"""AI provider protocol adapters, prompts and response validation.

Supported protocols:
* ``openai_responses`` – POST {base_url}/responses
* ``openai_chat``      – POST {base_url}/chat/completions
* ``custom_http``      – POST {base_url} with a documented JSON contract

API keys are passed in memory only.  They are never logged, stored in the
database, included in error details, or returned through the API.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx

from .errors import AppError

OPENAI_RESPONSES = "openai_responses"
OPENAI_CHAT = "openai_chat"
CUSTOM_HTTP = "custom_http"
PROVIDER_PROTOCOLS = (OPENAI_RESPONSES, OPENAI_CHAT, CUSTOM_HTTP)
QUALITY_VERDICTS = ("pass", "warn", "fail")
ISSUE_SEVERITIES = ("info", "warn", "fail")
MATCH_VERDICTS = ("match", "partial", "mismatch")
MATCH_DIMENSIONS = ("semantic", "timing", "visual", "audio")
MATCH_CATEGORIES = ("none", "content", "timing", "visual", "audio")


@dataclass(frozen=True)
class ProviderSpec:
    protocol: str
    base_url: str
    model: str = ""
    api_key: str | None = None
    extra_headers: Mapping[str, str] = field(default_factory=dict)
    timeout_s: float = 30.0
    max_retries: int = 2
    capabilities: Mapping[str, bool] = field(default_factory=dict)


def validate_base_url(url: str) -> str:
    value = (url or "").strip()
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise AppError("PROVIDER_INVALID", "Base URL is not a valid URL") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise AppError("PROVIDER_INVALID", "Base URL must start with http:// or https://")
    if parsed.username or parsed.password:
        raise AppError("PROVIDER_INVALID", "Credentials must not be embedded in the base URL")
    if any(ord(ch) < 0x20 for ch in value):
        raise AppError("PROVIDER_INVALID", "Base URL contains control characters")
    return value.rstrip("/") if not parsed.query else value


def validate_extra_headers(headers: Mapping[str, Any] | None) -> dict[str, str]:
    if headers is None:
        return {}
    if not isinstance(headers, Mapping):
        raise AppError("PROVIDER_INVALID", "Extra headers must be an object")
    result: dict[str, str] = {}
    for key, value in headers.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise AppError("PROVIDER_INVALID", "Extra header names and values must be strings")
        name = key.strip()
        if not name or any(ch in name for ch in " \t\r\n:") or any(ord(ch) < 0x20 for ch in value):
            raise AppError("PROVIDER_INVALID", "Extra headers contain an invalid name or value")
        if name.lower() in {"host", "content-length", "transfer-encoding"}:
            raise AppError("PROVIDER_INVALID", f"Header {name} is not allowed")
        result[name] = value
    return result


def _endpoint(base_url: str, suffix: str) -> str:
    base = base_url.rstrip("/")
    if suffix and base.endswith(suffix):
        return base
    return base + suffix


def _headers(spec: ProviderSpec) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    extra_lower = {key.lower() for key in spec.extra_headers}
    if spec.api_key and "authorization" not in extra_lower:
        headers["Authorization"] = f"Bearer {spec.api_key}"
    for key, value in spec.extra_headers.items():
        headers[key] = value
    return headers


def _truncate(value: str, limit: int = 220) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _provider_error_message(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict):
                message = error.get("message")
                if isinstance(message, str) and message.strip():
                    return _truncate(message.strip())
            if isinstance(error, str) and error.strip():
                return _truncate(error.strip())
    except ValueError:
        pass
    text = (response.text or "").strip().replace("\n", " ")
    return _truncate(text) if text else f"HTTP {response.status_code}"


def _status_kind(status_code: int) -> tuple[str, bool]:
    if status_code in {401, 403}:
        return "auth", False
    if status_code == 429:
        return "rate_limit", True
    if status_code == 408:
        return "network", True
    if status_code >= 500:
        return "service", True
    if 400 <= status_code < 500:
        return "configuration", False
    return "service", True


def _raise_request_error(kind: str, message: str, *, status: int | None = None, retryable: bool = False) -> None:
    raise AppError(
        "AI_REQUEST_FAILED",
        f"AI provider request failed ({kind}): {message}",
        details={"kind": kind, "status": status, "retryable": retryable},
    )


def extract_openai_responses_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise AppError("AI_RESPONSE_INVALID", "AI provider returned a non-object response")
    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct
    output = payload.get("output")
    parts: list[str] = []
    if isinstance(output, list):
        for item in output:
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if isinstance(content, str):
                parts.append(content)
                continue
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, dict):
                    value = block.get("text")
                    if isinstance(value, str):
                        parts.append(value)
    if parts:
        return "".join(parts)
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        return extract_openai_chat_text({"choices": choices})
    raise AppError("AI_RESPONSE_INVALID", "AI response does not contain output text")


def extract_openai_chat_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise AppError("AI_RESPONSE_INVALID", "AI provider returned a non-object response")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise AppError("AI_RESPONSE_INVALID", "AI response is missing choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise AppError("AI_RESPONSE_INVALID", "AI response choice is malformed")
    message = first.get("message")
    if not isinstance(message, dict):
        raise AppError("AI_RESPONSE_INVALID", "AI response is missing message")
    content = message.get("content")
    if isinstance(content, str):
        if content.strip():
            return content
        raise AppError("AI_RESPONSE_INVALID", "AI response message is empty")
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        text = "".join(parts)
        if text.strip():
            return text
    raise AppError("AI_RESPONSE_INVALID", "AI response message content is missing")


def extract_custom_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise AppError("AI_RESPONSE_INVALID", "Custom provider returned a non-object response")
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise AppError("AI_RESPONSE_INVALID", "Custom provider response must contain a non-empty string field 'text'")
    return text


def parse_json_text(text: str) -> Any:
    if not isinstance(text, str):
        raise AppError("AI_RESPONSE_INVALID", "AI response text is not a string")
    value = text.strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if len(lines) < 2 or not lines[-1].strip().startswith("```"):
            raise AppError("AI_RESPONSE_INVALID", "AI response code fence is malformed")
        inner = lines[1:-1]
        value = "\n".join(inner).strip()
    try:
        return json.loads(value)
    except (TypeError, ValueError) as exc:
        raise AppError("AI_RESPONSE_INVALID", "AI response is not valid JSON") from exc


class AIClient:
    def __init__(self, spec: ProviderSpec, *, transport: httpx.BaseTransport | None = None) -> None:
        self.spec = spec
        self._transport = transport

    def _request_body(
        self,
        system: str,
        user: str,
        *,
        task: str,
        evidence: Mapping[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        images = list((evidence or {}).get("images") or [])
        audio = list((evidence or {}).get("audio") or [])
        if self.spec.protocol == OPENAI_RESPONSES:
            url = _endpoint(self.spec.base_url, "/responses")
            content: list[dict[str, Any]] = [{"type": "input_text", "text": user}]
            for image in images:
                content.append(
                    {
                        "type": "input_image",
                        "image_url": f"data:{image['mime_type']};base64,{image['data_base64']}",
                    }
                )
            for clip in audio:
                content.append(
                    {
                        "type": "input_audio",
                        "input_audio": {"data": clip["data_base64"], "format": "wav"},
                    }
                )
            body: dict[str, Any] = {
                "model": self.spec.model,
                "input": [
                    {
                        "role": "system",
                        "content": [{"type": "input_text", "text": system}],
                    },
                    {
                        "role": "user",
                        "content": content,
                    },
                ],
                "temperature": 0.2,
            }
            return url, body
        if self.spec.protocol == OPENAI_CHAT:
            url = _endpoint(self.spec.base_url, "/chat/completions")
            if images or audio:
                user_content: list[dict[str, Any]] = [{"type": "text", "text": user}]
                for image in images:
                    user_content.append(
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{image['mime_type']};base64,{image['data_base64']}"
                            },
                        }
                    )
                for clip in audio:
                    user_content.append(
                        {
                            "type": "input_audio",
                            "input_audio": {"data": clip["data_base64"], "format": "wav"},
                        }
                    )
                body = {
                    "model": self.spec.model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.2,
                }
            else:
                body = {
                    "model": self.spec.model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    "temperature": 0.2,
                }
            return url, body
        if self.spec.protocol == CUSTOM_HTTP:
            url = self.spec.base_url
            body = {
                "task": task,
                "system": system,
                "user": user,
                "model": self.spec.model,
            }
            if evidence is not None:
                modalities = ["text"]
                if images:
                    modalities.append("image")
                if audio:
                    modalities.append("audio")
                body.update(
                    {
                        "protocol": "revoice-match-v1" if task == "match" else "revoice-quality-v1",
                        "modalities": modalities,
                        # The custom-http contract accepts base64 payloads in
                        # the same shape as the OpenAI-style data URLs below.
                        "evidence": {"images": images, "audio": audio},
                    }
                )
            return url, body
        raise AppError("PROVIDER_PROTOCOL_INVALID", "Unsupported provider protocol")

    def complete_text(
        self,
        system: str,
        user: str,
        *,
        task: str,
        evidence: Mapping[str, Any] | None = None,
    ) -> str:
        if self.spec.protocol not in PROVIDER_PROTOCOLS:
            raise AppError("PROVIDER_PROTOCOL_INVALID", "Unsupported provider protocol")
        url, body = self._request_body(system, user, task=task, evidence=evidence)
        headers = _headers(self.spec)
        attempts = max(0, int(self.spec.max_retries)) + 1
        client_kwargs: dict[str, Any] = {"timeout": float(self.spec.timeout_s), "follow_redirects": False}
        if self._transport is not None:
            client_kwargs["transport"] = self._transport
        with httpx.Client(**client_kwargs) as client:
            for attempt in range(attempts):
                try:
                    response = client.post(url, json=body, headers=headers)
                except httpx.TimeoutException as exc:
                    if attempt + 1 < attempts:
                        time.sleep(min(2.0, 0.2 * (2**attempt)))
                        continue
                    raise AppError(
                        "AI_REQUEST_FAILED",
                        "AI provider request failed (timeout)",
                        details={"kind": "timeout", "retryable": True},
                    ) from exc
                except httpx.HTTPError as exc:
                    if attempt + 1 < attempts:
                        time.sleep(min(2.0, 0.2 * (2**attempt)))
                        continue
                    raise AppError(
                        "AI_REQUEST_FAILED",
                        "AI provider request failed (network)",
                        details={"kind": "network", "retryable": True},
                    ) from exc

                if response.status_code >= 400:
                    kind, retryable = _status_kind(response.status_code)
                    if retryable and attempt + 1 < attempts:
                        retry_after = response.headers.get("retry-after")
                        delay = min(2.0, 0.2 * (2**attempt))
                        if retry_after:
                            try:
                                delay = min(2.0, max(0.0, float(retry_after)))
                            except ValueError:
                                pass
                        time.sleep(delay)
                        continue
                    message = _provider_error_message(response)
                    _raise_request_error(
                        kind,
                        f"HTTP {response.status_code}: {message}",
                        status=response.status_code,
                        retryable=retryable,
                    )

                try:
                    payload = response.json()
                except ValueError as exc:
                    raise AppError("AI_RESPONSE_INVALID", "AI provider response is not valid JSON") from exc
                if self.spec.protocol == OPENAI_RESPONSES:
                    return extract_openai_responses_text(payload)
                if self.spec.protocol == OPENAI_CHAT:
                    return extract_openai_chat_text(payload)
                return extract_custom_text(payload)
        raise AppError("AI_REQUEST_FAILED", "AI provider request failed after retries")


TRANSLATION_SYSTEM = """You are a professional subtitle translator.
Translate every subtitle segment from {source_language} to {target_language}.
Rules:
- Preserve meaning, tone and names. Do not add explanations.
- Translate each item independently; never merge, split, drop or reorder items.
- Use the same ids as the input.
- Return ONLY a JSON object with this exact shape:
  {{"translations":[{{"id":"<id>","text":"<translated subtitle>"}}]}}
