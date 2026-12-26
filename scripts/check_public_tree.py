#!/usr/bin/env python3
"""Advisory, read-only hygiene gate for a public source tree.

Checks filenames and generated artifacts, oversized files and a few common
credential shapes. It reports rule/path/line only, never matched text. This
supplements, and does not replace, professional secret scanning or licence,
privacy and data-minimisation review.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Sequence, TextIO

MAX_SCAN_BYTES = 1024 * 1024
GENERATED_DIRS = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".eggs",
    ".venv", "venv", "node_modules", ".runtime", "dist", "build", "coverage",
    "htmlcov", ".cache", ".parcel-cache", ".next", ".nuxt", ".turbo",
}
GENERATED_SUFFIXES = {
    ".pyc", ".pyo", ".pyd", ".class", ".o", ".obj", ".log", ".tmp", ".bak",
    ".swp", ".sqlite", ".sqlite3", ".db", ".zip", ".7z", ".tar", ".gz",
    ".tgz", ".xz", ".msi", ".exe", ".tsbuildinfo",
}
GENERATED_BASENAMES = {".ds_store", "thumbs.db", ".coverage"}
PUBLIC_TEMPLATE_NAMES = {".env.example", ".env.sample", ".env.template"}
SENSITIVE_BASENAMES = {
    ".env", ".npmrc", ".pypirc", ".netrc", "_netrc", "id_rsa", "id_ed25519",
    "id_ecdsa", "id_dsa", "credentials.json", "secrets.json",
    "application_default_credentials.json",
}
SENSITIVE_SUFFIXES = {
    ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".ppk", ".ovpn",
}

# Build token shapes from fragments so this detector does not flag its own source.
_TOKEN_PATTERNS: tuple[tuple[str, str], ...] = (
    ("github-token", "(?:gh" + "[posur]_[A-Za-z0-9]{30,}|github_" + "pat_[A-Za-z0-9_]{30,})"),
    ("openai-style-key", "(?<![A-Za-z0-9])s" + "k-[A-Za-z0-9_-]{20,}"),
    ("aws-access-key-id", "(?<![A-Z0-9])(?:AK" + "IA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    ("slack-token", "xo" + "x[baprs]-[A-Za-z0-9-]{12,}"),
    ("gitlab-token", "gl" + "pat-[A-Za-z0-9_-]{20,}"),
    ("private-key-block", "-----BEGIN (?:[A-Z0-9]+ )*PRIV" + "ATE KEY-----"),
)
TOKEN_PATTERNS = tuple((name, re.compile(pattern)) for name, pattern in _TOKEN_PATTERNS)


class ScanError(RuntimeError):
    """The tree could not be enumerated."""


@dataclass(frozen=True)
class Finding:
    rule: str
    path: str
    message: str
    line: int | None = None


@dataclass(frozen=True)
class ScanSettings:
    max_bytes: int = MAX_SCAN_BYTES
    allowed_paths: frozenset[str] = frozenset()


def normalize_allowed(values: Iterable[str]) -> frozenset[str]:
    allowed: set[str] = set()
    for value in values:
        normal = PurePosixPath(value.replace("\\", "/"))
        if not value or normal.is_absolute() or ".." in normal.parts:
            raise ScanError("--allow 必须是相对于扫描根目录的文件路径")
        allowed.add(normal.as_posix())
    return frozenset(allowed)


def filename_findings(rel: str) -> list[Finding]:
    p = PurePosixPath(rel)
    lower_parts = [part.lower() for part in p.parts[:-1]]
    base = p.name.lower()
    findings: list[Finding] = []
    generated_dir = next((part for part in lower_parts if part in GENERATED_DIRS), None)
    if generated_dir:
        findings.append(Finding("generated-directory", rel, f"位于构建/环境目录 {generated_dir}/ 内"))
    suffix = p.suffix.lower()
    if suffix in GENERATED_SUFFIXES or base in GENERATED_BASENAMES:
        findings.append(Finding("generated-file", rel, "疑似缓存、日志、数据库或打包产物"))
    elif base not in PUBLIC_TEMPLATE_NAMES and (
        base in SENSITIVE_BASENAMES
        or base.startswith(".env.")
        or suffix in SENSITIVE_SUFFIXES
        or base.startswith("service-account") and suffix == ".json"
    ):
        findings.append(Finding("sensitive-filename", rel, "疑似环境配置或凭据文件"))
    return findings


def token_findings(rel: str, data: bytes) -> list[Finding]:
    if b"\x00" in data[:8192]:
        return []
    text = data.decode("utf-8", errors="ignore")
    findings: list[Finding] = []
    for name, pattern in TOKEN_PATTERNS:
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            findings.append(Finding("possible-secret", rel, f"疑似凭据形态：{name}（内容不显示）", line))
    return findings


def check_relative_file(root: Path, rel: str, settings: ScanSettings) -> list[Finding]:
    rel = PurePosixPath(rel).as_posix()
    if rel in settings.allowed_paths:
        return []
    path = root.joinpath(*PurePosixPath(rel).parts)
    findings = filename_findings(rel)
    try:
        if not path.is_file():
            return findings
        size = path.stat().st_size
        if size > settings.max_bytes:
            findings.append(Finding("oversized-file", rel, f"{size} 字节，超过 {settings.max_bytes} 字节上限"))
        else:
            findings.extend(token_findings(rel, path.read_bytes()))
    except OSError as exc:
        findings.append(Finding("unreadable-file", rel, exc.strerror or type(exc).__name__))
    return findings


def enumerate_all_files(root: Path) -> list[str]:
    found: list[str] = []
    errors: list[str] = []

    def walk_error(exc: OSError) -> None:
        errors.append(exc.filename or str(exc))

    for directory, dirnames, filenames in os.walk(root, topdown=True, onerror=walk_error, followlinks=False):
        dirnames[:] = sorted(name for name in dirnames if name.lower() != ".git")
        for name in sorted(filenames):
            full = Path(directory) / name
            if not full.is_symlink():
                found.append(full.relative_to(root).as_posix())
    if errors:
        raise ScanError("无法遍历目录：" + "；".join(errors))
    return found


def enumerate_tracked_files(root: Path) -> list[str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached"],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ScanError("无法调用 git 枚举已跟踪文件；可改用 --all-files") from exc
    if proc.returncode != 0:
        raise ScanError("当前目录不是可枚举的 Git 工作树；可改用 --all-files")
    names = [item.decode("utf-8", errors="surrogateescape") for item in proc.stdout.split(b"\0") if item]
    return [PurePosixPath(name).as_posix() for name in names if (root / name).is_file()]


def scan(root: Path, settings: ScanSettings, tracked_only: bool) -> tuple[list[Finding], int]:
    if not root.is_dir():
        raise ScanError("扫描根目录不存在或不是目录")
    files = enumerate_tracked_files(root) if tracked_only else enumerate_all_files(root)
    findings: list[Finding] = []
    for rel in files:
        findings.extend(check_relative_file(root, rel, settings))
    return findings, len(files)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="只读的公开源码树卫生门禁；只报告规则、路径与行号，不输出命中的敏感文本。",
        epilog="这是辅助检查，不保证找出所有秘密或隐私；发现真实凭据应先撤销/轮换，不能只删当前文件。",
    )
    parser.add_argument("--root", type=Path, default=Path("."), help="待检查目录，默认当前目录")
    parser.add_argument("--all-files", action="store_true", help="遍历所有普通文件；默认只查 Git 已跟踪文件")
    parser.add_argument("--max-bytes", type=int, default=MAX_SCAN_BYTES, help="单文件大小上限，默认 1048576")
    parser.add_argument("--allow", action="append", default=[], metavar="PATH", help="人工复核后豁免的相对文件路径；可重复")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    return parser


def emit(findings: Sequence[Finding], scanned: int, as_json: bool, stream: TextIO) -> None:
    if as_json:
        print(json.dumps({"ok": not findings, "files_scanned": scanned, "findings": [asdict(f) for f in findings]}, ensure_ascii=False, indent=2), file=stream)
        return
    for finding in findings:
        location = finding.path + (f":{finding.line}" if finding.line else "")
        print(f"[{finding.rule}] {location} — {finding.message}", file=stream)
    print(f"扫描 {scanned} 个文件，发现 {len(findings)} 项需人工复核。", file=stream)
    if findings:
        print("未展示任何匹配值；请撤销/轮换真实凭据并从历史与构建产物中清除，不要只处理当前副本。", file=stream)


def main(argv: Sequence[str] | None = None, *, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    args = build_parser().parse_args(argv)
    if args.max_bytes < 0:
        print("参数错误：--max-bytes 不能为负数", file=err)
        return 2
    try:
        settings = ScanSettings(args.max_bytes, normalize_allowed(args.allow))
        findings, scanned = scan(args.root.expanduser().resolve(), settings, tracked_only=not args.all_files)
    except ScanError as exc:
        print(f"扫描错误：{exc}", file=err)
        return 2
    emit(findings, scanned, args.json, out)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
