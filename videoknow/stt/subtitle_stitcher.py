#!/usr/bin/env python3
"""
Subtitle Stitcher Module for Japanese STT and Korean Subtitle Post-Processing.

Features:
1. Japanese Pre-Merge: Detects fragmented Japanese cues caused by chunk/VAD boundaries
   and intelligently merges them into complete, natural sentences before translation.
2. Korean Post-Stitch: Cleans up fragmented Korean postpositions, verb endings, and split words
   after LLM translation, using both intelligent merging and smart word rebalancing.
"""

import re
from pathlib import Path

import pysrt

from .subtitle_timing import sanitize_subtitle_timing

# --- Japanese Fragment Heuristics ---
JA_INCOMPLETE_ENDINGS = (
    # Particles & Connectives
    "の",
    "に",
    "を",
    "は",
    "が",
    "で",
    "と",
    "も",
    "へ",
    "から",
    "より",
    "まで",
    "て",
    "で",
    "ば",
    "たら",
    "なら",
    "けど",
    "けれど",
    "だから",
    "なので",
    "ても",
    "でも",
    "って",
    "んで",
    "して",
    "くて",
    "でして",
    "し",
    "り",
    # Punctuation / Trailing symbols
    ",",
    "、",
    "・",
    "…",
    "...",
    "~",
    "〜",
    "-",
    "ー",
)

JA_INCOMPLETE_STARTINGS = (
    # Verb / Auxiliary endings
    "た",
    "て",
    "だ",
    "です",
    "ます",
    "ない",
    "ません",
    "でした",
    "なの",
    "んだ",
    "ね",
    "よ",
    "わ",
    "な",
    "ろ",
    "さ",
    "ぜ",
    "ぞ",
    "って",
    "んで",
    "から",
    "けど",
)

# --- Korean Fragment Heuristics ---
KO_INCOMPLETE_ENDINGS = (
    # Particles
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "의",
    "에",
    "에게",
    "한테",
    "로",
    "으로",
    "와",
    "과",
    "도",
    "만",
    "처럼",
    "보다",
    "서",
    "에서",
    # Incomplete stems / Short verb fragments
    "했",
    "하",
    "되",
    "있",
    "없",
    "같",
    "좋",
    "않",
    "보",
    "주",
    "오",
    "가",
    "나",
    "들",
    "살",
    "갈",
    "줄",
    "볼",
    "할 거",
    "안 나",
    "진심",
    "스",
    "발",
    "일",
    "부",
    "섹",
    "그",
    "그렇",
    "감",
    "탁",
    "청",
    # Trailing symbols
    ",",
    "…",
    "...",
    "~",
    "-",
)

KO_INCOMPLETE_STARTINGS = (
    # Verb endings / suffixes
    "나 보네",
    "나",
    "네",
    "냐",
    "니",
    "니까",
    "는데",
    "으면",
    "면",
    "어서",
    "아서",
    "고",
    "며",
    "자마자",
    "려고",
    "면서",
    "더니",
    "던",
    "이다",
    "야",
    "이야",
    "잖아",
    "잖아요",
    "어요",
    "아요",
    "습니다",
    "었어요",
    "았어요",
    "였어요",
    "더라",
    "게",
    "라고",
    "온다니까",
    "레",
    "트레스",
    "사합니다",
    "드려요",
    "었겠네",
    "돼요",
    "절",
    "부는",
    "스리스",
    "인 거야",
)

KATAKANA_RE = re.compile(r"[\u30a0-\u30ff]")


def is_japanese_fragment_boundary(text1: str, text2: str) -> bool:
    """Determine if two adjacent Japanese subtitle cues are part of a fragmented sentence/word."""
    t1 = text1.strip()
    t2 = text2.strip()
    if not t1 or not t2:
        return False

    # 1. Ends with known Japanese particle/connector/symbol
    if any(t1.endswith(end) for end in JA_INCOMPLETE_ENDINGS):
        return True

    # 2. Next starts with known verb/auxiliary ending
    if any(t2.startswith(start) for start in JA_INCOMPLETE_STARTINGS):
        return True

    # 3. Katakana mid-word split (e.g. "セ" + "ックスレス")
    if KATAKANA_RE.search(t1[-1]) and KATAKANA_RE.search(t2[0]):
        return True

    # 4. Single-character Kanji split (e.g. "夫" + "婦")
    if len(t1) <= 2 and not t1.endswith(("。", "！", "？")):
        return True
    if len(t2) <= 2 and not t2.endswith(("。", "！", "？")):
        return True

    # 5. Sentence doesn't end with terminal punctuation
    return bool(not t1.endswith(("。", "！", "？", "!", "?")) and len(t2) <= 6)