"""


def build_translation_prompts(
    segments: list[dict[str, Any]],
    *,
    source_language: str,
    target_language: str,
) -> tuple[str, str]:
    system = TRANSLATION_SYSTEM.format(
        source_language=source_language,
        target_language=target_language,
    )
    payload = {
        "source_language": source_language,
        "target_language": target_language,
        "segments": [{"id": str(segment["id"]), "text": segment["text"]} for segment in segments],
    }
    user = json.dumps(payload, ensure_ascii=False)
    return system, user


def parse_translation_response(text: str, expected_ids: list[str]) -> dict[str, str]:
    data = parse_json_text(text)
    if not isinstance(data, dict) or not isinstance(data.get("translations"), list):
        raise AppError("AI_RESPONSE_INVALID", "Translation response must contain a translations array")
    expected = list(expected_ids)
    seen: dict[str, str] = {}
    for item in data["translations"]:
        if not isinstance(item, dict):
            raise AppError("AI_RESPONSE_INVALID", "Translation item must be an object")
        identifier = item.get("id")
        value = item.get("text")
        if not isinstance(identifier, str) or not isinstance(value, str):
            raise AppError("AI_RESPONSE_INVALID", "Translation items require string id and text")
        if identifier not in expected:
            raise AppError("AI_RESPONSE_INVALID", f"Translation response contains an unknown id: {identifier}")
        if identifier in seen:
            raise AppError("AI_RESPONSE_INVALID", f"Translation response contains duplicate id: {identifier}")
        if not value.strip():
            raise AppError("AI_RESPONSE_INVALID", f"Translation for id {identifier} is empty")
        seen[identifier] = value.strip()
    if set(seen) != set(expected):
        missing = [identifier for identifier in expected if identifier not in seen]
        raise AppError(
            "AI_RESPONSE_INVALID",
            "Translation response is missing one or more ids",
            details={"missing_ids": missing[:20]},
        )
    return {identifier: seen[identifier] for identifier in expected}


QUALITY_SYSTEM = """You are a strict audiovisual localization QA reviewer.
Review translated and dubbed subtitle segments using the supplied rule report.
Consider meaning, omissions, timing, naturalness and terminology consistency.
When sampled video frames or original/dubbed audio clips are attached, use them
to evaluate visible actions, scene context, vocal performance and whether the
dubbed performance keeps the emotion and tone of the original. Never claim to
have seen or heard evidence that is not attached.
Rules:
- Do not invent segment ids.
- Write summary and issue messages in the language identified by "ui_language".
- Return ONLY a JSON object with this exact shape:
  {{"verdict":"pass|warn|fail","summary":"<short summary>","issues":[{{"segment_id":"<id or empty>","severity":"info|warn|fail","category":"<category>","message":"<description>"}}]}}
