"""Evidence and speech overlap on local frame observations."""

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

_NON_CAPTION_DATA_RE = re.compile(r"[\d%$₩€£¥±<>≤≥=]")
# Dates, percentages, currency or multi-digit values on camera frames must keep
# their exact numbers; never drop a changed date or figure via fuzzy matching.
_CAMERA_DATA_RE = re.compile(r"\d{2,}|[%$₩€£¥±<>≤≥=]")
_NUM_SEQ_RE = re.compile(r"\d+(?:[.,]\d+)*")
_IMPORTANT_NUM_RE = re.compile(
    r"(?:19|20)\d{2}|\d+,\d{3}|\d+(?:\.\d+)?(?:%|%p|배|원|달러|조|억|만)"
)


def _dominant_script(text):
    """Return the dominant writing system when it accounts for >= 70% of letters."""
    counts = {"hangul": 0, "latin": 0, "cjk": 0, "kana": 0}
    for ch in text:
        code = ord(ch)
        if 0xAC00 <= code <= 0xD7A3 or 0x3131 <= code <= 0x318E:
            counts["hangul"] += 1
        elif 0x41 <= code <= 0x5A or 0x61 <= code <= 0x7A:
            counts["latin"] += 1
        elif 0x4E00 <= code <= 0x9FFF:
            counts["cjk"] += 1
        elif 0x3040 <= code <= 0x30FF:
            counts["kana"] += 1
    total = sum(counts.values())
    if total < 4:
        return None
    script, top = max(counts.items(), key=lambda item: item[1])
    return script if top / total >= 0.70 else None


def speech_text(text, *, transcript=False):
    # Preserve numbers, signs, units and punctuation within the text.
    words = unicodedata.normalize("NFC", text).casefold().split()
    if transcript:
        words = [word for word in words if word.strip(",.!?。！？") not in {"어", "음", "uh", "um", "erm"}]
    # A sentence separator followed by a space is not a decimal separator.
    compact = "".join(re.sub(r"(?<!\d)[.,]|[.,](?!\d)", "", word) for word in words)
    return re.sub(r"[\"'“”‘’「」!?。！？]", "", compact)


def text_bounds(token):
    xs, ys = zip(*token["box"])
    return min(xs), min(ys), max(xs), max(ys)


