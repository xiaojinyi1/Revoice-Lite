"""Quality control: deterministic rules, ASR replay checks and optional AI review."""
from __future__ import annotations

import base64
import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Mapping

from ..ai import AIClient, build_quality_prompts, parse_quality_response
from ..db import transaction
from ..engines import get_asr_engine
from ..errors import AppError, TaskCancelled
from ..media import read_pcm16, wav_duration_ms
from ..utils import json_dumps, json_loads, new_id, resolve_under, sha256_bytes, utcnow
from . import artifacts as artifacts_service
from . import providers as providers_service
from .dubbing import latest_snapshot_row, snapshot_payload
from .projects import get_media, get_project, media_audio_path, media_source_path

logger = logging.getLogger(__name__)

VERDICT_ORDER = {"pass": 0, "warn": 1, "fail": 2}

RULE_MESSAGES: dict[str, dict[str, str]] = {
    "zh-CN": {
        "SEGMENT_RANGE_INVALID": "第 {idx} 段的时间轴无效（起止时间或范围越界）。",
        "SEGMENT_OVERLAP": "第 {idx} 段与上一段存在时间轴重叠。",
        "EMPTY_TEXT": "第 {idx} 段没有可用的文本。",
        "UNTRANSLATED_SEGMENT": "第 {idx} 段缺少译文，已回退使用原文配音。",
        "SEGMENT_NOT_RENDERED": "第 {idx} 段尚未生成配音音频。",
        "AUDIO_MISSING": "第 {idx} 段的配音音频文件缺失。",
        "AUDIO_INVALID": "第 {idx} 段的配音音频无法读取或格式不符合要求。",
        "DURATION_TRUNCATED": "第 {idx} 段超出时间槽，在最大变速后仍被截断。",
        "DURATION_OVERFLOW": "第 {idx} 段配音超出目标时间槽 {delta} ms，超过容差。",
        "ASR_MISMATCH": "第 {idx} 段语音回听与目标文本相似度为 {similarity}，低于阈值 {threshold}。",
    },
    "en": {
        "SEGMENT_RANGE_INVALID": "Segment {idx} has an invalid timeline range.",
        "SEGMENT_OVERLAP": "Segment {idx} overlaps the previous segment on the timeline.",
        "EMPTY_TEXT": "Segment {idx} has no usable text.",
        "UNTRANSLATED_SEGMENT": "Segment {idx} has no translation and fell back to source-language dubbing.",
        "SEGMENT_NOT_RENDERED": "Segment {idx} has no synthesized dubbing audio.",
        "AUDIO_MISSING": "The dubbing audio file for segment {idx} is missing.",
        "AUDIO_INVALID": "The dubbing audio file for segment {idx} cannot be read or has an invalid format.",
        "DURATION_TRUNCATED": "Segment {idx} exceeded its time slot and was truncated after maximum speed adjustment.",
        "DURATION_OVERFLOW": "Segment {idx} exceeds its target slot by {delta} ms, beyond tolerance.",
        "ASR_MISMATCH": "Replay of segment {idx} has similarity {similarity} to the target text, below threshold {threshold}.",
    },
    "ja": {
        "SEGMENT_RANGE_INVALID": "セグメント {idx} のタイムライン範囲が無効です。",
        "SEGMENT_OVERLAP": "セグメント {idx} が前のセグメントとタイムライン上で重なっています。",
        "EMPTY_TEXT": "セグメント {idx} に使用可能なテキストがありません。",
        "UNTRANSLATED_SEGMENT": "セグメント {idx} に翻訳がなく、原文の音声にフォールバックしました。",
        "SEGMENT_NOT_RENDERED": "セグメント {idx} の吹き替え音声がまだ生成されていません。",
        "AUDIO_MISSING": "セグメント {idx} の吹き替え音声ファイルが見つかりません。",
        "AUDIO_INVALID": "セグメント {idx} の吹き替え音声ファイルを読み込めないか、形式が不正です。",
        "DURATION_TRUNCATED": "セグメント {idx} は時間枠を超え、最大速度調整後も切り詰められました。",
        "DURATION_OVERFLOW": "セグメント {idx} は目標時間枠を {delta} ms 超過し、許容範囲を超えています。",
        "ASR_MISMATCH": "セグメント {idx} の聞き返し結果は目標テキストとの類似度が {similarity} で、閾値 {threshold} 未満です。",
    },
}

