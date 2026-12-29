"""Experimental state candidates from bounded, local grayscale video streams.

No OCR, embedding model or image interpretation. Only selected stills are saved.
"""

from __future__ import annotations

import hashlib

import numpy as np

from ..cancel import check_cancelled, run_cancellable
from ..media import executable

SETTINGS = dict(
    fps=2,
    width=640,
    height=360,
    rows=12,
    columns=20,
    pixel_delta=18,
    block_fraction=0.06,
    min_blocks=3,
    minimum_hold_seconds=1.5,
    motion_sample_seconds=4.0,
    temporal_median_frames=3,
)


def persistent_edge_mask(frames, settings=None):
    """Mask small corner/edge blocks (e.g. presenter PIP webcam or clock) that flicker persistently."""
    settings = dict(SETTINGS, **(settings or {}))
    frames = np.asarray(frames, dtype=np.uint8)
    if frames.ndim != 3 or len(frames) < 40:
        return np.zeros(frames.shape[1:], dtype=bool)
    height, width = frames.shape[1:]
    mask = np.zeros((height, width), dtype=bool)
    rows, cols = settings["rows"], settings["columns"]
    if height % rows or width % cols:
        return mask
    diffs = (
        np.abs(frames[1:].astype(np.int16) - frames[:-1].astype(np.int16))
        > settings["pixel_delta"]
    )
    block_changed = (
        diffs.reshape(len(diffs), rows, height // rows, cols, width // cols).mean(
            axis=(2, 4)
        )
        > settings["block_fraction"]
    )
    freq = block_changed.mean(axis=0)
    edge_hot = np.zeros((rows, cols), dtype=bool)
    for r in range(rows):
        for c in range(cols):
            if freq[r, c] >= 0.25 and (
                r <= 1 or r >= rows - 4 or c <= 2 or c >= cols - 5
            ):
                edge_hot[r, c] = True
    # Only mask compact corner/edge chatter; never mask full-screen motion or talking heads.
    if 0 < int(edge_hot.sum()) <= (rows * cols) // 4:
        bh, bw = height // rows, width // cols
        for r, c in zip(*np.where(edge_hot)):
            mask[r * bh : (r + 1) * bh, c * bw : (c + 1) * bw] = True
    return mask


def caption_mask(frames):
    """Ignore detected dark subtitle rectangles in comparisons only."""
    import cv2

    height, width = frames.shape[1:]
    mask = np.zeros((height, width), dtype=bool)
    for frame in frames:
        _, _, stats, _ = cv2.connectedComponentsWithStats(
            (frame < 30).astype("uint8"), 8
        )
        for x, y, w, h, area in stats[1:]:
            if (
                y > height * 0.6
                and 8 <= h <= height * 0.2
                and w > width * 0.3
                and area / (w * h) > 0.7
            ):
                mask[y : y + h, x : x + w] = True
    return mask


