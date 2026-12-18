#!/usr/bin/env python3
"""Read-only environment check for Bili English Dub.

Usage (from the repo root):
    .\\.venv\\Scripts\\python.exe skills\\bili-english-dub\\scripts\\check_env.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
ISSUES: list[str] = []
WARNINGS: list[str] = []


def section(title: str) -> None:
    print(f"\n== {title} ==")


def ok(message: str) -> None:
    print(f"  [ok]   {message}")


def warn(message: str) -> None:
    WARNINGS.append(message)
    print(f"  [warn] {message}")


def fail(message: str) -> None:
    ISSUES.append(message)
    print(f"  [FAIL] {message}")


def check_python() -> None:
    section("Python")
    version = sys.version_info
    print(f"  interpreter: {sys.executable}")
    print(f"  version: {sys.version.split()[0]}")
    if version < (3, 10):
        fail("Python >= 3.10 is required (3.12 is the tested version).")
    elif version[:2] != (3, 12):
        warn("Python 3.12 is the tested version; other versions may work but are not verified.")
    else:
        ok("Python 3.12 branch.")
    if sys.prefix == sys.base_prefix:
        warn("Not running inside the project virtualenv; run with .venv\\Scripts\\python.exe.")

    section("Python packages")
    for module in (
        "fastapi",
        "uvicorn",
        "soundfile",
        "numpy",
        "requests",
        "torch",
        "torchaudio",
        "chatterbox",
        "faster_whisper",
        "librosa",
    ):
        if importlib.util.find_spec(module):
            ok(f"{module} importable")
        else:
            fail(f"{module} missing -> install requirements / CUDA torch into .venv")

    if importlib.util.find_spec("torch"):
        try:
            import torch  # noqa: PLC0415

            cuda = bool(torch.cuda.is_available())
            if cuda:
                try:
                    name = torch.cuda.get_device_name(0)
                    vram = torch.cuda.get_device_properties(0).total_memory / 1024**3
                    ok(f"torch {torch.__version__} CUDA available: {name} ({vram:.1f} GB)")
                except Exception:
                    ok(f"torch {torch.__version__} CUDA available")
            else:
                warn(
                    f"torch {torch.__version__} has no usable CUDA; CPU fallback exists "
                    "but is very slow (set BILI_DUB_DEVICE=cpu explicitly to accept it)."
                )
        except Exception as exc:  # noqa: BLE001
            fail(f"torch import failed: {exc}")


def check_ffmpeg() -> None:
    section("FFmpeg / Node")
    override = os.environ.get("BILI_DUB_FFMPEG")
    candidates = [override] if override else []
    candidates += [shutil.which("ffmpeg"), r"C:\ffmpeg\bin\ffmpeg.exe"]
    ffmpeg = next((c for c in candidates if c and Path(c).exists()), None)
    if ffmpeg:
        ok(f"ffmpeg: {ffmpeg}")
        try:
            result = subprocess.run(
                [ffmpeg, "-version"], capture_output=True, text=True, timeout=8
            )
            first = (result.stdout or "").splitlines()[0] if result.stdout else ""
            if first:
                print(f"    {first}")
        except Exception:
            pass
    else:
        fail("ffmpeg not found. Install FFmpeg and add to PATH or set BILI_DUB_FFMPEG.")

    node = shutil.which("node")
    if node:
        try:
            version = subprocess.run(
                [node, "--version"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
            ok(f"node: {version} ({node})")
        except Exception:
            ok(f"node: {node}")
    else:
        warn("Node.js not found; desktop client injection bridge needs Node.js 22+ (extension does not).")


def check_models() -> None:
    section("Models (expected under repo models/)")
    models_dir = Path(os.environ.get("BILI_DUB_MODELS_DIR", ROOT / "models"))
    requirements = {
        "chatterbox-turbo": (
            [
                "ve.safetensors",
                "t3_turbo_v1.safetensors",
                "s3gen_meanflow.safetensors",
                "vocab.json",
                "merges.txt",
                "tokenizer_config.json",
            ],
            True,
        ),
        "chatterbox": (
            [
                "t3_mtl23ls_v2.safetensors",
                "s3gen.pt",
                "ve.pt",
                "grapheme_mtl_merged_expanded_v1.json",
            ],
            False,
        ),
        "faster-whisper-turbo": (["model.bin", "config.json", "tokenizer.json"], True),
    }
    for folder, (files, critical) in requirements.items():
        missing = [name for name in files if not (models_dir / folder / name).exists()]
        if not missing:
            ok(f"{folder}: required files present")
        elif critical:
            fail(
                f"{folder}: missing {', '.join(missing)} -> run scripts/download_models.py"
            )
        else:
            warn(
                f"{folder} (optional Multilingual fallback): missing {', '.join(missing)}"
            )
    print("  Hint: run scripts/download_models.py --check for exact manifest sizes.")


def check_services() -> None:
    section("Local services")
    try:
        with urllib.request.urlopen("http://127.0.0.1:8766/health", timeout=2.5) as response:
            health = json.load(response)
        if health.get("ok") and health.get("name") == "bili-en-dub":
            active = health.get("activeJobId") or "none"
            ok(
                f"backend 8766 online: version={health.get('version')} "
                f"activeJob={active} queue={health.get('queueDepth')}"
            )
            warmup = health.get("warmup") or {}
            if warmup:
                print(
                    f"    warmup={warmup.get('state')} "
                    f"tts={warmup.get('ttsBackend') or '-'} error={warmup.get('error') or '-'}"
                )
            models = health.get("models") or {}
            if not models.get("chatterbox_turbo"):
                warn("backend reports Turbo weights missing; it may need a restart or models download.")
        else:
            warn("something is listening on 8766, but it is not bili-en-dub.")
    except Exception:
        warn("backend 8766 is not running (start with scripts/start-backend.ps1).")
    try:
        with urllib.request.urlopen("http://127.0.0.1:9229/json/version", timeout=1.5) as response:
            json.load(response)
        ok("Bilibili CDP port 9229 reachable (desktop injection possible).")
    except Exception:
        warn("Bilibili CDP port 9229 not reachable (desktop bridge only; extension does not need it).")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    print(f"Project root: {ROOT}")
    check_python()
    check_ffmpeg()
    check_models()
    check_services()
    print("\n== Summary ==")
    print(f"  issues: {len(ISSUES)}, warnings: {len(WARNINGS)}")
    if ISSUES:
        print("  Fix the [FAIL] items above; this check is read-only and changed nothing.")
        for item in ISSUES:
            print(f"  - {item}")
        return 1
    print("  No blocking environment issues found. NEXT: see README / references/operations.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
