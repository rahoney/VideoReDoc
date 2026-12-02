"""Detection of Whisper hallucinations (pure functions, no model/GPU needed).

Whisper sometimes invents text over music/silence/hard speech:
  * stock phrases ("Thank you for joining us, see you next time")
  * echoes of the initial prompt ("The speakers discuss stocks, ETFs ...")
  * a few words stretched over a very long time span ("Thank you for" for 15 s)

Detection only *flags* segments.  The caller re-transcribes the flagged window
without the initial prompt and replaces the segment with that result, so real
speech hidden under a hallucination is recovered instead of lost.

Applies to English and Korean only.  Japanese is intentionally left untouched
because long sparse vocalizations are legitimate there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SUPPORTED_LANGUAGES = ("en", "ko")

# Lower-case phrases that Whisper habitually invents (YouTube-style outros etc.).
KNOWN_PHRASES: dict[str, tuple[str, ...]] = {
    "en": (
        "thank you for watching",
        "thanks for watching",
        "thank you for joining us",
        "thank you so much for joining",
        "see you next time",
        "see you in the next",
        "we'll be right back",
        "we will be right back",
        "please subscribe",
        "like and subscribe",
        "subscribe to",
        "subtitles by",
        "transcribed by",
        "amara.org",
        "the speakers discuss",
    ),
    "ko": (
        "시청해 주셔서 감사합니다",
        "시청해주셔서 감사합니다",
        "구독과 좋아요",
        "구독 좋아요",
        "다음 영상에서 만나요",
        "다음 시간에 만나요",
        "자막 제공",
        "자막 제작",
    ),
}

# A phrase hit only counts when the text is sparse for its duration (chars/s below).
PHRASE_MAX_CPS = {"en": 6.0, "ko": 2.5}
# A phrase hit with normal pacing still counts when Whisper itself was unsure.
PHRASE_MAX_AVG_LOGPROB = -0.6
# Sparse-only rule: long segment with very little text.
SPARSE_MIN_DURATION_S = 8.0
SPARSE_MAX_CPS = {"en": 2.0, "ko": 0.8}
# Prompt echo: share of the segment's words that come from the initial prompt.
ECHO_MIN_WORDS = 4
ECHO_MIN_RATIO = 0.70

_WORD_RE = re.compile(r"[\w']+", re.UNICODE)


@dataclass(frozen=True)
class Suspect:
    index: int
    start: float
    end: float
    text: str
    reason: str


def _chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def chars_per_second(seg: dict) -> float:
    dur = max(0.001, float(seg.get("end", 0.0)) - float(seg.get("start", 0.0)))
    return _chars(str(seg.get("text", ""))) / dur


def _words(text: str) -> list[str]:
    return [w.lower() for w in _WORD_RE.findall(text)]


def classify_segment(seg: dict, language: str, initial_prompt: str = "") -> str | None:
    """Return the reason a segment looks hallucinated, or None."""
    if language not in SUPPORTED_LANGUAGES:
        return None
    text = str(seg.get("text", "")).strip()
    if not text:
        return None
    dur = float(seg.get("end", 0.0)) - float(seg.get("start", 0.0))
    cps = chars_per_second(seg)

    # 1) echo of the initial prompt
    if initial_prompt:
        prompt_words = set(_words(initial_prompt))
        words = _words(text)
        if len(words) >= ECHO_MIN_WORDS and prompt_words:
            hit = sum(1 for w in words if w in prompt_words)
            if hit / len(words) >= ECHO_MIN_RATIO:
                return "prompt_echo"

    # 2) stock hallucination phrase AND sparse for its duration
    low = text.lower()
    if any(p in low for p in KNOWN_PHRASES.get(language, ())):
        if cps < PHRASE_MAX_CPS[language]:
            return "known_phrase_sparse"
        if float(seg.get("avg_logprob", 0.0)) < PHRASE_MAX_AVG_LOGPROB:
            return "known_phrase_low_conf"

    # 3) very long segment with almost no text
    if dur >= SPARSE_MIN_DURATION_S and cps < SPARSE_MAX_CPS[language]:
        return "sparse_long"
    return None


def find_suspects(
    segments: list[dict], language: str, initial_prompt: str = ""
) -> list[Suspect]:
    out: list[Suspect] = []
    for i, seg in enumerate(segments):
        reason = classify_segment(seg, language, initial_prompt)
        if reason:
            out.append(
                Suspect(
                    i,
                    float(seg["start"]),
                    float(seg["end"]),
                    str(seg.get("text", "")).strip(),
                    reason,
                )
            )
    return out


def group_windows(
    suspects: list[Suspect], max_gap_s: float = 2.0
) -> list[list[Suspect]]:
    """Group suspects that are close together into one re-transcription window."""
    groups: list[list[Suspect]] = []
    for s in sorted(suspects, key=lambda x: x.start):
        if groups and s.start - groups[-1][-1].end <= max_gap_s:
            groups[-1].append(s)
        else:
            groups.append([s])
    return groups