"""


def build_quality_prompts(
    snapshot_segments: list[dict[str, Any]],
    rule_report: dict[str, Any],
    *,
    source_language: str,
    target_language: str,
    qa_focus: str | None = None,
    ui_language: str = "zh-CN",
    evidence_manifest: list[dict[str, Any]] | None = None,
    modalities: dict[str, Any] | None = None,
) -> tuple[str, str]:
    payload = {
        "source_language": source_language,
        "target_language": target_language,
        "ui_language": ui_language,
        "qa_focus": qa_focus or "",
        "rule_report": rule_report,
        "modalities": modalities or {"text": True, "images": 0, "audio_clips": 0},
        "evidence_manifest": evidence_manifest or [],
        "segments": [
            {
                "id": str(segment.get("id", "")),
                "start_ms": segment.get("start_ms"),
                "end_ms": segment.get("end_ms"),
                "text": segment.get("text", ""),
                "translated_text": segment.get("translated_text", ""),
                "tts_text": segment.get("tts_text", ""),
            }
            for segment in snapshot_segments
        ],
    }
    return QUALITY_SYSTEM, json.dumps(payload, ensure_ascii=False)


def parse_quality_response(text: str, valid_ids: set[str]) -> dict[str, Any]:
    data = parse_json_text(text)
    if not isinstance(data, dict):
        raise AppError("AI_RESPONSE_INVALID", "Quality response must be a JSON object")
    verdict = data.get("verdict")
    summary = data.get("summary")
    issues = data.get("issues")
    if verdict not in QUALITY_VERDICTS:
        raise AppError("AI_RESPONSE_INVALID", "Quality response verdict must be pass, warn or fail")
    if not isinstance(summary, str) or not summary.strip():
        raise AppError("AI_RESPONSE_INVALID", "Quality response requires a non-empty summary")
    if not isinstance(issues, list):
        raise AppError("AI_RESPONSE_INVALID", "Quality response requires an issues array")
    if len(issues) > 100:
        raise AppError("AI_RESPONSE_INVALID", "Quality response contains too many issues")
    cleaned: list[dict[str, Any]] = []
    for issue in issues:
        if not isinstance(issue, dict):
            raise AppError("AI_RESPONSE_INVALID", "Quality issue must be an object")
        segment_id = issue.get("segment_id", "")
        if not isinstance(segment_id, str):
            raise AppError("AI_RESPONSE_INVALID", "Quality issue segment_id must be a string")
        if segment_id and segment_id not in valid_ids:
            raise AppError("AI_RESPONSE_INVALID", f"Quality issue references unknown segment id: {segment_id}")
        severity = issue.get("severity")
        category = issue.get("category")
        message = issue.get("message")
        if severity not in ISSUE_SEVERITIES:
            raise AppError("AI_RESPONSE_INVALID", "Quality issue severity must be info, warn or fail")
        if not isinstance(category, str) or not category.strip():
            raise AppError("AI_RESPONSE_INVALID", "Quality issue requires a category")
        if not isinstance(message, str) or not message.strip():
            raise AppError("AI_RESPONSE_INVALID", "Quality issue requires a message")
        cleaned.append(
            {
                "segment_id": segment_id,
                "severity": severity,
                "category": _truncate(category.strip(), 80),
                "message": _truncate(message.strip(), 1000),
            }
        )
    return {"verdict": verdict, "summary": _truncate(summary.strip(), 2000), "issues": cleaned}


MATCH_SYSTEM = """You are a strict audiovisual matching reviewer.
Decide whether a text, or speech synthesized from that text, matches a video's
visible content and timeline. This is NOT a translation or dubbing QA task.
Evaluate only the dimensions listed in "required_dimensions" and never claim
to have seen or heard evidence that is not attached.
Scoring guide (0.00-1.00):
- 0.90-1.00: strongly matched, no meaningful discrepancy;
- 0.75-0.89: generally matched, minor inconsistency that does not hurt comprehension;
- 0.45-0.74: partially matched, local content, timing or visual inconsistency;
- 0.00-0.44: clearly mismatched or little relevant content.
Rules:
- "semantic" checks whether subjects, actions, objects and scenes agree.
- "timing" checks whether segment positions, speech duration and order fit on-screen events.
- "visual" checks whether sampled frames support or contradict the content.
- "audio" checks whether synthesized speech rhythm, tone and duration fit the picture.
- Use the supplied local_checks, timeline, frame times and audio clip times as evidence.
- Do not invent segment ids. Return exactly one result per input segment.
- A non-"match" segment must use a category other than "none".
- Write summary and reasons in the language identified by "ui_language".
- Return ONLY a JSON object with this exact shape:
  {"summary":"<short summary>","dimensions":{"semantic":{"score":0.0,"confidence":0.0,"reason":"..."},"timing":{"score":0.0,"confidence":0.0,"reason":"..."}},"segments":[{"id":"<id>","match_score":0.0,"confidence":0.0,"verdict":"match|partial|mismatch","category":"none|content|timing|visual|audio","reason":"...","visual_summary":"..."}]}
  Include every dimension listed in required_dimensions and no other dimension.
