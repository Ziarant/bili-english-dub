"""Translate viewer danmaku (bullet comments) for the player overlay."""

from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict

from . import translate


DANMAKU_MODES = ("off", "bilingual", "replace")
MAX_TEXTS_PER_REQUEST = 20
MAX_TEXT_CHARS = 300
MAX_CACHE_ENTRIES = 2000

_CACHE: "OrderedDict[str, str]" = OrderedDict()
_LOCK = threading.RLock()
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af]")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def normalize_text(text: str) -> str:
    value = str(text or "").replace("\x00", "")
    value = re.sub(r"\s+", " ", value).strip()
    return value[:MAX_TEXT_CHARS]


def detect_language(text: str) -> str:
    """Return the source language for a danmaku line, or '' to leave it alone."""
    if _KANA_RE.search(text):
        return "ja"
    if _HANGUL_RE.search(text):
        return "ko"
    if _CJK_RE.search(text):
        return "zh"
    return ""


def _cache_get(key: str) -> str | None:
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    return None


def _cache_put(key: str, value: str) -> None:
    with _LOCK:
        _CACHE[key] = value
        _CACHE.move_to_end(key)
        while len(_CACHE) > MAX_CACHE_ENTRIES:
            _CACHE.popitem(last=False)


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def translate_danmaku(
    texts: list[str],
    *,
    provider: str | None = None,
    log=None,
) -> dict:
    """Translate a batch of danmaku texts to English.

    Pure Latin/number/emoji lines are returned unchanged. Chinese, Japanese
    and Korean groups are translated separately with the existing provider
    fallback chain; results are cached in memory by source text.
    """
    if not isinstance(texts, list):
        raise ValueError("texts 必须是字符串数组")
    if len(texts) > MAX_TEXTS_PER_REQUEST:
        raise ValueError(f"单次最多翻译 {MAX_TEXTS_PER_REQUEST} 条弹幕")
    normalized: list[str] = []
    for item in texts:
        if not isinstance(item, str):
            raise ValueError("texts 的每一项必须是字符串")
        normalized.append(normalize_text(item))

    results: list[str] = [""] * len(normalized)
    pending: dict[str, list[int]] = {}
    language_by_text: dict[str, str] = {}
    cache_hits = 0
    for index, text in enumerate(normalized):
        if not text:
            results[index] = ""
            continue
        language = detect_language(text)
        if not language:
            results[index] = text
            continue
        cached = _cache_get(text)
        if cached is not None:
            results[index] = cached
            cache_hits += 1
            continue
        if text not in pending:
            pending[text] = []
            language_by_text[text] = language
        pending[text].append(index)

    translated_count = 0
    by_language: dict[str, list[str]] = {}
    for text, language in language_by_text.items():
        by_language.setdefault(language, []).append(text)
    chosen_provider = (provider or os.getenv("BILI_DUB_TRANSLATOR", "auto")).lower()
    for language, group in by_language.items():
        translations = translate.translate_texts(
            group,
            language,
            provider=chosen_provider,
            batch_size=16,
            log=log,
        )
        if len(translations) != len(group):
            raise translate.TranslationError("弹幕翻译返回的条数与原文不符")
        for source, translated in zip(group, translations):
            cleaned = normalize_text(translated) or source
            _cache_put(source, cleaned)
            translated_count += 1
            for index in pending.get(source, []):
                results[index] = cleaned
    return {
        "translations": results,
        "provider": chosen_provider,
        "translated": translated_count,
        "cached": cache_hits,
    }
