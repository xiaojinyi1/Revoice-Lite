#!/usr/bin/env python3
"""Verify already-downloaded Revoice Lite release files, without modifying them.

This is a small, dependency-free companion for the public SHA256SUMS.txt.
It never downloads anything and never writes to the download directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence, TextIO

HASH_CHUNK_BYTES = 1024 * 1024
_LINE = re.compile(r"^([0-9a-fA-F]{64})(?:  | \*|\t+)(.+)$")


class ManifestError(ValueError):
    """The checksum manifest is unreadable, empty or not in sha256sum format."""


@dataclass(frozen=True)
class ManifestEntry:
    name: str
    expected_sha256: str


@dataclass(frozen=True)
class FileResult:
    name: str
    status: str  # ok | mismatch | missing | unreadable
    expected_sha256: str
    actual_sha256: str | None = None
    detail: str | None = None


def validate_name(name: str) -> str:
    """Allow a plain file name in the downloads folder, never a path escape."""
    if (
        not name
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or Path(name).name != name
    ):
        raise ManifestError("文件名必须是下载目录中的单个文件名，不能包含路径")
    return name


def parse_manifest(text: str) -> list[ManifestEntry]:
    """Parse the coreutils SHA256SUMS text format.

    Blank lines are allowed. A UTF-8 BOM and CRLF line endings are accepted.
    Every non-blank line must be a valid entry; silently skipping a corrupt line
    would make a partial verification look stronger than it is.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    entries: list[ManifestEntry] = []
    seen: set[str] = set()
    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.rstrip("\r")
        if not line.strip():
            continue
        match = _LINE.fullmatch(line)
        if not match:
            raise ManifestError(f"第 {line_number} 行不符合 SHA256SUMS 格式")
        try:
            name = validate_name(match.group(2))
        except ManifestError as exc:
            raise ManifestError(f"第 {line_number} 行：{exc}") from None
        if name in seen:
            raise ManifestError(f"第 {line_number} 行：文件名重复：{name}")
        seen.add(name)
        entries.append(ManifestEntry(name, match.group(1).lower()))
    if not entries:
        raise ManifestError("校验清单为空，没有可验证的文件")
    return entries


def load_manifest(path: Path) -> list[ManifestEntry]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ManifestError(f"无法读取校验清单 {path.name}：{exc.strerror or type(exc).__name__}") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ManifestError("校验清单不是有效的 UTF-8 文本") from None
    return parse_manifest(text)


def select_entries(
    entries: Sequence[ManifestEntry], requested: Iterable[str] | None
) -> list[ManifestEntry]:
    if not requested:
        return list(entries)
    by_name = {entry.name: entry for entry in entries}
    selected: list[ManifestEntry] = []
    seen: set[str] = set()
    for name in requested:
        if name not in by_name:
            raise ManifestError(f"清单中没有请求校验的文件：{name}")
        if name not in seen:
            selected.append(by_name[name])
            seen.add(name)
    return selected


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def verify_one(directory: Path, entry: ManifestEntry) -> FileResult:
    candidate = directory / entry.name
    if not candidate.exists() and not candidate.is_symlink():
        return FileResult(entry.name, "missing", entry.expected_sha256)
    if not candidate.is_file():
        return FileResult(entry.name, "unreadable", entry.expected_sha256, detail="目标不是常规文件")
    try:
        actual = sha256_file(candidate)
    except OSError as exc:
        return FileResult(
            entry.name,
            "unreadable",
            entry.expected_sha256,
            detail=exc.strerror or type(exc).__name__,
        )
    status = "ok" if actual == entry.expected_sha256 else "mismatch"
    return FileResult(entry.name, status, entry.expected_sha256, actual)


def verify_files(directory: Path, entries: Iterable[ManifestEntry]) -> list[FileResult]:
    return [verify_one(directory, entry) for entry in entries]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="离线校验已下载的 Revoice Lite 发行文件；只读，不下载、不写文件。",
        epilog=(
            "示例：python scripts/verify_release.py --dir D:\\Downloads\\Revoice-Lite "
            "--file Revoice-Lite-0.3.0-x64-Online.exe。默认校验清单中的全部条目；"
            "如果只下载了其中部分文件，请用 --file 逐个点名。"
        ),
    )
    parser.add_argument("--dir", required=True, type=Path, help="已下载文件所在目录")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="SHA256SUMS.txt 路径；省略时使用下载目录里的 SHA256SUMS.txt",
    )
    parser.add_argument(
        "--file",
        action="append",
        default=None,
        metavar="NAME",
        help="只校验清单中的这个文件名；可重复指定多个",
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    return parser


def emit_results(results: Sequence[FileResult], as_json: bool, stream: TextIO) -> None:
    if as_json:
        print(json.dumps({"ok": all(r.status == "ok" for r in results), "results": [asdict(r) for r in results]}, ensure_ascii=False, indent=2), file=stream)
        return
    for result in results:
        if result.status == "ok":
            print(f"[OK]       {result.name}  sha256={result.actual_sha256}", file=stream)
        elif result.status == "mismatch":
            print(f"[MISMATCH] {result.name}\n           期望 {result.expected_sha256}\n           实际 {result.actual_sha256}", file=stream)
        elif result.status == "missing":
            print(f"[MISSING]  {result.name} 尚未下载", file=stream)
        else:
            print(f"[UNREADABLE] {result.name}：{result.detail}", file=stream)
    counts = {key: sum(r.status == key for r in results) for key in ("ok", "mismatch", "missing", "unreadable")}
    print("汇总：" + "，".join(f"{key}={value}" for key, value in counts.items()), file=stream)


def main(argv: Sequence[str] | None = None, *, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    args = build_parser().parse_args(argv)
    directory = args.dir.expanduser()
    manifest_path = (args.manifest.expanduser() if args.manifest else directory / "SHA256SUMS.txt")
    try:
        if not directory.is_dir():
            raise ManifestError("下载目录不存在或不是目录")
        entries = load_manifest(manifest_path)
        selected = select_entries(entries, args.file)
    except ManifestError as exc:
        print(f"清单错误：{exc}", file=err)
        return 2
    results = verify_files(directory, selected)
    emit_results(results, args.json, out)
    return 0 if all(result.status == "ok" for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
