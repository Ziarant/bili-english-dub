"""ASR provider dispatch: local faster-whisper or OpenAI-compatible cloud."""

from __future__ import annotations

import re
from pathlib import Path

import requests

from . import settings, transcribe


CLOUD_TIMEOUT_DEFAULT = 120
_LANGUAGE_NAMES = {
    "chinese": "zh",
    "mandarin": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "zh-hant": "zh",
    "english": "en",
    "en-us": "en",
    "english-us": "en",
    "japanese": "ja",
    "korean": "ko",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "russian": "ru",
    "cantonese": "yue",
}


def _normalize_language(value) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if text in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[text]
    match = re.match(r"^([a-z]{2,3})(?:[-_][a-z0-9]+)?$", text)
    if match:
        code = match.group(1)
        return code
    return text[:16]


def _endpoint(base_url: str) -> str:
    base = str(base_url or "").strip().rstrip("/")
    if not base:
        raise transcribe.TranscriptionError("云端 ASR 未配置 Base URL")
    if base.endswith("/audio/transcriptions"):
        return base
    return base + "/audio/transcriptions"


def _error_message(response: requests.Response) -> str:
    try:
        body = response.json()
        message = ""
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                message = str(err.get("message") or "")
            elif err:
                message = str(err)
            message = message or str(body.get("message") or body.get("detail") or "")
    except Exception:
        try:
            message = response.text[:300]
        except Exception:
            message = ""
    return f"HTTP {response.status_code} {message[:300]}".strip()


def transcribe_cloud(
    wav_path: str | Path,
    config: dict,
    *,
    language: str | None = None,
    log=None,
    group: bool = True,
) -> dict:
    """Call a provider's OpenAI-compatible /audio/transcriptions endpoint."""
    cfg = config or {}
    base_url = str(cfg.get("base_url") or "").strip()
    model = str(cfg.get("model") or "").strip()
    api_key = str(cfg.get("api_key") or "").strip()
    url = _endpoint(base_url)
    if not model:
        raise transcribe.TranscriptionError("云端 ASR 未配置模型名")
    path = Path(wav_path)
    if not path.exists():
        raise transcribe.TranscriptionError(f"ASR 输入文件不存在: {path}")
    timeout_seconds = max(10, min(600, int(cfg.get("timeout_seconds") or CLOUD_TIMEOUT_DEFAULT)))
    headers = {"User-Agent": "bili-english-dub/0.3"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    data = {"model": model, "response_format": "verbose_json"}
    requested_language = str(language or "").strip()
    if requested_language and requested_language.lower() != "auto":
        data["language"] = requested_language
    try:
        with path.open("rb") as handle:
            response = requests.post(
                url,
                headers=headers,
                data=data,
                files={"file": (path.name, handle, "audio/wav")},
                timeout=(12, timeout_seconds),
            )
    except requests.RequestException as exc:
        raise transcribe.TranscriptionError(
            f"云端 ASR 请求失败: {type(exc).__name__}: {str(exc)[:260]}"
        ) from exc
    if response.status_code >= 400:
        raise transcribe.TranscriptionError(
            "云端 ASR 返回错误: " + _error_message(response)
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise transcribe.TranscriptionError("云端 ASR 返回的不是 JSON") from exc
    if not isinstance(payload, dict):
        raise transcribe.TranscriptionError("云端 ASR 返回格式异常")
    raw_segments = payload.get("segments")
    if not isinstance(raw_segments, list):
        raise transcribe.TranscriptionError(
            "云端 ASR 未返回带时间轴的 segments；请确认端点支持 response_format=verbose_json"
        )
    root_words = payload.get("words") if isinstance(payload.get("words"), list) else []
    segments: list[dict] = []
    for item in raw_segments:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start"))
            end = float(item.get("end"))
        except (TypeError, ValueError):
            continue
        text = transcribe._clean_text(item.get("text", ""))
        if not text:
            continue
        words: list[dict] = []
        source_words = item.get("words") if isinstance(item.get("words"), list) else root_words
        for word in source_words or []:
            if not isinstance(word, dict):
                continue
            try:
                ws = float(word.get("start"))
                we = float(word.get("end"))
            except (TypeError, ValueError):
                continue
            if not root_words or not (we <= start or ws >= end):
                words.append(
                    {
                        "word": str(word.get("word", word.get("text", "")) or ""),
                        "start": ws,
                        "end": we,
                    }
                )
        segments.append(
            {
                "start": round(start, 3),
                "end": round(max(end, start + 0.05), 3),
                "text": text,
                "words": words,
                "avg_logprob": float(item.get("avg_logprob") or 0.0),
                "no_speech_prob": float(item.get("no_speech_prob") or 0.0),
            }
        )
    grouped = transcribe.group_transcript(segments) if group else segments
    language_code = (
        _normalize_language(payload.get("language"))
        or _normalize_language(requested_language)
        or "zh"
    )
    duration = float(payload.get("duration") or 0.0)
    if log:
        log(
            f"云端 ASR ({model}) 识别完成: {len(segments)} 段原始结果 -> "
            f"{len(grouped)} 个{'配音片段' if group else '原始片段'}，语言 {language_code}"
        )
    return {
        "language": language_code,
        "language_probability": float(payload.get("language_probability") or 0.0),
        "duration": duration,
        "raw_segments": len(raw_segments),
        "segments": grouped,
        "device": "cloud",
        "provider": "openai-compatible",
        "endpoint": url,
        "model": model,
    }


def transcribe_audio(
    wav_path: str | Path,
    *,
    language: str | None = None,
    progress=None,
    log=None,
    group: bool = True,
    config: dict | None = None,
):
    """Use the configured ASR provider (with optional local fallback)."""
    cfg = dict(config) if config is not None else settings.asr_config()
    if str(cfg.get("provider") or "local").lower() == "cloud":
        try:
            return transcribe_cloud(
                wav_path,
                cfg,
                language=language,
                log=log,
                group=group,
            )
        except Exception as exc:  # noqa: BLE001
            if not cfg.get("fallback_to_local", True):
                raise
            if log:
                log(f"云端 ASR 不可用，回退本地 Whisper: {str(exc)[:220]}")
            result = transcribe.get_shared_recognizer(log=log).transcribe(
                wav_path,
                language=language,
                progress=progress,
                log=log,
                group=group,
            )
            result["device"] = "local-fallback"
            return result
    return transcribe.get_shared_recognizer(log=log).transcribe(
        wav_path,
        language=language,
        progress=progress,
        log=log,
        group=group,
    )
