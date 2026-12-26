"""Stage a self-contained Revoice Lite backend behind the Electron shell.

Run with the validated local runtime interpreter:
    %LOCALAPPDATA%\\RevoiceLite\\venv\\Scripts\\python.exe desktop/scripts/stage-runtime.py

The staged runtime contains its own Python standard library, the third-party
dependency closure of the real local engines, FFmpeg, and the offline models.
No absolute path to the development machine is written into the bundle.
"""
from __future__ import annotations

import argparse
import importlib.metadata as metadata
import os
from pathlib import Path
import re
import shutil
import sys
import time

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_VENV = Path(os.environ["LOCALAPPDATA"]) / "RevoiceLite" / "venv"
DEFAULT_STAGE = ROOT / ".runtime" / "desktop-stage" / "RevoiceLite-win32-x64"

ROOTS = [
    "fastapi",
    "uvicorn",
    "python-multipart",
    "httpx",
    "keyring",
    "pydantic",
    "imageio-ffmpeg",
    "faster-whisper==1.2.1",
    "ctranslate2==4.9.4",
    "av==16.1.0",
    "qwen-tts==0.1.1",
    "transformers==4.57.3",
    "accelerate==1.12.0",
    "soundfile==0.14.0",
    "librosa==1.1.0",
    "onnxruntime==1.32.0",
    "torch",
    "torchaudio",
]

# Runtime-only DLLs from conda's Library/bin. Dialogs, Qt, pandoc and other
# unrelated applications in the developer base environment are not shipped.
NATIVE_DLL_PREFIXES = (
    "mkl",
    "libiomp5md",
    "libssl",
    "libcrypto",
    "sqlite3",
    "libffi",
    # CPython's _ctypes extension uses the standalone libffi runtime.
    "ffi",
    # SciPy's compiled integrators link Intel Fortran; numba and YAML use TBB/libyaml.
    "libifcore",
    "libifport",
    "libmmd",
    "tbb",
    "yaml",
    "libbz2",
    "liblzma",
    "zlib",
    "zstd",
    "libexpat",
    "libmpdec",
    "libiconv",
    "libcharset",
    "libgcc_s",
    "libgfortran",
    "libquadmath",
    "libwinpthread",
    "msvcp140",
    "vcruntime",
    "concrt140",
    "vcomp140",
)


def log(message: str) -> None:
    print(f"[stage] {message}", flush=True)


def human_megabytes(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)


def resolve_closure() -> tuple[dict[str, metadata.Distribution], set[str]]:
    selected: dict[str, metadata.Distribution] = {}
    missing: set[str] = set()
    pending = list(ROOTS)
    while pending:
        requirement = Requirement(pending.pop())
        if requirement.marker and not requirement.marker.evaluate():
            continue
        name = canonicalize_name(requirement.name)
        if name in selected or name in missing:
            continue
        try:
            distribution = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            missing.add(name)
            continue
        if requirement.specifier and not requirement.specifier.contains(distribution.version, prereleases=True):
            raise RuntimeError(f"Version mismatch for {name}: {requirement} vs {distribution.version}")
        selected[name] = distribution
        for raw in distribution.requires or []:
            dependency = Requirement(raw)
            if dependency.marker and not dependency.marker.evaluate():
                continue
            pending.append(str(dependency))
    # The optional audio demo UI is not imported by the synthesis engine.
    missing.discard("gradio")
    if missing:
        raise RuntimeError(f"Required distributions are missing: {sorted(missing)}")
    return selected, missing


def parse_venv_home(venv: Path) -> Path:
    for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("home") and "=" in line:
            candidate = Path(line.split("=", 1)[1].strip())
            if (candidate / "python.exe").is_file():
                return candidate
    raise RuntimeError(f"Cannot determine base Python from {venv / 'pyvenv.cfg'}")


def stage_stdlib(base: Path, python_root: Path) -> None:
    excluded_root = {"site-packages", "test", "idlelib", "tkinter", "turtledemo", "ensurepip"}

    def ignore(directory: str, names: list[str]) -> set[str]:
        relative = Path(directory).relative_to(base / "Lib")
        ignored = {name for name in names if name == "__pycache__"}
        if relative == Path("."):
            ignored.update(name for name in names if name in excluded_root)
        if relative == Path("unittest") and "test" in names:
            ignored.add("test")
        if relative == Path("ctypes") and "test" in names:
            ignored.add("test")
        return ignored

    shutil.copytree(base / "Lib", python_root / "Lib", ignore=ignore)
    shutil.copytree(base / "DLLs", python_root / "DLLs")
    for item in base.iterdir():
        if item.is_file() and (item.suffix.lower() == ".dll" or item.name.lower() in {"python.exe", "pythonw.exe"}):
            copy_file(item, python_root / item.name)
    for name in ("python313.zip", "python313._pth"):
        if (base / name).is_file():
            copy_file(base / name, python_root / name)
    (base / "Library" / "bin").is_dir()
    library_bin = python_root / "Library" / "bin"
    library_bin.mkdir(parents=True, exist_ok=True)
    native_count = 0
    for item in (base / "Library" / "bin").iterdir():
        lowered = item.name.lower()
        if item.is_file() and lowered.endswith(".dll") and lowered.startswith(NATIVE_DLL_PREFIXES):
            copy_file(item, library_bin / item.name)
            native_count += 1
    log(f"Python standard library and {native_count} native runtime DLLs staged")


