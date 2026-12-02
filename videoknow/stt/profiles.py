"""Vocabulary bias is opt-in or derived from selected document topics."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path

DICTIONARY = Path(__file__).parent / "dictionary"
VALID_PROFILES = ("general", "none", "stock")
_TOPIC_LANGUAGES = ("ko", "en", "ja")
_PROMPT_FORMAT = {
    "ko": ("핵심 용어: ", ", ", ".", 220),
    "en": ("Key terms: ", ", ", ".", 360),
    "ja": ("主要用語: ", "、", "。", 220),
}
_MAX_TOPIC_TERMS = 28


@lru_cache(maxsize=1)
def load_topic_prompts() -> dict:
    return json.loads((DICTIONARY / "topic_prompts.json").read_text(encoding="utf-8"))


def build_topic_prompt(language: str, topics) -> str:
    """Build a bounded Whisper initial_prompt by round-robin merging selected topics."""
    if language not in _PROMPT_FORMAT or not topics:
        return ""
    catalog = load_topic_prompts().get("topics", {})
    lists = []
    seen_topics = set()
    for topic in topics:
        if topic in seen_topics or topic not in catalog:
            continue
        seen_topics.add(topic)
        terms = catalog[topic].get(language) or []
        if terms:
            lists.append(terms)
    if not lists:
        return ""

    prefix, sep, suffix, max_chars = _PROMPT_FORMAT[language]
    selected: list[str] = []
    seen_terms: set[str] = set()
    used_chars = len(prefix) + len(suffix)
    max_len = max(len(items) for items in lists)
    for idx in range(max_len):
        for items in lists:
            if idx >= len(items):
                continue
            term = str(items[idx]).strip()
            key = term.casefold()
            if not term or key in seen_terms:
                continue
            extra = len(term) + (len(sep) if selected else 0)
            if len(selected) >= _MAX_TOPIC_TERMS or used_chars + extra > max_chars:
                continue
            seen_terms.add(key)
            selected.append(term)
            used_chars += extra
    if not selected:
        return ""
    return prefix + sep.join(selected) + suffix


def get_initial_prompt(language, profile, topics=None):
    if profile == "none":
        return ""
    if profile == "stock":
        if language == "ko":
            from .korean_correct import load_stock_dictionary

            data = load_stock_dictionary()
            return data["stt_bias_prompt"]
        if language == "en":
            data = json.loads(
                (DICTIONARY / "initial_prompts_en.json").read_text(encoding="utf-8")
            )
            return data["stock"]
        raise ValueError("주식 사전은 --language ko 또는 en과 함께 사용하세요")
    if profile == "general":
        return build_topic_prompt(language, topics)
    return ""


def get_auto_prompts(profile, topics=None) -> dict[str, str]:
    """Return per-language topic prompts for language='auto' without cross-language bias."""
    if profile != "general" or not topics:
        return {}
    prompts = {}
    for lang in _TOPIC_LANGUAGES:
        prompt = build_topic_prompt(lang, topics)
        if prompt:
            prompts[lang] = prompt
    return prompts
