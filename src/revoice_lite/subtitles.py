"""Exact subtitle serialisation helpers (SRT, WebVTT, plain text)."""
from __future__ import annotations

from typing import Iterable, Mapping

from .errors import AppError


def format_ms(ms: int, *, decimal: str = ",") -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{decimal}{millis:03d}"


def _clean_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("\r\n", "\n").replace("\r", "\n")


def _segment_text(segment: Mapping[str, object], content: str) -> str:
    if content == "translation":
        return _clean_text(segment.get("translated_text", ""))
    if content == "source":
        return _clean_text(segment.get("text", ""))
    raise AppError("SUBTITLE_CONTENT_INVALID", "content must be 'source' or 'translation'")


def to_srt(segments: Iterable[Mapping[str, object]], *, content: str = "source") -> str:
    blocks: list[str] = []
    for index, segment in enumerate(segments, start=1):
        start = format_ms(int(segment.get("start_ms", 0)), decimal=",")
        end = format_ms(int(segment.get("end_ms", 0)), decimal=",")
        blocks.append(f"{index}\n{start} --> {end}\n{_segment_text(segment, content)}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def to_vtt(segments: Iterable[Mapping[str, object]], *, content: str = "source") -> str:
    blocks: list[str] = []
    for segment in segments:
        start = format_ms(int(segment.get("start_ms", 0)), decimal=".")[0:12]
        end = format_ms(int(segment.get("end_ms", 0)), decimal=".")[0:12]
        blocks.append(f"{start} --> {end}\n{_segment_text(segment, content)}")
    body = "\n\n".join(blocks)
    return "WEBVTT\n\n" + body + ("\n" if blocks else "")


def to_txt(segments: Iterable[Mapping[str, object]], *, content: str = "source") -> str:
    lines = [_segment_text(segment, content) for segment in segments]
    return "\n".join(lines) + ("\n" if lines else "")


FORMATTERS = {"srt": to_srt, "vtt": to_vtt, "txt": to_txt}


def serialize_subtitles(
    segments: Iterable[Mapping[str, object]],
    fmt: str,
    *,
    content: str = "source",
) -> str:
    key = (fmt or "").lower()
    if key not in FORMATTERS:
        raise AppError("SUBTITLE_FORMAT_INVALID", "format must be srt, vtt or txt")
    if content not in {"source", "translation"}:
        raise AppError("SUBTITLE_CONTENT_INVALID", "content must be source or translation")
    return FORMATTERS[key](segments, content=content)


def mime_for_format(fmt: str) -> str:
    return {"srt": "text/plain; charset=utf-8", "vtt": "text/vtt; charset=utf-8", "txt": "text/plain; charset=utf-8"}[fmt]