LABELS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "title": "配音质检报告",
        "version": "版本",
        "verdict": "最终结论",
        "local_verdict": "本地检查结论",
        "status": "报告状态",
        "ai_status": "AI 评审状态",
        "created": "生成时间",
        "summary": "结论摘要",
        "modalities": "模态与证据",
        "provider": "质检 Provider",
        "none": "无",
        "images": "抽样画面",
        "audio_clips": "原声/配音片段",
        "asr": "语音回听",
        "rules": "规则检查与语音回听",
        "issues": "问题列表",
        "no_issues": "未发现问题。",
        "asr_checks": "回听明细",
        "ai_review": "AI 评审",
        "degraded": "降级说明",
        "no_degradation": "无。",
        "segment": "片段",
        "expected": "目标文本",
        "heard": "回听文本",
        "similarity": "相似度",
        "passed": "通过",
        "failed": "未通过",
        "complete": "完整",
        "degraded_status": "已降级",
    },
    "en": {
        "title": "Dubbing Quality Report",
        "version": "Version",
        "verdict": "Final verdict",
        "local_verdict": "Local check verdict",
        "status": "Report status",
        "ai_status": "AI review status",
        "created": "Created at",
        "summary": "Summary",
        "modalities": "Modalities and evidence",
        "provider": "Quality provider",
        "none": "None",
        "images": "Sampled frames",
        "audio_clips": "Original/dubbed clips",
        "asr": "Speech replay",
        "rules": "Rules and speech replay",
        "issues": "Issues",
        "no_issues": "No issues found.",
        "asr_checks": "Replay details",
        "ai_review": "AI review",
        "degraded": "Degradations",
        "no_degradation": "None.",
        "segment": "Segment",
        "expected": "Expected text",
        "heard": "Heard text",
        "similarity": "Similarity",
        "passed": "Passed",
        "failed": "Failed",
        "complete": "Complete",
        "degraded_status": "Degraded",
    },
    "ja": {
        "title": "吹き替え品質レポート",
        "version": "バージョン",
        "verdict": "最終判定",
        "local_verdict": "ローカル検査判定",
        "status": "レポート状態",
        "ai_status": "AI レビュー状態",
        "created": "作成日時",
        "summary": "要約",
        "modalities": "モダリティと証拠",
        "provider": "品質プロバイダー",
        "none": "なし",
        "images": "抽出フレーム",
        "audio_clips": "原音/吹き替えクリップ",
        "asr": "聞き返し",
        "rules": "ルール検査と聞き返し",
        "issues": "問題一覧",
        "no_issues": "問題は見つかりませんでした。",
        "asr_checks": "聞き返し詳細",
        "ai_review": "AI レビュー",
        "degraded": "劣化・スキップ",
        "no_degradation": "なし。",
        "segment": "セグメント",
        "expected": "対象テキスト",
        "heard": "聞き取りテキスト",
        "similarity": "類似度",
        "passed": "合格",
        "failed": "不合格",
        "complete": "完全",
        "degraded_status": "劣化",
    },
}


def _labels(language: str) -> dict[str, str]:
    return LABELS.get(language) or LABELS["zh-CN"]


def _combine_verdicts(verdicts: list[str | None]) -> str:
    result = "pass"
    for verdict in verdicts:
        if verdict and VERDICT_ORDER.get(verdict, 0) > VERDICT_ORDER[result]:
            result = verdict
    return result


def _normalise_for_asr(text: str) -> str:
    return re.sub(r"[\W_]+", "", (text or "").lower(), flags=re.UNICODE)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        current = [i]
        for j, ch_b in enumerate(b, start=1):
            insert = current[j - 1] + 1
            delete = previous[j] + 1
            replace = previous[j - 1] + (ch_a != ch_b)
            current.append(min(insert, delete, replace))
        previous = current
    return previous[-1]


def similarity_ratio(expected: str, heard: str) -> float:
    left = _normalise_for_asr(expected)
    right = _normalise_for_asr(heard)
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    return max(0.0, 1.0 - _levenshtein(left, right) / max(len(left), len(right)))


def _issue(
    code: str,
    severity: str,
    *,
    language: str,
    segment_id: str | None = None,
    idx: int | None = None,
    source: str = "rule",
    **params: Any,
) -> dict[str, Any]:
    template = RULE_MESSAGES.get(language, RULE_MESSAGES["zh-CN"]).get(
        code, RULE_MESSAGES["en"].get(code, code)
    )
    try:
        message = template.format(**params)
    except (KeyError, ValueError):
        message = template
    return {
        "code": code,
        "severity": severity,
        "source": source,
        "segment_id": segment_id,
        "idx": idx,
        "message_key": code,
        "params": params,
        "message": message,
    }


def _even_positions(count: int, total: int) -> list[int]:
    if count <= 0 or total <= 0:
        return []
    count = min(count, total)
    if count == total:
        return list(range(total))
    width = total / count
    return [min(total - 1, int((index + 0.5) * width)) for index in range(count)]


