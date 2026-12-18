"""Optional speaker diarization via polyvoice and per-speaker references."""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config


_LOCK = threading.RLock()
_PIPELINE = None
MAX_DIARIZATION_SECONDS = 1200.0
REF_SR = 16000


def available() -> bool:
    try:
        module = importlib.util.find_spec("polyvoice") is not None
    except Exception:
        module = False
    weights = all(
        (config.POLYVOICE_DIR / name).exists()
        for name in ("powerset_int8.onnx", "resnet34_int8.onnx")
    )
    return module and weights


def _get_pipeline():
    global _PIPELINE
    with _LOCK:
        if _PIPELINE is None:
            if not available():
                raise RuntimeError(
                    "说话人区分依赖 polyvoice，请在 .venv 安装 polyvoice 并运行 "
                    "scripts/download_models.py --set diarization"
                )
            from polyvoice import Pipeline  # noqa: PLC0415

            _PIPELINE = Pipeline.balanced(
                models_cache=str(config.POLYVOICE_DIR), clusterer="ahc"
            )
        return _PIPELINE


def diarize_file(wav16_path: str | Path, *, log=None) -> dict:
    """Return speaker turns relative to the supplied 16 kHz mono file."""
    if not available():
        raise RuntimeError(
            "说话人区分依赖 polyvoice 与模型；请运行 "
            "scripts/download_models.py --set diarization 并确认已安装 polyvoice"
        )
    audio, sr = sf.read(str(wav16_path), dtype="float32", always_2d=False)
    audio = np.asarray(audio, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != REF_SR:
        import librosa  # noqa: PLC0415

        audio = librosa.resample(audio, orig_sr=sr, target_sr=REF_SR).astype(np.float32)
    duration = len(audio) / REF_SR
    if duration > MAX_DIARIZATION_SECONDS:
        if log:
            log(
                f"音频 {duration:.0f}s 超过说话人区分上限 "
                f"{MAX_DIARIZATION_SECONDS:.0f}s，回退单说话人"
            )
        return {
            "enabled": False,
            "reason": "too_long",
            "num_speakers": 1,
            "turns": [],
            "duration": round(duration, 2),
        }
    started = time.time()
    with _LOCK:
        pipeline = _get_pipeline()
        result = pipeline.run_result(audio.astype(np.float32).tolist(), REF_SR)
        elapsed = time.time() - started
    turns = []
    for turn in result.turns:
        turns.append(
            {
                "speaker": int(turn["speaker"]),
                "start": round(float(turn["start"]), 3),
                "end": round(float(turn["end"]), 3),
            }
        )
    speakers = sorted({turn["speaker"] for turn in turns})
    info = {
        "enabled": True,
        "num_speakers": int(result.num_speakers),
        "turns": turns,
        "speakers": speakers,
        "duration": round(duration, 2),
        "elapsed": round(elapsed, 2),
        "engine": "polyvoice",
        "device": "cpu",
    }
    if log:
        log(
            f"说话人区分完成 (polyvoice/CPU): {duration:.1f}s 音频，"
            f"{len(turns)} 个 turn，{info['num_speakers']} 个说话人，耗时 {elapsed:.1f}s"
        )
    return info


def assign_speakers(turns: list[dict], segments: list[dict], offset: float = 0.0) -> None:
    """Attach a ``speaker`` integer to each segment by maximum time overlap."""
    for segment in segments:
        start = float(segment.get("start") or 0.0) + offset
        end = float(segment.get("end") or start) + offset
        best_speaker = 0
        best_overlap = -1.0
        nearest_speaker = 0
        nearest_distance = 1e9
        for turn in turns:
            t_start = float(turn.get("start") or 0.0)
            t_end = float(turn.get("end") or t_start)
            overlap = max(0.0, min(end, t_end) - max(start, t_start))
            speaker = int(turn.get("speaker", 0))
            if overlap > best_overlap:
                best_overlap = overlap
                best_speaker = speaker
            mid_turn = (t_start + t_end) * 0.5
            mid_seg = (start + end) * 0.5
            distance = abs(mid_seg - mid_turn)
            if distance < nearest_distance:
                nearest_distance = distance
                nearest_speaker = speaker
        segment["speaker"] = int(best_speaker if best_overlap > 0.02 else nearest_speaker)


def speaker_totals(turns: list[dict]) -> dict[int, float]:
    totals: dict[int, float] = {}
    for turn in turns:
        speaker = int(turn.get("speaker", 0))
        totals[speaker] = totals.get(speaker, 0.0) + max(
            0.0, float(turn.get("end") or 0.0) - float(turn.get("start") or 0.0)
        )
    return totals


def primary_speaker(turns: list[dict]) -> int:
    totals = speaker_totals(turns)
    if not totals:
        return 0
    return max(totals, key=lambda speaker: totals[speaker])


def build_reference(
    wav16_path: str | Path,
    turns: list[dict],
    speaker: int,
    dest: str | Path,
    *,
    min_duration: float = 5.3,
    max_duration: float = 9.5,
) -> dict | None:
    """Concatenate this speaker's turns into a reference wav, if long enough."""
    total_available = speaker_totals(turns).get(speaker, 0.0)
    if total_available < min_duration:
        return None
    pieces: list[np.ndarray] = []
    collected = 0.0
    gap = np.zeros(int(0.06 * REF_SR), dtype=np.float32)
    first_start = None
    last_end = None
    with sf.SoundFile(str(wav16_path), mode="r") as handle:
        if handle.samplerate != REF_SR:
            raise RuntimeError("说话人参考音频需要 16kHz 单声道 WAV")
        for turn in sorted(turns, key=lambda item: float(item.get("start") or 0.0)):
            if int(turn.get("speaker", 0)) != int(speaker):
                continue
            start = max(0.0, float(turn.get("start") or 0.0))
            end = min(handle.frames / REF_SR, float(turn.get("end") or 0.0))
            if end <= start + 0.02:
                continue
            remaining = max_duration - collected
            if remaining <= 0.01:
                break
            frames = int(min(end - start, remaining) * REF_SR)
            handle.seek(int(round(start * REF_SR)))
            data = handle.read(frames, dtype="float32", always_2d=False)
            data = np.asarray(data, dtype=np.float32).reshape(-1)
            if data.size == 0:
                continue
            if pieces:
                pieces.append(gap)
                collected += len(gap) / REF_SR
            pieces.append(data)
            collected += len(data) / REF_SR
            if first_start is None:
                first_start = start
            last_end = start + len(data) / REF_SR
    if not pieces or collected < min_duration:
        return None
    merged = np.concatenate(pieces).astype(np.float32)
    target = Path(dest)
    target.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(target), merged[: int(max_duration * REF_SR)], REF_SR, subtype="PCM_16")
    return {
        "path": str(target),
        "speaker": int(speaker),
        "start": round(first_start or 0.0, 3),
        "end": round(last_end or 0.0, 3),
        "duration": round(min(len(merged) / REF_SR, max_duration), 3),
        "speechSeconds": round(total_available, 2),
    }