def is_korean_fragment_boundary(text1: str, text2: str) -> bool:
    """Determine if two adjacent Korean subtitle cues are part of a fragmented sentence/word."""
    t1 = text1.strip()
    t2 = text2.strip()
    if not t1 or not t2:
        return False

    # 1. Ends with known Korean particle / incomplete stem / symbol
    if any(t1.endswith(end) for end in KO_INCOMPLETE_ENDINGS):
        return True

    # 2. Next starts with known verb ending / suffix
    if any(t2.startswith(start) for start in KO_INCOMPLETE_STARTINGS):
        return True

    # 3. Very short trailing fragment (e.g., "나", "게.", "라고,")
    if len(t2) <= 3 and not t2.startswith(("[", "(")):
        return True

    # 4. Very short leading fragment (e.g., "너희 부", "부는 섹")
    if len(t1) <= 4 and not t1.endswith((".", "?", "!", "~")):
        return True

    # 5. No terminal punctuation and next cue is short continuation
    return bool(not t1.endswith((".", "?", "!", "~", "…")) and len(t2) <= 8)


def merge_japanese_fragmented_cues(
    subs: pysrt.SubRipFile,
    max_gap_sec: float = 0.45,
    max_duration_sec: float = 8.5,
    max_chars: int = 80,
) -> pysrt.SubRipFile:
    """
    Stage 1.5 Pre-Merge:
    Intelligently merge fragmented Japanese cues prior to LLM translation.
    """
    if len(subs) <= 1:
        return subs

    merged_items: list[pysrt.SubRipItem] = []
    curr = subs[0]

    for nxt in subs[1:]:
        gap_sec = (nxt.start.ordinal - curr.end.ordinal) / 1000.0
        combined_duration_sec = (nxt.end.ordinal - curr.start.ordinal) / 1000.0
        t1 = curr.text.strip()
        t2 = nxt.text.strip()
        combined_len = len(t1) + len(t2)

        should_merge = (
            gap_sec <= max_gap_sec
            and combined_duration_sec <= max_duration_sec
            and combined_len <= max_chars
            and (
                is_japanese_fragment_boundary(t1, t2)
                or (
                    gap_sec <= 0.15
                    and (len(t1) <= 12 or len(t2) <= 12)
                    and not t1.endswith(("。", "！", "？", "!", "?"))
                )
            )
        )

        if should_merge:
            # Merge into curr
            sep = (
                ""
                if (KATAKANA_RE.search(t1[-1:]) and KATAKANA_RE.search(t2[:1]))
                else " "
            )
            if t1.endswith((",", "、", "・", "…", "...", "-", "ー")):
                sep = " "
            combined_text = f"{t1}{sep}{t2}".strip()
            curr.text = combined_text
            curr.end = nxt.end
        else:
            merged_items.append(curr)
            curr = nxt

    merged_items.append(curr)

    # Re-index and sanitize timing
    result = pysrt.SubRipFile()
    for idx, item in enumerate(merged_items, 1):
        item.index = idx
        result.append(item)

    return sanitize_subtitle_timing(result)


def rebalance_korean_split_words(
    curr_text: str, next_text: str
) -> tuple[str, str, bool]:
    """
    If two cues cannot be merged due to length/duration,
    rebalance the fragmented word across boundary so both cues have intact words.
    Example:
    '일했' + '나 보네...' -> '' + '일했나 보네...'
    "'자위하면 이혼이니까, 진심" + "이야'라면서..." -> "'자위하면 이혼이니까," + "'진심이야'라면서..."
    """
    t1 = curr_text.strip()
    t2 = next_text.strip()

    # Split t1 into words
    words1 = t1.split(" ")
    if not words1:
        return curr_text, next_text, False

    last_word = words1[-1]

    # Check if last_word + beginning of t2 forms a known split
    # Case A: Quote split (e.g. "'진심" + "이야'...")
    if last_word.startswith(("'", '"')) and any(
        t2.startswith(sfx)
        for sfx in ("이야'", '이야"', "이라'", '이라"', "이다'", '이다"', "라면서")
    ):
        quote_char = last_word[0]
        word_content = last_word[1:]
        clean_t1 = " ".join(words1[:-1]).strip()
        clean_t2 = f"{quote_char}{word_content}{t2}"
        return clean_t1, clean_t2, True

    # Case B: Stem + Ending split (e.g. "진심" + "이야'", "일했" + "나 보네", "발" + "레", "안 나" + "온다니까", "일" + "절")
    if last_word in (
        "일했",
        "했",
        "하",
        "되",
        "있",
        "없",
        "같",
        "발",
        "안 나",
        "일",
        "너희 부",
        "부는 섹",
        "진심",
        "스...",
        "스",
        "그렇",
        "사다 줄",
        "할 거",
        "감",
        "탁",
    ):
        clean_t1 = " ".join(words1[:-1]).strip()
        clean_t2 = (
            f"{last_word}{t2}"
            if any(
                t2.startswith(sfx)
                for sfx in (
                    "나",
                    "레",
                    "절",
                    "온다니까",
                    "스리스",
                    "이야",
                    "트레스",
                    "구나",
                    "사합니다",
                )
            )
            else f"{last_word} {t2}"
        )
        return clean_t1, clean_t2, True

    return curr_text, next_text, False