def _check_segment_rules(
    ctx,
    snapshot: Mapping[str, Any],
    media: Mapping[str, Any],
    *,
    language: str,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    segments = list(snapshot.get("segments") or [])
    duration_ms = int(media.get("duration_ms") or 0)
    tolerance = int(ctx.settings.quality_duration_tolerance_ms)
    previous_end = 0
    for position, segment in enumerate(segments):
        identifier = str(segment.get("id") or "")
        idx = int(segment.get("idx", position))
        start = int(segment.get("start_ms") or 0)
        end = int(segment.get("end_ms") or 0)
        if start < 0 or end <= start or (duration_ms and end > duration_ms + tolerance):
            issues.append(
                _issue("SEGMENT_RANGE_INVALID", "fail", language=language, segment_id=identifier, idx=idx)
            )
        elif start < previous_end:
            issues.append(
                _issue("SEGMENT_OVERLAP", "warn", language=language, segment_id=identifier, idx=idx)
            )
        previous_end = max(previous_end, end)
        source_text = str(segment.get("text") or "").strip()
        tts_text = str(segment.get("tts_text") or "").strip()
        translated = str(segment.get("translated_text") or "").strip()
        if not tts_text or not source_text:
            issues.append(_issue("EMPTY_TEXT", "fail", language=language, segment_id=identifier, idx=idx))
        if segment.get("use_translation") and not translated:
            issues.append(
                _issue("UNTRANSLATED_SEGMENT", "warn", language=language, segment_id=identifier, idx=idx)
            )
        audio_relative = segment.get("audio_path")
        if not segment.get("generation_id") or not audio_relative:
            issues.append(
                _issue("SEGMENT_NOT_RENDERED", "fail", language=language, segment_id=identifier, idx=idx)
            )
            continue
        try:
            audio_path = resolve_under(ctx.settings.data_dir, audio_relative)
        except AppError:
            audio_path = None
        if audio_path is None or not audio_path.is_file():
            issues.append(
                _issue("AUDIO_MISSING", "fail", language=language, segment_id=identifier, idx=idx)
            )
            continue
        try:
            rate, channels, _samples = read_pcm16(audio_path)
            if rate != 24_000 or channels != 1:
                raise ValueError("non-canonical audio")
            actual_ms = wav_duration_ms(audio_path)
        except (AppError, ValueError):
            issues.append(
                _issue("AUDIO_INVALID", "fail", language=language, segment_id=identifier, idx=idx)
            )
            continue
        target_ms = max(0, end - start)
        reported_ms = int(segment.get("duration_ms") or 0)
        if segment.get("truncated"):
            issues.append(
                _issue("DURATION_TRUNCATED", "warn", language=language, segment_id=identifier, idx=idx)
            )
        overflow = max(reported_ms, actual_ms) - target_ms
        if overflow > tolerance:
            issues.append(
                _issue(
                    "DURATION_OVERFLOW",
                    "fail",
                    language=language,
                    segment_id=identifier,
                    idx=idx,
                    delta=overflow,
                )
            )
    return issues


def _run_asr_checks(
    ctx,
    snapshot: Mapping[str, Any],
    *,
    language: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str, list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    degradations: list[dict[str, Any]] = []
    engine = get_asr_engine(ctx.settings)
    threshold = float(ctx.settings.quality_similarity_threshold)
    checked = 0
    for position, segment in enumerate(snapshot.get("segments") or []):
        idx = int(segment.get("idx", position))
        identifier = str(segment.get("id") or "")
        expected = str(segment.get("tts_text") or segment.get("translated_text") or segment.get("text") or "").strip()
        audio_relative = segment.get("audio_path")
        if not audio_relative:
            continue
        try:
            audio_path = resolve_under(ctx.settings.data_dir, audio_relative)
        except AppError:
            continue
        if not audio_path.is_file():
            continue
        try:
            result = engine.transcribe(audio_path, language=segment.get("language") or "zh-CN")
            heard = " ".join(item.text for item in result.segments).strip()
        except Exception as exc:  # ASR is an optional verification layer; keep rule results.
            logger.warning("ASR replay failed for segment %s: %s", identifier, exc)
            degradations.append(
                {
                    "code": "ASR_FAILED",
                    "modality": "asr",
                    "severity": "warning",
                    "message": f"ASR replay failed: {str(exc)[:300]}",
                }
            )
            return issues, checks, "degraded", degradations
        similarity = round(similarity_ratio(expected, heard), 4)
        passed = similarity >= threshold
        checks.append(
            {
                "segment_id": identifier,
                "idx": idx,
                "expected": expected,
                "heard": heard,
                "similarity": similarity,
                "threshold": threshold,
                "passed": passed,
            }
        )
        checked += 1
        if not passed:
            severity = "fail" if similarity < 0.35 else "warn"
            issues.append(
                _issue(
                    "ASR_MISMATCH",
                    severity,
                    language=language,
                    segment_id=identifier,
                    idx=idx,
                    source="asr",
                    similarity=similarity,
                    threshold=threshold,
                )
            )
    return issues, checks, "ok" if checked > 0 else "skipped", degradations


def _local_report(
    ctx,
    snapshot: Mapping[str, Any],
    media: Mapping[str, Any],
    *,
    language: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    degradations: list[dict[str, Any]] = []
    rule_issues = _check_segment_rules(ctx, snapshot, media, language=language)
    asr_issues, checks, asr_status, asr_degradations = _run_asr_checks(ctx, snapshot, language=language)
    degradations.extend(asr_degradations)
    issues = sorted(
        rule_issues + asr_issues,
        key=lambda item: (int(item.get("idx") if item.get("idx") is not None else 10**9), item.get("code", "")),
    )
    verdict = _combine_verdicts([issue["severity"] for issue in issues])
    counts = {
        "total": len(issues),
        "fail": sum(1 for issue in issues if issue["severity"] == "fail"),
        "warn": sum(1 for issue in issues if issue["severity"] == "warn"),
        "info": sum(1 for issue in issues if issue["severity"] == "info"),
    }
    passed = sum(1 for check in checks if check["passed"])
    rule_report = {
        "verdict": verdict,
        "issues": issues,
        "counts": counts,
        "segments_checked": len(snapshot.get("segments") or []),
        "asr": {
            "status": asr_status,
            "checked": len(checks),
            "passed": passed,
            "failed": len(checks) - passed,
            "threshold": float(ctx.settings.quality_similarity_threshold),
            "checks": checks,
        },
    }
    return rule_report, degradations


def _extract_evidence(
    ctx,
    snapshot: Mapping[str, Any],
    media: Mapping[str, Any],
    *,
    evidence_dir: Path,
    send_vision: bool,
    send_audio: bool,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract sampled visual/audio evidence. Returns payloads, manifest, local entries and failures."""
    image_payloads: list[dict[str, Any]] = []
    audio_payloads: list[dict[str, Any]] = []
    image_manifest: list[dict[str, Any]] = []
    audio_manifest: list[dict[str, Any]] = []
    degradations: list[dict[str, Any]] = []
    evidence_dir.mkdir(parents=True, exist_ok=True)
    segments = list(snapshot.get("segments") or [])
    duration_ms = max(1, int(media.get("duration_ms") or 0))
    if send_vision:
        frame_count = min(int(ctx.settings.quality_max_images), 24)
        positions = _even_positions(frame_count, duration_ms)
        if not positions:
            degradations.append(
                {
                    "code": "NO_EVIDENCE_SAMPLED",
                    "modality": "vision",
                    "severity": "warning",
                    "message": "No frames were sampled because quality_max_images is zero or media has no duration",
                }
            )
        else:
            try:
                source = media_source_path(ctx, media)
            except AppError as exc:
                source = None
                degradations.append(
                    {
                        "code": "EVIDENCE_EXTRACTION_FAILED",
                        "modality": "vision",
                        "severity": "warning",
                        "message": exc.message,
                    }
                )
            if source is not None:
                for number, at_ms in enumerate(positions, start=1):
                    destination = evidence_dir / f"frame_{number:02d}.jpg"
                    try:
                        ctx.media.extract_frame(source, destination, at_ms=at_ms)
                        raw = destination.read_bytes()
                    except Exception as exc:
                        destination.unlink(missing_ok=True)
                        degradations.append(
                            {
                                "code": "EVIDENCE_EXTRACTION_FAILED",
                                "modality": "vision",
                                "severity": "warning",
                                "message": f"Frame at {at_ms} ms failed: {str(exc)[:200]}",
                            }
                        )
                        continue
                    image_payloads.append(
                        {"mime_type": "image/jpeg", "data_base64": base64.b64encode(raw).decode("ascii")}
                    )
                    image_manifest.append(
                        {
                            "filename": f"evidence/{destination.name}",
                            "at_ms": at_ms,
                            "bytes": len(raw),
                            "sha256": sha256_bytes(raw),
                            "mime_type": "image/jpeg",
                        }
                    )
    if send_audio:
        clip_segments = max(0, min(int(ctx.settings.quality_max_audio_clips), 12))
        selected = [_even_positions(clip_segments, len(segments))] if segments else []
        positions = selected[0] if selected else []
        if not positions:
            degradations.append(
                {
                    "code": "NO_EVIDENCE_SAMPLED",
                    "modality": "audio",
                    "severity": "warning",
                    "message": "No audio pairs were sampled because quality_max_audio_clips is zero or there are no segments",
                }
            )
        try:
            source_audio = media_audio_path(ctx, media)
        except AppError as exc:
            source_audio = None
            degradations.append(
                {
                    "code": "EVIDENCE_EXTRACTION_FAILED",
                    "modality": "audio",
                    "severity": "warning",
                    "message": exc.message,
                }
            )
        if source_audio is not None:
            for position in positions:
                segment = segments[position]
                identifier = str(segment.get("id") or "")
                idx = int(segment.get("idx", position))
                start_ms = int(segment.get("start_ms") or 0)
                end_ms = int(segment.get("end_ms") or start_ms + 1)
                clip_ms = max(250, min(end_ms - start_ms, 12_000))
                original_destination = evidence_dir / f"segment_{idx:04d}_original.wav"
                dub_destination = evidence_dir / f"segment_{idx:04d}_dub.wav"
                try:
                    ctx.media.cut_audio_clip(
                        source_audio,
                        original_destination,
                        start_ms=start_ms,
                        duration_ms=clip_ms,
                    )
                    dub_source = resolve_under(ctx.settings.data_dir, segment.get("audio_path") or "")
                    if not dub_source.is_file():
                        raise AppError("AUDIO_MISSING", "Dubbed segment audio is missing")
                    shutil.copy2(dub_source, dub_destination)
                except Exception as exc:
                    original_destination.unlink(missing_ok=True)
                    dub_destination.unlink(missing_ok=True)
                    degradations.append(
                        {
                            "code": "EVIDENCE_EXTRACTION_FAILED",
                            "modality": "audio",
                            "severity": "warning",
                            "message": f"Audio pair for segment {idx} failed: {str(exc)[:200]}",
                        }
                    )
                    continue
                for role, path in (("original", original_destination), ("dub", dub_destination)):
                    raw = path.read_bytes()
                    audio_payloads.append(
                        {"mime_type": "audio/wav", "data_base64": base64.b64encode(raw).decode("ascii")}
                    )
                    audio_manifest.append(
                        {
                            "segment_id": identifier,
                            "idx": idx,
                            "role": role,
                            "filename": f"evidence/{path.name}",
                            "start_ms": start_ms,
                            "clip_ms": clip_ms,
                            "bytes": len(raw),
                            "sha256": sha256_bytes(raw),
                            "mime_type": "audio/wav",
                        }
                    )
    return (
        {"images": image_payloads, "audio": audio_payloads},
        image_manifest,
        audio_manifest,
        degradations,
    )


def _markdown_report(
    payload: Mapping[str, Any],
    *,
    language: str,
    project: Mapping[str, Any],
) -> str:
    labels = _labels(language)
    rules = payload["rules"]
    evidence = payload["evidence"]
    ai = payload.get("ai")
    lines: list[str] = []
    lines.append(f"# {labels['title']}")
    lines.append("")
    lines.append(f"- **{labels['version']}**: {payload['version_no']}")
    lines.append(f"- **{labels['verdict']}**: {payload['final_verdict']}")
    lines.append(f"- **{labels['local_verdict']}**: {payload['overall_verdict']}")
    lines.append(f"- **{labels['status']}**: {labels['complete'] if payload['status'] == 'complete' else labels['degraded_status']}")
    lines.append(f"- **{labels['ai_status']}**: {payload['ai_status']}")
    lines.append(f"- **{labels['created']}**: {payload['created_at']}")
    lines.append("")
    lines.append(f"## {labels['summary']}")
    lines.append("")
    counts = rules.get("counts") or {}
    lines.append(
        f"- {labels['issues']}: {counts.get('total', 0)} "
        f"(fail: {counts.get('fail', 0)}, warn: {counts.get('warn', 0)}, info: {counts.get('info', 0)})"
    )
    if ai and ai.get("summary"):
        lines.append(f"- {labels['ai_review']}: {ai['summary']}")
    lines.append("")
    lines.append(f"## {labels['modalities']}")
    lines.append("")
    modalities = evidence.get("modalities") or {}
    lines.append(f"- {labels['images']}: {modalities.get('counts', {}).get('images', 0)}")
    lines.append(f"- {labels['audio_clips']}: {modalities.get('counts', {}).get('audio_clips', 0)}")
    lines.append(f"- {labels['asr']}: {modalities.get('asr_status', 'skipped')}")
    provider = evidence.get("provider")
    lines.append(
        f"- {labels['provider']}: "
        + (f"{provider.get('name')} ({provider.get('protocol')}, {provider.get('model') or '-'})" if provider else labels['none'])
    )
    lines.append(f"- {labels['verdict']}: {payload['final_verdict']}")
    lines.append("")
    lines.append(f"## {labels['rules']}")
    lines.append("")
    issues = rules.get("issues") or []
    if issues:
        for issue in issues:
            segment = f" [{labels['segment']} {issue.get('idx')}]" if issue.get("idx") is not None else ""
            lines.append(f"- **{issue.get('severity', '').upper()}** {issue.get('code')}{segment}: {issue.get('message', '')}")
    else:
        lines.append(labels["no_issues"])
    lines.append("")
    asr_checks = (rules.get("asr") or {}).get("checks") or []
    if asr_checks:
        lines.append(f"### {labels['asr_checks']}")
        lines.append("")
        for check in asr_checks:
            status = labels["passed"] if check.get("passed") else labels["failed"]
            lines.append(
                f"- {labels['segment']} {check.get('idx')} — {status} — "
                f"{labels['similarity']}: {check.get('similarity')} — "
                f"{labels['expected']}: {check.get('expected')} — "
                f"{labels['heard']}: {check.get('heard')}"
            )
        lines.append("")
    lines.append(f"## {labels['ai_review']}")
    lines.append("")
    if ai and ai.get("summary"):
        lines.append(f"**{ai.get('verdict', '')}**: {ai.get('summary')}")
        lines.append("")
        for issue in ai.get("issues") or []:
            lines.append(f"- **{issue.get('severity', '').upper()}** {issue.get('message', '')}")
    elif payload["ai_status"] == "unconfigured":
        lines.append(labels["none"])
    else:
        lines.append(str((ai or {}).get("error") or (ai or {}).get("message") or payload["ai_status"]))
    lines.append("")
    lines.append(f"## {labels['degraded']}")
    lines.append("")
    degradations = evidence.get("degradations") or []
    if degradations:
        for item in degradations:
            lines.append(f"- **{item.get('code')}** ({item.get('modality', '-')}): {item.get('message', '')}")
    else:
        lines.append(labels["no_degradation"])
    lines.append("")
    return "\n".join(lines)


def report_payload(conn, row: Any) -> dict[str, Any]:
    snapshot = conn.execute(
        "SELECT project_id, media_id FROM dubbing_snapshots WHERE id = ?", (row["snapshot_id"],)
    ).fetchone()
    project_id = snapshot["project_id"] if snapshot else ""
    rules = json_loads(row["rules_json"], {})
    ai = json_loads(row["ai_result_json"], None)
    evidence = json_loads(row["evidence_json"], {})
    artifacts: list[dict[str, Any]] = []
    if project_id:
        try:
            for artifact in artifacts_service.list_artifacts(conn, project_id):
                if artifact.get("meta", {}).get("report_id") == row["id"]:
                    artifacts.append(artifact)
        except AppError:
            artifacts = []
    payload = {
        "id": row["id"],
        "project_id": project_id,
        "snapshot_id": row["snapshot_id"],
        "version": int(row["version_no"]),
        "version_no": int(row["version_no"]),
        "status": row["status"],
        "overall_verdict": row["overall_verdict"],
        "final_verdict": row["final_verdict"],
        "ai_status": row["ai_status"],
        "rules": rules,
        "issues": rules.get("issues") or [],
        "asr_checks": (rules.get("asr") or {}).get("checks") or [],
        "summary": rules.get("counts") or {},
        "ai": ai,
        "evidence": evidence,
        "evidence_cleared": bool(row["evidence_cleared"]),
        "created_at": row["created_at"],
        "artifacts": artifacts,
    }
    return payload


def get_report(conn, project_id: str, report_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT q.* FROM quality_reports q
          JOIN dubbing_snapshots s ON s.id = q.snapshot_id
         WHERE q.id = ? AND s.project_id = ?
        """,
        (report_id, project_id),
    ).fetchone()
    if row is None:
        raise AppError("REPORT_NOT_FOUND", "Quality report was not found")
    return report_payload(conn, row)


def list_reports(conn, project_id: str, *, snapshot_id: str | None = None) -> list[dict[str, Any]]:
    get_project(conn, project_id)
    params: list[Any] = [project_id]
    clause = ""
    if snapshot_id:
        clause = " AND q.snapshot_id = ?"
        params.append(snapshot_id)
    rows = conn.execute(
        f"""
        SELECT q.* FROM quality_reports q
          JOIN dubbing_snapshots s ON s.id = q.snapshot_id
         WHERE s.project_id = ?{clause}
         ORDER BY q.created_at DESC, q.version_no DESC
        """,
        params,
    ).fetchall()
    return [report_payload(conn, row) for row in rows]


def latest_report(conn, project_id: str, *, snapshot_id: str | None = None) -> dict[str, Any] | None:
    rows = list_reports(conn, project_id, snapshot_id=snapshot_id)
    return rows[0] if rows else None


def clear_evidence(ctx, conn, project_id: str, report_id: str) -> dict[str, Any]:
    """Remove stored QA evidence payloads/files while keeping the report itself."""
    report = get_report(conn, project_id, report_id)
    report_dir = resolve_under(ctx.settings.data_dir, "quality", report_id)
    evidence_dir = report_dir / "evidence"
    if evidence_dir.is_dir():
        shutil.rmtree(evidence_dir)
    evidence = dict(report.get("evidence") or {})
    modalities = dict(evidence.get("modalities") or {})
    cleared_at = utcnow()
    evidence["images"] = []
    evidence["audio_clips"] = []
    evidence["cleared"] = True
    evidence["cleared_at"] = cleared_at
    if modalities:
        modalities["images_sent"] = False
        modalities["audio_sent"] = False
        modalities["cleared"] = True
        evidence["modalities"] = modalities
    with transaction(conn, immediate=True):
        updated = conn.execute(
            """
            UPDATE quality_reports
               SET evidence_json = ?, evidence_cleared = 1
             WHERE id = ?
            """,
            (json_dumps(evidence), report_id),
        )
        if updated.rowcount == 0:
            raise AppError("QUALITY_REPORT_NOT_FOUND", "Quality report not found")
    json_path = report_dir / "report.json"
    if json_path.is_file():
        try:
            payload = json_loads(json_path.read_text(encoding="utf-8"), {})
            payload["evidence"] = evidence
            payload["evidence_cleared"] = True
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            json_path.write_bytes(raw)
            # The JSON report is a registered, checksummed artifact; keep its metadata in sync.
            with transaction(conn, immediate=True):
                conn.execute(
                    """
                    UPDATE artifacts
                       SET size_bytes = ?, sha256 = ?
                     WHERE project_id = ? AND kind = 'quality_report_json'
                       AND json_extract(meta_json, '$.report_id') = ?
                    """,
                    (len(raw), sha256_bytes(raw), project_id, report_id),
                )
        except (OSError, ValueError):
            logger.warning("Could not update stored quality report JSON for %s", report_id)
    return get_report(conn, project_id, report_id)


def run_quality(
    ctx,
    conn,
    project_id: str,
    *,
    snapshot_id: str | None = None,
    qa_focus: str | None = None,
    ui_language: str = "zh-CN",
    use_vision: bool = True,
    use_audio: bool = True,
    progress: Callable[[int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    project = get_project(conn, project_id)
    language = ui_language if ui_language in LABELS else "zh-CN"
    snapshot_row = latest_snapshot_row(conn, project_id, snapshot_id)
    snapshot = snapshot_payload(conn, snapshot_row)
    media = get_media(conn, project_id, snapshot["media_id"])
    if progress:
        progress(5, "Evaluating local rules and speech replay")
    if cancel_check and cancel_check():
        raise TaskCancelled()
    rules, degradations = _local_report(ctx, snapshot, media, language=language)
    if progress:
        progress(30, "Local checks complete")
    if cancel_check and cancel_check():
        raise TaskCancelled()

    report_id = new_id()
    version_row = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) + 1 AS next_version FROM quality_reports WHERE snapshot_id = ?",
        (snapshot["id"],),
    ).fetchone()
    version_no = int(version_row["next_version"])
    report_dir = resolve_under(ctx.settings.data_dir, "quality", report_id)
    evidence_dir = report_dir / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)

    bound = providers_service.bound_provider(ctx, conn, "quality")
    provider_payload: dict[str, Any] | None = bound[0] if bound else None
    provider_spec = bound[1] if bound else None
    capabilities = (provider_payload or {}).get("capabilities") or {}
    send_vision = bool(bound and use_vision and capabilities.get("vision"))
    send_audio = bool(bound and use_audio and capabilities.get("audio"))
    if bound:
        if use_vision and not capabilities.get("vision"):
            degradations.append(
                {
                    "code": "CAPABILITY_DISABLED",
                    "modality": "vision",
                    "severity": "warning",
                    "message": "The bound quality provider has vision disabled; sampled frames were not sent",
                }
            )
        if use_audio and not capabilities.get("audio"):
            degradations.append(
                {
                    "code": "CAPABILITY_DISABLED",
                    "modality": "audio",
                    "severity": "warning",
                    "message": "The bound quality provider has audio disabled; audio clips were not sent",
                }
            )
    else:
        degradations.append(
            {
                "code": "NO_QUALITY_PROVIDER",
                "modality": "ai",
                "severity": "warning",
                "message": "No quality AI provider is bound; only rule checks and ASR replay are available",
            }
        )

    if send_vision or send_audio:
        if progress:
            progress(45, "Sampling QA evidence")
        evidence_payloads, image_manifest, audio_manifest, evidence_degradations = _extract_evidence(
            ctx,
            snapshot,
            media,
            evidence_dir=evidence_dir,
            send_vision=send_vision,
            send_audio=send_audio,
        )
        degradations.extend(evidence_degradations)
    else:
        evidence_payloads = {"images": [], "audio": []}
        image_manifest, audio_manifest = [], []

    if send_vision and not image_manifest:
        degradations.append(
            {
                "code": "NO_EVIDENCE_SAMPLED",
                "modality": "vision",
                "severity": "warning",
                "message": "Vision delivery was requested but no frame evidence could be prepared",
            }
        )
    if send_audio and not audio_manifest:
        degradations.append(
            {
                "code": "NO_EVIDENCE_SAMPLED",
                "modality": "audio",
                "severity": "warning",
                "message": "Audio delivery was requested but no audio evidence could be prepared",
            }
        )
    if cancel_check and cancel_check():
        raise TaskCancelled()

    ai_status = "unconfigured"
    ai_result: dict[str, Any] | None = None
    modalities_sent = {
        "text": False,
        "vision": bool(evidence_payloads.get("images")),
        "audio": bool(evidence_payloads.get("audio")),
        "images": len(image_manifest),
        "audio_clips": len(audio_manifest),
    }
    if bound is not None and provider_spec is not None and provider_payload is not None:
        system, user = build_quality_prompts(
            snapshot["segments"],
            rules,
            source_language=project.get("source_language") or "auto",
            target_language=project.get("target_language") or "zh-CN",
            qa_focus=qa_focus,
            ui_language=language,
            evidence_manifest={
                "images": image_manifest,
                "audio": audio_manifest,
            },
            modalities=modalities_sent,
        )
        request_evidence = None
        if evidence_payloads["images"] or evidence_payloads["audio"]:
            request_evidence = {
                "images": evidence_payloads["images"],
                "audio": evidence_payloads["audio"],
            }
        try:
            if progress:
                progress(60, "Requesting AI quality review")
            text = AIClient(provider_spec).complete_text(
                system,
                user,
                task="quality",
                evidence=request_evidence,
            )
            parsed = parse_quality_response(
                text,
                {str(segment.get("id")) for segment in snapshot["segments"]},
            )
            ai_status = "succeeded"
            modalities_sent["text"] = True
            ai_result = {
                **parsed,
                "provider": provider_payload,
                "modalities_sent": modalities_sent,
                "qa_focus": qa_focus or "",
            }
        except TaskCancelled:
            raise
        except Exception as exc:
            if isinstance(exc, AppError):
                code = exc.code
                message = exc.message
            else:
                code = "AI_REQUEST_FAILED"
                message = str(exc)
            logger.warning("Quality AI review failed: %s %s", code, message)
            ai_status = "failed"
            ai_result = {
                "provider": provider_payload,
                "modalities_sent": modalities_sent,
                "error_code": code,
                "error": message,
                "qa_focus": qa_focus or "",
            }
            degradations.append(
                {
                    "code": "AI_FAILED",
                    "modality": "ai",
                    "severity": "error",
                    "message": message,
                }
            )
    if cancel_check and cancel_check():
        raise TaskCancelled()
    if progress:
        progress(85, "Writing quality report")

    overall_verdict = rules["verdict"]
    ai_verdict = ai_result.get("verdict") if ai_status == "succeeded" and ai_result else None
    final_verdict = _combine_verdicts([overall_verdict, ai_verdict])
    status = "complete" if ai_status == "succeeded" and not degradations else "degraded"
    evidence_doc = {
        "modalities": {
            "rule": True,
            "asr": (rules.get("asr") or {}).get("status") == "ok",
            "asr_status": (rules.get("asr") or {}).get("status"),
            "text_ai": ai_status == "succeeded",
            "vision": modalities_sent["vision"],
            "audio": modalities_sent["audio"],
            "requested": {"vision": bool(use_vision), "audio": bool(use_audio)},
            "capabilities": {
                "vision": bool(capabilities.get("vision")),
                "audio": bool(capabilities.get("audio")),
            },
            "counts": {
                "images": len(image_manifest),
                "audio_clips": len(audio_manifest),
                "audio_pairs": len(audio_manifest) // 2,
                "segments": len(snapshot["segments"]),
            },
        },
        "provider": provider_payload,
        "images": image_manifest,
        "audio_clips": audio_manifest,
        "degradations": degradations,
        "privacy": {
            "images_sent": modalities_sent["vision"],
            "audio_sent": modalities_sent["audio"],
            "note": "Only sampled frames and a small number of segment clips are sent; media is never sent as a whole.",
        },
    }
    now = utcnow()
    with transaction(conn, immediate=True):
        conn.execute(
            """
            INSERT INTO quality_reports(
                id, snapshot_id, version_no, status, overall_verdict, rules_json,
                ai_status, ai_result_json, evidence_json, evidence_cleared, final_verdict, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                report_id,
                snapshot["id"],
                version_no,
                status,
                overall_verdict,
                json_dumps(rules),
                ai_status,
                json_dumps(ai_result) if ai_result is not None else None,
                json_dumps(evidence_doc),
                final_verdict,
                now,
            ),
        )
    payload = {
        "id": report_id,
        "project_id": project_id,
        "snapshot_id": snapshot["id"],
        "version": version_no,
        "version_no": version_no,
        "status": status,
        "overall_verdict": overall_verdict,
        "final_verdict": final_verdict,
        "ai_status": ai_status,
        "rules": rules,
        "ai": ai_result,
        "evidence": evidence_doc,
        "evidence_cleared": False,
        "created_at": now,
    }
    report_dir.mkdir(parents=True, exist_ok=True)
    json_path = report_dir / "report.json"
    markdown_path = report_dir / "report.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    markdown_path.write_text(
        _markdown_report(payload, language=language, project=project),
        encoding="utf-8",
    )
    artifacts = []
    for kind, path, mime_type in (
        ("quality_report_json", json_path, "application/json"),
        ("quality_report_md", markdown_path, "text/markdown; charset=utf-8"),
    ):
        artifacts.append(
            artifacts_service.register_artifact(
                ctx,
                conn,
                project_id=project_id,
                kind=kind,
                path=path,
                mime_type=mime_type,
                meta={
                    "report_id": report_id,
                    "snapshot_id": snapshot["id"],
                    "version_no": version_no,
                    "export_filename": f"quality_v{version_no}_{report_id[:8]}.{'json' if kind.endswith('json') else 'md'}",
                },
                task_id=task_id,
            )
        )
    if progress:
        progress(100, "Quality report ready")
    row = conn.execute("SELECT * FROM quality_reports WHERE id = ?", (report_id,)).fetchone()
    result = report_payload(conn, row)
    result["artifacts"] = artifacts
    return result
