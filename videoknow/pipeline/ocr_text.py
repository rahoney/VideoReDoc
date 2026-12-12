"""Lightweight OCR token helpers shared by local gating and remote encoding."""

from __future__ import annotations

import itertools
import re

# Editor line numbers appear as a column of consecutive integers;
# code/console UIs with multiple gutters can inflate the apparent digit share.
GUTTER_MIN_LINES = 4


def line_number_gutters(tokens) -> set[int]:
    """Indexes of tokens in left-aligned columns of consecutive line numbers."""
    columns: dict[int, list[tuple[int, int]]] = {}
    for index, token in enumerate(tokens):
        # Allow fold/brace punctuation beside editor line numbers, but keep
        # percent/currency values as data tokens (e.g. chart axes "1%", "2%").
        match = re.fullmatch(r"(\d+)[^\w%$€£¥₩]*", token["text"].strip())
        if match:
            left = round(min(point[0] for point in token["box"]) / 12)
            columns.setdefault(left, []).append((int(match.group(1)), index))
    gutter: set[int] = set()
    for left, column in columns.items():
        # Pair each column only with its right neighbour; += would mutate the
        # dict entry and chain several neighbouring columns together.
        rows = column + columns.get(left + 1, [])
        numbers = sorted({n for n, _ in rows})
        max_run = run = 1 if numbers else 0
        steps = 0
        for a, b in itertools.pairwise(numbers):
            if b - a == 1:
                steps += 1
                run += 1
                if run > max_run:
                    max_run = run
            else:
                run = 1
        if max_run >= GUTTER_MIN_LINES and steps * 2 >= len(numbers):
            gutter.update(i for _, i in rows)
    return gutter
