"""AI content-to-video matching reports.

A match report compares a piece of speech (an existing transcription or text
synthesized with a voice) with a video's visuals and timeline.  The feature is
intentionally independent from dubbing quality review: it answers whether the
spoken content fits the picture, with explicit scores, confidence, per-segment
verdicts and mismatch reasons.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Mapping

from ..ai import AIClient, build_match_prompts, parse_match_response
from ..db import transaction
from ..engines import get_tts_engine
from ..errors import AppError, TaskCancelled
from ..media import ensure_canonical_wav
from ..utils import json_dumps, json_loads, new_id, resolve_under, sha256_bytes, utcnow
from . import artifacts as artifacts_service
from . import providers as providers_service
from . import transcription as transcription_service
from . import voices as voices_service
from .projects import get_media, get_project, list_media, media_source_path

logger = logging.getLogger(__name__)

MAX_TEXT_CHARS = 20000
MAX_SEGMENTS = 100
MAX_IMAGES_CAP = 24
MAX_AUDIO_CLIP_CAP = 12
MAX_AUDIO_CLIP_MS = 12000

WEIGHTS: dict[str, float] = {
    "semantic": 0.4,
    "timing": 0.25,
    "visual": 0.2,
    "audio": 0.15,
}

UI_LANGUAGES = ("zh-CN", "en", "ja")

CHECK_MESSAGES: dict[str, dict[str, str]] = {
    "zh-CN": {
        "EMPTY_TEXT": "文本源包含空分段，已跳过。",
        "SEGMENT_OUTSIDE_VIDEO": "分段 {idx} 位于视频时长之外（起点 {start_ms} ms，视频 {video_duration_ms} ms）。",
        "SEGMENT_ENDS_AFTER_VIDEO": "分段 {idx} 超出视频结尾（结束 {end_ms} ms，视频 {video_duration_ms} ms）。",
        "SPEECH_ENDS_EARLY": "合成语音在 {speech_end_ms} ms 结束，明显早于视频长度 {video_duration_ms} ms。",
        "TIMELINE_ESTIMATED": "未提供语音，时间轴按文本长度比例估算。",
    },
    "en": {
        "EMPTY_TEXT": "The content source contained an empty segment; it was skipped.",
        "SEGMENT_OUTSIDE_VIDEO": "Segment {idx} starts outside the video duration ({start_ms} ms vs {video_duration_ms} ms).",
        "SEGMENT_ENDS_AFTER_VIDEO": "Segment {idx} extends past the end of the video ({end_ms} ms vs {video_duration_ms} ms).",
        "SPEECH_ENDS_EARLY": "Synthesized speech ends at {speech_end_ms} ms, well before the video length of {video_duration_ms} ms.",
        "TIMELINE_ESTIMATED": "No voice was supplied; the timeline was estimated from text length.",
    },
    "ja": {
        "EMPTY_TEXT": "コンテンツソースに空のセグメントがあったためスキップしました。",
        "SEGMENT_OUTSIDE_VIDEO": "セグメント {idx} の開始位置が動画の長さを超えています（{start_ms} ms / 動画 {video_duration_ms} ms）。",
        "SEGMENT_ENDS_AFTER_VIDEO": "セグメント {idx} が動画の終わりを越えています（{end_ms} ms / 動画 {video_duration_ms} ms）。",
        "SPEECH_ENDS_EARLY": "合成音声は {speech_end_ms} ms で終了し、動画の長さ {video_duration_ms} ms より大幅に短いです。",
        "TIMELINE_ESTIMATED": "音声が指定されていないため、タイムラインは文字数比で推定しました。",
    },
}

LABELS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "title": "AI 内容-画面匹配报告",
        "project": "项目",
        "media": "视频",
        "source": "内容来源",
        "timeline": "时间轴模式",
        "status": "报告状态",
        "verdict": "匹配结论",
        "match_score": "匹配度",
        "confidence": "置信度",
        "ai_status": "AI 状态",
        "summary": "结论摘要",
        "dimensions": "维度评分",
        "dimension": "维度",
        "score": "分数",
        "reason": "理由",
        "segments": "逐段结果",
        "segment": "片段",
        "time": "时间",
        "text": "文本",
        "category": "类别",
        "mismatches": "不匹配片段",
        "no_mismatches": "没有不匹配片段。",
        "local_checks": "本地检查",
        "no_checks": "没有本地检查提示。",
        "degradations": "降级说明",
        "no_degradation": "无。",
        "evidence": "证据与隐私",
        "images": "抽样画面",
        "audio_clips": "语音片段",
        "speech": "完整合成语音",
        "cleared": "证据已清理",
        "weights": "维度权重",
        "thresholds": "判定阈值",
        "created": "生成时间",
        "provider": "匹配 Provider",
        "none": "无",
        "complete": "完整",
        "degraded": "已降级",
    },
    "en": {
        "title": "AI Content-to-Video Match Report",
        "project": "Project",
        "media": "Video",
        "source": "Content source",
        "timeline": "Timeline mode",
        "status": "Report status",
        "verdict": "Match verdict",
        "match_score": "Match score",
        "confidence": "Confidence",
        "ai_status": "AI status",
        "summary": "Summary",
        "dimensions": "Dimension scores",
        "dimension": "Dimension",
        "score": "Score",
        "reason": "Reason",
        "segments": "Segment results",
        "segment": "Segment",
        "time": "Time",
        "text": "Text",
        "category": "Category",
        "mismatches": "Mismatched segments",
        "no_mismatches": "No mismatched segments.",
        "local_checks": "Local checks",
        "no_checks": "No local check findings.",
        "degradations": "Degradations",
        "no_degradation": "None.",
        "evidence": "Evidence and privacy",
        "images": "Sampled frames",
        "audio_clips": "Audio clips",
        "speech": "Synthesized speech",
        "cleared": "Evidence cleared",
        "weights": "Dimension weights",
        "thresholds": "Verdict thresholds",
        "created": "Created at",
        "provider": "Match provider",
        "none": "None",
        "complete": "Complete",
        "degraded": "Degraded",
    },
    "ja": {
        "title": "AI 内容・映像マッチレポート",
        "project": "プロジェクト",
        "media": "動画",
        "source": "コンテンツソース",
        "timeline": "タイムライン方式",
        "status": "レポート状態",
        "verdict": "マッチ判定",
        "match_score": "マッチ度",
        "confidence": "信頼度",
        "ai_status": "AI 状態",
        "summary": "要約",
        "dimensions": "次元スコア",
        "dimension": "次元",
        "score": "スコア",
        "reason": "理由",
        "segments": "セグメント結果",
        "segment": "セグメント",
        "time": "時間",
        "text": "テキスト",
        "category": "カテゴリ",
        "mismatches": "不一致セグメント",
        "no_mismatches": "不一致セグメントはありません。",
        "local_checks": "ローカル検査",
        "no_checks": "ローカル検査の指摘はありません。",
        "degradations": "劣化・スキップ",
        "no_degradation": "なし。",
        "evidence": "証拠とプライバシー",
        "images": "抽出フレーム",
        "audio_clips": "音声クリップ",
        "speech": "合成音声",
        "cleared": "証拠を削除済み",
        "weights": "次元の重み",
        "thresholds": "判定しきい値",
        "created": "作成日時",
        "provider": "マッチプロバイダー",
        "none": "なし",
        "complete": "完全",
        "degraded": "劣化",
    },
}


def _labels(language: str) -> dict[str, str]:
    return LABELS.get(language) or LABELS["zh-CN"]


def _check_message(language: str, key: str, params: Mapping[str, Any] | None = None) -> str:
    messages = CHECK_MESSAGES.get(language) or CHECK_MESSAGES["zh-CN"]
    template = messages.get(key) or key
    try:
        return template.format(**dict(params or {}))
    except (KeyError, ValueError):
        return template


def _local_check(
    language: str,
    code: str,
    severity: str,
    *,
    message_key: str | None = None,
    params: Mapping[str, Any] | None = None,
    segment_id: str | None = None,
    idx: int | None = None,
) -> dict[str, Any]:
    values = dict(params or {})
    key = message_key or code
    return {
        "code": code,
        "severity": severity,
        "message_key": f"match.local.{key}",
        "params": values,
        "segment_id": segment_id,
        "idx": idx,
        "message": _check_message(language, key, values),
    }


def _even_positions(count: int, total: int) -> list[int]:
    if count <= 0 or total <= 0:
        return []
    count = min(count, total)
    if count == total:
        return list(range(total))
    width = total / count
    return [min(total - 1, int((index + 0.5) * width)) for index in range(count)]


def parse_text_segments(text: Any) -> list[dict[str, Any]]:
    """Split text into sentence-like match segments.

    Raises ``MATCH_TEXT_REQUIRED`` for empty content and ``MATCH_TEXT_TOO_LONG``
    when the raw text or the derived number of segments exceeds the limits.
    """
    raw = text.strip() if isinstance(text, str) else ""
    if not raw:
        raise AppError("MATCH_TEXT_REQUIRED", "Match text is required")
    if len(raw) > MAX_TEXT_CHARS:
        raise AppError(
            "MATCH_TEXT_TOO_LONG",
            f"Match text must be at most {MAX_TEXT_CHARS} characters",
        )
    # Split after sentence-ending punctuation (including CJK punctuation) and
    # on line breaks.  Avoid splitting decimal numbers such as "1.5".
    parts = re.split(r"(?<=[.!?。！？])(?=\s|$|[^\x00-\x7F])|\n+", raw)
    texts = [part.strip() for part in parts if part.strip()]
    if not texts:
        raise AppError("MATCH_TEXT_REQUIRED", "Match text is required")
    if len(texts) > MAX_SEGMENTS:
        raise AppError(
            "MATCH_TEXT_TOO_LONG",
            f"Match text must produce at most {MAX_SEGMENTS} segments",
        )
    return [
        {"id": f"text-{index}", "idx": index, "text": value}
        for index, value in enumerate(texts)
    ]


def _resolve_ui_language(value: Any) -> str:
    return value if isinstance(value, str) and value in UI_LANGUAGES else "zh-CN"


def _resolve_video_media(conn, project_id: str, media_id: str | None) -> dict[str, Any]:
    if media_id:
        media = get_media(conn, project_id, media_id)
        if not media.get("has_video"):
            raise AppError("NOT_VIDEO_MEDIA", "The selected media has no video track")
        return media
    media_items = list_media(conn, project_id)
    if not media_items:
        raise AppError("NO_MEDIA", "The project has no media")
    for media in media_items:
        if media.get("has_video"):
            return media
    raise AppError("NOT_VIDEO_MEDIA", "The project has no video media")


def _content_segments(
    conn,
    project: Mapping[str, Any],
    media: Mapping[str, Any],
    *,
    source: str,
    text: Any,
    voice: Mapping[str, Any] | None,
    voice_path: Path | None,
    evidence_dir: Path,
    language: str | None,
    use_reference_text: bool,
    language_default: str,
    cancel_check: Callable[[], bool] | None,
    ctx,
    labels_language: str,
) -> tuple[list[dict[str, Any]], str, str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """Build the match segments and their timeline.

    Returns ``(segments, timeline_mode, transcription_version_id,
    speech_manifest, pre_checks)``.  Speech is synthesized even when no AI
    provider is bound because it defines the content timeline.
    """
    pre_checks: list[dict[str, Any]] = []
    speech_manifest: list[dict[str, Any]] = []
    transcription_version_id: str | None = None
    voice_id_value = str(voice["id"]) if voice else None

    if source == "transcription":
        version = transcription_service.get_current_for_media(
            conn, project["id"], media["id"], require_current=True
        )
        transcription_version_id = str(version["id"])
        source_segments: list[dict[str, Any]] = []
        for item in version.get("segments") or []:
            value = item.get("text")
            value = value.strip() if isinstance(value, str) else ""
            if not value:
                pre_checks.append(
                    _local_check(
                        labels_language,
                        "EMPTY_TEXT",
                        "info",
                        segment_id=str(item.get("id") or ""),
                        idx=int(item.get("idx") or 0),
                    )
                )
                continue
            source_segments.append(
                {
                    "id": str(item.get("id")),
                    "text": value,
                    "start_ms": max(0, int(item.get("start_ms") or 0)),
                    "end_ms": max(0, int(item.get("end_ms") or 0)),
                }
            )
        if not source_segments:
            raise AppError("MATCH_TEXT_REQUIRED", "Transcription has no usable text")
    else:
        parsed = parse_text_segments(text)
        source_segments = [
            {
                "id": item["id"],
                "text": item["text"],
                "start_ms": 0,
                "end_ms": 0,
            }
            for item in parsed
        ]

    if not voice:
        if source == "transcription":
            segments = []
            for index, item in enumerate(source_segments):
                start = int(item["start_ms"])
                end = int(item["end_ms"])
                if end <= start:
                    end = start + 1
                segments.append(
                    {
                        "id": item["id"],
                        "idx": index,
                        "start_ms": start,
                        "end_ms": end,
                        "duration_ms": end - start,
                        "text": item["text"],
                    }
                )
            timeline_mode = "transcription"
        else:
            video_duration = max(1, int(media.get("duration_ms") or 0))
            total_chars = sum(max(1, len(item["text"])) for item in source_segments)
            segments = []
            consumed = 0
            cursor = 0
            for index, item in enumerate(source_segments):
                consumed += max(1, len(item["text"]))
                if index == len(source_segments) - 1:
                    end = video_duration
                else:
                    end = int(round(video_duration * consumed / total_chars))
                end = max(cursor + 1, min(video_duration, end))
                segments.append(
                    {
                        "id": item["id"],
                        "idx": index,
                        "start_ms": cursor,
                        "end_ms": end,
                        "duration_ms": end - cursor,
                        "text": item["text"],
                    }
                )
                cursor = end
            timeline_mode = "estimated"
            pre_checks.append(_local_check(labels_language, "TIMELINE_ESTIMATED", "info"))
        return segments, timeline_mode, transcription_version_id, speech_manifest, pre_checks

    # A voice turns the content source into synthesized speech, regardless of
    # whether the text came from a transcription or from user input.
    engine = get_tts_engine(ctx.settings)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    tts_language = language or str(voice.get("language") or language_default or "zh-CN")
    voice_reference = voice.get("reference_text") if use_reference_text else None
    segments = []
    cursor = 0
    for index, item in enumerate(source_segments):
        if cancel_check and cancel_check():
            raise TaskCancelled()
        destination = evidence_dir / f"speech_{index:02d}.wav"
        try:
            engine.synthesize(
                item["text"],
                language=tts_language,
                voice_path=voice_path,
                output_path=destination,
                reference_text=voice_reference,
                use_reference_text=bool(use_reference_text),
                cancel_check=cancel_check,
            )
        except TaskCancelled:
            raise
        except AppError:
            raise
        except Exception as exc:
            raise AppError("ENGINE_UNAVAILABLE", f"TTS synthesis failed: {exc}") from exc
        if cancel_check and cancel_check():
            raise TaskCancelled()
        try:
            duration_ms = ensure_canonical_wav(destination)
        except AppError as exc:
            raise AppError(
                "ENGINE_UNAVAILABLE",
                f"TTS engine returned invalid audio: {exc.message}",
            ) from exc
        if duration_ms <= 0:
            raise AppError("ENGINE_UNAVAILABLE", "TTS engine returned empty audio")
        start = cursor
        end = start + duration_ms
        segments.append(
            {
                "id": item["id"],
                "idx": index,
                "start_ms": start,
                "end_ms": end,
                "duration_ms": duration_ms,
                "text": item["text"],
            }
        )
        raw = destination.read_bytes()
        speech_manifest.append(
            {
                "segment_id": item["id"],
                "idx": index,
                "role": "tts",
                "start_ms": start,
                "duration_ms": duration_ms,
                "filename": f"evidence/{destination.name}",
                "bytes": len(raw),
                "sha256": sha256_bytes(raw),
                "mime_type": "audio/wav",
            }
        )
        cursor = end
    timeline_mode = "tts"
    return segments, timeline_mode, transcription_version_id, speech_manifest, pre_checks


def _local_checks(
    segments: list[dict[str, Any]],
    *,
    video_duration_ms: int,
    timeline_mode: str,
    language: str,
    pre_checks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    checks = list(pre_checks)
    for segment in segments:
        idx = int(segment["idx"])
        start = int(segment["start_ms"])
        end = int(segment["end_ms"])
        if start >= video_duration_ms:
            checks.append(
                _local_check(
                    language,
                    "SEGMENT_OUTSIDE_VIDEO",
                    "fail",
                    params={
                        "idx": idx,
                        "start_ms": start,
                        "video_duration_ms": video_duration_ms,
                    },
                    segment_id=str(segment["id"]),
                    idx=idx,
                )
            )
        elif end > video_duration_ms:
            checks.append(
                _local_check(
                    language,
                    "SEGMENT_ENDS_AFTER_VIDEO",
                    "warn",
                    params={
                        "idx": idx,
                        "end_ms": end,
                        "video_duration_ms": video_duration_ms,
                    },
                    segment_id=str(segment["id"]),
                    idx=idx,
                )
            )
    if timeline_mode == "tts" and segments:
        speech_end = max(int(segment["end_ms"]) for segment in segments)
        if video_duration_ms > 0 and speech_end < int(video_duration_ms * 0.8):
            checks.append(
                _local_check(
                    language,
                    "SPEECH_ENDS_EARLY",
                    "warn",
                    params={
                        "speech_end_ms": speech_end,
                        "video_duration_ms": video_duration_ms,
                    },
                )
            )
    return checks


def _frame_evidence(
    ctx,
    media: Mapping[str, Any],
    segments: list[dict[str, Any]],
    *,
    evidence_dir: Path,
    max_images: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    payloads: list[dict[str, Any]] = []
    manifest: list[dict[str, Any]] = []
    degradations: list[dict[str, Any]] = []
    duration_ms = max(1, int(media.get("duration_ms") or 0))
    count = min(max(0, int(max_images)), MAX_IMAGES_CAP)
    positions = _even_positions(count, duration_ms)
    if not positions:
        degradations.append(
            {
                "code": "NO_EVIDENCE_SAMPLED",
                "modality": "vision",
                "severity": "warning",
                "message": "No frames were sampled because match_max_images is zero or the video has no duration",
            }
        )
        return payloads, manifest, degradations
    try:
        source = media_source_path(ctx, media)
    except AppError as exc:
        degradations.append(
            {
                "code": "EVIDENCE_EXTRACTION_FAILED",
                "modality": "vision",
                "severity": "warning",
                "message": exc.message,
            }
        )
        return payloads, manifest, degradations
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
        payloads.append(
            {
                "mime_type": "image/jpeg",
                "data_base64": base64.b64encode(raw).decode("ascii"),
            }
        )
        owner = next(
            (
                segment
                for segment in segments
                if int(segment["start_ms"]) <= at_ms < int(segment["end_ms"])
            ),
            None,
        )
        entry: dict[str, Any] = {
            "filename": f"evidence/{destination.name}",
            "at_ms": at_ms,
            "bytes": len(raw),
            "sha256": sha256_bytes(raw),
            "mime_type": "image/jpeg",
        }
        if owner is not None:
            entry["segment_id"] = str(owner["id"])
            entry["idx"] = int(owner["idx"])
        manifest.append(entry)
    return payloads, manifest, degradations


def _audio_clip_evidence(
    ctx,
    speech_manifest: list[dict[str, Any]],
    *,
    report_dir: Path,
    evidence_dir: Path,
    max_clips: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    payloads: list[dict[str, Any]] = []
    manifest: list[dict[str, Any]] = []
    degradations: list[dict[str, Any]] = []
    count = min(max(0, int(max_clips)), MAX_AUDIO_CLIP_CAP, len(speech_manifest))
    positions = _even_positions(count, len(speech_manifest))
    if speech_manifest and not positions and max_clips <= 0:
        degradations.append(
            {
                "code": "NO_EVIDENCE_SAMPLED",
                "modality": "audio",
                "severity": "warning",
                "message": "No audio clips were sampled because match_max_audio_clips is zero",
            }
        )
    for number, position in enumerate(positions, start=1):
        item = speech_manifest[position]
        source = resolve_under(report_dir, item["filename"])
        destination = evidence_dir / f"clip_{number:02d}.wav"
        source_duration = max(0, int(item.get("duration_ms") or 0))
        clip_ms = min(source_duration, MAX_AUDIO_CLIP_MS)
        try:
            if source_duration <= MAX_AUDIO_CLIP_MS:
                shutil.copyfile(source, destination)
            else:
                ctx.media.cut_audio_clip(
                    source,
                    destination,
                    start_ms=0,
                    duration_ms=MAX_AUDIO_CLIP_MS,
                )
            raw = destination.read_bytes()
            if clip_ms <= 0:
                clip_ms = min(MAX_AUDIO_CLIP_MS, max(250, source_duration))
        except Exception as exc:
            destination.unlink(missing_ok=True)
            degradations.append(
                {
                    "code": "EVIDENCE_EXTRACTION_FAILED",
                    "modality": "audio",
                    "severity": "warning",
                    "message": f"Audio clip {number} failed: {str(exc)[:200]}",
                }
            )
            continue
        payloads.append(
            {
                "mime_type": "audio/wav",
                "data_base64": base64.b64encode(raw).decode("ascii"),
            }
        )
        manifest.append(
            {
                "segment_id": item["segment_id"],
                "idx": int(item["idx"]),
                "role": "tts",
                "start_ms": int(item["start_ms"]),
                "clip_ms": int(clip_ms),
                "filename": f"evidence/{destination.name}",
                "bytes": len(raw),
                "sha256": sha256_bytes(raw),
                "mime_type": "audio/wav",
            }
        )
    return payloads, manifest, degradations


def _markdown_report(payload: Mapping[str, Any], *, language: str, project: Mapping[str, Any]) -> str:
    labels = _labels(language)
    lines = [f"# {labels['title']}", ""]
    lines.append(f"- {labels['project']}: {project.get('name', '')}")
    lines.append(f"- {labels['media']}: {payload.get('media_id', '')}")
    lines.append(f"- {labels['source']}: {payload.get('source', '')}")
    lines.append(f"- {labels['timeline']}: {payload.get('timeline_mode', '')}")
    lines.append(f"- {labels['status']}: {payload.get('status', '')}")
    lines.append(f"- {labels['verdict']}: {payload.get('verdict') or labels['none']}")
    score = payload.get("match_score")
    lines.append(f"- {labels['match_score']}: {score if score is not None else labels['none']}")
    lines.append(f"- {labels['confidence']}: {payload.get('confidence', 0)}")
    lines.append(f"- {labels['ai_status']}: {payload.get('ai_status', '')}")
    lines.append(f"- {labels['created']}: {payload.get('created_at', '')}")
    lines.append("")
    lines.append(f"## {labels['summary']}")
    lines.append(theme_or_none := (payload.get("summary") or labels["none"]))
    lines.append("")
    lines.append(f"## {labels['dimensions']}")
    dimensions = payload.get("dimensions") or {}
    if dimensions:
        lines.append(
            f"| {labels['dimension']} | {labels['score']} | {labels['confidence']} | {labels['reason']} |"
        )
        lines.append("| --- | --- | --- | --- |")
        for name, item in dimensions.items():
            lines.append(
                f"| {name} | {item.get('score')} | {item.get('confidence')} | {item.get('reason', '')} |"
            )
    else:
        lines.append(labels["none"])
    lines.append("")
    lines.append(f"## {labels['segments']}")
    segments = payload.get("segments") or []
    if segments:
        lines.append(
            f"| {labels['segment']} | {labels['time']} | {labels['text']} | {labels['verdict']} | {labels['match_score']} | {labels['category']} | {labels['reason']} |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for segment in segments:
            lines.append(
                "| {id} | {start}-{end} ms | {text} | {verdict} | {score} | {category} | {reason} |".format(
                    id=segment.get("id"),
                    start=segment.get("start_ms"),
                    end=segment.get("end_ms"),
                    text=str(segment.get("text") or "").replace("|", "/"),
                    verdict=segment.get("verdict"),
                    score=segment.get("match_score"),
                    category=segment.get("category"),
                    reason=str(segment.get("reason") or "").replace("|", "/"),
                )
            )
    else:
        lines.append(labels["none"])
    lines.append("")
    lines.append(f"## {labels['mismatches']}")
    mismatches = payload.get("mismatches") or []
    if mismatches:
        for item in mismatches:
            lines.append(
                f"- [{item.get('severity')}] {item.get('segment_id')} "
                f"({item.get('start_ms')}-{item.get('end_ms')} ms, {item.get('category')}): "
                f"{item.get('reason')}"
            )
            if item.get("visual_summary"):
                lines.append(f"  - {item.get('visual_summary')}")
    else:
        lines.append(labels["no_mismatches"])
    lines.append("")
    lines.append(f"## {labels['local_checks']}")
    checks = payload.get("local_checks") or []
    if checks:
        for item in checks:
            lines.append(f"- [{item.get('severity')}] {item.get('code')}: {item.get('message')}")
    else:
        lines.append(labels["no_checks"])
    lines.append("")
    lines.append(f"## {labels['degradations']}")
    degradations = payload.get("degradations") or []
    if degradations:
        for item in degradations:
            lines.append(f"- [{item.get('severity')}] {item.get('code')}: {item.get('message')}")
    else:
        lines.append(labels["no_degradation"])
    lines.append("")
    lines.append(f"## {labels['evidence']}")
    evidence = payload.get("evidence") or {}
    lines.append(f"- {labels['images']}: {len(evidence.get('images') or [])}")
    lines.append(f"- {labels['audio_clips']}: {len(evidence.get('audio_clips') or [])}")
    lines.append(f"- {labels['speech']}: {len(evidence.get('speech') or [])}")
    lines.append(f"- {labels['cleared']}: {bool(evidence.get('cleared'))}")
    lines.append("")
    return "\n".join(lines)


def report_payload(conn, row: Any) -> dict[str, Any]:
    evidence = json_loads(row["evidence_json"], {}) or {}
    artifacts: list[dict[str, Any]] = []
    project_id = row["project_id"]
    if project_id:
        try:
            for artifact in artifacts_service.list_artifacts(conn, project_id):
                if artifact.get("meta", {}).get("match_report_id") == row["id"]:
                    artifacts.append(artifact)
        except AppError:
            artifacts = []
    return {
        "id": row["id"],
        "project_id": project_id,
        "media_id": row["media_id"],
        "transcription_version_id": row["transcription_version_id"],
        "source": row["source"],
        "voice_id": row["voice_id"],
        "timeline_mode": row["timeline_mode"],
        "language": row["language"],
        "status": row["status"],
        "verdict": row["verdict"],
        "match_score": row["match_score"],
        "confidence": row["confidence"],
        "dimensions": json_loads(row["dimensions_json"], {}) or {},
        "segments": json_loads(row["segments_json"], []) or [],
        "mismatches": json_loads(row["mismatches_json"], []) or [],
        "local_checks": json_loads(row["local_checks_json"], []) or [],
        "ai_status": row["ai_status"],
        "ai": json_loads(row["ai_result_json"], None),
        "summary": row["summary"] or "",
        "evidence": evidence,
        "degradations": evidence.get("degradations") or [],
        "evidence_cleared": bool(row["evidence_cleared"]),
        "weights": json_loads(row["weights_json"], WEIGHTS) or WEIGHTS,
        "thresholds": json_loads(row["thresholds_json"], {}) or {},
        "created_at": row["created_at"],
        "artifacts": artifacts,
    }


def get_report(conn, project_id: str, report_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM match_reports WHERE id = ? AND project_id = ?",
        (report_id, project_id),
    ).fetchone()
    if row is None:
        raise AppError("MATCH_REPORT_NOT_FOUND", "Match report was not found")
    return report_payload(conn, row)


def list_reports(conn, project_id: str, *, media_id: str | None = None) -> list[dict[str, Any]]:
    get_project(conn, project_id)
    params: list[Any] = [project_id]
    clause = ""
    if media_id:
        clause = " AND media_id = ?"
        params.append(media_id)
    rows = conn.execute(
        f"SELECT * FROM match_reports WHERE project_id = ?{clause} ORDER BY created_at DESC, rowid DESC",
        params,
    ).fetchall()
    return [report_payload(conn, row) for row in rows]


def latest_report(conn, project_id: str, *, media_id: str | None = None) -> dict[str, Any] | None:
    rows = list_reports(conn, project_id, media_id=media_id)
    return rows[0] if rows else None


def clear_evidence(ctx, conn, project_id: str, report_id: str) -> dict[str, Any]:
    report = get_report(conn, project_id, report_id)
    report_dir = resolve_under(ctx.settings.projects_dir, project_id, "match", report_id)
    evidence_dir = report_dir / "evidence"
    if evidence_dir.is_dir():
        shutil.rmtree(evidence_dir, ignore_errors=True)
    evidence = dict(report.get("evidence") or {})
    cleared_at = utcnow()
    evidence["images"] = []
    evidence["audio_clips"] = []
    evidence["speech"] = []
    evidence["cleared"] = True
    evidence["cleared_at"] = cleared_at
    modalities = dict(evidence.get("modalities") or {})
    if modalities:
        modalities["vision"] = False
        modalities["audio"] = False
        modalities["images_sent"] = False
        modalities["audio_sent"] = False
        modalities["cleared"] = True
        counts = dict(modalities.get("counts") or {})
        counts.update({"images": 0, "audio_clips": 0, "speech": 0})
        modalities["counts"] = counts
        evidence["modalities"] = modalities
    privacy = dict(evidence.get("privacy") or {})
    if privacy:
        privacy["images_sent"] = False
        privacy["audio_sent"] = False
        evidence["privacy"] = privacy
    with transaction(conn, immediate=True):
        updated = conn.execute(
            "UPDATE match_reports SET evidence_json = ?, evidence_cleared = 1 WHERE id = ? AND project_id = ?",
            (json_dumps(evidence), report_id, project_id),
        )
        if updated.rowcount == 0:
            raise AppError("MATCH_REPORT_NOT_FOUND", "Match report was not found")
    json_path = report_dir / "report.json"
    if json_path.is_file():
        try:
            payload = json_loads(json_path.read_text(encoding="utf-8"), {}) or {}
            payload["evidence"] = evidence
            payload["evidence_cleared"] = True
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            json_path.write_bytes(raw)
            with transaction(conn, immediate=True):
                conn.execute(
                    """
                    UPDATE artifacts
                       SET size_bytes = ?, sha256 = ?
                     WHERE project_id = ? AND kind = 'match_report_json'
                       AND json_extract(meta_json, '$.match_report_id') = ?
                    """,
                    (len(raw), sha256_bytes(raw), project_id, report_id),
                )
        except (OSError, ValueError):
            logger.warning("Could not update stored match report JSON for %s", report_id)
    return get_report(conn, project_id, report_id)


def segment_audio_path(ctx, conn, project_id: str, report_id: str, idx: int) -> Path:
    report = get_report(conn, project_id, report_id)
    evidence = report.get("evidence") or {}
    if report.get("evidence_cleared") or evidence.get("cleared"):
        raise AppError("MATCH_AUDIO_NOT_FOUND", "Match audio evidence has been cleared")
    for item in evidence.get("speech") or []:
        try:
            item_idx = int(item.get("idx"))
        except (TypeError, ValueError):
            continue
        if item_idx != int(idx):
            continue
        filename = item.get("filename")
        if not isinstance(filename, str) or not filename:
            break
        try:
            path = resolve_under(ctx.settings.projects_dir, project_id, "match", report_id, filename)
        except AppError:
            break
        if path.is_file():
            return path
        break
    raise AppError("MATCH_AUDIO_NOT_FOUND", "No synthesized speech exists for this segment")


def run_match(
    ctx,
    conn,
    project_id: str,
    *,
    media_id: str | None = None,
    source: str = "transcription",
    text: Any = None,
    voice_id: str | None = None,
    language: str | None = None,
    use_reference_text: bool = True,
    qa_focus: str | None = None,
    ui_language: str = "zh-CN",
    use_vision: bool = True,
    use_audio: bool = False,
    progress: Callable[[int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    if source not in ("transcription", "text"):
        raise AppError("VALIDATION_ERROR", "source must be transcription or text")
    project = get_project(conn, project_id)
    media = _resolve_video_media(conn, project_id, media_id)
    video_duration_ms = max(1, int(media.get("duration_ms") or 0))
    labels_language = _resolve_ui_language(ui_language)
    if progress:
        progress(5, "Preparing match content")

    voice: dict[str, Any] | None = None
    voice_path: Path | None = None
    if voice_id:
        voice, voice_path = voices_service.voice_audio_path(ctx, conn, voice_id)
    if language is None:
        language = (
            (voice or {}).get("language")
            or (project.get("source_language") if project.get("source_language") != "auto" else None)
            or "zh-CN"
        )
    language = str(language)
    if not isinstance(use_reference_text, bool):
        use_reference_text = bool(use_reference_text)
    qa_focus = (qa_focus or "").strip()[:2000] if isinstance(qa_focus, str) else (str(qa_focus or "")[:2000])

    report_id = new_id()
    report_dir = resolve_under(ctx.settings.projects_dir, project_id, "match", report_id)
    evidence_dir = report_dir / "evidence"
    report_dir.mkdir(parents=True, exist_ok=True)
    if cancel_check and cancel_check():
        raise TaskCancelled()

    inserted = False
    try:
        segments, timeline_mode, transcription_version_id, speech_manifest, pre_checks = _content_segments(
            conn,
            project,
            media,
            source=source,
            text=text,
            voice=voice,
            voice_path=voice_path,
            evidence_dir=evidence_dir,
            language=language,
            use_reference_text=use_reference_text,
            language_default=labels_language if labels_language in UI_LANGUAGES else "zh-CN",
            cancel_check=cancel_check,
            ctx=ctx,
            labels_language=labels_language,
        )
        local_checks = _local_checks(
            segments,
            video_duration_ms=video_duration_ms,
            timeline_mode=timeline_mode,
            language=labels_language,
            pre_checks=pre_checks,
        )
        if progress:
            progress(35, "Timeline and local checks complete")
        if cancel_check and cancel_check():
            raise TaskCancelled()

        degradations: list[dict[str, Any]] = []
        bound = providers_service.bound_provider(ctx, conn, "match")
        provider_payload: dict[str, Any] | None = bound[0] if bound else None
        provider_spec = bound[1] if bound else None
        capabilities = (provider_payload or {}).get("capabilities") or {}
        requested_audio = bool(voice and use_audio)
        send_vision = bool(bound and use_vision and capabilities.get("vision"))
        send_audio = bool(bound and requested_audio and capabilities.get("audio"))
        if bound:
            if not use_vision:
                degradations.append(
                    {
                        "code": "VISION_DISABLED",
                        "modality": "vision",
                        "severity": "warning",
                        "message": "Vision analysis was disabled for this match run",
                    }
                )
            elif not capabilities.get("vision"):
                degradations.append(
                    {
                        "code": "CAPABILITY_DISABLED",
                        "modality": "vision",
                        "severity": "warning",
                        "message": "The bound match provider has vision disabled; frames were not sent",
                    }
                )
            if voice and not use_audio:
                degradations.append(
                    {
                        "code": "AUDIO_DISABLED",
                        "modality": "audio",
                        "severity": "warning",
                        "message": "Audio analysis was disabled for this match run",
                    }
                )
            elif requested_audio and not capabilities.get("audio"):
                degradations.append(
                    {
                        "code": "CAPABILITY_DISABLED",
                        "modality": "audio",
                        "severity": "warning",
                        "message": "The bound match provider has audio disabled; speech clips were not sent",
                    }
                )
        else:
            degradations.append(
                {
                    "code": "NO_MATCH_PROVIDER",
                    "modality": "ai",
                    "severity": "warning",
                    "message": "No match AI provider is bound; only local checks are available",
                }
            )

        image_payloads: list[dict[str, Any]] = []
        image_manifest: list[dict[str, Any]] = []
        audio_payloads: list[dict[str, Any]] = []
        audio_manifest: list[dict[str, Any]] = []
        if send_vision:
            if progress:
                progress(45, "Sampling video frames")
            image_payloads, image_manifest, image_degradations = _frame_evidence(
                ctx,
                media,
                segments,
                evidence_dir=evidence_dir,
                max_images=ctx.settings.match_max_images,
            )
            degradations.extend(image_degradations)
            if not image_manifest:
                degradations.append(
                    {
                        "code": "NO_EVIDENCE_SAMPLED",
                        "modality": "vision",
                        "severity": "warning",
                        "message": "Vision delivery was requested but no frame evidence could be prepared",
                    }
                )
        if send_audio:
            if progress:
                progress(52, "Sampling speech clips")
            audio_payloads, audio_manifest, audio_degradations = _audio_clip_evidence(
                ctx,
                speech_manifest,
                report_dir=report_dir,
                evidence_dir=evidence_dir,
                max_clips=ctx.settings.match_max_audio_clips,
            )
            degradations.extend(audio_degradations)
            if not audio_manifest:
                degradations.append(
                    {
                        "code": "NO_EVIDENCE_SAMPLED",
                        "modality": "audio",
                        "severity": "warning",
                        "message": "Audio delivery was requested but no speech clip evidence could be prepared",
                    }
                )
        if cancel_check and cancel_check():
            raise TaskCancelled()

        modalities_sent = {
            "text": False,
            "vision": bool(image_manifest),
            "audio": bool(audio_manifest),
            "images": len(image_manifest),
            "audio_clips": len(audio_manifest),
        }
        ai_status = "unconfigured"
        ai_result: dict[str, Any] | None = None
        if bound is not None and provider_spec is not None and provider_payload is not None:
            required_dimensions = ["semantic", "timing"]
            if image_manifest:
                required_dimensions.append("visual")
            if audio_manifest:
                required_dimensions.append("audio")
            thresholds = {
                "match": float(ctx.settings.match_pass_threshold),
                "mismatch": float(ctx.settings.match_mismatch_threshold),
            }
            prompt_modalities = {
                "text": True,
                "image": bool(image_manifest),
                "audio": bool(audio_manifest),
                "images": len(image_manifest),
                "audio_clips": len(audio_manifest),
            }
            evidence_manifest: list[dict[str, Any]] = [
                {"modality": "image", **item} for item in image_manifest
            ] + [{"modality": "audio", **item} for item in audio_manifest]
            system, user = build_match_prompts(
                segments,
                video_info={
                    "id": media["id"],
                    "filename": media.get("original_name") or media.get("filename") or "",
                    "duration_ms": video_duration_ms,
                    "width": media.get("width"),
                    "height": media.get("height"),
                    "fps": media.get("fps"),
                    "has_audio": bool(media.get("has_audio")),
                },
                timeline_mode=timeline_mode,
                source_language=project.get("source_language") or "auto",
                language=language,
                ui_language=labels_language,
                qa_focus=qa_focus,
                local_checks=local_checks,
                modalities=prompt_modalities,
                evidence_manifest=evidence_manifest,
                required_dimensions=required_dimensions,
                weights=WEIGHTS,
                thresholds=thresholds,
            )
            request_evidence = None
            if image_payloads or audio_payloads:
                request_evidence = {"images": image_payloads, "audio": audio_payloads}
            try:
                if progress:
                    progress(65, "Requesting AI content-to-video match review")
                response_text = AIClient(provider_spec).complete_text(
                    system,
                    user,
                    task="match",
                    evidence=request_evidence,
                )
                expected_ids = [str(segment["id"]) for segment in segments]
                parsed = parse_match_response(response_text, expected_ids, required_dimensions)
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
                logger.warning("Match AI review failed: %s %s", code, message)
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
            progress(85, "Writing match report")

        thresholds = {
            "match": float(ctx.settings.match_pass_threshold),
            "mismatch": float(ctx.settings.match_mismatch_threshold),
        }
        dimensions: dict[str, Any] = {}
        verdict: str | None = None
        match_score: float | None = None
        confidence = 0.0
        summary = ""
        report_segments: list[dict[str, Any]] = []
        mismatches: list[dict[str, Any]] = []
        if ai_status == "succeeded" and ai_result is not None:
            dimensions = ai_result.get("dimensions") or {}
            summary = ai_result.get("summary") or ""
            required_dimensions = [name for name in ("semantic", "timing", "visual", "audio") if name in dimensions]
            weight_sum = sum(WEIGHTS[name] for name in required_dimensions) or 1.0
            score = sum(float(dimensions[name]["score"]) * WEIGHTS[name] for name in required_dimensions) / weight_sum
            dimension_confidence = (
                sum(float(dimensions[name]["confidence"]) * WEIGHTS[name] for name in required_dimensions)
                / weight_sum
            )
            if not image_manifest:
                factor = 0.35
            elif requested_audio and not audio_manifest:
                factor = 0.75
            else:
                factor = 1.0
            match_score = round(max(0.0, min(1.0, score)), 3)
            confidence = round(max(0.0, min(1.0, dimension_confidence * factor)), 3)
            if match_score >= thresholds["match"]:
                verdict = "match"
            elif match_score < thresholds["mismatch"]:
                verdict = "mismatch"
            else:
                verdict = "partial"
            ai_segments = {str(item["id"]): item for item in ai_result.get("segments") or []}
            for segment in segments:
                ai_segment = ai_segments.get(str(segment["id"])) or {}
                entry = {
                    "id": segment["id"],
                    "idx": int(segment["idx"]),
                    "start_ms": int(segment["start_ms"]),
                    "end_ms": int(segment["end_ms"]),
                    "duration_ms": int(segment["duration_ms"]),
                    "text": segment["text"],
                    "verdict": ai_segment.get("verdict"),
                    "match_score": ai_segment.get("match_score"),
                    "confidence": ai_segment.get("confidence", 0),
                    "category": ai_segment.get("category"),
                    "reason": ai_segment.get("reason") or "",
                }
                if "visual_summary" in ai_segment:
                    entry["visual_summary"] = ai_segment.get("visual_summary")
                report_segments.append(entry)
            for segment in report_segments:
                if segment.get("verdict") != "match":
                    mismatch = {
                        "segment_id": segment["id"],
                        "idx": int(segment["idx"]),
                        "start_ms": int(segment["start_ms"]),
                        "end_ms": int(segment["end_ms"]),
                        "text": segment["text"],
                        "verdict": segment.get("verdict"),
                        "match_score": segment.get("match_score"),
                        "confidence": segment.get("confidence", 0),
                        "category": segment.get("category"),
                        "severity": "fail" if segment.get("verdict") == "mismatch" else "warn",
                        "reason": segment.get("reason") or "",
                    }
                    if "visual_summary" in segment:
                        mismatch["visual_summary"] = segment.get("visual_summary")
                    mismatches.append(mismatch)
        else:
            for segment in segments:
                report_segments.append(
                    {
                        "id": segment["id"],
                        "idx": int(segment["idx"]),
                        "start_ms": int(segment["start_ms"]),
                        "end_ms": int(segment["end_ms"]),
                        "duration_ms": int(segment["duration_ms"]),
                        "text": segment["text"],
                        "verdict": None,
                        "match_score": None,
                        "confidence": 0,
                        "category": None,
                        "reason": "",
                    }
                )

        status = "complete" if ai_status == "succeeded" and not degradations else "degraded"
        evidence_modalities = {
            "text": ai_status == "succeeded",
            "vision": bool(image_manifest),
            "audio": bool(audio_manifest),
            "images_sent": bool(image_manifest),
            "audio_sent": bool(audio_manifest),
            "requested": {"vision": bool(use_vision), "audio": requested_audio},
            "capabilities": {
                "vision": bool(capabilities.get("vision")),
                "audio": bool(capabilities.get("audio")),
            },
            "counts": {
                "images": len(image_manifest),
                "audio_clips": len(audio_manifest),
                "speech": len(speech_manifest),
                "segments": len(segments),
            },
        }
        evidence_doc = {
            "modalities": evidence_modalities,
            "provider": provider_payload,
            "images": image_manifest,
            "audio_clips": audio_manifest,
            "speech": speech_manifest,
            "degradations": degradations,
            "privacy": {
                "images_sent": bool(image_manifest),
                "audio_sent": bool(audio_manifest),
                "note": "Only sampled frames and a small number of short synthesized speech clips are sent; the full video or audio is never sent.",
            },
            "cleared": False,
        }
        now = utcnow()
        payload = {
            "id": report_id,
            "project_id": project_id,
            "media_id": media["id"],
            "transcription_version_id": transcription_version_id,
            "source": source,
            "voice_id": voice_id,
            "timeline_mode": timeline_mode,
            "language": language,
            "status": status,
            "verdict": verdict,
            "match_score": match_score,
            "confidence": confidence,
            "dimensions": dimensions,
            "segments": report_segments,
            "mismatches": mismatches,
            "local_checks": local_checks,
            "ai_status": ai_status,
            "ai": ai_result,
            "summary": summary,
            "evidence": evidence_doc,
            "degradations": degradations,
            "evidence_cleared": False,
            "weights": WEIGHTS,
            "thresholds": thresholds,
            "created_at": now,
        }
        with transaction(conn, immediate=True):
            conn.execute(
                """
                INSERT INTO match_reports(
                    id, project_id, media_id, transcription_version_id, source, voice_id,
                    timeline_mode, language, status, verdict, match_score, confidence,
                    dimensions_json, segments_json, mismatches_json, local_checks_json,
                    ai_status, ai_result_json, summary, evidence_json, evidence_cleared,
                    weights_json, thresholds_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    report_id,
                    project_id,
                    media["id"],
                    transcription_version_id,
                    source,
                    voice_id,
                    timeline_mode,
                    language,
                    status,
                    verdict,
                    match_score,
                    confidence,
                    json_dumps(dimensions),
                    json_dumps(report_segments),
                    json_dumps(mismatches),
                    json_dumps(local_checks),
                    ai_status,
                    json_dumps(ai_result) if ai_result is not None else None,
                    summary,
                    json_dumps(evidence_doc),
                    json_dumps(WEIGHTS),
                    json_dumps(thresholds),
                    now,
                ),
            )
            inserted = True
        json_path = report_dir / "report.json"
        markdown_path = report_dir / "report.md"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        markdown_path.write_text(
            _markdown_report(payload, language=labels_language, project=project),
            encoding="utf-8",
        )
        artifacts = []
        for kind, path, mime_type in (
            ("match_report_json", json_path, "application/json"),
            ("match_report_md", markdown_path, "text/markdown; charset=utf-8"),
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
                        "match_report_id": report_id,
                        "media_id": media["id"],
                        "source": source,
                        "export_filename": f"match_{report_id[:8]}.{'json' if kind.endswith('json') else 'md'}",
                    },
                    task_id=task_id,
                )
            )
        if progress:
            progress(100, "Match report ready")
        result = report_payload(
            conn, conn.execute("SELECT * FROM match_reports WHERE id = ?", (report_id,)).fetchone()
        )
        result["artifacts"] = artifacts
        return result
    except BaseException:
        if not inserted:
            shutil.rmtree(report_dir, ignore_errors=True)
        raise