def stitch_korean_fragmented_cues(
    subs: pysrt.SubRipFile,
    max_gap_sec: float = 0.50,
    max_duration_sec: float = 9.0,
    max_chars: int = 80,
) -> pysrt.SubRipFile:
    """
    Stage 4.5 Post-Stitch:
    Clean up fragmented Korean postpositions, split words, and trailing syllables after translation.
    Performs intelligent merging for close cues and smart word rebalancing for long cues.
    """
    if len(subs) <= 1:
        return subs

    merged_items: list[pysrt.SubRipItem] = []
    curr = subs[0]

    for nxt in subs[1:]:
        gap_sec = (nxt.start.ordinal - curr.end.ordinal) / 1000.0
        combined_duration_sec = (nxt.end.ordinal - curr.start.ordinal) / 1000.0
        t1 = curr.text.strip()
        t2 = nxt.text.strip()
        combined_len = len(t1) + len(t2)

        should_merge = (
            gap_sec <= max_gap_sec
            and combined_duration_sec <= max_duration_sec
            and combined_len <= max_chars
            and (
                is_korean_fragment_boundary(t1, t2)
                or (
                    gap_sec <= 0.15
                    and (len(t1) <= 8 or len(t2) <= 8)
                    and not t1.endswith((".", "?", "!", "~"))
                )
            )
        )

        if should_merge:
            # Handle clean Korean word connection
            if any(
                t2.startswith(sfx)
                for sfx in (
                    "이야",
                    "이라",
                    "이다",
                    "라면서",
                    "게",
                    "나 보네",
                    "라고",
                    "트레스",
                    "레",
                    "절",
                )
            ):
                combined_text = f"{t1}{t2}".strip()
            elif t1.endswith((",", "…", "...", "~", "-")):
                combined_text = f"{t1} {t2}".strip()
            else:
                combined_text = f"{t1} {t2}".strip()

            combined_text = re.sub(r"\s+", " ", combined_text)
            curr.text = combined_text
            curr.end = nxt.end
        else:
            # Check if we should rebalance words between curr and nxt
            if gap_sec <= 0.8:
                new_t1, new_t2, changed = rebalance_korean_split_words(
                    curr.text, nxt.text
                )
                if changed and new_t1:
                    curr.text = new_t1
                    nxt.text = new_t2

            merged_items.append(curr)
            curr = nxt

    merged_items.append(curr)

    # Chunked STT can leave a short cue inside the time span of the previous
    # cue.  When its text is already contained in the previous cue, it is a
    # duplicate boundary artifact and can be removed safely.  For different
    # text, split the overlap at the midpoint instead of allowing two cues to
    # be displayed simultaneously.
    overlap_resolved: list[pysrt.SubRipItem] = []
    for item in merged_items:
        if not overlap_resolved:
            overlap_resolved.append(item)
            continue
        prev = overlap_resolved[-1]
        if item.start.ordinal >= prev.end.ordinal:
            overlap_resolved.append(item)
            continue

        prev_norm = re.sub(r"\s+", "", prev.text).lower()
        item_norm = re.sub(r"\s+", "", item.text).lower()
        if item_norm and item_norm in prev_norm:
            # Keep the longer cue and its original timing.
            continue

        midpoint = (prev.end.ordinal + item.start.ordinal) // 2
        if midpoint > prev.start.ordinal + 400:
            prev.end = pysrt.SubRipTime.from_ordinal(midpoint)
        if item.end.ordinal > midpoint + 400:
            item.start = pysrt.SubRipTime.from_ordinal(midpoint + 1)
        if item.end.ordinal > item.start.ordinal:
            overlap_resolved.append(item)

    # Re-index and sanitize timing
    result = pysrt.SubRipFile()
    for idx, item in enumerate(overlap_resolved, 1):
        item.index = idx
        result.append(item)

    return sanitize_subtitle_timing(result)


def process_srt_file(
    input_path: Path, output_path: Path | None = None, is_korean: bool = False
) -> Path:
    """Process an SRT file directly (CLI / standalone utility)."""
    target = output_path or input_path
    subs = pysrt.open(str(input_path), encoding="utf-8")
    original_count = len(subs)

    if is_korean:
        processed = stitch_korean_fragmented_cues(subs)
    else:
        processed = merge_japanese_fragmented_cues(subs)

    processed.save(str(target), encoding="utf-8")
    print(f"Stitched {input_path.name}: {original_count} -> {len(processed)} cues")
    return target
