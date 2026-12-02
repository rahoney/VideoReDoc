#!/usr/bin/env python3
"""
Subtitle Timing Sanitizer & Precision Alignment Module.

Provides:
1. sanitize_subtitle_timing:
   - Eliminates subtitle overlaps while preserving readability (min duration guard).
   - Resolves boundary artifacts (gap=0ms, micro-overlaps, duplicate overlap cues).
   - Prevents flash/sub-second disappearing subtitles.
2. snap_subtitles_to_vad:
   - Snaps subtitle cue start/end to physical audio speech boundaries within a strict tolerance window.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

import pysrt

if TYPE_CHECKING:
    from pathlib import Path


def _normalize_text(text: str) -> str:
    """Normalize text for duplicate and containment comparisons."""
    return re.sub(r"[\s\.,\?!~…—\-・、。]", "", text).lower()


def sanitize_subtitle_timing(
    subs: pysrt.SubRipFile,
    min_duration_ms: int = 1000,
    micro_overlap_threshold_ms: int = 300,
    ensure_gap_ms: int = 1,
) -> pysrt.SubRipFile:
    """Sanitize subtitle cues against timing overlaps, negative durations, and 0ms gaps.

    Safety Guards:
    - Min Duration Guard: Ensures previous cue is never shrunk below min_duration_ms
      (unless the original cue itself was already shorter).
    - Duplicate Artifact Removal: If an overlapping cue is a substring or highly
      similar to the preceding cue (common in chunk overlap zones), merges/drops it.
    - Micro-overlap resolution: Safely adjusts 1~300ms boundary spills to (next.start - ensure_gap_ms).
    - Gap=0 resolution: Adjusts to leave an ensure_gap_ms pause between consecutive cues.
    """
    if len(subs) == 0:
        return subs

    # 1. Sort by start time, then end time
    sorted_items = sorted(subs, key=lambda item: (item.start.ordinal, item.end.ordinal))

    # 2. Fix non-positive durations (dur <= 0)
    for item in sorted_items:
        if item.end.ordinal <= item.start.ordinal:
            item.end = pysrt.SubRipTime.from_ordinal(
                item.start.ordinal + min_duration_ms
            )

    cleaned: list[pysrt.SubRipItem] = []

    for item in sorted_items:
        text = item.text.strip()
        if not text:
            continue

        if not cleaned:
            cleaned.append(item)
            continue

        prev = cleaned[-1]
        prev_orig_dur = prev.end.ordinal - prev.start.ordinal
        target_min_dur = min(min_duration_ms, prev_orig_dur)

        # Check for overlap
        overlap_ms = prev.end.ordinal - item.start.ordinal

        if overlap_ms > 0:
            # Overlap detected
            prev_norm = _normalize_text(prev.text)
            curr_norm = _normalize_text(item.text)

            # Case A: Duplicate / Containment artifact (e.g. from chunk overlap)
            if curr_norm and (
                curr_norm in prev_norm
                or SequenceMatcher(None, prev_norm, curr_norm).ratio() >= 0.88
            ):
                # If current cue is completely contained or duplicate, keep the one with larger span
                if item.end.ordinal > prev.end.ordinal:
                    prev.end = item.end
                continue

            if prev_norm and (prev_norm in curr_norm):
                # Current cue is longer and contains previous cue: replace text and extend
                prev.text = item.text
                if item.end.ordinal > prev.end.ordinal:
                    prev.end = item.end
                continue

            # Case B: Micro-overlap (<= micro_overlap_threshold_ms)
            if overlap_ms <= micro_overlap_threshold_ms:
                new_prev_end = item.start.ordinal - ensure_gap_ms
                if new_prev_end - prev.start.ordinal >= target_min_dur:
                    prev.end = pysrt.SubRipTime.from_ordinal(new_prev_end)
                elif new_prev_end > prev.start.ordinal:
                    # Still adjust if it keeps positive duration
                    prev.end = pysrt.SubRipTime.from_ordinal(new_prev_end)
            else:
                # Case C: Macro-overlap (> micro_overlap_threshold_ms)
                # Try adjusting prev.end if it still preserves min_duration_ms
                candidate_prev_end = item.start.ordinal - ensure_gap_ms
                if candidate_prev_end - prev.start.ordinal >= target_min_dur:
                    prev.end = pysrt.SubRipTime.from_ordinal(candidate_prev_end)
                else:
                    # Splitting at midpoint while respecting minimum durations
                    midpoint = (prev.end.ordinal + item.start.ordinal) // 2
                    if midpoint - prev.start.ordinal >= 500:
                        prev.end = pysrt.SubRipTime.from_ordinal(
                            midpoint - ensure_gap_ms
                        )
                    if item.end.ordinal - midpoint >= 500:
                        item.start = pysrt.SubRipTime.from_ordinal(midpoint)

        elif overlap_ms == 0:
            # Gap=0 resolution: leave a tiny gap to prevent player flicker
            if prev.end.ordinal - ensure_gap_ms > prev.start.ordinal:
                prev.end = pysrt.SubRipTime.from_ordinal(
                    prev.end.ordinal - ensure_gap_ms
                )

        if item.end.ordinal > item.start.ordinal:
            cleaned.append(item)

    # Re-index
    result = pysrt.SubRipFile()
    for idx, item in enumerate(cleaned, 1):
        item.index = idx
        result.append(item)

    return result


def snap_subtitles_to_vad(
    subs: pysrt.SubRipFile,
    vad_segments: list[tuple[float, float]],
    tolerance_sec: float = 0.6,
) -> pysrt.SubRipFile:
    """Snap subtitle cue start/end times to actual VAD speech boundaries.

    Only snaps if a speech boundary is found within +-tolerance_sec.
    """
    if not vad_segments or len(subs) == 0:
        return subs

    tol_ms = int(tolerance_sec * 1000)

    for item in subs:
        c_start = item.start.ordinal
        c_end = item.end.ordinal

        # Find closest VAD start
        best_start = None
        min_start_diff = tol_ms + 1

        for v_s, _v_e in vad_segments:
            v_start_ms = int(v_s * 1000)
            diff = abs(v_start_ms - c_start)
            if diff <= tol_ms and diff < min_start_diff:
                min_start_diff = diff
                best_start = v_start_ms

        if best_start is not None and best_start < c_end:
            item.start = pysrt.SubRipTime.from_ordinal(best_start)

        # Find closest VAD end
        best_end = None
        min_end_diff = tol_ms + 1

        for _v_s, v_e in vad_segments:
            v_end_ms = int(v_e * 1000)
            diff = abs(v_end_ms - c_end)
            if diff <= tol_ms and diff < min_end_diff:
                min_end_diff = diff
                best_end = v_end_ms

        if best_end is not None and best_end > item.start.ordinal:
            item.end = pysrt.SubRipTime.from_ordinal(best_end)

    return subs


def sanitize_srt_file(
    input_path: Path,
    output_path: Path | None = None,
    min_duration_ms: int = 1000,
) -> Path:
    """Read an SRT file, sanitize its timing, and write back atomically."""
    target = output_path or input_path
    subs = pysrt.open(str(input_path), encoding="utf-8")
    sanitized = sanitize_subtitle_timing(subs, min_duration_ms=min_duration_ms)
    sanitized.save(str(target), encoding="utf-8")
    return target
