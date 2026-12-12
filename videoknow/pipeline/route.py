"""Input checks, section ownership, and size-aware routing."""

from __future__ import annotations

import math
import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass

from .encoding import (
    CACHE_BREAK,
    compact,
    ledger_prompt,
    preface_prompt,
    repair_prompt,
    representation,
)
from .prompts import final_prompt


INPUT_TOKEN_ALLOWANCE = 32_000


class InputLimit(ValueError):
    """An actual or predicted request cannot fit the configured input budget."""


@dataclass(frozen=True)
class Budget:
    chars: int = 1_048_576
    context_tokens: int = 872_000
    output_tokens: int = 32_000

    @property
    def audit_margin(self):
        # Scale the planning reserve with usable input space. The real audit
        # still checks the full prompt with its ledger, draft and lookups.
        available = max(0, self.context_tokens - self.output_tokens - INPUT_TOKEN_ALLOWANCE)
        return min(96_000, self.chars // 5, available // 6)

    def estimate(self, prompt):
        # Dense ASCII JSON (ids, coordinates, numbers) is ~1.7 chars/token, not
        # English-like 3-4. Across 65 saved Gemini/Claude calls the provider
        # reported 0.94-1.35x of this estimate and never exceeded it with the
        # allowance; UTF-8 bytes / 3 alone under-counted by 1.50-2.14x.
        return (
            max(math.ceil(len(prompt.encode()) / 3), math.ceil(len(prompt) / 1.7))
            + INPUT_TOKEN_ALLOWANCE
        )

    def fits(self, prompt, audit_margin=0):
        return (
            len(prompt) + audit_margin <= self.chars
            and self.estimate(prompt) + self.output_tokens + audit_margin
            <= self.context_tokens
        )

    def check(self, prompt):
        if not self.fits(prompt):
            raise InputLimit(
                f"요청 한도 초과 ({len(prompt):,}자, 입력 추정 {self.estimate(prompt):,}토큰)"
            )


@dataclass(frozen=True)
class Window:
    start: float
    stop: float
    read_start: float
    route: str
    part: bool


def checked_source(raw, duration):
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("양의 영상 길이가 필요합니다")
    if raw.get("remote_visual_analysis"):
        raise ValueError("문서 입력은 로컬 화면 추출 데이터여야 합니다")
    cues, scenes = [], []
    cue_ids, scene_ids = set(), set()
    for c in raw["cues"]:
        key, start, end = c["cue_id"], c["t"], c["end"]
        if (
            type(key) is not int
            or key <= 0
            or key in cue_ids
            or not isinstance(c["text"], str)
            or not math.isfinite(start)
            or not math.isfinite(end)
            or not 0 <= start <= end
            or start >= duration
        ):
            raise ValueError(f"잘못된 대사 ID 또는 시각: {key}")
        cue_ids.add(key)
        cues.append({k: c[k] for k in ("cue_id", "t", "end", "text")})
    for s in raw["scenes"]:
        key, at = s["scene_id"], s["time_seconds"]
        if (
            not isinstance(key, str)
            or not key.strip()
            or key in scene_ids
            or not math.isfinite(at)
            or not 0 <= at < duration
            or not set(s["cue_ids"]) <= cue_ids
        ):
            raise ValueError(f"잘못된 장면 또는 대사 연결: {key}")
        scene_ids.add(key)
        row = {k: s[k] for k in ("scene_id", "time_seconds", "cue_ids", "ocr_tokens")}
        row["ocr_tokens"] = [
            {k: t[k] for k in ("text", "score", "box")} for t in row["ocr_tokens"]
        ]
        row["classification"] = s.get("classification") or {}
        row["local_meaning"] = s.get("local_meaning") or {}
        for k in ("width", "height"):
            if k in s:
                row[k] = s[k]
        if not all(
            isinstance(row[k], dict) for k in ("classification", "local_meaning")
        ):
            raise ValueError(f"구조화 로컬 관측 필요: {key}")
        scenes.append(row)
    if not cues and not scenes:
        raise ValueError("대사 또는 관측 장면이 하나 이상 필요합니다")
    return {
        "cues": sorted(cues, key=lambda c: (c["t"], c["cue_id"])),
        "scenes": sorted(scenes, key=lambda s: (s["time_seconds"], s["scene_id"])),
    }


def bounds_data(source, start, stop):
    scenes = [s for s in source["scenes"] if start <= s["time_seconds"] < stop]
    linked = {key for s in scenes for key in s["cue_ids"]}
    cues = [
        c
        for c in source["cues"]
        if (c["t"] < stop and c["end"] >= start) or c["cue_id"] in linked
    ]
    return {"cues": cues, "scenes": scenes}


def owners(source, window):
    return {
        "scene_ids": [
            s["scene_id"]
            for s in source["scenes"]
            if window.start <= s["time_seconds"] < window.stop
        ],
        "cue_ids": [
            c["cue_id"] for c in source["cues"] if window.start <= c["t"] < window.stop
        ],
    }


SECTION = """중심 구간의 내용만 새 본문으로 작성하세요. 겹침 부분과 조회 자료는 원래 대상의 정의·적용 범위·정정을 연결하는 데 쓰고 별도로 반복 설명하지 마세요.
기존 document_markdown 필드 대신 blocks 배열을 내세요. 각각 {"text":"완결된 문단이나 절의 Markdown","scene_ids":[],"cue_ids":[]}이며 중심 구간 출처를 하나 이상 적으세요.
인용은 중심 밖의 출처도 추가할 수 있습니다. tables와 graphs는 각각 scene_ids와 cue_ids를 적고 같은 중심 구간 소유 규칙을 따르세요.
초안과 근거 목록에서는 필요한 과거/후속 근거를 lookups 배열 최대 4개로 요청할 수 있습니다. 형식은 {"terms":["대상명","관련 속성"],"scene_ids":[],"cue_ids":[]}입니다.
정정과 시점에 따른 실제 변화는 명확히 구별하고 동일한 이름의 다른 대상을 합치지 마세요. 증거가 부족하면 uncertainties에 기록하세요.
"""
SECTION_EN = """Write new body content only for the core window. Use overlap context and lookup evidence only to connect definitions, scope, or corrections of subjects without repeating them separately.
Instead of document_markdown, return a blocks array. Each item is {"text":"Complete Markdown paragraph or section","scene_ids":[],"cue_ids":[]} and must cite at least one source owned by the core window.
Citations may also include out-of-window supporting IDs. For tables and graphs, include both scene_ids and cue_ids following the same core-window ownership rule.
In the draft and ledger, you may request up to 4 needed past/future lookups in a lookups array with format {"terms":["subject","attribute"],"scene_ids":[],"cue_ids":[]}.
Clearly distinguish corrections from real changes over time, and never merge distinct subjects that share a name. Record insufficient evidence in uncertainties.
"""


def make_prompt(
    role,
    evidence,
    window,
    core,
    ledger=None,
    draft=None,
    related=None,
    *,
    tag_hint="",
    output_language="ko",
):
    en = output_language != "ko"
    instructions = {
        "ledger": ledger_prompt(output_language),
        "draft": final_prompt(output_language),
        "audit": repair_prompt(output_language) + "\n" + final_prompt(output_language),
    }[role]
    if tag_hint:
        instructions += "\n" + tag_hint
    if window.part:
        if en:
            instructions += (
                f"\nCore window {window.start:g}–{window.stop:g}s\n"
                f"IDs owned by the core window\n{compact(core)}"
            )
            if role == "ledger":
                instructions += (
                    "\nBuild the key evidence ledger for the core window. For needed out-of-window "
                    'sources, list up to 4 entries in lookups as {"terms":["subject and attribute"],"scene_ids":[],"cue_ids":[]}.'
                )
            else:
                instructions += (
                    "\n"
                    + SECTION_EN
                    + "\nIn scene_use, list only the core-window scenes in chronological order."
                )
        else:
            instructions += f"\n중심 구간 {window.start:g}~{window.stop:g}초\n중심 구간이 소유한 ID\n{compact(core)}"
            if role == "ledger":
                instructions += (
                    "\n중심 구간의 핵심 근거 목록을 작성하세요. 필요한 구간 밖 출처는 "
                    'lookups 배열에 {"terms":["대상과 속성"],"scene_ids":[],"cue_ids":[]} 형식으로 최대 4개 적으세요.'
                )
            else:
                instructions += (
                    "\n"
                    + SECTION
                    + "\nscene_use에는 중심 구간 장면만 시간순으로 기록하세요."
                )
    elif role != "ledger":
        if en:
            instructions += (
                "\nFor full-video synthesis as well, return a blocks array instead of document_markdown. Each item is "
                '{"text":"Complete Markdown paragraph or section","scene_ids":[],"cue_ids":[]}. '
                "For every paragraph, table, and graph, cite at least one supporting scene_id or cue_id."
            )
        else:
            instructions += (
                "\n전편도 document_markdown 대신 blocks 배열을 사용하세요. 각 항목은 "
                '{"text":"완결된 Markdown 문단이나 절","scene_ids":[],"cue_ids":[]}입니다. '
                "각 문단·표·그래프마다 실제로 뒷받침하는 장면 또는 대사 ID를 하나 이상 적으세요."
            )
    if role == "audit":
        if en:
            instructions += (
                "\nPrior evidence ledger\n" + compact(ledger) + "\nIndependent draft\n" + compact(draft)
            )
        else:
            instructions += (
                "\n사전 근거 목록\n" + compact(ledger) + "\n독립 초안\n" + compact(draft)
            )
    if related:
        label = "\nAdditional out-of-window evidence\n" if en else "\n구간 밖 조회 근거\n"
        instructions += label + compact(related)
    # The evidence comes first and is identical for every role of a window, so
    # the draft and audit requests can read it from the provider's cache.
    data_heading = "\nLocal extracted text\n" if en else "\n로컬 추출 텍스트\n"
    return preface_prompt(output_language) + data_heading + evidence + CACHE_BREAK + instructions


def choose(
    source,
    start,
    stop,
    overlap,
    budget,
    part,
    routes=("g2", "k"),
    *,
    tag_hint="",
    output_language="ko",
):
    left = max(0, start - overlap)
    data = bounds_data(source, left, stop)
    for route in routes:
        window = Window(start, stop, left, route, part)
        encoded = representation(data, route, output_language=output_language)
        core = owners(data, window)
        if all(
            budget.fits(
                make_prompt(
                    role,
                    encoded,
                    window,
                    core,
                    {},
                    {},
                    tag_hint=tag_hint,
                    output_language=output_language,
                ),
                budget.audit_margin if role == "audit" else 0,
            )
            for role in ("ledger", "draft", "audit")
        ):
            return window
    return None


def boundary(source, start, target):
    ends = [
        c["end"] for c in source["cues"] if max(start, target - 20) < c["end"] <= target
    ]
    return max(ends, default=target)


def evidence_times(source):
    return sorted(
        {cue["t"] for cue in source["cues"]}
        | {scene["time_seconds"] for scene in source["scenes"]}
    )


def fit_overlap(source, core, overlap, budget, *, tag_hint, output_language="ko"):
    """Use the requested lookback when it fits, then add back what fits."""
    earliest = max(0, core.start - overlap)
    if earliest == core.start:
        return core
    window = choose(
        source,
        core.start,
        core.stop,
        core.start - earliest,
        budget,
        True,
        tag_hint=tag_hint,
        output_language=output_language,
    )
    if window:
        return window
    best = core
    while best.read_start - earliest > 1:
        middle = (earliest + best.read_start) / 2
        window = choose(
            source,
            core.start,
            core.stop,
            core.start - middle,
            budget,
            True,
            tag_hint=tag_hint,
            output_language=output_language,
        )
        if window:
            best = window
        else:
            earliest = middle
    return best


def split(source, start, stop, overlap, budget, *, tag_hint="", output_language="ko"):
    result = []
    times = evidence_times(source)
    while start < stop:
        limit = min(start + 1500, stop)
        end = limit if limit == stop else boundary(source, start, limit)
        core = choose(
            source, start, end, 0, budget, True, tag_hint=tag_hint, output_language=output_language
        )
        if core is None:
            # An end at the next ownership time includes the first record(s).
            # Distinct records can be less than one second apart.
            low = bisect_left(times, start) + 1
            high = bisect_left(times, end)
            while low < high:
                middle = (low + high) // 2
                window = choose(
                    source,
                    start,
                    times[middle],
                    0,
                    budget,
                    True,
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
                if window:
                    core = window
                    low = middle + 1
                else:
                    high = middle
            if core is None:
                raise InputLimit(f"{start:g}초의 최소 중심 구간도 예산을 넘습니다")
        result.append(
            fit_overlap(
                source, core, overlap, budget, tag_hint=tag_hint, output_language=output_language
            )
        )
        start = core.stop
    return result


# Videos of 30 minutes or longer always split into <=25-minute windows even when
# a provider offers a large context window (e.g. Codex 872K), preventing severe
# whole-video output compression and scene_use bloat in a single pass.
MAX_WHOLE_SECONDS = 1800


def plan(source, duration, overlap, budget, *, tag_hint="", output_language="ko"):
    if overlap not in (180, 240, 300):
        raise ValueError("겹침은 3, 4, 5분 중 하나입니다")
    if duration >= MAX_WHOLE_SECONDS:
        return split(
            source, 0, duration, overlap, budget, tag_hint=tag_hint, output_language=output_language
        )
    if duration <= 1200:
        routes = ("g2", "k")
    else:
        # 20-30 min: measure K as a viable full-length alternative when G2 does not fit.
        alternate = choose(
            source,
            0,
            duration,
            0,
            budget,
            False,
            ("k",),
            tag_hint=tag_hint,
            output_language=output_language,
        )
        return (
            [window]
            if (
                window := choose(
                    source,
                    0,
                    duration,
                    0,
                    budget,
                    False,
                    ("g2",),
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
                or alternate
            )
            else split(
                source,
                0,
                duration,
                overlap,
                budget,
                tag_hint=tag_hint,
                output_language=output_language,
            )
        )
    whole = choose(
        source,
        0,
        duration,
        0,
        budget,
        False,
        routes,
        tag_hint=tag_hint,
        output_language=output_language,
    )
    return (
        [whole]
        if whole
        else split(
            source, 0, duration, overlap, budget, tag_hint=tag_hint, output_language=output_language
        )
    )


def related_evidence(source, window, requests, in_context=None):
    """Return at most eight complete evidence records, ordered deterministically."""

    def norm(value):
        return unicodedata.normalize("NFKC", value).casefold()

    read = bounds_data(source, window.read_start, window.stop)
    read_cues = {c["cue_id"] for c in read["cues"]}
    cues = [c for c in source["cues"] if c["cue_id"] not in read_cues]
    scenes = [
        s
        for s in source["scenes"]
        if not window.read_start <= s["time_seconds"] < window.stop
    ]
    records = [("cue", c["cue_id"], c["t"], c) for c in cues]
    records += [("scene", s["scene_id"], s["time_seconds"], s) for s in scenes]
    chosen, missing, size = [], [], 0
    for request in requests[:4]:
        terms = [
            norm(t.strip()) for t in request.get("terms", [])[:4] if len(t.strip()) >= 2
        ]
        explicit = {
            "cue": set(request.get("cue_ids", [])),
            "scene": set(request.get("scene_ids", [])),
        }
        matches = []
        for kind, key, time, row in records:
            text = norm(compact(row))
            hits = sum(t in text for t in terms)
            if key in explicit[kind] or (terms and hits == len(terms)):
                polarity = bool(re.search("정정|취소|수정|예외|오류", text))
                matches.append(
                    (
                        key not in explicit[kind],
                        not polarity,
                        abs(window.start - time),
                        str(key),
                        kind,
                        row,
                    )
                )
        answered = False
        for _, _, _, _, kind, row in sorted(matches, key=lambda it: it[:4])[:2]:
            entry = {"kind": kind, "row": row}
            if entry in chosen:
                answered = True
                continue
            length = len(compact(entry))
            if len(chosen) >= 8 or size + length > 24_000:
                continue
            chosen.append(entry)
            answered = True
            size += length
        if not answered:
            available = {}
            for kind, field, rows in (
                ("cue", "cue_id", read["cues"]),
                ("scene", "scene_id", read["scenes"]),
            ):
                ids = [
                    r[field]
                    for r in rows
                    if r[field] in explicit[kind]
                    or (terms and all(t in norm(compact(r)) for t in terms))
                ]
                if ids:
                    available[field + "s"] = ids[:4]
            if available:
                if in_context is not None:
                    in_context.append({"request": request, **available})
            else:
                missing.append(request)
    return chosen, missing
