"""Chinese/other-language -> English translation providers."""

from __future__ import annotations

import json
import os
import re
import time

import requests

from . import config


class TranslationError(RuntimeError):
    pass


EDGE_URL = "https://edge.microsoft.com/translate/translatetext"
MYMEMORY_URL = "https://api.mymemory.translated.net/get"
_EDGE_FROM = {
    "zh": "zh-Hans",
    "zh-cn": "zh-Hans",
    "zh-hans": "zh-Hans",
    "zh-tw": "zh-Hant",
    "zh-hant": "zh-Hant",
    "en": "en",
    "ja": "ja",
    "ko": "ko",
    "fr": "fr",
    "de": "de",
    "es": "es",
    "ru": "ru",
}


def load_glossary() -> dict:
    """Load optional source corrections and protected English terms.

    File shape (all keys optional):
      {"source_fixes": {"misrecognized": "correct source text"},
       "terms": {"原词": "Preferred English rendering"}}
    """
    path = config.GLOSSARY_FILE
    if not path.exists():
        return {"source_fixes": {}, "terms": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"source_fixes": {}, "terms": {}}
    fixes = raw.get("source_fixes") if isinstance(raw.get("source_fixes"), dict) else {}
    terms = raw.get("terms") if isinstance(raw.get("terms"), dict) else {}
    return {
        "source_fixes": {str(k): str(v) for k, v in fixes.items() if str(k)},
        "terms": {str(k): str(v) for k, v in terms.items() if str(k)},
    }


def apply_source_fixes(texts: list[str], log=None) -> list[str]:
    fixes = load_glossary()["source_fixes"]
    if not fixes:
        return list(texts)
    ordered = sorted(fixes.items(), key=lambda item: len(item[0]), reverse=True)
    out = []
    changes = 0
    for text in texts:
        fixed = str(text)
        for wrong, right in ordered:
            if wrong in fixed:
                changes += fixed.count(wrong)
                fixed = fixed.replace(wrong, right)
        out.append(fixed)
    if changes and log:
        log(f"术语纠错: 依据 glossary.json 修正了 {changes} 处识别文本")
    return out


def _protect_terms(text: str, terms: dict) -> tuple[str, list[tuple[str, str]]]:
    if not terms:
        return text, []
    protected = str(text)
    replacements: list[tuple[str, str]] = []
    # Longest first so "AG超玩会" wins over "AG".
    for index, (source, target) in enumerate(
        sorted(terms.items(), key=lambda item: len(item[0]), reverse=True)
    ):
        if source and source in protected:
            token = f"ZXQTERM{index}QZX"
            protected = protected.replace(source, f" {token} ")
            replacements.append((token, target))
    protected = re.sub(r"\s+", " ", protected).strip()
    return protected, replacements


def _restore_terms(text: str, replacements: list[tuple[str, str]]) -> str:
    restored = str(text)
    for token, target in replacements:
        restored = re.sub(re.escape(token), target, restored, flags=re.IGNORECASE)
        # Be tolerant if a translation service inserted spaces inside the token.
        spaced = r"\s*".join(re.escape(char) for char in token)
        restored = re.sub(spaced, target, restored, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", restored).strip()


def _edge_batch(session: requests.Session, texts: list[str], source_lang: str) -> list[str]:
    source = _EDGE_FROM.get((source_lang or "zh").lower(), "zh-Hans")
    url = f"{EDGE_URL}?from={source}&to=en&isEnterpriseClient=false"
    last_error = None
    for attempt in range(3):
        try:
            response = session.post(
                url,
                data=json.dumps(texts, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "Origin": "https://www.bing.com",
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
                    ),
                },
                timeout=(10, 35),
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list) or len(payload) != len(texts):
                raise ValueError(f"翻译响应条数不符: {len(payload) if isinstance(payload, list) else type(payload)}")
            out = []
            for item in payload:
                translated = item["translations"][0]["text"]
                out.append(str(translated).strip())
            return out
        except Exception as exc:  # noqa: BLE001 - network retry
            last_error = exc
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
    raise TranslationError(f"Edge 批量翻译失败: {last_error}")