def caption_tokens(tokens, size, speech):
    """Find a conventional 1- or 2-line caption that matches active speech."""
    width, height = size
    lines = []
    for index, token in enumerate(tokens):
        left, top, right, bottom = text_bounds(token)
        if (
            top >= height * 0.68
            and bottom - top <= height * 0.135
            and abs((left + right) / 2 - width / 2) <= width * 0.16
        ):
            line = speech_text(token["text"])
            if token.get("score", 1.0) >= 0.70 and sum(c.isalpha() for c in line) >= 5:
                lines.append((top, bottom, index, line))
    # More than two lines or non-stacked layouts could be a table, UI or label set.
    if not lines or len(lines) > 2:
        return set()
    lines.sort()
    if len(lines) == 2:
        gap = lines[1][0] - lines[0][1]
        line_height = max(lines[0][1] - lines[0][0], 1)
        if gap < -line_height * 0.35 or gap > line_height * 1.5:
            return set()
    joined = "".join(item[3] for item in lines)
    # Don't match a substring at the edge of a different amount or quantity.
    left = r"(?<![\d.,/+−-])" if joined[0].isdecimal() else ""
    right = r"(?![\d.,/%‰])" if joined[-1].isdecimal() else ""
    if re.search(left + re.escape(joined) + right, speech):
        return {item[2] for item in lines}
    if not speech:
        return set()
    joined_nums = _NUM_SEQ_RE.findall(joined)
    if joined_nums:
        speech_nums = set(_NUM_SEQ_RE.findall(speech))
        if any(num not in speech_nums for num in joined_nums):
            return set()
    if len(speech) >= max(5, int(len(joined) * 0.8)):
        win = min(len(speech), len(joined) + 4)
        step = max(1, len(joined) // 5)
        best = max(
            SequenceMatcher(None, joined, speech[k : k + win]).ratio()
            for k in range(0, max(1, len(speech) - win + 1), step)
        )
        if best >= 0.74:
            return {item[2] for item in lines}
    return set()


def detect_caption_band(frame_tokens_and_sizes):
    """Detect a recurring bottom-centered prose subtitle vertical band across frames."""
    if len(frame_tokens_and_sizes) < 12:
        return None
    centers = []
    for tokens, size in frame_tokens_and_sizes:
        width, height = max(size[0], 1), max(size[1], 1)
        for token in tokens:
            left, top, right, bottom = text_bounds(token)
            bh_ratio = (bottom - top) / height
            cx_ratio = (left + right) / (2 * width)
            if (
                top / height >= 0.72
                and 0.03 <= bh_ratio <= 0.14
                and abs(cx_ratio - 0.5) <= 0.16
                and not _NON_CAPTION_DATA_RE.search(token["text"])
                and sum(c.isalpha() for c in token["text"]) >= 4
            ):
                centers.append(((top + bottom) / (2 * height), bh_ratio))
    if len(centers) < 8:
        return None
    med_cy = float(statistics.median(c[0] for c in centers))
    med_bh = float(statistics.median(c[1] for c in centers))
    inliers = [c for c in centers if abs(c[0] - med_cy) <= 0.035]
    if len(inliers) < max(8, len(frame_tokens_and_sizes) * 0.15):
        return None
    return (med_cy, med_bh)


def band_caption_tokens(tokens, size, band):
    """Identify bottom prose subtitle boxes lying in a detected video caption band."""
    if band is None:
        return set()
    med_cy, med_bh = band
    width, height = max(size[0], 1), max(size[1], 1)
    matched = set()
    for index, token in enumerate(tokens):
        left, top, right, bottom = text_bounds(token)
        bh_ratio = (bottom - top) / height
        cy_ratio = (top + bottom) / (2 * height)
        cx_ratio = (left + right) / (2 * width)
        if (
            top >= height * 0.68
            and abs(cy_ratio - med_cy) <= 0.035
            and bh_ratio <= max(0.135, med_bh * 1.45)
            and abs(cx_ratio - 0.5) <= 0.18
            and (right - left) >= width * 0.12
            and not _NON_CAPTION_DATA_RE.search(token["text"])
        ):
            matched.add(index)
    return matched


def content_ocr_compatible(previous_tokens, current_tokens) -> bool:
    """True when non-caption, non-PIP OCR tokens represent the same static slide text."""
    prev_hi = [
        norm
        for token in previous_tokens
        if token.get("score", 1.0) >= 0.75 and (norm := camera_token_norm(token["text"]))
    ]
    curr_hi = [
        norm
        for token in current_tokens
        if token.get("score", 1.0) >= 0.75 and (norm := camera_token_norm(token["text"]))
    ]
    if bool(prev_hi) != bool(curr_hi):
        non_empty = prev_hi or curr_hi
        return not any(len(item) >= 3 for item in non_empty)
    if not prev_hi and not curr_hi:
        return True
    prev_nums = {
        _num_signature(norm)
        for token in previous_tokens
        if (norm := camera_token_norm(token["text"]))
    }
    for token in current_tokens:
        norm = camera_token_norm(token["text"])
        if norm and _CAMERA_DATA_RE.search(norm) and token.get("score", 1.0) >= 0.75:
            sig = _num_signature(norm)
            if sig and sig not in prev_nums:
                return False

    def _match_share(src, dst):
        if not src:
            return 1.0
        hits = sum(
            1
            for item in src
            if item in dst
            or any(SequenceMatcher(None, item, other).ratio() >= 0.70 for other in dst)
        )
        return hits / len(src)

    return _match_share(curr_hi, prev_hi) >= 0.65 and _match_share(prev_hi, curr_hi) >= 0.55


def translated_caption_tokens(tokens, size, speech):
    """Find a 1- or 2-line bottom-centered translated prose caption on camera frames.

    Only matches when active speech has a distinct dominant script and the
    candidate caption contains no digits or quantitative symbols.
    """
    speech_script = _dominant_script(speech)
    if speech_script is None:
        return set()
    width, height = size
    lines = []
    for index, token in enumerate(tokens):
        left, top, right, bottom = text_bounds(token)
        if (
            top >= height * 0.68
            and bottom - top <= height * 0.10
            and abs((left + right) / 2 - width / 2) <= width * 0.08
        ):
            if _NON_CAPTION_DATA_RE.search(token["text"]):
                return set()
            if token["score"] >= 0.70:
                lines.append((top, bottom, index, token["text"].strip()))
    if not lines or len(lines) > 2:
        return set()
    lines.sort()
    if len(lines) == 2:
        gap = lines[1][0] - lines[0][1]
        line_height = max(lines[0][1] - lines[0][0], 1)
        if gap < -line_height * 0.3 or gap > line_height * 1.4:
            return set()
    if lines[-1][1] - lines[0][0] > height * 0.22:
        return set()
    caption_script = _dominant_script(" ".join(item[3] for item in lines))
    if caption_script is not None and caption_script != speech_script:
        return {item[2] for item in lines}
    return set()


def caption_region_mask(tokens, captions, size):
    """Return a tight pixel mask covering only confirmed spoken caption boxes."""
    import numpy as np

    width, height = size
    mask = np.zeros((height, width), dtype=bool)
    for index in captions:
        left, top, right, bottom = text_bounds(tokens[index])
        box_h = max(bottom - top, 1)
        pad_y = round(box_h * 0.6)
        pad_x = round(box_h * 1.2)
        y0 = max(int(height * 0.62), int(top) - pad_y)
        y1 = min(height, int(bottom) + pad_y)
        x0 = max(0, int(left) - pad_x)
        x1 = min(width, int(right) + pad_x)
        mask[y0:y1, x0:x1] = True
    return mask


def same_except_captions(previous_pixels, pixels, previous_obs, current_obs):
    """True when only a proven spoken caption changed while the rest stayed static."""
    import numpy as np

    if previous_pixels.shape != pixels.shape:
        return False
    prev_caps = tuple(previous_obs.tokens[i]["text"] for i in sorted(previous_obs.captions))
    curr_caps = tuple(current_obs.tokens[i]["text"] for i in sorted(current_obs.captions))
    # Require a proven spoken caption to have actually changed; otherwise any
    # pixel difference (e.g., a small color or indicator change) must be kept.
    if prev_caps == curr_caps or (not prev_caps and not curr_caps):
        return False
    if ocr_key(previous_obs.independent_tokens) != ocr_key(current_obs.independent_tokens):
        return False
    mask = caption_region_mask(
        previous_obs.tokens, previous_obs.captions, previous_obs.size
    ) | caption_region_mask(
        current_obs.tokens, current_obs.captions, current_obs.size
    )
    diff = np.abs(pixels.astype(np.int16) - previous_pixels.astype(np.int16)).max(axis=2)
    outside = diff[~mask]
    if not outside.size:
        return False
    return float((outside > 18).mean()) < 0.0005 and float(outside.mean()) < 1.0


def camera_token_norm(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _num_signature(text):
    return tuple(n.replace(",", "") for n in _NUM_SEQ_RE.findall(text))


def _digits_only(text):
    return "".join(ch for ch in text if ch.isdecimal())


def _rel_center(token, size):
    if size is None or not token.get("box"):
        return None
    left, top, right, bottom = text_bounds(token)
    width, height = max(size[0], 1), max(size[1], 1)
    return (left + right) / (2 * width), (top + bottom) / (2 * height)


def _centers_near(a, b):
    return (
        a is not None
        and b is not None
        and abs(a[0] - b[0]) <= 0.12
        and abs(a[1] - b[1]) <= 0.12
    )


def camera_scene_equivalent(previous_tokens, current_tokens, recurring_counts=None, *, size=None):
    """True when a consecutive camera frame adds no novel data or legible overlay.

    Preserves changed dates, numbers and new speaker/topic captions
    (L-SEL-SMALL-VISUAL-OVERLAY) while merging studio-wall OCR jitter, repeated
    short channel badges/props and identical-number OCR typos across camera cuts.
    """
    rep_entries = []
    rep_norms = set()
    rep_by_nums = {}
    for token in previous_tokens:
        norm = camera_token_norm(token["text"])
        if not norm:
            continue
        rep_norms.add(norm)
        sig = _num_signature(norm)
        entry = (
            norm,
            _rel_center(token, size),
            sig,
            _digits_only(norm),
            bool(_CAMERA_DATA_RE.search(norm)),
        )
        rep_entries.append(entry)
        if sig:
            rep_by_nums.setdefault(sig, []).append(norm)
    rep_non_data = [e[0] for e in rep_entries if len(e[0]) >= 3 and not e[4]]
    rep_non_data_entries = [e for e in rep_entries if len(e[0]) >= 3 and not e[4]]
    counts = recurring_counts or {}
    rec_by_nums = {}
    for key, count in counts.items():
        if count >= 4 and len(key) <= 14:
            sig = _num_signature(key)
            if sig:
                rec_by_nums.setdefault(sig, []).append(key)
    for token in current_tokens:
        norm = camera_token_norm(token["text"])
        if not norm or norm in rep_norms:
            continue
        score = token.get("score", 1.0)
        ctr = _rel_center(token, size)
        if _CAMERA_DATA_RE.search(norm):
            sig = _num_signature(norm)
            # Same exact numeric sequence with minor OCR typo around it (e.g. "3,700원" vs "3,700월").
            if sig and any(
                SequenceMatcher(None, norm, prev).ratio() >= 0.70
                for prev in rep_by_nums.get(sig, ())
            ):
                continue
            # Same spatial spot on a studio poster with identical >=8-digit phone/ID tail.
            digits = _digits_only(norm)
            if len(digits) >= 8 and ctr is not None and any(
                _centers_near(ctr, e[1]) and len(e[3]) >= 8 and digits[-8:] == e[3][-8:]
                for e in rep_entries
            ):
                continue
            # Short recurring camera badge/ad prop already preserved in >=4 earlier camera scenes.
            if len(norm) <= 14 and (
                counts.get(norm, 0) >= 4
                or (
                    sig
                    and any(
                        SequenceMatcher(None, norm, rec).ratio() >= 0.70
                        for rec in rec_by_nums.get(sig, ())
                    )
                )
            ):
                continue
            # Short low-confidence blurred wall hallucination (e.g. "N280") without a date/unit/figure.
            if score < 0.75 and len(norm) <= 6 and not _IMPORTANT_NUM_RE.search(norm):
                continue
            return False
        if counts.get(norm, 0) >= 4 and len(norm) <= 14:
            continue
        if score < 0.80:
            continue
        if len(norm) >= 3 and any(
            SequenceMatcher(None, norm, prev).ratio() >= 0.75 for prev in rep_non_data
        ):
            continue
        if len(norm) >= 3 and ctr is not None and any(
            _centers_near(ctr, e[1]) and SequenceMatcher(None, norm, e[0]).ratio() >= 0.60
            for e in rep_non_data_entries
        ):
            continue
        return False
    return True


def ocr_key(tokens, size=None):
    if size is None:
        # Keep exact recognized text, location and order for pixel-level checks.
        return tuple((token["text"], text_bounds(token)) for token in tokens)
    width = max(size[0], 1)
    height = max(size[1], 1)
    items = []
    for token in tokens:
        text = token["text"]
        if token.get("score", 1.0) < 0.55 and not _NON_CAPTION_DATA_RE.search(text):
            continue
        left, top, _, _ = text_bounds(token)
        items.append((
            "".join(text.split()),
            round(left / width * 20),
            round(top / height * 20),
        ))
    return tuple(items)


@dataclass
class Observation:
    path: Path
    first: float
    last: float
    count: int
    size: tuple
    tokens: list
    captions: set
    translated_captions: set = field(default_factory=set)

    @property
    def independent_tokens(self):
        return [token for i, token in enumerate(self.tokens) if i not in self.captions]

    @property
    def camera_tokens(self):
        hidden = self.captions | self.translated_captions
        return [token for i, token in enumerate(self.tokens) if i not in hidden]