def stage_packages(
    selected: dict[str, metadata.Distribution], venv: Path, python_root: Path
) -> None:
    target_root = python_root / "Lib" / "site-packages"
    target_root.mkdir(parents=True, exist_ok=True)
    venv_site = (venv / "Lib" / "site-packages").resolve()
    copied = 0
    copied_bytes = 0
    for name, distribution in sorted(selected.items()):
        started = time.monotonic()
        dist_dir = Path(str(distribution._path)).resolve()  # type: ignore[attr-defined]
        source_root = dist_dir.parent
        items = 0
        size = 0
        for recorded in distribution.files or []:
            source = Path(distribution.locate_file(recorded))
            if not source.is_file():
                continue
            relative = Path(*recorded.parts)
            if relative.is_absolute():
                raise RuntimeError(f"Unsafe dist entry {recorded} in {name}")
            # Wheel RECORD files also list launcher scripts under ../../Scripts.
            # The backend invokes modules directly and does not ship those CLIs.
            if ".." in relative.parts:
                continue
            destination = target_root / relative
            copy_file(source, destination)
            items += 1
            size += source.stat().st_size
        copied += items
        copied_bytes += size
        origin = "runtime overlay" if str(source_root).lower() == str(venv_site).lower() else "base"
        if size > 8 * 1024 * 1024:
            log(f"  {name:<22} {size / 1048576:7.1f} MB ({items} files, {origin}, {time.monotonic() - started:.1f}s)")
    log(f"Copied {copied} package files ({copied_bytes / 1073741824:.2f} GiB) for {len(selected)} distributions")


def patch_bundled_sox(python_root: Path) -> None:
    """Make python-sox's optional executable probe immune to cmd.exe startup hooks.

    The module probes `sox -h` with os.popen at import time. On Windows a console
    AutoRun hook (for example conda_hook.bat) can print a line into that pipe even
    though sox is absent. python-sox then assumes the executable exists and fails
    later in subprocess.check_output. Qwen's Base voice-clone path uses PyTorch
    directly; it only imports sox, so an accurate PATH lookup is sufficient.
    """
    init_file = python_root / "Lib" / "site-packages" / "sox" / "__init__.py"
    if not init_file.is_file():
        return
    source = init_file.read_text(encoding="utf-8")
    pattern = re.compile(
        r"# Check that SoX is installed and callable\n"
        r"NO_SOX = False\n"
        r"stream_handler = os\.popen\('sox -h'\)\n"
        r"if not len\(stream_handler\.readlines\(\)\):.*?"
        r"stream_handler\.close\(\)\n",
        re.DOTALL,
    )
    replacement = (
        "# Revoice Lite: a shell hook must not count as SoX output.\n"
        "import shutil as _revoice_shutil\n"
        "NO_SOX = _revoice_shutil.which('sox') is None\n"
        "if NO_SOX:\n"
        "    logger.warning('SoX is not installed; Qwen TTS uses its PyTorch path.')\n"
    )
    patched, count = pattern.subn(replacement, source, count=1)
    if count != 1:
        raise RuntimeError(f"Could not apply the isolated-runtime SoX probe patch to {init_file}")
    init_file.write_text(patched, encoding="utf-8")
    log("Patched python-sox command detection for packaged Windows runtime")


def link_or_copy(source: str, destination: str) -> str:
    try:
        os.link(source, destination)
        return destination
    except OSError:
        return shutil.copy2(source, destination)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--venv", type=Path, default=DEFAULT_VENV)
    parser.add_argument("--stage", type=Path, default=DEFAULT_STAGE)
    parser.add_argument("--skip-models", action="store_true")
    args = parser.parse_args()
    venv = args.venv.resolve()
    base = parse_venv_home(venv).resolve()
    backend = args.stage.resolve() / "resources" / "backend"
    if backend.exists():
        # Only a staging directory created by this build script may be replaced.
        if ".runtime" not in backend.parts or "desktop-stage" not in backend.parts:
            raise RuntimeError(f"Refusing to replace unexpected directory {backend}")
        shutil.rmtree(backend)
    python_root = backend / "python"
    python_root.mkdir(parents=True)
    log(f"Using Python {base} with runtime overlay {venv}")
    selected, _ = resolve_closure()
    stage_stdlib(base, python_root)
    stage_packages(selected, venv, python_root)
    patch_bundled_sox(python_root)

    import imageio_ffmpeg

    bin_dir = backend / "bin"
    bin_dir.mkdir(parents=True)
    ffmpeg = Path(imageio_ffmpeg.get_ffmpeg_exe())
    copy_file(ffmpeg, bin_dir / "ffmpeg.exe")
    log(f"FFmpeg staged ({ffmpeg.stat().st_size / 1048576:.1f} MB)")

    app_root = backend / "app"
    shutil.copytree(
        ROOT / "src" / "revoice_lite",
        app_root / "src" / "revoice_lite",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )
    log("Backend application and built frontend staged")
    if not args.skip_models:
        models_source = ROOT / "data" / "models"
        models_target = backend / "models"
        models_target.mkdir()
        for name in ("faster-whisper-small", "Qwen3-TTS-12Hz-0.6B-Base"):
            source = models_source / name
            if not (source / ("model.bin" if name.startswith("faster") else "model.safetensors")).is_file():
                raise RuntimeError(f"Incomplete offline model at {source}")
            shutil.copytree(source, models_target / name, copy_function=link_or_copy)
            log(f"Model {name} staged ({human_megabytes(source) / 1073741824:.2f} GiB)")
    total = human_megabytes(python_root) + human_megabytes(bin_dir) + human_megabytes(app_root)
    if not args.skip_models:
        total += human_megabytes(backend / "models")
    log(f"Done: {backend} ({total / 1073741824:.2f} GiB)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"[stage] ERROR: {error}", file=sys.stderr, flush=True)
        raise