"""


def build_match_prompts(
    segments: list[dict[str, Any]],
    *,
    video_info: dict[str, Any],
    timeline_mode: str,
    source_language: str | None,
    language: str | None,
    ui_language: str,
    qa_focus: str | None,
    local_checks: list[dict[str, Any]],
    modalities: dict[str, Any],
    evidence_manifest: list[dict[str, Any]],
    required_dimensions: list[str],
    weights: dict[str, float],
    thresholds: dict[str, float],
) -> tuple[str, str]:
    payload = {
        "video": video_info,
        "timeline_mode": timeline_mode,
        "source_language": source_language or "",
        "content_language": language or "",
        "ui_language": ui_language,
        "qa_focus": qa_focus or "",
        "local_checks": local_checks,
        "modalities": modalities,
        "evidence_manifest": evidence_manifest,
        "required_dimensions": list(required_dimensions),
        "weights": weights,
        "thresholds": thresholds,
        "segments": [
            {
                "id": str(segment.get("id", "")),
                "idx": segment.get("idx"),
                "start_ms": segment.get("start_ms"),
                "end_ms": segment.get("end_ms"),
                "duration_ms": segment.get("duration_ms"),
                "text": segment.get("text", ""),
            }
            for segment in segments
        ],
    }
    return MATCH_SYSTEM, json.dumps(payload, ensure_ascii=False)


def _match_ratio(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise AppError("AI_RESPONSE_INVALID", f"Match {label} must be a number between 0 and 1")
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise AppError("AI_RESPONSE_INVALID", f"Match {label} must be a finite number between 0 and 1")
    return round(number, 4)


def parse_match_response(
    text: str,
    expected_ids: list[str],
    required_dimensions: list[str],
) -> dict[str, Any]:
    data = parse_json_text(text)
    if not isinstance(data, dict):
        raise AppError("AI_RESPONSE_INVALID", "Match response must be a JSON object")
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise AppError("AI_RESPONSE_INVALID", "Match response requires a non-empty summary")
    required = list(dict.fromkeys(str(item) for item in required_dimensions))
    if not required:
        raise AppError("AI_RESPONSE_INVALID", "Match response requires at least one dimension")
    for dimension in required:
        if dimension not in MATCH_DIMENSIONS:
            raise AppError("AI_RESPONSE_INVALID", f"Unknown match dimension: {dimension}")
    if "semantic" not in required or "timing" not in required:
        raise AppError("AI_RESPONSE_INVALID", "semantic and timing are required match dimensions")
    raw_dimensions = data.get("dimensions")
    if not isinstance(raw_dimensions, dict):
        raise AppError("AI_RESPONSE_INVALID", "Match response requires a dimensions object")
    keys = set(raw_dimensions)
    required_set = set(required)
    if keys != required_set:
        missing = [item for item in required if item not in keys]
        if missing:
            raise AppError(
                "AI_RESPONSE_INVALID",
                "Match response is missing required dimensions",
                details={"missing": missing[:10]},
            )
        raise AppError(
            "AI_RESPONSE_INVALID",
            "Match response contains dimensions not requested",
            details={"unexpected": sorted(keys - required_set)[:10]},
        )
    dimensions: dict[str, dict[str, Any]] = {}
    for dimension in required:
        item = raw_dimensions[dimension]
        if not isinstance(item, dict):
            raise AppError("AI_RESPONSE_INVALID", f"Match dimension {dimension} must be an object")
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise AppError("AI_RESPONSE_INVALID", f"Match dimension {dimension} requires a reason")
        dimensions[dimension] = {
            "score": _match_ratio(item.get("score"), f"{dimension} score"),
            "confidence": _match_ratio(item.get("confidence"), f"{dimension} confidence"),
            "reason": _truncate(reason.strip(), 1000),
        }
    raw_segments = data.get("segments")
    if not isinstance(raw_segments, list):
        raise AppError("AI_RESPONSE_INVALID", "Match response requires a segments array")
    expected = list(expected_ids)
    expected_set = set(expected)
    cleaned: dict[str, dict[str, Any]] = {}
    for item in raw_segments:
        if not isinstance(item, dict):
            raise AppError("AI_RESPONSE_INVALID", "Match segment result must be an object")
        identifier = item.get("id")
        if not isinstance(identifier, str) or identifier not in expected_set:
            raise AppError("AI_RESPONSE_INVALID", f"Match response references unknown segment id: {identifier}")
        if identifier in cleaned:
            raise AppError("AI_RESPONSE_INVALID", f"Match response contains duplicate segment id: {identifier}")
        verdict = item.get("verdict")
        if verdict not in MATCH_VERDICTS:
            raise AppError("AI_RESPONSE_INVALID", "Match segment verdict must be match, partial or mismatch")
        category = item.get("category")
        if category not in MATCH_CATEGORIES:
            raise AppError("AI_RESPONSE_INVALID", "Match segment category is invalid")
        if verdict != "match" and category == "none":
            raise AppError("AI_RESPONSE_INVALID", "Non-matching segments require a mismatch category")
        reason = item.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise AppError("AI_RESPONSE_INVALID", "Match segment requires a reason")
        visual_summary = item.get("visual_summary")
        if visual_summary is not None and not isinstance(visual_summary, str):
            raise AppError("AI_RESPONSE_INVALID", "Match segment visual_summary must be a string")
        entry: dict[str, Any] = {
            "id": identifier,
            "match_score": _match_ratio(item.get("match_score"), "segment match_score"),
            "confidence": _match_ratio(item.get("confidence"), "segment confidence"),
            "verdict": verdict,
            "category": category,
            "reason": _truncate(reason.strip(), 1000),
        }
        if visual_summary is not None:
            entry["visual_summary"] = _truncate(visual_summary.strip(), 1000)
        cleaned[identifier] = entry
    if set(cleaned) != expected_set:
        missing = [identifier for identifier in expected if identifier not in cleaned]
        raise AppError(
            "AI_RESPONSE_INVALID",
            "Match response is missing one or more segment ids",
            details={"missing_ids": missing[:20]},
        )
    return {
        "summary": _truncate(summary.strip(), 2000),
        "dimensions": dimensions,
        "segments": [cleaned[identifier] for identifier in expected],
    }


def provider_connectivity_check(spec: ProviderSpec, *, transport: httpx.BaseTransport | None = None) -> None:
    client = AIClient(spec, transport=transport)
    text = client.complete_text(
        "You are a connectivity probe. Reply with a short acknowledgement.",
        "Reply with the single word OK.",
        task="provider_connectivity",
    )
    if not isinstance(text, str) or not text.strip():
        raise AppError("AI_RESPONSE_INVALID", "Provider returned no text during connectivity test")
