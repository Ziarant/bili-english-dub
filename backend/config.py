"""Paths and runtime settings for the local dubbing backend."""

from __future__ import annotations

import os
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = Path(os.getenv("BILI_DUB_RUNTIME_DIR", ROOT / "runtime"))
JOBS_DIR = RUNTIME_DIR / "jobs"
LOGS_DIR = RUNTIME_DIR / "logs"
GLOSSARY_FILE = Path(os.getenv("BILI_DUB_GLOSSARY_FILE", RUNTIME_DIR / "glossary.json"))
SETTINGS_FILE = Path(os.getenv("BILI_DUB_SETTINGS_FILE", RUNTIME_DIR / "settings.json"))

MODELS_DIR = Path(os.getenv("BILI_DUB_MODELS_DIR", ROOT / "models"))
CHATTERBOX_DIR = Path(
    os.getenv("BILI_DUB_CHATTERBOX_DIR", MODELS_DIR / "chatterbox")
)
TURBO_DIR = Path(
    os.getenv("BILI_DUB_TURBO_DIR", MODELS_DIR / "chatterbox-turbo")
)
WHISPER_DIR = Path(
    os.getenv("BILI_DUB_WHISPER_DIR", MODELS_DIR / "faster-whisper-turbo")
)
DEMUCS_DIR = Path(
    os.getenv("BILI_DUB_DEMUCS_DIR", MODELS_DIR / "demucs")
)
POLYVOICE_DIR = Path(
    os.getenv("BILI_DUB_POLYVOICE_DIR", MODELS_DIR / "polyvoice")
)

_DEFAULT_FFMPEG = Path(r"C:\ffmpeg\bin\ffmpeg.exe")
FFMPEG = os.getenv("BILI_DUB_FFMPEG") or shutil.which("ffmpeg") or (
    str(_DEFAULT_FFMPEG) if _DEFAULT_FFMPEG.exists() else "ffmpeg"
)

API_HOST = "127.0.0.1"
API_PORT = int(os.getenv("BILI_DUB_PORT", "8766"))
DESKTOP_DEBUG_PORT = int(os.getenv("BILI_EN_DUB_DEBUG_PORT", "9229"))

MAX_CLIP_SECONDS = float(os.getenv("BILI_DUB_MAX_CLIP_SECONDS", "7200"))
PREVIEW_DEFAULT_SECONDS = 45.0
MAX_STRETCH = float(os.getenv("BILI_DUB_MAX_STRETCH", "1.5"))
BACKGROUND_GAIN = float(os.getenv("BILI_DUB_BACKGROUND_GAIN", "0.55"))
VOICE_GAIN = float(os.getenv("BILI_DUB_VOICE_GAIN", "0.95"))

# Rolling long-video dubbing. Blocks end at quiet points near the target length.
STREAM_FIRST_TARGET = float(os.getenv("BILI_DUB_STREAM_FIRST_TARGET", "22"))
STREAM_FIRST_MIN = float(os.getenv("BILI_DUB_STREAM_FIRST_MIN", "14"))
STREAM_FIRST_MAX = float(os.getenv("BILI_DUB_STREAM_FIRST_MAX", "32"))
STREAM_TARGET = float(os.getenv("BILI_DUB_STREAM_TARGET", "30"))
STREAM_MIN = float(os.getenv("BILI_DUB_STREAM_MIN", "18"))
STREAM_MAX = float(os.getenv("BILI_DUB_STREAM_MAX", "45"))
STREAM_CONTEXT_PAD = float(os.getenv("BILI_DUB_STREAM_CONTEXT_PAD", "1.2"))
STREAM_CHUNK_BITRATE = os.getenv("BILI_DUB_STREAM_CHUNK_BITRATE", "96k")
PREWARM = os.getenv("BILI_DUB_PREWARM", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)


def ensure_dirs() -> None:
    for path in (RUNTIME_DIR, JOBS_DIR, LOGS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def requested_device() -> str:
    """Return the configured model device ('auto' means detect CUDA)."""
    return os.getenv("BILI_DUB_DEVICE", "auto").strip().lower() or "auto"


def requested_tts_backend() -> str:
    """'auto' prefers Chatterbox Turbo (fast English) and falls back to Multilingual."""
    return os.getenv("BILI_DUB_TTS", "auto").strip().lower() or "auto"


TURBO_REQUIRED = [
    "ve.safetensors",
    "t3_turbo_v1.safetensors",
    "s3gen_meanflow.safetensors",
    "vocab.json",
    "merges.txt",
    "tokenizer_config.json",
]
MULTILINGUAL_REQUIRED = [
    "t3_mtl23ls_v2.safetensors",
    "s3gen.pt",
    "ve.pt",
    "grapheme_mtl_merged_expanded_v1.json",
]


def turbo_files_present() -> bool:
    return all((TURBO_DIR / name).exists() for name in TURBO_REQUIRED)


def model_files_present() -> dict:
    whisper_required = ["model.bin", "config.json", "tokenizer.json"]
    return {
        "chatterbox": all((CHATTERBOX_DIR / name).exists() for name in MULTILINGUAL_REQUIRED),
        "chatterbox_turbo": turbo_files_present(),
        "faster_whisper": all((WHISPER_DIR / name).exists() for name in whisper_required),
        "demucs": (DEMUCS_DIR / "955717e8-8726e21a.th").exists(),
        "polyvoice": all(
            (POLYVOICE_DIR / name).exists()
            for name in ("powerset_int8.onnx", "resnet34_int8.onnx")
        ),
        "ffmpeg": bool(FFMPEG and (Path(FFMPEG).exists() or shutil.which(FFMPEG))),
    }


def gpu_description() -> dict:
    """Best-effort GPU information; never imports torch at module import time."""
    try:
        import torch  # noqa: PLC0415

        available = bool(torch.cuda.is_available())
        name = torch.cuda.get_device_name(0) if available else None
        vram_gb = None
        if available:
            props = torch.cuda.get_device_properties(0)
            vram_gb = round(props.total_memory / (1024**3), 1)
        return {
            "torch": torch.__version__,
            "cuda_available": available,
            "name": name,
            "vram_gb": vram_gb,
        }
    except Exception as exc:  # pragma: no cover - diagnostic only
        return {"torch": None, "cuda_available": False, "error": str(exc)}
