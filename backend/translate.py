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


def _resolve_translate_config(config: dict | None) -> dict:
    """Return provider settings; config=None preserves the legacy env path."""
    if isinstance(config, dict):
        provider = str(config.get("provider") or "auto").strip().lower()
        if provider not in ("auto", "edge", "llm"):
            provider = "auto"
        try:
            timeout = max(20, min(300, int(config.get("timeout_seconds") or 90)))
        except (TypeError, ValueError):
            timeout = 90
        return {
            "provider": provider,
            "base": str(config.get("base_url") or "").strip().rstrip("/"),
            "model": str(config.get("model") or "").strip(),
            "key": str(config.get("api_key") or "").strip(),
            "fallback": config.get("fallback_to_edge", True) is not False,
            "timeout": timeout,
        }
    provider = os.getenv("BILI_DUB_TRANSLATOR", "auto").strip().lower()
    if provider not in ("auto", "edge", "llm"):
        provider = "auto"
    return {
        "provider": provider,
        "base": os.getenv("BILI_DUB_LLM_BASE_URL", "").strip().rstrip("/"),
        "model": os.getenv("BILI_DUB_LLM_MODEL", "").strip(),
        "key": os.getenv("BILI_DUB_LLM_API_KEY", "").strip(),
        "fallback": True,
        "timeout": 90,
    }


