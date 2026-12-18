"""Speech recognition with faster-whisper and subtitle-friendly segmentation."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config

_SHARED_RECOGNIZER = None


class TranscriptionError(RuntimeError):
    pass


_PUNCT = "。！？!?；;，,、…"


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _word_text(word) -> str:
    if isinstance(word, dict):
        return str(word.get("word") or "")
    return str(getattr(word, "word", "") or "")


def _word_time(word, key: str) -> float:
    if isinstance(word, dict):
        return float(word.get(key) or 0.0)
    return float(getattr(word, key, 0.0) or 0.0)


def split_long_segment(segment: dict, max_dur: float = 9.5, max_chars: int = 150) -> list[dict]:
    """Split a Whisper segment on word boundaries so each TTS call stays short."""
    words = segment.get("words") or []
    if not words:
        text = _clean_text(segment.get("text", ""))
        return [{**segment, "text": text}] if text else []
    chunks: list[list[dict]] = []
    current: list[dict] = []
    current_chars = 0
    for word in words:
        token = _word_text(word)
        if not token.strip():
            # Keep original spacing/word timing but do not create a chunk for whitespace.
            if current:
                current.append(word)
            continue
        new_start = _word_time(current[0], "start") if current else _word_time(word, "start")
        new_end = _word_time(word, "end")
        token_len = len(token.strip())
        if current and (
            new_end - new_start > max_dur or current_chars + token_len > max_chars
        ):
            chunks.append(current)
            current = []
            current_chars = 0
        current.append(word)
        current_chars += token_len
    if current:
        chunks.append(current)

    out: list[dict] = []
    for idx, chunk in enumerate(chunks):
        text = _clean_text("".join(_word_text(word) for word in chunk))
        if not text:
            continue
        start = max(0.0, _word_time(chunk[0], "start"))
        end = max(start + 0.1, _word_time(chunk[-1], "end"))
        out.append(
            {
                "start": round(start, 3),
                "end": round(end, 3),
                "text": text,
                "words": [
                    {
                        "word": _word_text(word),
                        "start": _word_time(word, "start"),
                        "end": _word_time(word, "end"),
                    }
                    for word in chunk
                ],
                "probability": float(segment.get("avg_logprob", 0.0) or 0.0),
            }
        )
    # Merge an ultra-short trailing fragment into the previous chunk.
    if len(out) >= 2 and out[-1]["end"] - out[-1]["start"] < 0.45:
        if out[-1]["end"] - out[-2]["start"] <= max_dur + 1.0:
            out[-2]["text"] = _clean_text(out[-2]["text"] + " " + out[-1]["text"])
            out[-2]["end"] = out[-1]["end"]
            out.pop()
    return out


def group_transcript(raw_segments: list[dict], max_dur: float = 9.5) -> list[dict]:
    """Clean and split Whisper segments while preserving timestamps."""
    out: list[dict] = []
    for segment in raw_segments:
        text = _clean_text(segment.get("text", ""))
        if not text:
            continue
        if len(re.sub(r"[\W_]+", "", text)) <= 1:
            continue
        out.extend(split_long_segment(segment, max_dur=max_dur))
    out = [item for item in out if item["end"] - item["start"] >= 0.15]
    # Whisper often chops fast Chinese speech into 1-2 second fragments. Tiny
    # TTS slots force heavy time-stretching and clipped English words. Merge
    # adjacent fragments separated by a short pause into natural 3-9 s groups
    # while preserving word/sentence timestamps for the final cue range.
    merged: list[dict] = []
    for seg in out:
        if merged:
            last = merged[-1]
            gap = float(seg["start"]) - float(last["end"])
            combined = float(seg["end"]) - float(last["start"])
            last_len = float(last["end"]) - float(last["start"])
            seg_len = float(seg["end"]) - float(seg["start"])
            if (
                gap <= 0.5
                and combined <= 9.5
                and (last_len < 2.6 or seg_len < 2.6)
            ):
                joined = str(last["text"]) + str(seg["text"])
                if not re.search(r"[\u4e00-\u9fff]", joined):
                    joined = str(last["text"]) + " " + str(seg["text"])
                last["text"] = joined
                last["end"] = seg["end"]
                last["words"] = list(last.get("words") or []) + list(seg.get("words") or [])
                continue
        merged.append({
            **seg,
            "words": list(seg.get("words") or []),
        })
    return merged


class SpeechRecognizer:
    """Lazily loaded faster-whisper engine with CPU fallback."""

    def __init__(self, log=None):
        self.model = None
        self.device = "unloaded"
        self.compute_type = None
        self.log = log or (lambda _msg: None)

    def _load(self) -> None:
        if self.model is not None:
            return
        model_dir = Path(config.WHISPER_DIR)
        if not (model_dir / "model.bin").exists():
            raise TranscriptionError(f"找不到 faster-whisper 模型: {model_dir}")
        from faster_whisper import WhisperModel  # noqa: PLC0415

        requested = config.requested_device()
        want_cuda = requested in ("cuda", "auto")
        errors: list[str] = []
        if want_cuda:
            try:
                import torch  # noqa: PLC0415

                torch_lib = Path(torch.__file__).resolve().parent / "lib"
                if torch_lib.exists():
                    os.add_dll_directory(str(torch_lib))  # type: ignore[attr-defined]
                    os.environ["PATH"] = str(torch_lib) + os.pathsep + os.environ.get("PATH", "")
                if torch.cuda.is_available():
                    self.model = WhisperModel(
                        str(model_dir),
                        device="cuda",
                        compute_type="float16",
                        device_index=0,
                        local_files_only=True,
                    )
                    self.device, self.compute_type = "cuda", "float16"
                    self.log("faster-whisper 使用 CUDA (float16)")
                    return
                errors.append("torch.cuda.is_available() == False")
            except Exception as exc:  # noqa: BLE001 - fall back to CPU
                errors.append(f"CUDA 加载失败: {exc}")
                self.model = None
        if requested == "cuda" and not self.model:
            raise TranscriptionError("ASR CUDA 不可用: " + " | ".join(errors))
        self.model = WhisperModel(
            str(model_dir),
            device="cpu",
            compute_type="int8",
            cpu_threads=max(4, min(12, (os.cpu_count() or 8) - 2)),
            local_files_only=True,
        )
        self.device, self.compute_type = "cpu", "int8"
        if errors:
            self.log("faster-whisper CUDA 不可用，回退 CPU int8: " + errors[-1][:240])
        else:
            self.log("faster-whisper 使用 CPU (int8)")

    def load(self) -> None:
        """Load the model without transcribing (used for background prewarm)."""
        self._load()

    def transcribe(
        self,
        wav_path: str | Path,
        *,
        language: str | None = None,
        progress=None,
        log=None,
        group: bool = True,
    ) -> dict:
        log = log or self.log
        self._load()
        assert self.model is not None
        # Decode the PCM ourselves instead of letting faster-whisper call PyAV.
        # This avoids version coupling between faster-whisper and PyAV's
        # ``metadata_errors`` argument while keeping the exact same 16 kHz input.
        audio, sample_rate = sf.read(str(wav_path), dtype="float32", always_2d=False)
        audio = np.asarray(audio, dtype=np.float32)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        if sample_rate != 16000:
            raise TranscriptionError(f"ASR 输入需要 16 kHz WAV，实际为 {sample_rate} Hz")
        lang = None if not language or language == "auto" else language
        options = dict(
            language=lang,
            beam_size=5,
            best_of=5,
            temperature=0.0,
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 120},
            condition_on_previous_text=True,
            without_timestamps=False,
        )
        segments_iter, info = self.model.transcribe(audio, **options)
        total = float(getattr(info, "duration", 0.0) or 0.0) or 1.0
        collected: list[dict] = []
        count = 0
        for index, segment in enumerate(segments_iter):
            text = _clean_text(getattr(segment, "text", ""))
            no_speech = float(getattr(segment, "no_speech_prob", 0.0) or 0.0)
            avg_logprob = float(getattr(segment, "avg_logprob", 0.0) or 0.0)
            words = []
            for word in getattr(segment, "words", None) or []:
                words.append(
                    {
                        "word": _word_text(word),
                        "start": _word_time(word, "start"),
                        "end": _word_time(word, "end"),
                    }
                )
            if text and not (no_speech > 0.72 and avg_logprob < -0.9):
                collected.append(
                    {
                        "start": round(float(segment.start), 3),
                        "end": round(float(segment.end), 3),
                        "text": text,
                        "words": words,
                        "avg_logprob": avg_logprob,
                        "no_speech_prob": no_speech,
                    }
                )
            count += 1
            if progress and (index % 2 == 0):
                progress(min(0.99, float(getattr(segment, "end", 0.0)) / total))
        if progress:
            progress(1.0)
        grouped = group_transcript(collected) if group else collected
        language_code = str(getattr(info, "language", lang or "zh") or "zh")
        log(
            f"识别完成: {len(collected)} 段原始结果 -> "
            f"{len(grouped)} 个{'配音片段' if group else '原始片段'}，"
            f"语言 {language_code} ({float(getattr(info, 'language_probability', 0.0) or 0.0):.2f})"
        )
        return {
            "language": language_code,
            "language_probability": float(getattr(info, "language_probability", 0.0) or 0.0),
            "duration": total,
            "raw_segments": count,
            "segments": grouped,
            "device": self.device,
        }


def get_shared_recognizer(log=None) -> SpeechRecognizer:
    """Reuse the loaded ASR model across preview jobs and rolling sessions."""
    global _SHARED_RECOGNIZER
    if _SHARED_RECOGNIZER is None:
        _SHARED_RECOGNIZER = SpeechRecognizer()
    if log is not None:
        _SHARED_RECOGNIZER.log = log
    return _SHARED_RECOGNIZER


def _debug_main() -> None:
    if len(sys.argv) < 2:
        print("usage: python -m backend.transcribe <wav> [language]")
        raise SystemExit(2)
    recognizer = SpeechRecognizer(log=print)
    result = recognizer.transcribe(sys.argv[1], language=sys.argv[2] if len(sys.argv) > 2 else None)
    for seg in result["segments"]:
        print(f"{seg['start']:7.2f} - {seg['end']:7.2f}  {seg['text']}")


if __name__ == "__main__":
    _debug_main()
