"""Zero-shot voice-cloning TTS: Chatterbox Turbo (fast English) or Multilingual."""

from __future__ import annotations

import gc
import asyncio
import os
import re
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config

_SHARED_ENGINE: "VoiceCloneEngine | None" = None
_SHARED_EDGE_ENGINES: dict[tuple[str, str], "EdgeTTSEngine"] = {}

EDGE_VOICES = {
    ("en-US", "female"): ("en-US-AriaNeural", "美音 · 女声（Aria）"),
    ("en-US", "male"): ("en-US-GuyNeural", "美音 · 男声（Guy）"),
    ("en-GB", "female"): ("en-GB-SoniaNeural", "英音 · 女声（Sonia）"),
    ("en-GB", "male"): ("en-GB-RyanNeural", "英音 · 男声（Ryan）"),
}


class TTSError(RuntimeError):
    pass


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    b = np.asarray(b, dtype=np.float32).reshape(-1)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


class VoiceCloneEngine:
    """One loaded Chatterbox model, with cached speaker conditionals."""

    def __init__(self, log=None, backend: str | None = None):
        self.model = None
        self.device = "unloaded"
        self.backend = backend
        self.engine_name = "Chatterbox"
        self.sr = 24000
        self.log = log or (lambda _msg: None)
        self.reference_path: str | None = None
        self.reference_embedding: np.ndarray | None = None
        self._reference_cache: dict[str, dict] = {}
        self.active_reference_key: str = "default"

    def _select_device(self) -> str:
        requested = config.requested_device()
        if requested in ("cpu", "cuda"):
            if requested == "cuda":
                import torch  # noqa: PLC0415

                if not torch.cuda.is_available():
                    raise TTSError("配置要求 CUDA，但 torch.cuda.is_available() 为 False")
            return requested
        try:
            import torch  # noqa: PLC0415

            if torch.cuda.is_available():
                return "cuda"
        except Exception:  # noqa: BLE001
            pass
        return "cpu"

    @staticmethod
    def _patch_runtime() -> None:
        os.environ.setdefault("HF_HOME", str(config.RUNTIME_DIR / "cache" / "huggingface"))
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        try:
            from chatterbox.models.tokenizers import tokenizer as cb_tokenizer  # noqa: PLC0415

            class _EnglishOnlyCangjie:
                def __init__(self, model_dir=None):
                    self.word2cj = {}
                    self.cj2word = {}
                    self.segmenter = None

                def __call__(self, text):
                    return text

            cb_tokenizer.ChineseCangjieConverter = _EnglishOnlyCangjie
        except Exception:
            pass
        try:
            import perth  # noqa: PLC0415

            if getattr(perth, "PerthImplicitWatermarker", None) is None:
                perth.PerthImplicitWatermarker = perth.DummyWatermarker
        except Exception:
            pass

    def _candidates(self) -> list[str]:
        requested = self.backend or config.requested_tts_backend()
        if requested in ("multilingual", "chatterbox", "mtl"):
            return ["multilingual"]
        if requested == "turbo":
            return ["turbo"]
        # auto: prefer the much faster English Turbo model when weights exist.
        ordered = ["turbo", "multilingual"] if config.turbo_files_present() else ["multilingual"]
        return ordered

    def _model_exists(self, backend: str) -> bool:
        if backend == "turbo":
            return config.turbo_files_present()
        return all((config.CHATTERBOX_DIR / name).exists() for name in config.MULTILINGUAL_REQUIRED)

    def _instantiate(self, backend: str, device: str):
        if backend == "turbo":
            from chatterbox.tts_turbo import ChatterboxTurboTTS  # noqa: PLC0415

            return ChatterboxTurboTTS.from_local(str(config.TURBO_DIR), device)
        from chatterbox.mtl_tts import ChatterboxMultilingualTTS  # noqa: PLC0415

        return ChatterboxMultilingualTTS.from_local(str(config.CHATTERBOX_DIR), device)

    def load(self) -> None:
        if self.model is not None:
            return
        self._patch_runtime()
        device = self._select_device()
        errors: list[str] = []
        for backend in self._candidates():
            if not self._model_exists(backend):
                errors.append(f"{backend}: 权重文件不完整")
                continue
            label = "Chatterbox Turbo" if backend == "turbo" else "Chatterbox Multilingual"
            self.log(f"加载 {label} ({device}) …")
            try:
                self.model = self._instantiate(backend, device)
                self.backend = backend
                self.device = device
                self.sr = int(getattr(self.model, "sr", 24000))
                self.engine_name = label
                self.log(f"{label} 已加载，设备 {device}，采样率 {self.sr} Hz")
                try:
                    import torch  # noqa: PLC0415

                    if device == "cuda":
                        self.log(
                            f"GPU 显存占用约 {torch.cuda.memory_allocated() / 1024**3:.2f} GB"
                        )
                except Exception:
                    pass
                return
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{backend} 加载失败: {exc}")
                self.model = None
                self.log(f"{label} 加载失败: {str(exc)[:300]}")
        raise TTSError("无法加载任何 Chatterbox 引擎: " + " | ".join(errors))

    def _embed_audio(self, wav: np.ndarray, sr: int) -> np.ndarray:
        if self.model is None:
            raise TTSError("TTS 尚未加载")
        import librosa  # noqa: PLC0415

        arr = np.asarray(wav, dtype=np.float32).reshape(-1)
        if sr != 16000:
            arr = librosa.resample(arr, orig_sr=sr, target_sr=16000).astype(np.float32)
        emb = self.model.ve.embeds_from_wavs([arr], sample_rate=16000)
        return np.asarray(emb, dtype=np.float32).reshape(-1)

    def prepare_reference(
        self,
        wav_path: str | Path,
        *,
        key: str | None = None,
        meta: dict | None = None,
    ) -> None:
        self.load()
        assert self.model is not None
        wav_path = Path(wav_path)
        if not wav_path.exists():
            raise TTSError(f"参考音频不存在: {wav_path}")
        try:
            duration = sf.info(str(wav_path)).frames / float(sf.info(str(wav_path)).samplerate)
            if self.backend == "turbo" and duration <= 5.05:
                raise TTSError(
                    f"Chatterbox Turbo 需要超过 5 秒的参考音频，当前 {duration:.2f}s"
                )
            if self.backend == "turbo":
                self.model.prepare_conditionals(str(wav_path), exaggeration=0.0)
            else:
                self.model.prepare_conditionals(str(wav_path), exaggeration=0.5)
            wav, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
            if wav.ndim > 1:
                wav = wav.mean(axis=1)
            self.reference_embedding = self._embed_audio(wav, sr)
            self.reference_path = str(wav_path)
            cache_key = key or "default"
            self.active_reference_key = cache_key
            self._reference_cache[cache_key] = {
                "conds": self.model.conds,
                "embedding": self.reference_embedding.copy()
                if self.reference_embedding is not None
                else None,
                "path": str(wav_path),
                "meta": dict(meta or {}),
            }
        except TTSError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"提取原说话人音色失败: {exc}") from exc

    def has_reference(self, key: str) -> bool:
        return key in self._reference_cache

    def use_reference(self, key: str) -> None:
        """Switch to a previously prepared speaker's cached conditionals."""
        entry = self._reference_cache.get(key)
        if entry is None or entry.get("conds") is None:
            raise TTSError(f"未准备的音色参考: {key}")
        self.model.conds = entry["conds"]  # type: ignore[union-attr]
        self.reference_embedding = entry.get("embedding")
        self.reference_path = entry.get("path")
        self.active_reference_key = key

    @staticmethod
    def _clean_text(text: str) -> str:
        text = re.sub(r"\s+", " ", str(text or "")).strip()
        text = text.replace("…", "...")
        text = re.sub(r"[^\x20-\x7E]", " ", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def speak(self, text: str, out_wav: str | Path) -> np.ndarray:
        self.load()
        if self.model is None:
            raise TTSError("TTS 尚未加载")
        if self.reference_path is None:
            raise TTSError("尚未设置参考音频")
        clean = self._clean_text(text)
        if not re.search(r"[A-Za-z]", clean):
            raise TTSError("文本不含可朗读的字母")
        if len(clean) > 360:
            clean = clean[:357].rsplit(" ", 1)[0] + "."
        try:
            if self.backend == "turbo":
                wav_tensor = self.model.generate(
                    clean,
                    temperature=0.8,
                    repetition_penalty=1.2,
                    top_k=1000,
                    top_p=0.95,
                    norm_loudness=True,
                )
            else:
                wav_tensor = self.model.generate(
                    clean,
                    language_id="en",
                    exaggeration=0.5,
                    cfg_weight=0.5,
                    temperature=0.8,
                    repetition_penalty=2.0,
                    min_p=0.05,
                    top_p=1.0,
                )
            arr = wav_tensor.detach().cpu().float().numpy().reshape(-1)
        except Exception as exc:  # noqa: BLE001
            if self.device == "cuda":
                try:
                    import torch  # noqa: PLC0415

                    torch.cuda.empty_cache()
                except Exception:  # noqa: BLE001
                    pass
            raise TTSError(f"语音合成失败: {exc}") from exc
        if arr.size == 0 or not np.isfinite(arr).all():
            raise TTSError("语音合成返回空音频或非法数值")
        peak = float(np.max(np.abs(arr)))
        if peak > 0.985:
            arr = arr * (0.985 / peak)
        sf.write(str(out_wav), arr.astype(np.float32), self.sr, subtype="PCM_16")
        return arr

    def speak_with_retry(self, text: str, out_wav: str | Path, retries: int = 2) -> np.ndarray:
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                arr = self.speak(text, out_wav)
                if arr.size >= 2400:
                    return arr
                last_error = TTSError("语音合成结果过短")
            except Exception as exc:  # noqa: BLE001
                last_error = exc
            if attempt < retries:
                gc.collect()
                try:
                    import torch  # noqa: PLC0415

                    if self.device == "cuda":
                        torch.cuda.empty_cache()
                except Exception:  # noqa: BLE001
                    pass
        raise TTSError(str(last_error))

    def speak_robust(
        self,
        text: str,
        out_wav: str | Path,
        retries: int = 1,
        log=None,
    ) -> np.ndarray:
        """Synthesize one cue, splitting into shorter phrases when a generation fails."""
        out_wav = Path(out_wav)
        try:
            return self.speak_with_retry(text, out_wav, retries=retries)
        except Exception as first:  # noqa: BLE001
            parts = split_tts_text(text)
            if len(parts) <= 1:
                raise
            if log:
                log(
                    f"整句合成失败，拆成 {len(parts)} 个小句重试: "
                    f"{str(first)[:140]}"
                )
            arrays: list[np.ndarray] = []
            for index, part in enumerate(parts):
                part_wav = out_wav.with_name(f"{out_wav.stem}.part{index}.wav")
                arrays.append(
                    self.speak_with_retry(part, part_wav, retries=retries)
                )
            silence = np.zeros(int(self.sr * 0.06), dtype=np.float32)
            joined: list[np.ndarray] = []
            for index, arr in enumerate(arrays):
                if index:
                    joined.append(silence)
                joined.append(np.asarray(arr, dtype=np.float32))
            merged = np.concatenate(joined)
            peak = float(np.max(np.abs(merged)))
            if peak > 0.985:
                merged = merged * (0.985 / peak)
            sf.write(str(out_wav), merged, self.sr, subtype="PCM_16")
            return merged

    def similarity_to_reference(self, wav_path: str | Path) -> float:
        if self.reference_embedding is None:
            return 0.0
        wav, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
        if wav.ndim > 1:
            wav = wav.mean(axis=1)
        try:
            return cosine_similarity(self._embed_audio(wav, sr), self.reference_embedding)
        except Exception:  # noqa: BLE001
            return 0.0


class EdgeTTSEngine(VoiceCloneEngine):
    """Standard US/UK English voices via Microsoft Edge neural TTS.

    Accent presets intentionally do not clone the original speaker's timbre:
    the online voice guarantees the chosen accent. The "clone" setting keeps
    using Chatterbox exactly as before.
    """

    def __init__(self, accent: str = "en-US", gender: str = "female", log=None):
        super().__init__(log=log)
        voice_info = EDGE_VOICES.get((accent, gender))
        if voice_info is None:
            raise TTSError(f"不支持的英语口音组合: {accent}/{gender}")
        self.accent = accent
        self.gender = gender
        self.voice, self.voice_label = voice_info
        self.backend = "edge"
        self.engine_name = "Edge TTS"
        self.device = "edge"
        self.sr = 24000
        self._loaded = False

    def load(self) -> None:
        if self._loaded:
            return
        try:
            import edge_tts  # noqa: PLC0415,F401
        except Exception as exc:  # noqa: BLE001
            raise TTSError(
                "美音/英音需要 edge-tts；请重新安装 requirements.txt 或选择原声克隆"
            ) from exc
        self._loaded = True
        self.log(f"英语口音: {self.voice_label}（Edge 在线神经语音，不使用原声克隆）")

    def prepare_reference(self, wav_path: str | Path, *, key: str | None = None, meta: dict | None = None) -> None:
        self.load()

    def has_reference(self, key: str) -> bool:
        return True

    def use_reference(self, key: str) -> None:
        self.active_reference_key = key or "edge"

    def speak(self, text: str, out_wav: str | Path) -> np.ndarray:
        self.load()
        import edge_tts  # noqa: PLC0415

        clean = self._clean_text(text)
        if not re.search(r"[A-Za-z]", clean):
            raise TTSError("文本不含可朗读的字母")
        if len(clean) > 600:
            clean = clean[:597].rsplit(" ", 1)[0] + "."
        out_wav = Path(out_wav)
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        mp3_path = out_wav.with_suffix(".edge.mp3")

        async def _save() -> None:
            communicator = edge_tts.Communicate(
                clean, self.voice, rate="+0%", volume="+0%"
            )
            await communicator.save(str(mp3_path))

        try:
            asyncio.run(_save())
            from . import media  # noqa: PLC0415

            media.extract_audio(mp3_path, out_wav, sr=self.sr, channels=1)
        except Exception as exc:  # noqa: BLE001
            raise TTSError(f"Edge TTS 合成失败（{self.voice_label}）: {exc}") from exc
        finally:
            try:
                mp3_path.unlink(missing_ok=True)
            except Exception:  # noqa: BLE001
                pass
        arr, _sr = sf.read(str(out_wav), dtype="float32", always_2d=False)
        arr = np.asarray(arr, dtype=np.float32).reshape(-1)
        if arr.size == 0 or not np.isfinite(arr).all():
            raise TTSError("Edge TTS 返回空音频或非法数值")
        peak = float(np.max(np.abs(arr)))
        if peak > 0.985:
            arr = arr * (0.985 / peak)
            sf.write(str(out_wav), arr, self.sr, subtype="PCM_16")
        return arr

    def similarity_to_reference(self, wav_path: str | Path) -> float:
        # Not a voice clone; VoiceEncoder similarity is not applicable.
        return 0.0


def split_tts_text(text: str) -> list[str]:
    """Split a problematic English cue into smaller speakable phrases."""
    clean = VoiceCloneEngine._clean_text(text)
    parts = [
        part.strip()
        for part in re.split(r"(?<=[.!?;:])\s+", clean)
        if re.search(r"[A-Za-z]", part)
    ]
    if len(parts) > 1:
        return parts
    if len(clean) > 45:
        comma_parts = [
            part.strip()
            for part in re.split(r"(?<=,)\s+", clean)
            if re.search(r"[A-Za-z]", part)
        ]
        if len(comma_parts) > 1:
            return comma_parts
        words = clean.split()
        if len(words) >= 6:
            middle = len(words) // 2
            return [" ".join(words[:middle]), " ".join(words[middle:])]
    return [clean] if re.search(r"[A-Za-z]", clean) else []


def get_shared_engine(backend: str | None = None) -> VoiceCloneEngine:
    """Reuse the loaded model across preview jobs and rolling sessions."""
    global _SHARED_ENGINE
    if (
        _SHARED_ENGINE is None
        or _SHARED_ENGINE.model is None
        or (backend is not None and _SHARED_ENGINE.backend != backend)
    ):
        _SHARED_ENGINE = VoiceCloneEngine(backend=backend)
    return _SHARED_ENGINE


def get_shared_edge_engine(accent: str, gender: str, log=None) -> EdgeTTSEngine:
    key = (accent, gender)
    engine = _SHARED_EDGE_ENGINES.get(key)
    if engine is None:
        engine = EdgeTTSEngine(accent=accent, gender=gender, log=log)
        _SHARED_EDGE_ENGINES[key] = engine
    if log:
        engine.log = log
    return engine


def get_tts_engine(tts_settings: dict | None = None, log=None, tts_engine=None):
    """Pick Chatterbox clone (default) or an Edge accent engine for a job."""
    cfg = tts_settings or {}
    accent = str(cfg.get("accent") or "clone")
    if accent in ("en-US", "en-GB"):
        gender = str(cfg.get("gender") or "female").lower()
        if gender not in ("female", "male"):
            gender = "female"
        return get_shared_edge_engine(accent, gender, log=log)
    return tts_engine or get_shared_engine()