def _parse_llm_translations(content: str, expected: int) -> list[str]:
    """Accept {"translations":[...]}, a bare array, or fenced JSON."""
    text = str(content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    decoder = json.JSONDecoder()
    for index, char in enumerate(text):
        if char not in "[{":
            continue
        try:
            obj, _end = decoder.raw_decode(text[index:])
        except Exception:  # noqa: BLE001 - try the next JSON-looking bracket
            continue
        items = None
        if isinstance(obj, list):
            items = obj
        elif isinstance(obj, dict):
            for key in ("translations", "subtitles", "lines"):
                if isinstance(obj.get(key), list):
                    items = obj[key]
                    break
        if not isinstance(items, list) or len(items) != expected:
            continue
        parsed: list[str] = []
        for item in items:
            if isinstance(item, str):
                value = item
            elif isinstance(item, dict):
                value = next(
                    (
                        item.get(key)
                        for key in ("text", "translation", "english")
                        if isinstance(item.get(key), str)
                    ),
                    None,
                )
                if value is None:
                    break
            else:
                break
            value = " ".join(str(value).split())
            if not value or not re.search(r"[A-Za-z]", value):
                break
            parsed.append(value)
        if len(parsed) == expected:
            return parsed
    raise TranslationError("LLM 未返回可解析的 JSON 译文数组（或条数/内容不符）")


def _llm_translate(
    texts: list[str],
    log=None,
    *,
    base: str | None = None,
    key: str | None = None,
    model: str | None = None,
    timeout: float = 90,
    context: list[dict] | None = None,
    source_lang: str = "zh",
) -> list[str] | None:
    """Translate with an OpenAI-compatible chat model using spoken-English guidance."""
    if base is None:
        base = os.getenv("BILI_DUB_LLM_BASE_URL", "").rstrip("/")
    if key is None:
        key = os.getenv("BILI_DUB_LLM_API_KEY", "")
    if model is None:
        model = os.getenv("BILI_DUB_LLM_MODEL", "")
    base = (base or "").strip().rstrip("/")
    model = (model or "").strip()
    if not (base and model):
        return None
    previous: list[dict] = []
    for item in context or []:
        if not isinstance(item, dict):
            continue
        src = str(item.get("source") or "").strip()[:400]
        eng = str(item.get("english") or "").strip()[:500]
        if src or eng:
            previous.append({"source": src, "english": eng})
    previous = previous[-8:]
    system_prompt = (
        "You are a professional subtitle translator and dialogue writer for English dubbing. "
        "Translate every source line into natural, idiomatic, conversational English that a native speaker would actually say. "
        "Use previous_context (earlier source/English cue pairs) and all lines in this batch for coherence: "
        "keep pronouns, names, terminology, tone and facts consistent. "
        "Preserve meaning, names, numbers and game/league terms; do not add facts or commentary; do not merge, skip or reorder lines. "
        "A source line may contain multiple sentences or be a long spoken run: translate its full meaning into one natural cue or at most two concise sentences suitable for dubbing within the same slot. "
        "Keep placeholder tokens like ZXQTERM0QZX unchanged. "
        "Return ONLY valid JSON in the form {\"translations\":[\"...\", ...]} with exactly the same number and order as the input lines. "
        "No markdown, no explanations."
    )
    user_payload = {
        "source_language": source_lang,
        "previous_context": previous,
        "lines": [{"id": index, "source": text} for index, text in enumerate(texts)],
    }
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    response = requests.post(
        url,
        headers=headers,
        json={
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
            ],
        },
        timeout=(10, max(20, int(timeout))),
    )
    response.raise_for_status()
    payload = response.json()
    try:
        content = payload["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001
        raise TranslationError("LLM 返回格式异常") from exc
    result = _parse_llm_translations(content, len(texts))
    if log:
        log(f"大模型翻译完成: {len(texts)} 条（{model}）")
    return result


def translate_texts(
    texts: list[str],
    source_lang: str = "zh",
    *,
    provider: str | None = None,
    config: dict | None = None,
    context: list[dict] | None = None,
    batch_size: int = 16,
    progress=None,
    log=None,
) -> list[str]:
    """Translate subtitle lines with LLM (optional) / Edge / MyMemory and context."""
    if not texts:
        return []
    cfg = _resolve_translate_config(config)
    selected = (provider or cfg["provider"] or "auto").strip().lower()
    if selected not in ("auto", "edge", "llm"):
        selected = "auto"
    session = requests.Session()
    session.headers["User-Agent"] = "bili-en-dub/0.1 (local dubbing prototype)"
    glossary_terms = load_glossary()["terms"]
    protected_inputs: list[str] = []
    protections: list[list[tuple[str, str]]] = []
    for text in texts:
        protected, replacements = _protect_terms(text, glossary_terms)
        protected_inputs.append(protected)
        protections.append(replacements)
    run_context: list[dict] = list(context or [])
    result: list[str] = []
    for start in range(0, len(texts), batch_size):
        batch = protected_inputs[start : start + batch_size]
        translated: list[str] | None = None
        if selected in ("auto", "llm"):
            try:
                if selected == "llm" and not (cfg["base"] and cfg["model"]) and not cfg["fallback"]:
                    raise TranslationError("大模型翻译尚未配置 Base URL 或模型")
                translated = _llm_translate(
                    batch,
                    log,
                    base=cfg["base"],
                    key=cfg["key"],
                    model=cfg["model"],
                    timeout=cfg["timeout"],
                    context=run_context,
                    source_lang=source_lang,
                )
                if translated is None and selected == "llm" and not cfg["fallback"]:
                    raise TranslationError("大模型翻译尚未配置 Base URL 或模型")
            except Exception as exc:  # noqa: BLE001
                if log:
                    log(f"大模型翻译不可用，回退免费翻译: {str(exc)[:220]}")
                if selected == "llm" and not cfg["fallback"]:
                    if isinstance(exc, TranslationError):
                        raise
                    raise TranslationError(f"大模型翻译失败: {str(exc)[:220]}") from exc
                translated = None
        if translated is None and selected in ("auto", "edge", "llm"):
            try:
                translated = _edge_batch(session, batch, source_lang)
            except Exception as exc:  # noqa: BLE001
                if log:
                    log(f"Edge 翻译失败，回退 MyMemory: {str(exc)[:220]}")
                translated = None
        if translated is None:
            translated = []
            for text in batch:
                try:
                    translated.append(_mymemory_one(session, text))
                except Exception as exc:  # noqa: BLE001
                    if log:
                        log(f"单句翻译失败: {str(exc)[:180]}")
                    translated.append("")
                time.sleep(0.3)
        if len(translated) != len(batch):
            raise TranslationError("翻译服务返回的条数与原文不符")
        result.extend(translated)
        for source_text, english_text in zip(batch, translated):
            if english_text.strip():
                run_context.append({"source": source_text, "english": english_text})
        run_context = run_context[-8:]
        if progress:
            progress(min(1.0, (start + len(batch)) / max(1, len(texts))))
    # Restore protected terms, then normalize whitespace.
    return [
        _restore_terms(item, protections[index])
        for index, item in enumerate(result)
    ]
