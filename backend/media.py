"""FFmpeg and WAV helpers."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config


CREATE_NO_WINDOW = 0x08000000 if __import__("os").name == "nt" else 0


class MediaError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"命令超时: {' '.join(cmd[:4])}") from exc
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-1200:]
        raise MediaError(f"命令失败 ({proc.returncode}): {' '.join(cmd[:5])}\n{tail}")
    return proc


def _ffmpeg(args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    return _run([config.FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args], timeout)


def probe_duration(path: str | Path) -> float:
    """Return media duration without requiring ffprobe (not installed here)."""
    path = str(path)
    proc = subprocess.run(
        [config.FFMPEG, "-hide_banner", "-i", path],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    text = (proc.stderr or "") + (proc.stdout or "")
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if match:
        hours, minutes, seconds = match.groups()
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    # Some raw/fragmented streams omit Duration in the header. Decode to null and
    # read the final timestamp as a slower fallback.
    decode = subprocess.run(
        [config.FFMPEG, "-hide_banner", "-i", path, "-f", "null", "-"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        creationflags=CREATE_NO_WINDOW,
    )
    times = re.findall(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)", (decode.stderr or ""))
    if times:
        h, m, s = times[-1]
        return int(h) * 3600 + int(m) * 60 + float(s)
    raise MediaError(f"无法读取媒体时长: {path}")


def _clip_args(start: float | None, duration: float | None) -> list[str]:
    args: list[str] = []
    if start is not None and start > 0.001:
        args += ["-ss", f"{start:.3f}"]
    if duration is not None and duration > 0.001:
        args += ["-t", f"{duration:.3f}"]
    return args


def extract_audio(
    source: str | Path,
    output: str | Path,
    *,
    sr: int = 16000,
    channels: int = 1,
    start: float | None = None,
    duration: float | None = None,
) -> Path:
    output = Path(output)
    _ffmpeg(
        [
            *_clip_args(start, duration),
            "-i",
            str(source),
            "-vn",
            "-map",
            "0:a:0",
            "-ac",
            str(channels),
            "-ar",
            str(sr),
            "-c:a",
            "pcm_s16le",
            str(output),
        ],
        timeout=600,
    )
    if not output.exists() or output.stat().st_size < 100:
        raise MediaError(f"音频提取结果为空: {output}")
    return output


def wav_duration(path: str | Path) -> float:
    info = sf.info(str(path))
    return info.frames / float(info.samplerate)


def read_wav(path: str | Path, target_sr: int | None = None) -> tuple[np.ndarray, int]:
    data, sr = sf.read(str(path), dtype="float32", always_2d=False)
    if target_sr is not None and sr != target_sr:
        raise MediaError(f"采样率不符: 期望 {target_sr}, 实际 {sr}")
    return np.asarray(data, dtype=np.float32), int(sr)


def write_wav(path: str | Path, data: np.ndarray, sr: int) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.asarray(data, dtype=np.float32), sr, subtype="PCM_16")
    return path


def atempo_chain(ratio: float) -> str:
    """Build an atempo filter chain for a speed ratio (1.0 = unchanged)."""
    ratio = max(0.5, min(2.0, float(ratio)))
    return f"atempo={ratio:.5f}"


def time_stretch(source: str | Path, output: str | Path, ratio: float, sr: int = 24000) -> Path:
    """Speed up audio (ratio > 1) while preserving pitch."""
    output = Path(output)
    _ffmpeg(
        [
            "-i",
            str(source),
            "-af",
            atempo_chain(ratio),
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-c:a",
            "pcm_s16le",
            str(output),
        ],
        timeout=180,
    )
    return output


def encode_m4a(source_wav: str | Path, output: str | Path, bitrate: str = "160k") -> Path:
    output = Path(output)
    _ffmpeg(
        [
            "-i",
            str(source_wav),
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            bitrate,
            "-movflags",
            "+faststart",
            str(output),
        ],
        timeout=600,
    )
    return output


def mix_voice_and_background(
    voice: np.ndarray,
    stereo_source: np.ndarray,
    *,
    sr: int = 24000,
    background_gain: float = config.BACKGROUND_GAIN,
    voice_gain: float = config.VOICE_GAIN,
    mode: str = "side_channel",
) -> tuple[np.ndarray, bool]:
    """Mix the cloned voice with a lightweight center-vocal-suppressed background.

    The original Bilibili audio is usually stereo. Subtracting L and R removes
    center-panned speech/music and leaves the side channel as a cheap background
    bed. It is not a neural source separation and is skipped for mono audio.
    """
    voice = np.asarray(voice, dtype=np.float32).reshape(-1)
    if mode == "off":
        out = np.column_stack([voice * voice_gain, voice * voice_gain]).astype(np.float32)
        return out, False
    if stereo_source is None or stereo_source.ndim != 2 or stereo_source.shape[1] < 2:
        return np.column_stack([voice, voice]).astype(np.float32), False
    left = stereo_source[:, 0].astype(np.float32)
    right = stereo_source[:, 1].astype(np.float32)
    n = min(len(voice), len(left), len(right))
    if n <= 0:
        return np.column_stack([voice, voice]).astype(np.float32), False
    left, right, voice = left[:n], right[:n], voice[:n]
    if mode == "accompaniment":
        # ``stereo_source`` is a separated accompaniment bed.
        out = np.column_stack(
            [
                voice * voice_gain + left * background_gain,
                voice * voice_gain + right * background_gain,
            ]
        ).astype(np.float32)
        peak = float(np.max(np.abs(out))) if out.size else 0.0
        if peak > 0.985:
            out *= 0.985 / peak
        has_bed = float(np.sqrt(np.mean(left * left + right * right))) >= 0.0015
        return out, has_bed
    difference = left - right
    # For mono-ish streams there is no usable side channel.
    if float(np.sqrt(np.mean(difference * difference))) < 0.002:
        out = np.column_stack([voice * voice_gain, voice * voice_gain])
        return out.astype(np.float32), False
    side_l = (left - right) * 0.5
    side_r = (right - left) * 0.5
    out = np.column_stack(
        [
            voice * voice_gain + side_l * background_gain,
            voice * voice_gain + side_r * background_gain,
        ]
    ).astype(np.float32)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > 0.985:
        out *= 0.985 / peak
    return out, True


def srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    hours, ms = divmod(ms, 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def write_srt(path: str | Path, cues: list[dict]) -> Path:
    path = Path(path)
    lines: list[str] = []
    for index, cue in enumerate(cues, 1):
        lines += [
            str(index),
            f"{srt_time(cue['start'])} --> {srt_time(cue['end'])}",
            str(cue["text"]).strip(),
            "",
        ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
