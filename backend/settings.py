"""Runtime-editable settings persisted in runtime/settings.json."""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import os
import re
import threading
from pathlib import Path

from . import config


_LOCK = threading.RLock()
ASR_PROVIDERS = ("local", "cloud")
BACKGROUND_MODES = ("off", "side_channel", "demucs")
DIARIZATION_MODES = ("off", "auto")
DANMAKU_MODES = ("off", "bilingual", "replace")
TTS_ACCENTS = ("clone", "en-US", "en-GB")
TTS_GENDERS = ("female", "male")
TRANSLATOR_PROVIDERS = ("auto", "edge", "llm")


def normalize_accent(value) -> str | None:
    text = str(value or "").strip().lower()
    if text == "clone":
        return "clone"
    if text == "en-us":
        return "en-US"
    if text == "en-gb":
        return "en-GB"
    return None


def _as_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return default


def _module_installed(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def capabilities() -> dict:
    demucs_module = _module_installed("demucs_infer")
    polyvoice_module = _module_installed("polyvoice")
    demucs_weights = (config.DEMUCS_DIR / "955717e8-8726e21a.th").exists()
    polyvoice_weights = all(
        (config.POLYVOICE_DIR / name).exists()
        for name in ("powerset_int8.onnx", "resnet34_int8.onnx")
    )
    return {
        "asrProviders": list(ASR_PROVIDERS),
        "backgroundModes": list(BACKGROUND_MODES),
        "diarizationModes": list(DIARIZATION_MODES),
        "demucs": demucs_module and demucs_weights,
        "demucsModule": demucs_module,
        "demucsWeights": demucs_weights,
        "polyvoice": polyvoice_module and polyvoice_weights,
        "edgeTts": _module_installed("edge_tts"),
        "ttsAccents": list(TTS_ACCENTS),
        "ttsGenders": list(TTS_GENDERS),
        "translatorProviders": list(TRANSLATOR_PROVIDERS),
        "polyvoiceModule": polyvoice_module,
        "polyvoiceWeights": polyvoice_weights,
    }


def defaults() -> dict:
    env = os.environ
    background = env.get("BILI_DUB_BACKGROUND_MODE", "side_channel").strip().lower()
    if background not in BACKGROUND_MODES:
        background = "side_channel"
    diarization = env.get("BILI_DUB_DIARIZATION_MODE", "off").strip().lower()
    if diarization not in DIARIZATION_MODES:
        diarization = "off"
    provider = env.get("BILI_DUB_ASR_PROVIDER", "local").strip().lower()
    if provider not in ASR_PROVIDERS:
        provider = "local"
    danmaku_mode = env.get("BILI_DUB_DANMAKU_MODE", "off").strip().lower()
    if danmaku_mode not in DANMAKU_MODES:
        danmaku_mode = "off"
    tts_accent = normalize_accent(env.get("BILI_DUB_TTS_ACCENT", "clone")) or "clone"
    tts_gender = env.get("BILI_DUB_TTS_GENDER", "female").strip().lower()
    if tts_gender not in TTS_GENDERS:
        tts_gender = "female"
    translator = env.get("BILI_DUB_TRANSLATOR", "auto").strip().lower()
    if translator not in TRANSLATOR_PROVIDERS:
        translator = "auto"
    return {
        "version": 1,
        "asr": {
            "provider": provider,
            "base_url": env.get("BILI_DUB_ASR_BASE_URL", "").strip(),
            "model": env.get("BILI_DUB_ASR_MODEL", "whisper-1").strip() or "whisper-1",
            "api_key": env.get("BILI_DUB_ASR_API_KEY", "").strip(),
            "fallback_to_local": True,
            "timeout_seconds": 120,
        },
        "background_mode": background,
        "diarization_mode": diarization,
        "subtitles": {
            "show": True,
            "font_scale": 1.0,
            "color": "#FFFFFF",
            "background": True,
            "x": 0.5,
            "y": 0.68,
        },
        "danmaku": {"mode": danmaku_mode},
        "tts": {"accent": tts_accent, "gender": tts_gender},
        "translate": {
            "provider": translator,
            "base_url": env.get("BILI_DUB_LLM_BASE_URL", "").strip().rstrip("/"),
            "model": env.get("BILI_DUB_LLM_MODEL", "").strip(),
            "api_key": env.get("BILI_DUB_LLM_API_KEY", "").strip(),
            "fallback_to_edge": True,
            "timeout_seconds": 90,
        },
    }


def _merge_known(raw, base: dict) -> dict:
    result = copy.deepcopy(base)
    if not isinstance(raw, dict):
        return result
    raw_asr = raw.get("asr") if isinstance(raw.get("asr"), dict) else {}
    asr = result["asr"]
    provider = str(raw_asr.get("provider", asr["provider"])).strip().lower()
    asr["provider"] = provider if provider in ASR_PROVIDERS else asr["provider"]
    if "base_url" in raw_asr:
        asr["base_url"] = str(raw_asr.get("base_url") or "").strip()
    if "model" in raw_asr:
        asr["model"] = str(raw_asr.get("model") or "").strip()
    if "api_key" in raw_asr and isinstance(raw_asr.get("api_key"), str):
        asr["api_key"] = raw_asr["api_key"].strip()
    if "fallback_to_local" in raw_asr:
        asr["fallback_to_local"] = _as_bool(raw_asr["fallback_to_local"], True)
    if "timeout_seconds" in raw_asr:
        try:
            asr["timeout_seconds"] = max(10, min(600, int(raw_asr["timeout_seconds"])))
        except (TypeError, ValueError):
            pass
    background = str(raw.get("background_mode", result["background_mode"])).strip().lower()
    if background in BACKGROUND_MODES:
        result["background_mode"] = background
    diarization = str(raw.get("diarization_mode", result["diarization_mode"])).strip().lower()
    if diarization in DIARIZATION_MODES:
        result["diarization_mode"] = diarization
    raw_subtitles = raw.get("subtitles") if isinstance(raw.get("subtitles"), dict) else None
    if raw_subtitles is not None:
        sub = result["subtitles"]
        if "show" in raw_subtitles:
            sub["show"] = _as_bool(raw_subtitles["show"], True)
        if "background" in raw_subtitles:
            sub["background"] = _as_bool(raw_subtitles["background"], True)
        if "font_scale" in raw_subtitles:
            try:
                value = float(raw_subtitles["font_scale"])
                if math.isfinite(value):
                    sub["font_scale"] = round(max(0.6, min(1.8, value)), 2)
            except (TypeError, ValueError):
                pass
        if "color" in raw_subtitles:
            color = str(raw_subtitles["color"] or "").strip()
            if re.match(r"^#[0-9a-fA-F]{6}$", color):
                sub["color"] = color.upper()
        if "x" in raw_subtitles:
            try:
                value = float(raw_subtitles["x"])
                if math.isfinite(value):
                    sub["x"] = round(max(0.08, min(0.92, value)), 4)
            except (TypeError, ValueError):
                pass
        if "y" in raw_subtitles:
            try:
                value = float(raw_subtitles["y"])
                if math.isfinite(value):
                    sub["y"] = round(max(0.06, min(0.94, value)), 4)
            except (TypeError, ValueError):
                pass
    raw_danmaku = raw.get("danmaku") if isinstance(raw.get("danmaku"), dict) else None
    if raw_danmaku is not None and "mode" in raw_danmaku:
        mode = str(raw_danmaku.get("mode") or "").strip().lower()
        if mode in DANMAKU_MODES:
            result["danmaku"]["mode"] = mode
    raw_tts = raw.get("tts") if isinstance(raw.get("tts"), dict) else None
    if raw_tts is not None:
        if "accent" in raw_tts:
            accent = normalize_accent(raw_tts.get("accent"))
            if accent:
                result["tts"]["accent"] = accent
        if "gender" in raw_tts:
            gender = str(raw_tts.get("gender") or "").strip().lower()
            if gender in TTS_GENDERS:
                result["tts"]["gender"] = gender
    raw_translate = raw.get("translate") if isinstance(raw.get("translate"), dict) else None
    if raw_translate is not None:
        tr = result["translate"]
        if "provider" in raw_translate:
            provider_value = str(raw_translate.get("provider") or "").strip().lower()
            if provider_value in TRANSLATOR_PROVIDERS:
                tr["provider"] = provider_value
        for key in ("base_url", "model"):
            if key in raw_translate:
                tr[key] = str(raw_translate.get(key) or "").strip()
        tr["base_url"] = tr["base_url"].rstrip("/")
        if "api_key" in raw_translate and isinstance(raw_translate.get("api_key"), str):
            tr["api_key"] = raw_translate["api_key"].strip()
        if "fallback_to_edge" in raw_translate:
            tr["fallback_to_edge"] = _as_bool(raw_translate["fallback_to_edge"], True)
        if "timeout_seconds" in raw_translate:
            try:
                tr["timeout_seconds"] = max(15, min(300, int(raw_translate["timeout_seconds"])))
            except (TypeError, ValueError):
                pass
    return result


def load_settings() -> dict:
    with _LOCK:
        base = defaults()
        path = Path(config.SETTINGS_FILE)
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                return _merge_known(raw, base)
            except Exception:
                pass
        return base


def public_settings() -> dict:
    with _LOCK:
        data = load_settings()
        secret = data["asr"].pop("api_key", "")
        data["asr"]["api_key_set"] = bool(secret)
        translate_secret = data["translate"].pop("api_key", "")
        data["translate"]["api_key_set"] = bool(translate_secret)
        data["capabilities"] = capabilities()
        return data


def asr_config() -> dict:
    return copy.deepcopy(load_settings()["asr"])


def update_settings(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("设置必须是 JSON 对象")
    with _LOCK:
        current = load_settings()
        raw_asr = payload.get("asr") if isinstance(payload.get("asr"), dict) else None
        raw_translate = payload.get("translate") if isinstance(payload.get("translate"), dict) else None
        stored_key = ""
        stored_translate_key = ""
        stored_path = Path(config.SETTINGS_FILE)
        if stored_path.exists():
            try:
                stored_raw = json.loads(stored_path.read_text(encoding="utf-8"))
                stored_key = str((stored_raw.get("asr") or {}).get("api_key") or "").strip()
                stored_translate_key = str(
                    (stored_raw.get("translate") or {}).get("api_key") or ""
                ).strip()
            except Exception:
                stored_key = ""
        merged_input = copy.deepcopy(payload)
        if raw_asr is not None:
            asr_patch = {}
            for key in ("provider", "base_url", "model", "fallback_to_local", "timeout_seconds"):
                if key in raw_asr:
                    asr_patch[key] = raw_asr[key]
            # API keys: omitted/blank keeps the existing saved key.
            if raw_asr.get("clear_api_key"):
                asr_patch["api_key"] = ""
            elif isinstance(raw_asr.get("api_key"), str) and raw_asr["api_key"].strip():
                asr_patch["api_key"] = raw_asr["api_key"].strip()
            merged_input["asr"] = asr_patch
        candidate = _merge_known(merged_input, current)
        # Keep the key that was actually stored in the file; only replace it
        # when the user supplied a new non-empty key or asked to clear it.
        explicit_key = ""
        explicit_key_change = False
        if raw_asr is not None:
            if raw_asr.get("clear_api_key"):
                explicit_key_change = True
            elif isinstance(raw_asr.get("api_key"), str) and raw_asr["api_key"].strip():
                explicit_key = raw_asr["api_key"].strip()
                explicit_key_change = True
        if explicit_key_change:
            candidate["asr"]["api_key"] = explicit_key
        elif stored_key:
            candidate["asr"]["api_key"] = stored_key
        else:
            # No file-stored key: leave the field absent so an environment
            # key can still act as the default without being persisted.
            candidate["asr"].pop("api_key", None)
        explicit_translate_key = ""
        explicit_translate_change = False
        if raw_translate is not None:
            if raw_translate.get("clear_api_key"):
                explicit_translate_change = True
            elif isinstance(raw_translate.get("api_key"), str) and raw_translate["api_key"].strip():
                explicit_translate_key = raw_translate["api_key"].strip()
                explicit_translate_change = True
        if explicit_translate_change:
            candidate["translate"]["api_key"] = explicit_translate_key
        elif stored_translate_key:
            candidate["translate"]["api_key"] = stored_translate_key
        else:
            candidate["translate"].pop("api_key", None)
        asr = candidate["asr"]
        provider = asr["provider"]
        if provider == "cloud":
            url = str(asr.get("base_url") or "").strip()
            if not (url.startswith("https://") or url.startswith("http://")):
                raise ValueError("云端 ASR 需要 http(s) 的 Base URL，例如 https://api.openai.com/v1")
            if not str(asr.get("model") or "").strip():
                raise ValueError("云端 ASR 需要填写模型名")
        translate_cfg = candidate["translate"]
        if translate_cfg["provider"] == "llm":
            url = str(translate_cfg.get("base_url") or "").strip()
            if not (url.startswith("https://") or url.startswith("http://")):
                raise ValueError("大模型翻译需要 http(s) 的 Base URL，例如 https://api.openai.com/v1")
            if not str(translate_cfg.get("model") or "").strip():
                raise ValueError("大模型翻译需要填写模型名")
        caps = capabilities()
        if candidate["background_mode"] == "demucs" and not caps["demucs"]:
            raise ValueError("Demucs 不可用：请安装 demucs-infer 并运行 scripts/download_models.py --set demucs")
        if candidate["diarization_mode"] == "auto" and not caps["polyvoice"]:
            raise ValueError("说话人区分不可用：请安装 polyvoice 并运行 scripts/download_models.py --set diarization")
        config.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = config.SETTINGS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(candidate, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(config.SETTINGS_FILE)
        return public_settings()