def changed_blocks(a, b, mask, settings):
    delta = (
        np.abs(a.astype(np.int16) - b.astype(np.int16)) > settings["pixel_delta"]
    ) & ~mask
    rows, cols = settings["rows"], settings["columns"]
    h, w = delta.shape
    block = delta.reshape(rows, h // rows, cols, w // cols).mean(axis=(1, 3))
    return int((block > settings["block_fraction"]).sum()), float(delta.mean())


def _candidate_entry(frames, smooth, start, fps, a, b, *, kind):
    eligible = [
        i for i in range(a, b) if frames[i].mean() > 8 and frames[i].std() > 5
    ]
    if not eligible:
        return None
    # Preserve the latest sufficiently bright frame; a fade is not a new
    # final result merely because it occurs at the end of the interval.
    peak = max(float(frames[i].mean()) for i in eligible)
    eligible = [i for i in eligible if frames[i].mean() >= peak * 0.85]
    index = eligible[-1]
    picture = smooth[index]
    edges = (np.abs(np.diff(picture.astype(np.int16), axis=1)) > 18).mean()
    return dict(
        start=round(start + a / fps, 1),
        end=round(start + b / fps, 1),
        time_seconds=round(start + index / fps, 1),
        hold_seconds=round((b - a) / fps, 2),
        kind=kind,
        edge_density=round(float(edges), 6),
        comparison_sha256=hashlib.sha256(picture.tobytes()).hexdigest(),
    )


def state_candidates(frames, *, start=0.0, settings=None, mask=None):
    settings = dict(SETTINGS, **(settings or {}))
    frames = np.asarray(frames, dtype=np.uint8)
    if frames.ndim != 3 or not len(frames):
        raise ValueError("로컬 비교 프레임 없음")
    if frames.shape[1] % settings["rows"] or frames.shape[2] % settings["columns"]:
        raise ValueError("비교 블록 크기 불일치")
    if mask is None:
        mask = caption_mask(frames)
    if mask.shape != frames.shape[1:]:
        raise ValueError("비교 마스크 크기 불일치")
    motion_step = settings["motion_sample_seconds"]
    if motion_step is not None and motion_step <= 0:
        raise ValueError("연속 동작 표본 간격 오류")
    fps = settings["fps"]
    # A one-frame cursor or animation must not become a persistent state.
    smooth = np.empty_like(frames)
    for i in range(len(frames)):
        smooth[i] = np.median(frames[max(0, i - 1) : min(len(frames), i + 2)], axis=0)
    boundaries = [0]
    anchor = smooth[0]
    for i in range(1, len(smooth) - 1):
        now, _ = changed_blocks(anchor, smooth[i], mask, settings)
        following, _ = changed_blocks(anchor, smooth[i + 1], mask, settings)
        if min(now, following) >= settings["min_blocks"]:
            boundaries.append(i)
            # Anchor at the boundary frame itself; advancing to i + 1 forces
            # i + 1 to be skipped and turns continuous motion into 1.0s states.
            anchor = smooth[i]
    if len(smooth) > 1:
        tail, _ = changed_blocks(anchor, smooth[-1], mask, settings)
        if tail >= settings["min_blocks"]:
            boundaries.append(len(smooth) - 1)
    boundaries.append(len(frames))
    step_frames = (
        max(1, int(round(motion_step * fps))) if motion_step is not None else None
    )
    tail_frames = max(2, step_frames // 2) if step_frames is not None else None
    states = []

    def flush_motion(m_start, m_end):
        if step_frames is None or m_start is None or m_end <= m_start:
            return
        cursor = m_start
        # Sample inside continuous-motion spans at a bounded cadence so brief
        # overlays beside moving presenters survive without 1fps capture bloat.
        while cursor + step_frames < m_end:
            entry = _candidate_entry(
                frames, smooth, start, fps, cursor, cursor + step_frames + 1, kind="motion"
            )
            if entry is not None:
                states.append(entry)
            cursor += step_frames
        if m_end - cursor >= tail_frames:
            entry = _candidate_entry(
                frames, smooth, start, fps, cursor, m_end, kind="motion"
            )
            if entry is not None:
                states.append(entry)

    motion_start = None
    for a, b in zip(boundaries, boundaries[1:]):
        if (b - a) / fps < settings["minimum_hold_seconds"]:
            if motion_start is None:
                motion_start = a
            continue
        flush_motion(motion_start, a)
        motion_start = None
        entry = _candidate_entry(frames, smooth, start, fps, a, b, kind="static")
        if entry is not None:
            states.append(entry)
    flush_motion(motion_start, len(frames))
    return states, dict(
        sampled_arrays=len(frames),
        masked_pixels=int(mask.sum()),
        state_candidates=len(states),
        static_candidates=sum(s["kind"] == "static" for s in states),
        motion_candidates=sum(s["kind"] == "motion" for s in states),
        minimum_hold_seconds=settings["minimum_hold_seconds"],
        motion_sample_seconds=motion_step,
    )


def decode_window(video, start, end, settings=None):
    settings = dict(SETTINGS, **(settings or {}))
    args = [
        executable("ffmpeg"),
        "-v",
        "error",
        "-ss",
        str(start),
        "-i",
        str(video),
        "-t",
        str(end - start),
        "-vf",
        f"fps={settings['fps']},scale={settings['width']}:{settings['height']}",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "-",
    ]
    check_cancelled()
    response = run_cancellable(args, capture_output=True, check=True)
    size = settings["width"] * settings["height"]
    if not response.stdout or len(response.stdout) % size:
        raise ValueError("불완전한 로컬 비교 스트림")
    return np.frombuffer(response.stdout, np.uint8).reshape(
        -1, settings["height"], settings["width"]
    )
