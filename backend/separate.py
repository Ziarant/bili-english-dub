"""Optional Demucs neural vocal/accompaniment separation via demucs-infer."""

from __future__ import annotations

import importlib.util
import threading
import time

import numpy as np

from . import config


_LOCK = threading.RLock()
_SEPARATOR = None
_DEVICE: str | None = None
HTDEMUCS_SR = 44100


def available() -> bool:
    try:
        return importlib.util.find_spec("demucs_infer") is not None
    except Exception:
        return False


def _select_device() -> str:
    requested = config.requested_device()
    if requested in ("cpu", "cuda"):
        return requested
    try:
        import torch  # noqa: PLC0415

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


def _get_separator():
    global _SEPARATOR, _DEVICE
    with _LOCK:
        if _SEPARATOR is None:
            if not available():
                raise RuntimeError(
                    "未安装 demucs-infer；请执行 pip install demucs-infer 后重试"
                )
            from demucs_infer import DemucsSeparator  # noqa: PLC0415

            _DEVICE = _select_device()
            _SEPARATOR = DemucsSeparator(
                model="htdemucs",
                device=_DEVICE,
                cache_dir=str(config.DEMUCS_DIR),
            )
        return _SEPARATOR


def _to_numpy_stereo(tensor) -> np.ndarray:
    arr = tensor.detach().cpu().float().numpy() if hasattr(tensor, "detach") else np.asarray(tensor)
    arr = np.asarray(arr, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    elif arr.shape[0] <= 2 and arr.shape[1] > arr.shape[0]:
        arr = arr.T
    if arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    return np.ascontiguousarray(arr[:, :2], dtype=np.float32)


def separate_stereo(
    audio: np.ndarray,
    sr: int,
    *,
    log=None,
) -> dict:
    """Separate one stereo clip into vocals and accompaniment.

    Returns {"vocals": (n,2), "accompaniment": (n,2), "sr": 44100, ...}.
    """
    data = np.asarray(audio, dtype=np.float32)
    if data.ndim == 1:
        data = np.column_stack([data, data])
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    data = np.ascontiguousarray(data[:, :2])
    if len(data) < int(0.2 * sr):
        raise RuntimeError("Demucs 输入过短")
    try:
        import torch  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Demucs 需要 PyTorch") from exc
    wave = torch.from_numpy(np.ascontiguousarray(data.T, dtype=np.float32))
    with _LOCK:
        separator = _get_separator()
        started = time.time()
        with torch.inference_mode():
            _mixture, stems = separator(wave, sample_rate=sr)
        elapsed = time.time() - started
    if not isinstance(stems, dict) or "vocals" not in stems:
        raise RuntimeError("Demucs 未返回 vocals stem")
    vocals = _to_numpy_stereo(stems["vocals"])
    accompaniment = np.zeros_like(vocals)
    for name in ("drums", "bass", "other"):
        if name in stems:
            accompaniment += _to_numpy_stereo(stems[name])
    accompaniment = np.clip(accompaniment, -1.0, 1.0).astype(np.float32)
    if log:
        log(
            f"Demucs 人声/伴奏分离完成: {len(data) / sr:.1f}s 音频，"
            f"耗时 {elapsed:.1f}s，设备 {_DEVICE}，stem {HTDEMUCS_SR}Hz"
        )
    return {
        "vocals": vocals,
        "accompaniment": accompaniment,
        "sr": HTDEMUCS_SR,
        "elapsed": elapsed,
        "device": _DEVICE,
    }


def resample_mono(audio: np.ndarray, sr: int, target_sr: int) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    if sr == target_sr:
        return arr.astype(np.float32)
    import librosa  # noqa: PLC0415

    return librosa.resample(arr, orig_sr=sr, target_sr=target_sr).astype(np.float32)


def resample_stereo(audio: np.ndarray, sr: int, target_sr: int) -> np.ndarray:
    arr = np.asarray(audio, dtype=np.float32)
    if arr.ndim == 1:
        arr = np.column_stack([arr, arr])
    if arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    if sr == target_sr:
        return arr.astype(np.float32)
    import librosa  # noqa: PLC0415

    left = librosa.resample(arr[:, 0], orig_sr=sr, target_sr=target_sr)
    right = librosa.resample(arr[:, 1], orig_sr=sr, target_sr=target_sr)
    n = min(len(left), len(right))
    return np.column_stack([left[:n], right[:n]]).astype(np.float32)