def _mymemory_one(session: requests.Session, text: str) -> str:
    last_error = None
    for attempt in range(2):
        try:
            response = session.get(
                MYMEMORY_URL,
                params={"q": text[:490], "langpair": "zh-CN|en"},
                timeout=(10, 30),
            )
            response.raise_for_status()
            data = response.json()
            if int(data.get("responseStatus") or 0) != 200:
                raise ValueError(str(data.get("responseDetails"))[:200])
            translated = str((data.get("responseData") or {}).get("translatedText") or "").strip()
            if not translated:
                raise ValueError("空译文")
            return translated
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == 0:
                time.sleep(1.0)
    raise TranslationError(f"MyMemory 翻译失败: {last_error}")


def _llm_translate(texts: list[str], log=None) -> list[str] | None:
    """Optional OpenAI-compatible translation for users with a better LLM."""
    base = os.getenv("BILI_DUB_LLM_BASE_URL", "").rstrip("/")
    key = os.getenv("BILI_DUB_LLM_API_KEY", "")
    model = os.getenv("BILI_DUB_LLM_MODEL", "")
    if not (base and model):
        return None
    prompt = (
        "Translate each subtitle line into natural spoken English for dubbing. "
        "Keep names and league/game terms accurate. Return ONLY a JSON array of "
        "strings with exactly the same length and order. Do not merge or skip lines.\n\n"
        + json.dumps(texts, ensure_ascii=False)
    )
    response = requests.post(
        base + "/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0.2,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=(10, 90),
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"]
    match = re.search(r"\[[\s\S]*\]", content)
    if not match:
        raise TranslationError("LLM 未返回 JSON 数组")
    result = json.loads(match.group(0))
    if not isinstance(result, list) or len(result) != len(texts):
        raise TranslationError("LLM 译文条数不符")
    return [str(item).strip() for item in result]


def translate_texts(
    texts: list[str],
    source_lang: str = "zh",
    *,
    provider: str | None = None,
    batch_size: int = 16,
    progress=None,
    log=None,
) -> list[str]:
    """Translate subtitle lines to English. Falls back Edge -> MyMemory."""
    if not texts:
        return []
    provider = (provider or os.getenv("BILI_DUB_TRANSLATOR", "auto")).lower()
    session = requests.Session()
    session.headers["User-Agent"] = "bili-en-dub/0.1 (local dubbing prototype)"
    glossary_terms = load_glossary()["terms"]
    protected_inputs: list[str] = []
    protections: list[list[tuple[str, str]]] = []
    for text in texts:
        protected, replacements = _protect_terms(text, glossary_terms)
        protected_inputs.append(protected)
        protections.append(replacements)
    result: list[str] = []
    for start in range(0, len(texts), batch_size):
        batch = protected_inputs[start : start + batch_size]
        translated: list[str] | None = None
        if provider in ("auto", "llm"):
            try:
                translated = _llm_translate(batch, log)
            except Exception as exc:  # noqa: BLE001
                if log:
                    log(f"LLM 翻译不可用，回退 Edge: {exc}")
                if provider == "llm":
                    raise
        if translated is None and provider in ("auto", "edge", "llm"):
            try:
                translated = _edge_batch(session, batch, source_lang)
            except Exception as exc:  # noqa: BLE001
                if log:
                    log(f"Edge 翻译失败，回退 MyMemory: {exc}")
                if provider == "edge":
                    raise
        if translated is None:
            translated = []
            for text in batch:
                try:
                    translated.append(_mymemory_one(session, text))
                except Exception as exc:  # noqa: BLE001
                    if log:
                        log(f"单句翻译失败: {exc}")
                    translated.append("")
                time.sleep(0.3)
        if len(translated) != len(batch):
            raise TranslationError("翻译服务返回的条数与原文不符")
        result.extend(translated)
        if progress:
            progress(min(1.0, (start + len(batch)) / max(1, len(texts))))
    # Restore protected terms, then normalize whitespace.
    return [
        _restore_terms(item, protections[index])
        for index, item in enumerate(result)
    ]
