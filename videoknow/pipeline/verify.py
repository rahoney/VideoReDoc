"""Local post-synthesis verification of numbers, units, conditions, periods, and terms."""

from __future__ import annotations

import re
import unicodedata
from calendar import monthrange
from dataclasses import dataclass, replace
from decimal import Decimal
from difflib import SequenceMatcher

from ..facts import numeric as facts_numeric
from ..facts import text as facts_text
from ..storage import digest

_UNITS = (
    "조원", "억원", "만원", "천원", "원",
    "퍼센트 포인트", "퍼센트포인트", "%포인트", "%p", "%", "주", "달러", "dollars", "dollar", "USD", "KRW",
    "개월", "시간", "년", "월", "일", "분", "초",
    "GB", "MB", "KB", "ms", "fps", "px", "배", "건", "개",
)
_SCALABLE_UNITS = ("원", "달러", "USD", "KRW", "주", "건", "개")
_SCALABLE_UNIT_ALT = "|".join(re.escape(u) for u in _SCALABLE_UNITS)
_KO_SCALE = {"조": 12, "억": 8, "만": 4, "천": 3}
_EN_SCALE = {"thousand": 3, "million": 6, "billion": 9}
_PREFIX_CURRENCIES = {"$": "달러", "₩": "원"}
_UNIT_ALT = "|".join(re.escape(u) for u in _UNITS)
_UNIT_LOWS = frozenset(u.lower() for u in _UNITS)
_KO_NUM_PART_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*([조억만천])?")
_COMPOUND_KO_RE = re.compile(
    rf"(?<![0-9A-Za-z_.:/$₩])(>=|<=|>|<)?\s*([+\-▲▼]?)\s*"
    rf"(\d[\d,]*(?:\.\d+)?\s*[조억만천](?:\s+\d[\d,]*(?:\.\d+)?\s*[조억만천]?)*)"
    rf"\s*({_SCALABLE_UNIT_ALT})(?![A-Za-z\d_%/:]|\.[A-Za-z\d])"
    r"\s*(이상|초과|이하|미만)?(?![A-Za-z\d_%/:]|\.[A-Za-z\d])",
    re.IGNORECASE,
)
_QTY_RE = re.compile(
    rf"(?<![0-9A-Za-z_.:/$₩])(>=|<=|>|<)?\s*([$₩])?\s*([+\-▲▼]?)\s*([$₩])?\s*(\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d+)?)(?![.\d]|[eE][+-]?\d)"
    r"(?:\s+(thousand|million|billion)(?![A-Za-z\d_]))?"
    rf"\s*(?:({_UNIT_ALT})(?![A-Za-z\d_%/])|((?:{_UNIT_ALT})/[^\s,;()\[\]]+|%[A-Za-z][A-Za-z\d]*))?"
    r"\s*(이상|초과|이하|미만)?(?![A-Za-z\d_%/:]|\.[A-Za-z\d])",
    re.IGNORECASE,
)
_RANGE_JOIN_RE = re.compile(r"(?:[~∼〜-]|부터|내지)")
_RANGE_LABELED_JOIN_RE = re.compile(r"(?:에서|와|과)")
_RANGE_END_RE = re.compile(r"\s*(?:사이|범위|까지)")
_HEADER_UNIT_RE = re.compile(
    rf"(?:\(\s*({_UNIT_ALT})\s*\)|\[\s*({_UNIT_ALT})\s*\]|단위\s*[:=]\s*({_UNIT_ALT})(?![\w%/])|/\s*({_UNIT_ALT})(?:\s|$))",
    re.IGNORECASE,
)
_RATE_SUFFIX_RE = re.compile(r"%(?:p|포인트)?$", re.IGNORECASE)
_PERIOD_RE = re.compile(
    r"(?:"
    r"(?<!\d)(?P<y1>(?:19|20)\d{2}|\d{2})[./-](?P<m1>0?[1-9]|1[0-2])[./-](?P<d1>0?[1-9]|[12]\d|3[01])(?!\d)"
    r"|(?<!\d)(?P<y2>(?:19|20)\d{2}|\d{2})년\s*(?P<m2>1[0-2]|0?[1-9])월\s*(?P<d2>3[01]|[12]\d|0?[1-9])일"
    r"|(?<!\d)(?:(?P<y3a>(?:19|20)\d{2}|\d{2})년|(?P<y3b>(?:19|20)\d{2}))\s*(?P<q3>[1-4])분기"
    r"|(?<!\d)(?P<y4>(?:19|20)\d{2})[-.\s]?[Qq](?P<q4>[1-4])\b"
    r"|(?<!\d)(?P<q5>[1-4])[Qq](?P<y5>(?:19|20)\d{2}|\d{2})\b"
    r"|\b[Qq](?P<q6>[1-4])[-.\s]?(?P<y6>(?:19|20)\d{2})\b"
    r"|(?<!\d)(?:(?P<y7a>(?:19|20)\d{2}|\d{2})년|(?P<y7b>(?:19|20)\d{2}))\s*(?P<h7>상반기|하반기)"
    r"|(?<!\d)(?P<y8>(?:19|20)\d{2})[-.\s]?(?:[Hh](?P<h8a>[12])|(?P<h8b>[12])[Hh])\b"
    r"|(?<!\d)(?P<y9>(?:19|20)\d{2}|\d{2})년\s*(?P<m9>1[0-2]|0?[1-9])월"
    r"|(?<!\d)(?P<y10>(?:19|20)\d{2})(?:[/-](?P<m10a>0?[1-9]|1[0-2])|\.(?P<m10b>0[1-9]|1[0-2]))(?![./\d%배원달러-])"
    r"|(?<!\d)(?P<m11>1[0-2]|0?[1-9])월\s*(?P<d11>3[01]|[12]\d|0?[1-9])일"
    r"|(?<!\d)(?P<y12>(?:19|20)\d{2})년"
    r"|(?<!\d)(?P<q13>[1-4])분기"
    r"|\b(?:[Qq](?P<q14a>[1-4])|(?P<q14b>[1-4])[Qq])\b"
    r"|(?P<h15>상반기|하반기)"
    r"|(?<!\d)(?P<dur>\d+\s*(?:개월|년|주일))"
    r"|(?<![개\d])(?P<m16>1[0-2]|0?[1-9])월(?!\s*\d)"
    r")"
)
_DAY_COORDINATE_RE = re.compile(r"([0-9]{1,2})\s*일")
_NUMERIC_DAY_RE = re.compile(r"([0-9]{1,2})")
_DATE_AXIS_RE = re.compile(r"(?:일자|날짜|기준일|거래일)(?:\s*\([^)]*\))?")
_DURATION_AXIS_RE = re.compile(r"소요|경과|기간|간격|지속")
_RELATIVE_TIME_RE = re.compile(
    r"(?<!\w)(?P<time>현재|지금|요즘|최근|오늘|어제|내일|올해|작년|재작년|내년|전날|다음날|"
    r"전일|당일|익일|전월|익월|전년|당시|이후|이전|직전|직후|"
    r"(?:지난|다음|이번|이전|직전)\s*(?:날|주|달|월|분기|반기|연도|해))"
    r"(?:부터는|까지는|에는|에도|로는|부터|까지|으로|은|는|의|도|에)?(?!\w)"
)
_RELATIVE_TIME_ALIASES = {
    "지금": "현재", "전년": "작년", "지난해": "작년", "다음해": "내년",
    "이번해": "올해", "전월": "지난달", "지난월": "지난달", "익월": "다음달",
    "당일": "오늘", "전일": "어제", "전날": "어제", "익일": "내일", "다음날": "내일",
}
_BASELINE_SEPARATOR_RE = re.compile(r"(?<!\w)(?:대비(?:해|하여)?|비해|비교하면|비교해|비교하여)(?!\w)")
_CLAUSE_SPLIT_RE = re.compile(
    r"(?:\n+|[.!?](?:\s+|$)|;\s*|,\s+|"
    r"(?P<joined>(?<=\S)(?:(?P<past>이었|였|했|됐|되었)(?:고|으며)|이고|이며|인데|지만|으나)\s+)|"
    r"(?:\s+)(?:반면|한편|그리고|그러나|하지만)\s+)"
)
_AFTER_CONJ_RE = re.compile(
    r"(?:^|\s)(?:와|과|및|그리고|반면|한편)(?:\s|$)|(?:와|과)\s+"
)
_CORRECTION_RE = re.compile(r"정정|아니라|정확히는|다시\s*말|오타|오기")
_DENIED_VALUE_RE = re.compile(
    r"^\s*(?:(?:이|가|은|는)\s*)?"
    r"(?:아닙니다|아니다|아니라|아니고|아닌|아니었\w*|아니$)"
    r"|^\s*(?:(?:을|를)\s*)?(?:기록|측정|관측|기록되|측정되|관측되)\s*하지\s*않\w*"
)
_NON_OBSERVED_VALUE = r"예상|예측|추정|전망|가정|목표|계획"
_QUALIFIER_TAG = rf"(?:\(\s*(?:{_NON_OBSERVED_VALUE})(?:치|값)?\s*\)|\[\s*(?:{_NON_OBSERVED_VALUE})(?:치|값)?\s*\])"
_QUALIFIER_TAG_BEFORE_RE = re.compile(rf"{_QUALIFIER_TAG}(?:은|는|이|가)?\s*[:=]?\s*$")
_QUALIFIER_TAG_AFTER_RE = re.compile(rf"^\s*{_QUALIFIER_TAG}")
_UNCONFIRMED_VALUE_BEFORE_RE = re.compile(
    rf"(?<!\w)(?:{_NON_OBSERVED_VALUE})(?:치|값)?"
    r"(?:(?:은|는|이|가)?|\s+[\w·-]+(?:\s+[\w·-]+)*[은는이가]?)\s*[:=]?\s*$"
)
_OBSERVED_CONTEXT_RE = re.compile(r"\b(?:대비|비교|실제(?:로|의)?|실측(?:치|값)?|관측(?:치|값)|측정(?:치|값)|결과)\b")
_UNCONFIRMED_VALUE_AFTER_RE = re.compile(
    r"^\s*(?:(?:으로|로|라고|이라고|라|이라|일|가|이|을|를)\s*)?"
    r"(?:(?:(?:기록|측정|관측|도달)할\s*)?(?:것으로\s*)?"
    rf"(?:{_NON_OBSERVED_VALUE})\w*|수(?:도)?\s*있\w*|가능성이?\s*있\w*|경우)"
)
_QUESTION_VALUE_AFTER_RE = re.compile(r"^\s*(?:입니까|인가요|인가|일까요|일까|맞습니까|맞나요)\s*\??$")
_CHANGE_FROM_RE = re.compile(r"\s*에서\s*")
_CHANGE_TO_RE = re.compile(
    r"\s*(?:으로|로)\s*(?:(?P<completed>늘었|줄었|올랐|내렸|떨어졌)(?:습니다|다)?|"
    r"증가|감소|상승|하락|개선|악화|변경|변화|전환|올라|내려|높아|낮아|늘어|줄어|떨어져)"
)
_PAST_CHANGE_RE = re.compile(r"\s*(?:했|됐|되었|갔|졌|났)(?:습니다|다|고|으며)?(?=\s|[?!.,]|$)")
_CHANGE_END_RE = re.compile(r"(?=\s|[?!.,]|$)")
_INDEX_COL_RE = re.compile(r"^(?:#|no\.?|번호|순번|구분|단계|index)$", re.IGNORECASE)
_CODE_TOKEN_RE = re.compile(r"(?:--[a-zA-Z0-9][a-zA-Z0-9_-]*|[A-Za-z][A-Za-z0-9_.-]*[A-Za-z0-9_-])")
_KO_TERM_RE = re.compile(r"[가-힣]{3,8}")
_TOKEN_RE = re.compile(r"[가-힣A-Za-z](?:[가-힣A-Za-z0-9_.-]*[가-힣A-Za-z0-9])?")
_COMPARISON_NAME = r"[가-힣A-Za-z][가-힣A-Za-z0-9_.-]+?"
_COMPARISON_REFERENCE_RE = re.compile(
    rf"(?<![가-힣A-Za-z0-9])(?:{_COMPARISON_NAME}(?:[와과]\s+|,\s*|\s+(?:및|또는|그리고)\s+))*"
    rf"{_COMPARISON_NAME}"
    r"(?:\s*보다(?:는|도)?|에(?:는)?\s+비(?:해|하면|하여)|"
    r"[와과]\s+비교(?:하면|해|하여|할\s+때)|\s+대비(?:해|하여)?)"
    r"(?![가-힣A-Za-z0-9])"
)
_COMPARISON_PREDICATE_RE = re.compile(
    r"(?:더|덜|훨씬|상대적으로|큰|작은|"
    r"(?:높|낮|많|적|같|좋|작)(?:은|고|다|습니다|았(?:다|습니다|고))|"
    r"(?:컸|달랐|앞섰|뒤처졌)(?:다|습니다|고))"
)
_SUBJECT_PARTICLE_RE = re.compile(r"(?:[가-힣A-Za-z0-9_.-]{2,}|[a-z])(?:의|은|는|이|가)")
_KO_PARTICLE_SUFFIX_RE = re.compile(
    r"(?:에서는|에서의|으로는|에서도|에게는|에게도|부터는|까지는|이라고|이라는|이라면|"
    r"입니다|이었다|이었|였다|이고|이며|인데|이나|부터|까지|에서|으로|에게|에는|에도|"
    r"과는|와는|처럼|보다|마저|조차|밖에|뿐|이다|은|는|이|가|을|를|의|에|로|와|과|도|만)"
)
_KO_INFLECTION_SUFFIX_RE = re.compile(rf"(?:님|씨|들)?(?:{_KO_PARTICLE_SUFFIX_RE.pattern})?")
_DOC_SAFE_PARTICLE_RE = re.compile(
    r"(?:에서는|에서의|으로는|에서도|부터는|까지는|입니다|이다|였다|이고|이며|"
    r"에서|으로|부터|까지|과는|와는|은|는|을|를|의)$"
)
_SHARE_QUAL_AFTER_RE = re.compile(
    rf"^(?:\(\s*(?:우|우선주|보통주|\d*우[a-z]?)\s*\)|\s+(?:우선주|구형우선주|신형우선주|\d*우[a-z]?)(?:{_KO_PARTICLE_SUFFIX_RE.pattern})?(?![가-힣A-Za-z0-9]))",
    re.IGNORECASE,
)
_SHARE_QUAL_TERM_RE = re.compile(r"(?:우선주|보통주|\d*우[a-z]?)$", re.IGNORECASE)
_PAREN_PREF_RE = re.compile(r"([가-힣A-Za-z0-9]+)\(\s*(우|\d*우[a-z]?)\s*\)", re.IGNORECASE)
_GENERIC_SUBJECT_TERMS = frozenset({
    "확인", "결과", "내용", "항목", "기준", "대상", "예시", "설정", "기본", "기본값",
    "실제", "단계", "방식", "범위", "조건", "의미", "이름", "조회", "입력", "출력",
    "화면", "대사", "추가", "변경", "수정", "등록", "요청", "처리", "접속", "권장",
    "구분", "비교", "상태", "작업", "실행", "설명", "판단", "관측", "정정", "정도",
    "수준", "약간", "대비", "당시", "경우", "이상", "이하", "초과", "미만", "아니라",
    "정확히", "다시", "다음", "기준일", "현재", "과거", "전체", "합계", "평균", "최대", "최소",
    "입니다", "이다", "였다", "합니다", "됩니다", "있습니다", "없습니다", "나옵니다",
    "단위", "수치", "금액", "비율",
})
_PERIOD_SCOPE_WORDS = frozenset({
    "주간", "월간", "연간", "일간",
    "일별", "주별", "월별", "분기별", "반기별", "연도별", "연간별", "연별", "기간별",
})
_TITLE_SCOPE_WORDS = _PERIOD_SCOPE_WORDS | frozenset({
    "추이", "추세", "현황", "통계", "요약", "상세", "도표", "그래프", "차트", "기록", "실적",
    "측정", "실측", "계측", "집계",
})

_COMP_MAP = {
    "이상": ">=",
    ">=": ">=",
    "초과": ">",
    ">": ">",
    "이하": "<=",
    "<=": "<=",
    "미만": "<",
    "<": "<",
}
_UNIT_NORM = {
    "$": "달러",
    "dollar": "달러",
    "dollars": "달러",
    "usd": "달러",
    "₩": "원",
    "krw": "원",
    "%p": "%p",
    "%포인트": "%p",
    "퍼센트포인트": "%p",
    "퍼센트 포인트": "%p",
    "gb": "GB",
    "mb": "MB",
    "kb": "KB",
    "ms": "ms",
    "fps": "fps",
    "px": "px",
}
_WON_SCALE = {"천원": 3, "만원": 4, "억원": 8, "조원": 12}


def _norm_unit(unit):
    if not unit or unit == "unknown":
        return None
    return _UNIT_NORM.get(unit.lower(), unit)


def _normalized_quantity(number, unit):
    original = _decimal_text(number)
    if unit in _WON_SCALE:
        sign, digits, exponent = number.as_tuple()
        number = Decimal((sign, digits, int(exponent) + _WON_SCALE[unit]))
        canonical_unit = "원"
    else:
        canonical_unit = unit
    value = _decimal_text(number)
    return {
        "value": value, "abs_value": value.lstrip("-"), "unit": canonical_unit,
        "original_value": original, "original_unit": unit,
    }


def _norm_comp(prefix, suffix):
    raw = suffix or prefix
    return _COMP_MAP.get(raw) if raw else None


@dataclass(frozen=True)
class _Period:
    kind: str  # "calendar" or "duration"
    year: int | None = None
    half: int | None = None
    quarter: int | None = None
    month: int | None = None
    day: int | None = None
    duration: str | None = None
    label: str = ""

    def granularity(self):
        if self.kind != "calendar":
            return "duration"
        if self.day is not None:
            return "day"
        if self.month is not None:
            return "month"
        if self.quarter is not None:
            return "quarter"
        if self.half is not None:
            return "half"
        if self.year is not None:
            return "year"
        return None


def _norm_year(raw):
    val = int(raw)
    return 2000 + val if len(raw) == 2 else val


def _format_calendar_label(year, half, quarter, month, day):
    if year is not None and month is not None and day is not None:
        return f"{year:04d}-{month:02d}-{day:02d}"
    if year is not None and month is not None:
        return f"{year:04d}-{month:02d}"
    if year is not None and quarter is not None:
        return f"{year:04d}년 {quarter}분기"
    if year is not None and half is not None:
        return f"{year:04d}년 {'상반기' if half == 1 else '하반기'}"
    if month is not None and day is not None:
        return f"{month}월 {day}일"
    if day is not None:
        return f"{year:04d}년 {day}일" if year is not None else f"{day}일"
    if year is not None:
        return f"{year:04d}년"
    if quarter is not None:
        return f"{quarter}분기"
    if half is not None:
        return "상반기" if half == 1 else "하반기"
    if month is not None:
        return f"{month}월"
    return ""


def _parse_period_match(match):
    g = match.groupdict()
    if g["y1"]:
        y, m, d = _norm_year(g["y1"]), int(g["m1"]), int(g["d1"])
        return _Period("calendar", year=y, month=m, day=d, label=_format_calendar_label(y, None, None, m, d))
    if g["y2"]:
        y, m, d = _norm_year(g["y2"]), int(g["m2"]), int(g["d2"])
        return _Period("calendar", year=y, month=m, day=d, label=_format_calendar_label(y, None, None, m, d))
    if g["q3"]:
        y = _norm_year(g["y3a"] or g["y3b"])
        q = int(g["q3"])
        return _Period("calendar", year=y, quarter=q, label=_format_calendar_label(y, None, q, None, None))
    if g["q4"]:
        y, q = _norm_year(g["y4"]), int(g["q4"])
        return _Period("calendar", year=y, quarter=q, label=_format_calendar_label(y, None, q, None, None))
    if g["q5"]:
        y, q = _norm_year(g["y5"]), int(g["q5"])
        return _Period("calendar", year=y, quarter=q, label=_format_calendar_label(y, None, q, None, None))
    if g["q6"]:
        y, q = _norm_year(g["y6"]), int(g["q6"])
        return _Period("calendar", year=y, quarter=q, label=_format_calendar_label(y, None, q, None, None))
    if g["h7"]:
        y = _norm_year(g["y7a"] or g["y7b"])
        h = 1 if g["h7"] == "상반기" else 2
        return _Period("calendar", year=y, half=h, label=_format_calendar_label(y, h, None, None, None))
    if g["y8"]:
        y = _norm_year(g["y8"])
        h = int(g["h8a"] or g["h8b"])
        return _Period("calendar", year=y, half=h, label=_format_calendar_label(y, h, None, None, None))
    if g["y9"]:
        y, m = _norm_year(g["y9"]), int(g["m9"])
        return _Period("calendar", year=y, month=m, label=_format_calendar_label(y, None, None, m, None))
    if g["y10"]:
        y, m = _norm_year(g["y10"]), int(g["m10a"] or g["m10b"])
        return _Period("calendar", year=y, month=m, label=_format_calendar_label(y, None, None, m, None))
    if g["m11"]:
        m, d = int(g["m11"]), int(g["d11"])
        return _Period("calendar", month=m, day=d, label=_format_calendar_label(None, None, None, m, d))
    if g["y12"]:
        y = _norm_year(g["y12"])
        return _Period("calendar", year=y, label=_format_calendar_label(y, None, None, None, None))
    if g["q13"]:
        q = int(g["q13"])
        return _Period("calendar", quarter=q, label=_format_calendar_label(None, None, q, None, None))
    if g["q14a"] or g["q14b"]:
        q = int(g["q14a"] or g["q14b"])
        return _Period("calendar", quarter=q, label=_format_calendar_label(None, None, q, None, None))
    if g["h15"]:
        h = 1 if g["h15"] == "상반기" else 2
        return _Period("calendar", half=h, label=_format_calendar_label(None, h, None, None, None))
    if g["dur"]:
        dur = re.sub(r"\s+", "", g["dur"])
        return _Period("duration", duration=dur, label=dur)
    if g["m16"]:
        m = int(g["m16"])
        return _Period("calendar", month=m, label=_format_calendar_label(None, None, None, m, None))
    raw = re.sub(r"\s+", "", match.group(0))
    return _Period("duration", duration=raw, label=raw)


def _norm_term(s):
    return unicodedata.normalize("NFKC", s).casefold().strip()


def _is_short_identifier(token):
    return len(token) == 1 and "a" <= token <= "z"


def _is_identity_token(token):
    return (len(token) >= 2 or _is_short_identifier(token)) and token not in _UNIT_LOWS


def _strip_doc_particle(token):
    if _is_short_identifier(token[:1]) and _KO_PARTICLE_SUFFIX_RE.fullmatch(token[1:]):
        return token[:1]
    if len(token) >= 3 and re.search(r"[가-힣]$", token):
        stripped = _DOC_SAFE_PARTICLE_RE.sub("", token)
        if len(stripped) >= 2:
            return stripped
    return token


def _is_generic_token(token):
    if token in _GENERIC_SUBJECT_TERMS or token in _UNIT_LOWS:
        return True
    if len(token) >= 3 and re.search(r"[가-힣]$", token):
        m = _KO_PARTICLE_SUFFIX_RE.search(token)
        if m and m.end() == len(token) and m.start() >= 2:
            stem = token[: m.start()]
            if stem in _GENERIC_SUBJECT_TERMS or stem in _UNIT_LOWS:
                return True
    return False


def _tokenize_norm(text_norm):
    if not text_norm:
        return []
    masked = _PERIOD_RE.sub(lambda m: " " * len(m.group(0)), text_norm)
    tokens = []
    for match in _TOKEN_RE.finditer(masked):
        tok = match.group(0)
        if not _is_identity_token(tok):
            continue
        tokens.append((tok, match.start(), match.end()))
    return tokens


def _token_matches_term(ev_token, term):
    if ev_token == term:
        return True
    if ev_token.startswith(term):
        suffix = ev_token[len(term):]
        if _KO_PARTICLE_SUFFIX_RE.fullmatch(suffix):
            return True
    return False


def _evidence_tokens(text_norm):
    tokens = _tokenize_norm(text_norm)
    references = list(_COMPARISON_REFERENCE_RE.finditer(text_norm))
    if not references:
        return tokens
    # A comparison reference and its predicate do not establish a different subject.
    return [
        (token, start, end) for token, start, end in tokens
        if not any(start < ref.end() and end > ref.start() for ref in references)
        and not _COMPARISON_PREDICATE_RE.fullmatch(token)
    ]


def _has_share_qual(terms):
    return any(_SHARE_QUAL_TERM_RE.search(t) for t in terms)


def _compile_subject(subject_terms):
    key = tuple(subject_terms)
    return (
        key,
        any(_is_short_identifier(term) for term in key),
        _has_share_qual(key),
        "".join(key),
    )


def _matches_subject_compiled(text_norm, tokens, entry):
    subject_terms, has_short, allow_share_qual, collapsed = entry
    if not subject_terms or not tokens:
        return False
    if has_short:
        return _matches_term_group(tokens, subject_terms)

    def token_ok(term):
        for tok, _, end in tokens:
            if not _token_matches_term(tok, term):
                continue
            if not allow_share_qual and _SHARE_QUAL_AFTER_RE.match(text_norm[end:]):
                continue
            return True
        return False

    if len(subject_terms) == 1:
        return token_ok(subject_terms[0])
    if all(token_ok(term) for term in subject_terms):
        return True
    return token_ok(collapsed)


def _matches_subject(text_norm, tokens, subject_terms):
    """Match a subject by token identity (allowing Korean particles, rejecting different suffixes)."""
    if not subject_terms or not tokens:
        return False
    return _matches_subject_compiled(text_norm, tokens, _compile_subject(subject_terms))


class _SubjectIndex:
    """Prefix index + per-table token-list cache for exact competing-subject matching."""

    def __init__(self, subject_groups):
        self._by_p2: dict[str, list[tuple[tuple[str, ...], bool, bool, str]]] = {}
        self._by_p1: dict[str, list[tuple[tuple[str, ...], bool, bool, str]]] = {}
        self._cache: dict[int, frozenset[tuple[str, ...]]] = {}
        seen = set()
        for group in subject_groups:
            if not group:
                continue
            key = tuple(group)
            if key in seen:
                continue
            seen.add(key)
            entry = _compile_subject(key)
            first = key[0]
            if len(first) == 1:
                self._by_p1.setdefault(first, []).append(entry)
            else:
                self._by_p2.setdefault(first[:2], []).append(entry)

    def _matched_keys(self, text_norm, tokens):
        tid = id(tokens)
        cached = self._cache.get(tid)
        if cached is not None:
            return cached
        matched = set()
        for tok, _, _ in tokens:
            for bucket in (
                self._by_p2.get(tok[:2]) if len(tok) >= 2 else None,
                self._by_p1.get(tok[:1]) if self._by_p1 else None,
            ):
                if not bucket:
                    continue
                for entry in bucket:
                    key = entry[0]
                    if key not in matched and _matches_subject_compiled(text_norm, tokens, entry):
                        matched.add(key)
        res = frozenset(matched)
        self._cache[tid] = res
        return res

    def matches_other(self, text_norm, tokens, excluded_key):
        if not tokens or (not self._by_p2 and not self._by_p1):
            return False
        matched = self._matched_keys(text_norm, tokens)
        return bool(matched) and (len(matched) > 1 or excluded_key not in matched)


def _norm_entity_text(s):
    return _PAREN_PREF_RE.sub(r"\1\2", _norm_term(facts_text(s)))


def _matches_term_group(tokens, group):
    if not group or not tokens:
        return False
    collapsed = "".join(group)
    if any(_token_matches_term(tok, collapsed) for tok, _, _ in tokens):
        return True
    width = len(group)
    return any(
        all(_token_matches_term(tok, term) for (tok, _, _), term in zip(tokens[i:i + width], group))
        for i in range(len(tokens) - width + 1)
    )


def _matches_metric(tokens, metric_groups):
    return any(_matches_term_group(tokens, g) for g in metric_groups)


def _is_partial_metric_only(tokens, metric_groups):
    """True when evidence matches only a subset of a compound metric (e.g. '성장률' without '매출')."""
    if not metric_groups or not tokens or _matches_metric(tokens, metric_groups):
        return False
    return any(
        len(g) > 1 and any(_token_matches_term(tok, m) for tok, _, _ in tokens for m in g)
        for g in metric_groups
    )


def _matches_any_subject(text_norm, tokens, subject_groups):
    return any(_matches_subject(text_norm, tokens, group) for group in subject_groups)


def extract_header_unit(header):
    """Extract an explicit unit declared in a table column header or graph axis label."""
    cleaned = facts_text(header)
    if not cleaned:
        return None
    match = _HEADER_UNIT_RE.search(cleaned)
    if match:
        unit = next((g for g in match.groups() if g), None)
        return _norm_unit(unit)
    return None


def _scale_decimal(number, exponent_delta):
    sign, digits, exponent = number.as_tuple()
    return Decimal((sign, digits, int(exponent) + exponent_delta))


def _extract_compound_ko_quantities(masked):
    """Extract scaled/compound Korean amounts (e.g. '114만 7,607달러', '230만 달러', '10억 원')."""
    results = []
    chars = list(masked)
    for match in _COMPOUND_KO_RE.finditer(masked):
        prefix, sign, body, unit_raw, suffix = match.groups()
        parts = list(_KO_NUM_PART_RE.finditer(body))
        if not parts:
            continue
        prev_exp = 99
        total = Decimal(0)
        valid = True
        parsed_parts = []
        for part in parts:
            num_str, scale_char = part.groups()
            parsed, _, _ = facts_numeric(num_str)
            if parsed is None:
                valid = False
                break
            exp = _KO_SCALE[scale_char] if scale_char else 0
            if exp >= prev_exp:
                valid = False
                break
            prev_exp = exp
            val = Decimal(num_str.replace(",", ""))
            total += _scale_decimal(val, exp) if exp else val
            parsed_parts.append((val, scale_char))
        if not valid:
            continue
        if sign in ("-", "▼"):
            total = -total
        canonical_unit = _norm_unit(unit_raw)
        if len(parsed_parts) == 1 and parsed_parts[0][1]:
            base_num = -parsed_parts[0][0] if sign in ("-", "▼") else parsed_parts[0][0]
            original_val = _decimal_text(base_num)
            original_unit = f"{parsed_parts[0][1]}{canonical_unit}"
        else:
            original_val = _decimal_text(total)
            original_unit = canonical_unit
        value = _decimal_text(total)
        comp = _norm_comp(prefix, suffix)
        results.append({
            "value": value,
            "abs_value": value.lstrip("-"),
            "unit": canonical_unit,
            "original_value": original_val,
            "original_unit": original_unit,
            "raw": match.group(0).strip(),
            "sign": "-" if value.startswith("-") else ("+" if sign in ("+", "▲") else None),
            "unsupported_unit": None,
            "comparator": comp,
            "comparator_raw": suffix or prefix or None,
            "start": match.start(),
            "end": match.end(),
        })
        for idx in range(match.start(), match.end()):
            chars[idx] = " "
    return results, "".join(chars)


def extract_quantities(raw, *, default_unit=None):
    """Extract normalized quantities reusing videoknow.facts.numeric."""
    if type(raw) in (int, float):
        number = Decimal(str(raw))
        if not number.is_finite():
            return []
        unit = _norm_unit(default_unit)
        normalized = _normalized_quantity(number, unit)
        val = normalized["original_value"]
        return [{
            **normalized,
            "raw": f"{val} ({unit})" if unit else val,
            "comparator": None,
        }]
    cleaned = facts_text(raw)
    if not cleaned:
        return []
    masked = _PERIOD_RE.sub(lambda m: " " * len(m.group(0)), cleaned)
    results, masked = _extract_compound_ko_quantities(masked)
    for match in _QTY_RE.finditer(masked):
        prefix, curr_pre, sign, curr_post, num, en_scale, unit, unsupported_unit, suffix = match.groups()
        if curr_pre and curr_post:
            continue
        curr = curr_pre or curr_post
        base_str = f"{sign}{num}"
        if "e" in num.lower():
            if "," in num:
                continue
            exponent = num.lower().partition("e")[2].lstrip("+-").lstrip("0")
            if len(exponent) > 3 or int(exponent or "0") > 400:
                continue
            parsed_unit, parsed_sign = None, sign
        else:
            parsed, parsed_unit, parsed_sign = facts_numeric(base_str)
            if parsed is None:
                continue
        sign_text = "-" if sign in ("-", "▼") else ""
        number = Decimal(sign_text + num.replace(",", ""))
        prefix_unit = _PREFIX_CURRENCIES.get(curr) if curr else None
        suffix_unit = _norm_unit(unit or parsed_unit)
        if prefix_unit and suffix_unit and prefix_unit != suffix_unit:
            unsupported_unit = f"{curr}{unit or parsed_unit}"
        explicit_unit = suffix_unit or prefix_unit
        final_unit = None if unsupported_unit else explicit_unit or _norm_unit(default_unit)
        if en_scale:
            scale_key = en_scale.lower()
            original = _decimal_text(number)
            scaled = _scale_decimal(number, _EN_SCALE[scale_key])
            scaled_text = _decimal_text(scaled)
            normalized = {
                "value": scaled_text,
                "abs_value": scaled_text.lstrip("-"),
                "unit": final_unit,
                "original_value": original,
                "original_unit": f"{scale_key} {final_unit}" if final_unit else scale_key,
            }
        else:
            normalized = _normalized_quantity(number, final_unit)
        comp = _norm_comp(prefix, suffix)
        raw_text = match.group(0).strip()
        if not explicit_unit and final_unit:
            raw_text = f"{raw_text} ({final_unit})"
        results.append({
            **normalized,
            "raw": raw_text,
            "sign": "-" if normalized["value"].startswith("-") else ("+" if parsed_sign in ("+", "▲") else None),
            "unsupported_unit": unsupported_unit,
            "comparator": comp,
            "comparator_raw": suffix or prefix or None,
            "start": match.start(),
            "end": match.end(),
        })
    results.sort(key=lambda item: item["start"])
    return _group_quantity_ranges(cleaned, results)


def _decimal_text(number):
    if number.is_zero():
        return "0"
    fixed = format(number, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def _group_quantity_ranges(text, quantities):
    """Keep both bounds in one piece of evidence so neither reads as an observation."""
    grouped = []
    index = 0
    while index < len(quantities):
        first = quantities[index]
        if index + 1 < len(quantities):
            second = quantities[index + 1]
            between = text[first["end"]:second["start"]].strip()
            second_text = text[second["start"]:second["end"]].lstrip()
            range_end = _RANGE_END_RE.match(text, second["end"])
            if (
                _RANGE_JOIN_RE.fullmatch(between)
                or not between and second_text.startswith("-")
                or range_end and _RANGE_LABELED_JOIN_RE.fullmatch(between)
            ):
                end = range_end.end() if range_end else second["end"]
                units = {qty["unit"] for qty in (first, second) if qty["unit"]}
                grouped.append({
                    **first, "raw": text[first["start"]:end].strip(), "end": end, "range": True,
                    "unit": next(iter(units)) if len(units) == 1 else None,
                })
                index += 2
                continue
        grouped.append(first)
        index += 1
    return grouped


def extract_periods(raw):
    cleaned = facts_text(raw)
    if not cleaned:
        return set()
    return {_parse_period_match(m) for m in _PERIOD_RE.finditer(cleaned)}


def _relative_periods(text):
    return frozenset(
        _RELATIVE_TIME_ALIASES.get(term, term)
        for match in _RELATIVE_TIME_RE.finditer(facts_text(text))
        for term in (re.sub(r"\s+", "", match.group("time")),)
    )


def _document_relative_periods(*scopes):
    for text, periods in scopes:
        if any(period.kind == "calendar" for period in periods):
            return frozenset()
        if relative := _relative_periods(text):
            return relative
    return frozenset()


def _quantity_time_context(text):
    """Separate the period of a comparison baseline from the period of its measured value."""
    for boundary in _BASELINE_SEPARATOR_RE.finditer(text):
        reference, measurement = text[:boundary.start()], text[boundary.end():]
        if (extract_periods(reference) or _relative_periods(reference)) and (
            extract_periods(measurement) or _relative_periods(measurement)
        ):
            return measurement, True
    return text, False


def _axis_periods(raw, axis_name, companion=()):
    """Interpret plain numbers only on an explicitly identified date axis."""
    cleaned = facts_text(raw)
    axis = facts_text(axis_name)
    date_axis = bool(_DATE_AXIS_RE.fullmatch(axis))
    day = _DAY_COORDINATE_RE.fullmatch(cleaned)
    if date_axis and day is None:
        day = _NUMERIC_DAY_RE.fullmatch(cleaned)
    if day and (
        date_axis
        or (not _DURATION_AXIS_RE.search(axis) and any(p.granularity() == "month" for p in companion))
    ):
        value = int(day[1])
        return {_Period("calendar", day=value, label=f"{value}일")}
    return extract_periods(cleaned)


def _extract_terms(*parts, exclude_generic=False):
    terms = []
    for part in parts:
        cleaned = _PAREN_PREF_RE.sub(r"\1\2", _PERIOD_RE.sub(" ", facts_text(part)))
        cleaned = _RELATIVE_TIME_RE.sub(" ", _HEADER_UNIT_RE.sub(" ", cleaned))
        cleaned = _RATE_SUFFIX_RE.sub("", cleaned.rstrip())
        if not cleaned:
            continue
        for token in _TOKEN_RE.findall(cleaned):
            low = _strip_doc_particle(_norm_term(token))
            if not _is_identity_token(low):
                continue
            if exclude_generic and low in _GENERIC_SUBJECT_TERMS:
                continue
            if low not in terms:
                terms.append(low)
    return terms


def _title_subject(title, metric, *, time_coordinate):
    """Use the title's entity when a time coordinate cannot supply one."""
    if not metric:
        return []
    title_terms = [
        term for term in _extract_terms(title, exclude_generic=True)
        if term in metric or term not in _TITLE_SCOPE_WORDS
    ]
    metric_key = "".join(metric)
    for width in range(1, len(title_terms)):
        if "".join(title_terms[-width:]) == metric_key:
            return title_terms[:-width]
        if "".join(title_terms[:width]) == metric_key:
            return title_terms[width:]
    if time_coordinate and len(title_terms) == 1 and title_terms[0] != metric_key:
        return title_terms
    return []


def _coordinate_subject(value):
    terms = _extract_terms(value, exclude_generic=True)
    if terms and _PERIOD_SCOPE_WORDS.issuperset(terms) and extract_periods(value):
        return []
    return terms


def _split_clauses(text):
    cleaned = facts_text(text)
    if not cleaned:
        return []
    references = list(_COMPARISON_REFERENCE_RE.finditer(cleaned))
    start = 0
    joined_to_previous = False
    parts = []
    for boundary in _CLAUSE_SPLIT_RE.finditer(cleaned):
        if any(ref.start() <= boundary.start() < ref.end() for ref in references):
            continue
        stop = boundary.end("past") if boundary.group("past") else boundary.start()
        if cleaned[stop] == "?":
            stop += 1
        if fragment := cleaned[start:stop].strip():
            parts.append((fragment, joined_to_previous))
        start = boundary.end()
        joined_to_previous = bool(boundary.group("joined"))
    if fragment := cleaned[start:].strip():
        parts.append((fragment, joined_to_previous))
    return parts or [(cleaned, False)]


def _quantity_assertion(before, after, raw, *, question=False, unresolved_value=False):
    """Keep explicit denial and uncertainty attached to the quantity they qualify."""
    if denial := _DENIED_VALUE_RE.match(after):
        return "denied", f"{raw}{denial.group().rstrip()}", after[denial.end():]
    if unresolved_value:
        return "unconfirmed", raw, after
    if question or _QUESTION_VALUE_AFTER_RE.fullmatch(after):
        return "unconfirmed", f"{raw}{after}".rstrip(), ""
    if qualifier := _QUALIFIER_TAG_BEFORE_RE.search(before):
        return "unconfirmed", f"{qualifier.group().strip()} {raw}", after
    if qualifier := _QUALIFIER_TAG_AFTER_RE.match(after):
        return "unconfirmed", f"{raw}{qualifier.group().rstrip()}", after[qualifier.end():]
    if qualifier := _UNCONFIRMED_VALUE_AFTER_RE.match(after):
        return "unconfirmed", f"{raw}{qualifier.group().rstrip()}", after[qualifier.end():]
    if qualifier := _UNCONFIRMED_VALUE_BEFORE_RE.search(before):
        if not _OBSERVED_CONTEXT_RE.search(qualifier.group()):
            return "unconfirmed", f"{qualifier.group().strip()} {raw}", after
    return "asserted", raw, after


def _group_quantity_changes(clause, quantities):
    """Bind a change's start and destination to one metric and keep both in the excerpt."""
    grouped = []
    index = 0
    while index < len(quantities):
        origin = quantities[index]
        if index + 1 < len(quantities):
            destination = quantities[index + 1]
            connector = clause[origin["end"]:destination["start"]]
            if (
                not origin.get("range") and not destination.get("range")
                and origin["comparator"] is None and destination["comparator"] is None
                and _CHANGE_FROM_RE.fullmatch(connector)
                and (change := _CHANGE_TO_RE.match(clause, destination["end"]))
            ):
                completion = _PAST_CHANGE_RE.match(clause, change.end())
                completed_word = change.group("completed") and _CHANGE_END_RE.match(clause, change.end())
                units = {qty["unit"] for qty in (origin, destination) if qty["unit"]}
                end = completion.end() if completion else change.end()
                grouped.append({
                    **destination, "start": origin["start"], "end": end,
                    "raw": clause[origin["start"]:end].strip(), "change": True,
                    "completed_change": (
                        bool(completed_word or completion) and len(units) <= 1
                        and not origin.get("unsupported_unit") and not destination.get("unsupported_unit")
                        and not (origin["original_unit"] in _WON_SCALE and destination["unit"] is None)
                    ),
                    "unit": next(iter(units)) if len(units) == 1 else None,
                })
                index += 2
                continue
        grouped.append(origin)
        index += 1
    return grouped


def _parse_clauses(label, lines, *, is_speech=False):
    parsed = []
    for line_idx, line in enumerate(lines):
        for c_idx, (clause, joined_to_previous) in enumerate(_split_clauses(line)):
            qtys = _group_quantity_changes(clause, extract_quantities(clause))
            clause_periods = extract_periods(clause)
            leading_text = clause[: qtys[0]["start"]] if qtys else clause
            leading_norm = _norm_entity_text(leading_text)
            leading_tokens = _evidence_tokens(leading_norm)
            if not qtys and not clause_periods and not leading_tokens:
                continue
            bound_qtys = []
            for idx, eq in enumerate(qtys):
                prev_end = qtys[idx - 1]["end"] if idx > 0 else 0
                next_start = qtys[idx + 1]["start"] if idx + 1 < len(qtys) else len(clause)
                before = clause[prev_end : eq["start"]]
                after_raw = clause[eq["end"] : next_start]
                after = _AFTER_CONJ_RE.split(after_raw, maxsplit=1)[0]
                assertion, evidence_text, identity_after = _quantity_assertion(
                    before, after, eq["raw"], question=clause.endswith("?"),
                    unresolved_value=eq.get("range", False) or (eq.get("change") and not eq["completed_change"]),
                )
                local_text = f"{before} {identity_after}".strip()
                time_context, baseline_removed = _quantity_time_context(f"{before} {after}")
                relative_time = _RELATIVE_TIME_RE.search(time_context)
                local_norm = _norm_entity_text(_RELATIVE_TIME_RE.sub(" ", local_text))
                local_periods = extract_periods(time_context)
                if local_periods:
                    eq_periods = local_periods
                elif relative_time is None and not baseline_removed and len(clause_periods) == 1:
                    eq_periods = set(clause_periods)
                else:
                    eq_periods = set()
                bound_qtys.append({
                    **eq,
                    "idx": idx,
                    "before": before,
                    "local_norm": local_norm,
                    "local_tokens": _evidence_tokens(local_norm),
                    "periods": eq_periods,
                    "relative_time": relative_time.group() if relative_time else None,
                    "relative_periods": _relative_periods(time_context) if relative_time else frozenset(),
                    "time_boundary": bool(relative_time or baseline_removed),
                    "assertion": assertion,
                    "evidence_text": evidence_text,
                    "after_correction": bool(is_speech and _CORRECTION_RE.search(before)),
                })
            parsed.append({
                "label": label,
                "line_idx": line_idx,
                "is_speech": is_speech,
                "clause_idx": c_idx,
                "joined_to_previous": joined_to_previous,
                "text": clause,
                "norm": _norm_term(clause),
                "leading_norm": leading_norm,
                "leading_tokens": leading_tokens,
                "qtys": bound_qtys,
                "periods": clause_periods,
            })
    return parsed


class _EvidenceCache:
    """Lazily parse and cache only cited cues and scenes once per document."""

    def __init__(self, source, *, output_language="ko"):
        self._raw_cues = {c["cue_id"]: c for c in source.get("cues", [])}
        self._raw_scenes = {s["scene_id"]: s for s in source.get("scenes", [])}
        self._cues = {}
        self._scenes = {}
        self._en = output_language != "ko"

    def cue(self, cid):
        if cid in self._cues:
            return self._cues[cid]
        raw = self._raw_cues.get(cid)
        if not raw:
            self._cues[cid] = None
            return None
        text = raw.get("text") or ""
        label = f"Speech #{cid}" if self._en else f"대사 #{cid}"
        entry = {
            "text": text,
            "clauses": _parse_clauses(label, [text], is_speech=True) if text else [],
        }
        self._cues[cid] = entry
        return entry

    def scene(self, sid):
        if sid in self._scenes:
            return self._scenes[sid]
        raw = self._raw_scenes.get(sid)
        if not raw:
            self._scenes[sid] = None
            return None
        label = f"Screen {sid}" if self._en else f"화면 {sid}"
        tokens = [t.get("text", "") for t in raw.get("ocr_tokens") or [] if t.get("text")]
        ocr_joined = " ".join(tokens)
        lm = raw.get("local_meaning") or {}
        meaning_lines = [
            line
            for key in ("observed_facts", "conditions_and_results")
            for line in (lm.get(key) or [])
            if line
        ]
        clauses = _parse_clauses(label, [*tokens, *meaning_lines], is_speech=False)
        if not clauses and ocr_joined:
            clauses = _parse_clauses(label, [ocr_joined], is_speech=False)
        entry = {"ocr_text": ocr_joined, "clauses": clauses}
        self._scenes[sid] = entry
        return entry


def _gather_evidence(cue_ids, scene_ids, cache):
    clauses = []
    speech_texts = []
    ocr_texts = []
    for cid in cue_ids:
        entry = cache.cue(cid)
        if entry:
            if entry["text"]:
                speech_texts.append(entry["text"])
            clauses.extend(entry["clauses"])
    for sid in scene_ids:
        entry = cache.scene(sid)
        if entry:
            if entry["ocr_text"]:
                ocr_texts.append(entry["ocr_text"])
            clauses.extend(entry["clauses"])
    return speech_texts, ocr_texts, clauses


def _has_conflicting_metric(eq, subject_terms, metric_groups):
    """True when an aligned fragment specifies a different or incomplete metric than metric_groups."""
    if not metric_groups or _matches_metric(eq["local_tokens"], metric_groups):
        return False
    if _is_partial_metric_only(eq["local_tokens"], metric_groups):
        return True
    flat_metrics = [m for g in metric_groups for m in g]
    for tok, _, _ in eq["local_tokens"]:
        if _is_generic_token(tok):
            continue
        if any(_token_matches_term(tok, s) for s in subject_terms):
            continue
        if any(_token_matches_term(tok, m) for m in flat_metrics):
            continue
        return True
    return False


def _collapse_periods(periods):
    """Combine a bare context year (e.g. '2025년') with year-less finer periods (e.g. '1분기')."""
    calendars = [p for p in periods if p.kind == "calendar"]
    durations = [p for p in periods if p.kind != "calendar"]
    if len(calendars) <= 1:
        return list(calendars) + list(durations)
    years = [p for p in calendars if p.granularity() == "year"]
    others = [p for p in calendars if p.granularity() != "year"]
    distinct_years = {p.year for p in years if p.year is not None}
    if len(distinct_years) == 1 and others:
        y = next(iter(distinct_years))
        merged = []
        keep_bare_year = False
        for p in others:
            if p.year is None:
                merged.append(
                    _Period(
                        "calendar",
                        year=y,
                        half=p.half,
                        quarter=p.quarter,
                        month=p.month,
                        day=p.day,
                        label=_format_calendar_label(y, p.half, p.quarter, p.month, p.day),
                    )
                )
            elif p.year == y:
                merged.append(p)
            else:
                merged.append(p)
                keep_bare_year = True
        if keep_bare_year:
            merged.extend(years)
        return list(dict.fromkeys(merged)) + list(durations)
    return list(calendars) + list(durations)


def _period_relation(doc_p, ev_p):
    """Return 'match', 'partial', or 'conflict' requiring identical aggregation granularity."""
    if doc_p.kind != ev_p.kind:
        return "conflict"
    if doc_p.kind == "duration":
        return "match" if doc_p.duration == ev_p.duration else "conflict"
    if doc_p.granularity() != ev_p.granularity():
        return "conflict"
    if doc_p.year is not None and ev_p.year is not None and doc_p.year != ev_p.year:
        return "conflict"
    if doc_p.half is not None and ev_p.half != doc_p.half:
        return "conflict"
    if doc_p.quarter is not None and ev_p.quarter != doc_p.quarter:
        return "conflict"
    if doc_p.month is not None and ev_p.month != doc_p.month:
        return "conflict"
    if doc_p.day is not None and ev_p.day != doc_p.day:
        return "conflict"
    if doc_p.day is not None and doc_p.month is None:
        return "partial"
    if doc_p.year is not None and ev_p.year is None:
        return "partial"
    return "match"


def _fill_missing_year(periods, year):
    return [
        _Period(
            "calendar",
            year=year,
            half=p.half,
            quarter=p.quarter,
            month=p.month,
            day=p.day,
            label=_format_calendar_label(year, p.half, p.quarter, p.month, p.day),
        )
        if p.year is None
        else p
        for p in periods
    ]


def _combine_month_and_day(cal_a, cal_b):
    if len(cal_a) != 1 or len(cal_b) != 1:
        return None
    day_scope, month_scope = cal_a[0], cal_b[0]
    if day_scope.day is None:
        day_scope, month_scope = month_scope, day_scope
    day, month = day_scope.day, month_scope.month
    if day is None or day_scope.month is not None or month is None or month_scope.day is not None:
        return None
    years = {year for year in (day_scope.year, month_scope.year) if year is not None}
    year = next(iter(years), None)
    if len(years) > 1 or not 1 <= day <= monthrange(year or 2000, month)[1]:
        return None
    return replace(day_scope, year=year, month=month, label=_format_calendar_label(year, None, None, month, day))


def _combine_orthogonal_calendar(cal_a, cal_b):
    """Symmetrically combine two orthogonal coordinate axes (e.g. series '2025년' + label '1분기')."""
    if not cal_a:
        return list(cal_b)
    if not cal_b:
        return list(cal_a)
    date = _combine_month_and_day(cal_a, cal_b)
    if date is not None:
        return [date]
    return [p for p in _collapse_periods([*cal_a, *cal_b]) if p.kind == "calendar"]


def _resolve_scoped_periods(cell_p, axis_a, axis_b, title_p):
    """Resolve periods combining orthogonal axes (col/row or series/label) before subordinate title.

    Complementary year/quarter or month/day components can come from either axis.
    Explicit cell periods take precedence. A compatible axis or title may supply
    an unambiguous missing date component.
    """
    def split_kind(raw):
        collapsed = _collapse_periods(raw) if raw else []
        return (
            [p for p in collapsed if p.kind == "calendar"],
            [p for p in collapsed if p.kind != "calendar"],
        )

    cell_cal, cell_dur = split_kind(cell_p)
    a_cal, a_dur = split_kind(axis_a)
    b_cal, b_dur = split_kind(axis_b)
    title_cal, title_dur = split_kind(title_p)

    axes_cal = _combine_orthogonal_calendar(a_cal, b_cal)
    if cell_cal:
        date = _combine_month_and_day(cell_cal, axes_cal)
        if date is not None:
            local_cal = [date]
        elif any(p.year is None for p in cell_cal):
            ax_years = {p.year for p in axes_cal if p.year is not None}
            local_cal = _fill_missing_year(cell_cal, next(iter(ax_years))) if len(ax_years) == 1 else list(cell_cal)
        elif all(p.granularity() == "year" for p in cell_cal) and len(axes_cal) == 1 and axes_cal[0].year is None:
            local_cal = _combine_orthogonal_calendar(cell_cal, axes_cal)
        else:
            local_cal = list(cell_cal)
    else:
        local_cal = axes_cal

    date = _combine_month_and_day(local_cal, title_cal)
    if date is not None:
        final_cal = [date]
    elif not local_cal:
        final_cal = list(title_cal)
    elif any(p.year is None for p in local_cal):
        title_years = {p.year for p in title_cal if p.year is not None}
        final_cal = _fill_missing_year(local_cal, next(iter(title_years))) if len(title_years) == 1 else list(local_cal)
    elif (
        all(p.granularity() == "year" for p in local_cal)
        and len(title_cal) == 1
        and title_cal[0].year is None
        and title_cal[0].granularity() != "year"
    ):
        final_cal = _combine_orthogonal_calendar(local_cal, title_cal)
    else:
        final_cal = list(local_cal)

    final_dur = cell_dur or a_dur or b_dur or title_dur
    return set(final_cal) | set(final_dur)


def _kind_period_status(doc_items, ev_items):
    """Compare periods of the same kind ('calendar' or 'duration')."""
    if not ev_items:
        return "unconfirmed"
    if len(doc_items) > 1:
        has_any_non_conflict = any(
            any(_period_relation(dp, ep) in ("match", "partial") for ep in ev_items)
            for dp in doc_items
        )
        return "unconfirmed" if has_any_non_conflict else "conflict"
    dp = doc_items[0]
    rels = [_period_relation(dp, ep) for ep in ev_items]
    if "match" in rels and "conflict" not in rels:
        return "matched"
    if "partial" in rels and "conflict" not in rels:
        return "unconfirmed"
    return "conflict"


def _filter_by_period(pool, doc_periods, doc_relative):
    """Partition candidate pool into ('matched' | 'unconfirmed' | 'mismatch_only') by period."""
    if doc_relative:
        matched = [(cl, eq) for cl, eq in pool if eq["relative_periods"] == doc_relative]
        return (matched, "matched") if matched and len(doc_relative) == 1 else (pool, "relative_unconfirmed")
    if not doc_periods:
        undated = [(cl, eq) for cl, eq in pool if not eq["periods"] and not eq["relative_periods"]]
        return (undated, "matched") if undated else (pool, "unconfirmed")
    doc_eff = _collapse_periods(doc_periods)
    doc_cal = [p for p in doc_eff if p.kind == "calendar"]
    doc_dur = [p for p in doc_eff if p.kind != "calendar"]
    matched = []
    unconfirmed = []
    for cl, eq in pool:
        ev_eff = _collapse_periods(eq["periods"])
        if not ev_eff:
            unconfirmed.append((cl, eq))
            continue
        ev_cal = [p for p in ev_eff if p.kind == "calendar"]
        ev_dur = [p for p in ev_eff if p.kind != "calendar"]
        statuses = []
        if doc_cal:
            statuses.append(_kind_period_status(doc_cal, ev_cal))
        if doc_dur:
            statuses.append(_kind_period_status(doc_dur, ev_dur))
        if "conflict" in statuses:
            continue
        if all(st == "matched" for st in statuses):
            matched.append((cl, eq))
        else:
            unconfirmed.append((cl, eq))
    if matched:
        return matched, "matched"
    if unconfirmed:
        return unconfirmed, "unconfirmed"
    return pool, "mismatch_only"


def _check_clause_pool(qty, doc_periods, pool, *, confirmed):
    """Compare qty against a pool of evidence entries: (clause, eq).

    confirmed=True when subject, item, and period are aligned;
    confirmed=False when alignment is uncertain (always emits needs_check, never mismatch).
    """
    filtered, period_status = _filter_by_period(pool, doc_periods, qty.get("relative_periods", frozenset()))
    if period_status == "relative_unconfirmed":
        if confirmed:
            cl, eq = next(((cl, eq) for cl, eq in filtered if eq["relative_time"]), filtered[0])
            excerpt = " ".join(part for part in (eq["relative_time"], eq["evidence_text"]) if part)
            evidence = f"{cl['label']}: {excerpt}"
        else:
            evidence = "같은 대상·항목의 시점 근거 미확인"
        return "needs_check", "period", evidence, "문서와 근거의 상대 시점이 다르거나 확인되지 않습니다"
    if period_status == "mismatch_only":
        cl, eq = filtered[0]
        ev_labels = sorted({p.label for p in _collapse_periods(eq["periods"])})
        doc_labels = sorted({p.label for p in _collapse_periods(doc_periods)})
        return (
            "needs_check",
            "period",
            f"{cl['label']}: {eq['raw']} ({', '.join(ev_labels)})",
            f"같은 대상·항목의 다른 시점 근거만 확인됩니다 (문서 {', '.join(doc_labels)})",
        )
    if period_status == "unconfirmed":
        confirmed = False

    if qty.get("unsupported_unit"):
        return "needs_check", "unit", _format_quantity_evidence(filtered[:3]), "문서의 단위를 확인할 수 없습니다"

    if qty.get("range"):
        comparable = [
            (cl, eq) for cl, eq in filtered
            if confirmed and eq["unit"] == qty["unit"] and eq["comparator"] == qty["comparator"]
        ]
        evidence = _format_quantity_evidence(comparable[:3]) or "비교 가능한 단일 수치 근거 미확인"
        return (
            "needs_check", "value", evidence,
            "문서의 범위는 단일 관측값과 확정 대조할 수 없습니다",
        )

    asserted = [(cl, eq) for cl, eq in filtered if eq["assertion"] == "asserted"]
    if doc_periods and not any(eq["periods"] for _, eq in asserted):
        relative = [
            f"{cl['label']}: {eq['relative_time']} {eq['evidence_text']}"
            for cl, eq in pool
            if eq["relative_time"] and not eq["periods"] and eq["assertion"] == "asserted"
        ]
        if relative:
            return (
                "needs_check", "period", " · ".join(dict.fromkeys(relative[:3])),
                "근거의 상대 시점을 문서에 명시된 기간과 연결할 수 없습니다",
            )
    comparable_units = [(cl, eq) for cl, eq in asserted if not eq.get("unsupported_unit")]
    if asserted and not comparable_units:
        return "needs_check", "unit", _format_quantity_evidence(asserted[:3]), "근거의 단위를 확인할 수 없습니다"
    asserted = comparable_units
    if not asserted:
        return (
            "needs_check", "value", _format_quantity_evidence(filtered),
            "연결된 근거로 확정 관측값을 확인할 수 없습니다 (부정·예상·질문 또는 범위 표현)",
        )

    # Retire an earlier value only when its explicit replacement also survived
    # subject, metric and period filtering in the same clause.
    corrections: dict[tuple[int, str | None, str | None], int] = {}
    for cl, eq in asserted:
        if eq["after_correction"]:
            key = (id(cl), eq["unit"], eq["comparator"])
            corrections[key] = max(corrections.get(key, -1), eq["idx"])
    filtered_asserted = [
        (cl, eq) for cl, eq in asserted
        if eq["idx"] >= corrections.get((id(cl), eq["unit"], eq["comparator"]), -1)
    ]
    # A destination supports its stated value. A different document value may
    # describe another point in the change, so a change alone cannot refute it.
    if all(eq.get("change") for _, eq in filtered_asserted):
        confirmed = False
    unit_matched = [
        (cl, eq) for cl, eq in filtered_asserted
        if eq["unit"] == qty["unit"] and eq["comparator"] == qty["comparator"]
    ]
    values = {eq["value"] for _, eq in unit_matched}
    denied_values = [
        (cl, eq) for cl, eq in filtered
        if eq["assertion"] == "denied"
        and eq["unit"] == qty["unit"] and eq["comparator"] == qty["comparator"]
        and eq["value"] in values
    ]
    if confirmed and (len(values) > 1 or denied_values):
        return (
            "needs_check", "value", _format_quantity_evidence([*unit_matched, *denied_values]),
            "연결된 근거에서 같은 항목에 서로 다른 주장이나 부정 진술이 확인됩니다",
        )

    filtered = filtered_asserted
    status_on_conflict = "mismatch" if confirmed else "needs_check"
    same_value = [(cl, eq) for cl, eq in filtered if eq["value"] == qty["value"]]
    same_abs = [(cl, eq) for cl, eq in filtered if eq["abs_value"] == qty["abs_value"]]

    if same_value:
        unit_compatible = [
            (cl, eq) for cl, eq in same_value
            if qty["unit"] is None or eq["unit"] is None or eq["unit"] == qty["unit"]
        ]
        if unit_compatible:
            exact_unit = [(cl, eq) for cl, eq in unit_compatible if eq["unit"] == qty["unit"]]
            if not exact_unit:
                cl, eq = unit_compatible[0]
                return "needs_check", "unit", f"{cl['label']}: {eq['raw']}", "근거와 문서의 단위를 모두 확인할 수 없습니다"
            unit_compatible = exact_unit
            # 1. Comparator direction & boundary check
            exact_condition = [(cl, eq) for cl, eq in unit_compatible if eq["comparator"] == qty["comparator"]]
            if not exact_condition:
                cl, eq = unit_compatible[0]
                known = qty["comparator"] is not None and all(c["comparator"] for _, c in unit_compatible)
                return (
                    status_on_conflict if known else "needs_check",
                    "condition",
                    f"{cl['label']}: {eq['raw']}",
                    "문서와 근거의 비교 조건이 다르거나 한쪽의 조건을 확인할 수 없습니다",
                )
            if period_status == "unconfirmed":
                cl, eq = exact_condition[0]
                return (
                    "needs_check",
                    "period",
                    f"{cl['label']}: {eq['raw']}",
                    "값은 일치하나 문서와 근거가 같은 시점인지 확인할 수 없습니다",
                )
            return None

        # Value matches, but explicit unit differs!
        cl, eq = same_value[0]
        return (
            status_on_conflict,
            "unit",
            f"{cl['label']}: {eq['raw']}",
            f"숫자는 같으나 단위가 다릅니다 (문서 '{qty['unit']}' vs 근거 '{eq['unit']}')",
        )

    # 3. Same absolute value with opposite sign
    if same_abs:
        sign_compatible = [
            (cl, eq) for cl, eq in same_abs
            if qty["unit"] is None or eq["unit"] is None or eq["unit"] == qty["unit"]
        ]
        if sign_compatible:
            cl, eq = sign_compatible[0]
            return (
                status_on_conflict if eq["unit"] == qty["unit"] and eq["comparator"] == qty["comparator"]
                else "needs_check",
                "value",
                f"{cl['label']}: {eq['raw']}",
                f"절댓값은 같으나 부호가 다릅니다 (문서 '{qty['raw']}' vs 근거 '{eq['raw']}')",
            )

    # 4. Value missing from pool
    if confirmed and unit_matched and (qty["unit"] is not None or qty["comparator"] is not None):
        cl, eq = unit_matched[0]
        if qty["original_value"] == eq["original_value"] and qty["original_unit"] != eq["original_unit"]:
            return "mismatch", "unit", f"{cl['label']}: {eq['raw']}", "표기 단위의 배율이 달라 실제 금액이 다릅니다"
        return (
            "mismatch",
            "value",
            f"{cl['label']}: {eq['raw']}",
            "연결된 같은 대상의 근거 값과 다릅니다",
        )
    if confirmed and qty["unit"] is None and not unit_matched:
        for cl, eq in filtered:
            if eq["unit"] is not None and eq["comparator"] == qty["comparator"]:
                return "needs_check", "unit", f"{cl['label']}: {eq['raw']}", "문서의 단위를 확인할 수 없습니다"
    if qty["unit"] and not unit_matched and all(eq["unit"] and eq["unit"] != qty["unit"] for _, eq in filtered):
        cl, eq = filtered[0]
        return "needs_check", "unit", f"{cl['label']}: {eq['raw']}", "단위가 달라 수치를 직접 비교할 수 없습니다"
    candidates = unit_matched or filtered
    cl, _ = candidates[0]
    if qty["unit"] or qty["comparator"]:
        samples = ", ".join(sorted({e["raw"] for _, e in candidates})[:3])
        reason = (
            "근거의 시점을 확정할 수 없어 확인이 필요합니다"
            if period_status == "unconfirmed"
            else "연결된 근거에서 같은 대상·항목의 일치 값을 확정할 수 없어 확인이 필요합니다"
        )
        return (
            "needs_check",
            "value",
            f"{cl['label']}: {samples}",
            reason,
        )
    return None


def _format_quantity_evidence(pool):
    excerpts = dict.fromkeys(f"{cl['label']}: {eq['evidence_text']}" for cl, eq in pool)
    return " · ".join(excerpts)


def _compare_quantity(
    qty,
    doc_periods,
    subject_terms,
    metric_groups,
    other_subjects,
    clauses,
    *,
    other_row_values=(),
    subject_index=None,
    excluded_subject=None,
):
    """Align each evidence quantity by subject, metric, and period before checking values."""
    if not clauses:
        return None

    flat_metrics = [m for g in metric_groups for m in g]
    own_subject_entry = _compile_subject(subject_terms) if subject_terms else None
    excluded_key = tuple(excluded_subject) if excluded_subject is not None else tuple(subject_terms)
    subject_pool = []
    metric_only_pool = []
    unaligned_pool = []
    other_subject_pool = []

    def has_foreign_token(tokens):
        return any(
            not _is_generic_token(tok)
            and not any(_token_matches_term(tok, t) for t in (*flat_metrics, *subject_terms))
            for tok, _, _ in tokens
        )

    def has_competing_subject(norm, tokens):
        matched_other = (
            subject_index.matches_other(norm, tokens, excluded_key)
            if subject_index is not None
            else _matches_any_subject(norm, tokens, other_subjects)
        )
        return matched_other or any(
            _SUBJECT_PARTICLE_RE.fullmatch(tok)
            and (metric_groups or tok.endswith("의"))
            and not _is_generic_token(tok)
            and not any(_token_matches_term(tok, t) for t in (*flat_metrics, *subject_terms))
            for tok, _, _ in tokens
        )

    cur_line_key = None
    active_subj_is_ours = False
    active_periods = set()

    for cl in clauses:
        line_key = (cl["label"], cl["line_idx"])
        if line_key != cur_line_key:
            cur_line_key = line_key
            active_subj_is_ours = False
        if not cl["joined_to_previous"] or not active_subj_is_ours:
            active_periods = set()

        if not cl["qtys"]:
            norm, tokens = cl["leading_norm"], cl["leading_tokens"]
            if has_competing_subject(norm, tokens):
                active_subj_is_ours = False
            elif own_subject_entry is not None and _matches_subject_compiled(norm, tokens, own_subject_entry):
                active_subj_is_ours = True
            elif has_foreign_token(tokens):
                active_subj_is_ours = False
            active_periods = set()
            continue

        for eq in cl["qtys"]:
            if eq["time_boundary"]:
                active_periods = set()
            norm, tokens = eq["local_norm"], eq["local_tokens"]
            local_has_other = has_competing_subject(norm, tokens) if subject_terms else False
            local_has_subj = (
                not local_has_other
                and own_subject_entry is not None
                and _matches_subject_compiled(norm, tokens, own_subject_entry)
            )
            local_has_metric = _matches_metric(tokens, metric_groups)
            no_extra_tokens = not has_foreign_token(tokens)

            # Inherit the most recent active subject in the same cue/line ONLY if no other
            # entity intervened and this quantity is a spoken correction or names our metric.
            inherited_subj = (
                not local_has_subj
                and not local_has_other
                and active_subj_is_ours
                and no_extra_tokens
                and (eq["after_correction"] or local_has_metric)
            )

            if local_has_subj or inherited_subj:
                if local_has_metric and eq["periods"]:
                    active_periods = eq["periods"]
                elif local_has_metric and inherited_subj and len(active_periods) == 1:
                    eq = {**eq, "periods": active_periods}
                else:
                    active_periods = set()
                subject_pool.append((cl, eq))
            elif local_has_other:
                other_subject_pool.append((cl, eq))
            elif local_has_metric:
                metric_only_pool.append((cl, eq))
            else:
                unaligned_pool.append((cl, eq))

            if local_has_subj:
                active_subj_is_ours = True
            elif local_has_other or not no_extra_tokens:
                active_subj_is_ours = False
                active_periods = set()

    # Case 1: Subject-aligned evidence exists -> compare strictly against it!
    if subject_pool:
        both = [(cl, eq) for cl, eq in subject_pool if _matches_metric(eq["local_tokens"], metric_groups)]
        if both:
            # An explicit correction can omit the metric while keeping the same subject and clause.
            metric_clauses = {id(cl) for cl, _ in both}
            both.extend(
                (cl, eq) for cl, eq in subject_pool
                if eq["after_correction"] and id(cl) in metric_clauses
                and not _matches_metric(eq["local_tokens"], metric_groups)
                and not _has_conflicting_metric(eq, subject_terms, metric_groups)
            )
            return _check_clause_pool(qty, doc_periods, both, confirmed=True)
        # Do not confirm mismatch if every subject-aligned entry names a DIFFERENT/incomplete metric
        # (e.g. 근거 '배당률 5%' vs 문서 '수익률 4%', or '영업이익 성장률' vs '매출 성장률')
        # or matches another column of this same row.
        other_vals = set(other_row_values)
        only_other_col = bool(other_vals) and all(eq["value"] in other_vals for _, eq in subject_pool)
        conflicting_metric = all(
            _has_conflicting_metric(eq, subject_terms, metric_groups)
            for _, eq in subject_pool
        )
        confirmed = not metric_groups and not only_other_col and not conflicting_metric
        return _check_clause_pool(qty, doc_periods, subject_pool, confirmed=confirmed)

    # Case 2: No subject terms exist (e.g., date-only row label) and metric-aligned evidence exists
    if not subject_terms and metric_only_pool:
        return _check_clause_pool(qty, doc_periods, metric_only_pool, confirmed=True)

    # Case 3: Unconfirmed subject alignment -> NEVER emit confirmed mismatch
    usable_pool = metric_only_pool + unaligned_pool
    if usable_pool:
        return _check_clause_pool(qty, doc_periods, usable_pool, confirmed=False)

    # Only other-subject entries exist in linked evidence
    if other_subject_pool and (qty["unit"] or qty["comparator"]):
        cl, eq = other_subject_pool[0]
        return (
            "needs_check",
            "value",
            f"{cl['label']}: {eq['raw']}",
            "같은 대상의 근거가 직접 확인되지 않고 다른 대상의 수치만 존재합니다",
        )
    return None


_KO_TERM_SUFFIX_RE = re.compile(
    rf"(?:님|씨|들)?(?:{_KO_PARTICLE_SUFFIX_RE.pattern}|다|까)$"
)


def _ko_term_stem(word):
    stem = _KO_TERM_SUFFIX_RE.sub("", word)
    return stem if len(stem) >= 2 else word


def _same_ko_inflection(a, b):
    if a == b:
        return True
    short, long = (a, b) if len(a) < len(b) else (b, a)
    if len(short) >= 2 and long.startswith(short):
        suffix = long[len(short):]
        if suffix and (
            _KO_INFLECTION_SUFFIX_RE.fullmatch(suffix) is not None
            or suffix in {"다", "까"}
        ):
            return True
    stem_a, stem_b = _ko_term_stem(a), _ko_term_stem(b)
    if stem_a == stem_b:
        return True
    short_s, long_s = (stem_a, stem_b) if len(stem_a) < len(stem_b) else (stem_b, stem_a)
    # Compound Korean spacing (e.g. '주봉차트' vs '차트', '저점신호' vs '신호', '최저점' vs '저점')
    # is not an OCR/STT spelling conflict; keep preferred-share qualifiers ('우'/'우선주') distinct.
    if (
        len(short_s) >= 2
        and long_s.endswith(short_s)
        and not _SHARE_QUAL_TERM_RE.search(long_s)
        and not _SHARE_QUAL_TERM_RE.search(short_s)
    ):
        return True
    return False


def _suspicious_terms(doc_text, speech_texts, ocr_texts):
    """Find commands, config names, or domain terms where speech and OCR diverge."""
    if not speech_texts or not ocr_texts:
        return []
    doc_cleaned = facts_text(doc_text)
    if not doc_cleaned:
        return []
    speech_text = " ".join(speech_texts)
    ocr_text = " ".join(ocr_texts)

    findings = []
    seen = set()

    def scan(pattern, min_len, ratio_threshold, *, ko_inflection=False):
        doc_tokens = {m.group(0) for m in pattern.finditer(doc_cleaned) if len(m.group(0)) >= min_len}
        speech_tokens = {m.group(0) for m in pattern.finditer(speech_text) if len(m.group(0)) >= min_len}
        ocr_tokens = {m.group(0) for m in pattern.finditer(ocr_text) if len(m.group(0)) >= min_len}
        if not doc_tokens or not speech_tokens or not ocr_tokens:
            return
        speech_by_norm = {_norm_term(t): t for t in speech_tokens}
        ocr_by_norm = {_norm_term(t): t for t in ocr_tokens}
        for tok in sorted(doc_tokens):
            ntok = _norm_term(tok)
            in_speech = ntok in speech_by_norm
            in_ocr = ntok in ocr_by_norm
            if in_speech == in_ocr:
                continue
            other_map = ocr_by_norm if in_speech else speech_by_norm
            if ko_inflection and any(_same_ko_inflection(ntok, onorm) for onorm in other_map):
                continue
            best = None
            best_ratio = 0.0
            for onorm, oraw in other_map.items():
                if onorm == ntok:
                    continue
                ratio = SequenceMatcher(None, ntok, onorm).ratio()
                if ratio >= ratio_threshold and ratio > best_ratio:
                    best_ratio = ratio
                    best = oraw
            if best:
                speech_val = speech_by_norm[ntok] if in_speech else best
                ocr_val = best if in_speech else ocr_by_norm[ntok]
                key = (_norm_term(speech_val), _norm_term(ocr_val))
                if key in seen:
                    continue
                seen.add(key)
                findings.append((tok, f"대사 '{speech_val}' / 화면 OCR '{ocr_val}'"))

    scan(_CODE_TOKEN_RE, 3, 0.72)
    scan(_KO_TERM_RE, 3, 0.75, ko_inflection=True)
    return findings


_EN_EXACT_REASONS = {
    "문서와 근거의 상대 시점이 다르거나 확인되지 않습니다": "Relative time in the document differs from or cannot be confirmed in the evidence",
    "문서의 단위를 확인할 수 없습니다": "The unit in the document cannot be confirmed",
    "문서의 범위는 단일 관측값과 확정 대조할 수 없습니다": "A range in the document cannot be definitively checked against a single observed value",
    "근거의 상대 시점을 문서에 명시된 기간과 연결할 수 없습니다": "Relative time in the evidence cannot be linked to the period stated in the document",
    "근거의 단위를 확인할 수 없습니다": "The unit in the evidence cannot be confirmed",
    "연결된 근거로 확정 관측값을 확인할 수 없습니다 (부정·예상·질문 또는 범위 표현)": "Linked evidence does not confirm a definite observed value (negated, projected, question, or range)",
    "연결된 근거에서 같은 항목에 서로 다른 주장이나 부정 진술이 확인됩니다": "Linked evidence contains conflicting claims or negations for the same item",
    "근거와 문서의 단위를 모두 확인할 수 없습니다": "Units cannot be confirmed in both the document and the evidence",
    "문서와 근거의 비교 조건이 다르거나 한쪽의 조건을 확인할 수 없습니다": "Comparison conditions differ or cannot be confirmed on one side",
    "값은 일치하나 문서와 근거가 같은 시점인지 확인할 수 없습니다": "The value matches, but it cannot be confirmed whether the document and evidence refer to the same period",
    "표기 단위의 배율이 달라 실제 금액이 다릅니다": "The unit scale differs, resulting in a different actual amount",
    "연결된 같은 대상의 근거 값과 다릅니다": "Differs from the linked evidence value for the same subject",
    "단위가 달라 수치를 직접 비교할 수 없습니다": "Units differ, so values cannot be compared directly",
    "근거의 시점을 확정할 수 없어 확인이 필요합니다": "Needs review because the time period of the evidence cannot be confirmed",
    "연결된 근거에서 같은 대상·항목의 일치 값을 확정할 수 없어 확인이 필요합니다": "Needs review because a matching value for the same subject/item cannot be confirmed in linked evidence",
    "같은 대상의 근거가 직접 확인되지 않고 다른 대상의 수치만 존재합니다": "No direct evidence for the same subject; only values for other subjects exist",
    "직접 연결된 대사와 화면 OCR의 용어 표기가 다릅니다": "Terminology spelling differs between directly linked speech and screen OCR",
}
_EN_EVIDENCE_EXACT = {
    "같은 대상·항목의 시점 근거 미확인": "No matching period evidence for the same subject/item",
    "비교 가능한 단일 수치 근거 미확인": "No comparable single numeric evidence found",
}
_EN_PERIOD_REASON_RE = re.compile(r"^같은 대상·항목의 다른 시점 근거만 확인됩니다 \(문서 (.+)\)$")
_EN_UNIT_REASON_RE = re.compile(r"^숫자는 같으나 단위가 다릅니다 \(문서 '(.+)' vs 근거 '(.+)'\)$")
_EN_SIGN_REASON_RE = re.compile(r"^절댓값은 같으나 부호가 다릅니다 \(문서 '(.+)' vs 근거 '(.+)'\)$")
_EN_TERM_PAIR_RE = re.compile(r"^대사 '(.+)' / 화면 OCR '(.+)'$")


def _translate_reason_en(reason):
    if reason in _EN_EXACT_REASONS:
        return _EN_EXACT_REASONS[reason]
    if m := _EN_PERIOD_REASON_RE.match(reason):
        return f"Only evidence from a different period was found for the same subject/item (document: {m[1]})"
    if m := _EN_UNIT_REASON_RE.match(reason):
        return f"Same number but different units (document '{m[1]}' vs evidence '{m[2]}')"
    if m := _EN_SIGN_REASON_RE.match(reason):
        return f"Same magnitude but opposite sign (document '{m[1]}' vs evidence '{m[2]}')"
    return reason


def _translate_evidence_en(ev_value):
    if ev_value in _EN_EVIDENCE_EXACT:
        return _EN_EVIDENCE_EXACT[ev_value]
    if m := _EN_TERM_PAIR_RE.match(ev_value):
        return f"Speech '{m[1]}' / Screen OCR '{m[2]}'"
    return ev_value


def verify_document(structured, source, *, output_language="ko"):
    """Run local post-synthesis verification and return deduplicated check items."""
    if not source or not structured:
        return []
    en = output_language != "ko"
    cache = _EvidenceCache(source, output_language=output_language)
    checks = []
    seen = set()

    def add_check(section, status, kind, target, doc_value, ev_value, reason, cue_ids, scene_ids):
        c_ids = sorted(set(cue_ids))
        s_ids = sorted(set(scene_ids))
        if en:
            ev_value = _translate_evidence_en(ev_value)
            reason = _translate_reason_en(reason)
        sig = (kind, target, doc_value, ev_value, tuple(c_ids), tuple(s_ids))
        if sig in seen:
            return
        seen.add(sig)
        status_label = (
            ("Mismatch" if status == "mismatch" else "Needs Check")
            if en
            else ("불일치" if status == "mismatch" else "확인 필요")
        )
        item = {
            "id": "chk-" + digest(sig)[:16],
            "status": status,
            "status_label": status_label,
            "kind": kind,
            "section_id": section["id"],
            "target": target,
            "document_value": doc_value,
            "evidence_value": ev_value,
            "reason": reason,
            "cue_ids": c_ids,
            "scene_ids": s_ids,
        }
        idx = len(checks)
        checks.append(item)
        section.setdefault("evidence_checks", []).append(idx)

    table_prefix = "Table" if en else "표"
    graph_prefix = "Graph" if en else "그래프"
    body_prefix = "Body" if en else "본문"
    col_prefix = "Column" if en else "열"

    for section in structured.get("sections", []):
        section.setdefault("evidence_checks", [])

        # 1. Verify tables
        for t_idx in section.get("tables", []):
            table = structured["tables"][t_idx]
            cue_ids = table.get("cue_ids") or []
            scene_ids = table.get("scene_ids") or []
            if not cue_ids and not scene_ids:
                continue
            speech_texts, ocr_texts, clauses = _gather_evidence(cue_ids, scene_ids, cache)
            title = facts_text(table.get("title")) or table_prefix
            columns = [facts_text(col) for col in (table.get("columns") or [])]
            col_units = [extract_header_unit(col) for col in columns]
            table_periods = extract_periods(title)
            rows = table.get("rows") or []
            row_subject_lists = [
                _coordinate_subject(r[0]) if r and r[0] is not None else []
                for r in rows
            ]
            row_subject_index = _SubjectIndex(row_subject_lists)

            for r_idx, row in enumerate(rows):
                row_label = facts_text(row[0]) if row else ""
                subject_terms = row_subject_lists[r_idx]
                row_cell_qtys = []
                row_cell_periods = []
                for col_idx, cell in enumerate(row):
                    if cell is None:
                        row_cell_qtys.append([])
                        row_cell_periods.append(set())
                        continue
                    cell_str = str(cell)
                    col_name = columns[col_idx] if col_idx < len(columns) and columns[col_idx] else f"{col_prefix} {col_idx + 1}"
                    cell_periods = _axis_periods(cell_str, col_name)
                    row_cell_periods.append(cell_periods)
                    is_date_coordinate = bool(cell_periods) and (
                        _DAY_COORDINATE_RE.fullmatch(facts_text(cell_str))
                        or _DATE_AXIS_RE.fullmatch(facts_text(col_name))
                        and _NUMERIC_DAY_RE.fullmatch(facts_text(cell_str))
                    )
                    if _INDEX_COL_RE.match(col_name.strip()) or is_date_coordinate:
                        row_cell_qtys.append([])
                        continue
                    col_unit = col_units[col_idx] if col_idx < len(col_units) else None
                    row_cell_qtys.append(extract_quantities(cell_str, default_unit=col_unit))
                row_ctx_periods = set()
                row_scope_text = [row_label]
                for idx2, pset in enumerate(row_cell_periods):
                    if pset and (idx2 == 0 or not row_cell_qtys[idx2]):
                        if idx2 == 0:
                            row_ctx_periods |= pset
                        else:
                            row_ctx_periods |= {p for p in pset if p.kind == "calendar"}
                    if idx2 and not row_cell_qtys[idx2] and _RELATIVE_TIME_RE.fullmatch(facts_text(row[idx2])):
                        row_scope_text.append(str(row[idx2]))
                time_coordinate = bool(row_cell_periods[0] or _RELATIVE_TIME_RE.fullmatch(facts_text(row_label))) if row else False
                for col_idx, qtys in enumerate(row_cell_qtys):
                    if not qtys:
                        continue
                    col_name = columns[col_idx] if col_idx < len(columns) and columns[col_idx] else f"{col_prefix} {col_idx + 1}"
                    col_metric = _extract_terms(col_name, exclude_generic=True)
                    metric_groups = [col_metric] if col_metric else []
                    cell_subject = subject_terms or _title_subject(title, col_metric, time_coordinate=time_coordinate)
                    col_periods = _axis_periods(col_name, columns[0] if columns else "", row_ctx_periods | table_periods)
                    cell_periods = _resolve_scoped_periods(
                        row_cell_periods[col_idx],
                        col_periods,
                        row_ctx_periods,
                        table_periods,
                    )
                    relative_periods = _document_relative_periods(
                        (row[col_idx], row_cell_periods[col_idx]),
                        (" ".join([col_name, *row_scope_text]), col_periods | row_ctx_periods),
                        (title, table_periods),
                    )
                    if relative_periods:
                        cell_periods = {period for period in cell_periods if period.kind != "calendar"}
                    other_row_values = [
                        q["value"]
                        for idx2, qlist in enumerate(row_cell_qtys)
                        if idx2 != col_idx
                        for q in qlist
                    ]
                    for qty in qtys:
                        finding = _compare_quantity(
                            {**qty, "relative_periods": relative_periods},
                            cell_periods, cell_subject, metric_groups, (), clauses,
                            other_row_values=other_row_values,
                            subject_index=row_subject_index,
                            excluded_subject=subject_terms,
                        )
                        if finding:
                            status, kind, ev_val, reason = finding
                            add_check(
                                section, status, kind,
                                f"{table_prefix} · {title} ({row_label} / {col_name})",
                                qty["raw"], ev_val, reason, cue_ids, scene_ids,
                            )
            table_text = " ".join([
                title, *columns, *(facts_text(c) for r in rows for c in r if c is not None),
            ])
            for tok, pair in _suspicious_terms(table_text, speech_texts, ocr_texts):
                add_check(
                    section, "needs_check", "term",
                    f"{table_prefix} · {title}", tok, pair,
                    "직접 연결된 대사와 화면 OCR의 용어 표기가 다릅니다",
                    cue_ids, scene_ids,
                )

        # 2. Verify graphs
        for g_idx in section.get("graphs", []):
            graph = structured["graphs"][g_idx]
            cue_ids = graph.get("cue_ids") or []
            scene_ids = graph.get("scene_ids") or []
            if not cue_ids and not scene_ids:
                continue
            speech_texts, ocr_texts, clauses = _gather_evidence(cue_ids, scene_ids, cache)
            title = facts_text(graph.get("title")) or graph_prefix
            x_label = facts_text(graph.get("x_label"))
            y_label = facts_text(graph.get("y_label"))
            axis_label = y_label
            y_unit = extract_header_unit(axis_label)
            if y_unit is None:
                if axis_label.lower() in _UNIT_LOWS:
                    y_unit = _norm_unit(axis_label)
                elif symbol := _RATE_SUFFIX_RE.search(axis_label):
                    y_unit = _norm_unit(symbol.group())
            labels = graph.get("labels") or []
            label_terms_list = [_coordinate_subject(lbl) for lbl in labels]
            label_subject_index = _SubjectIndex(label_terms_list)
            title_periods = extract_periods(title)
            value_axis_periods = extract_periods(y_label)
            graph_periods = _resolve_scoped_periods(value_axis_periods, set(), set(), title_periods)
            y_terms = _extract_terms(y_label, exclude_generic=True)
            for series in graph.get("series") or []:
                s_name = facts_text(series.get("name"))
                s_terms = _extract_terms(s_name, exclude_generic=True)
                for l_idx, (lbl, val) in enumerate(zip(labels, series.get("values") or [])):
                    qtys = extract_quantities(val, default_unit=y_unit)
                    if not qtys:
                        continue
                    row_subject = label_terms_list[l_idx]
                    subject_terms = row_subject
                    if s_terms:
                        y_extra = [t for t in y_terms if t not in s_terms and t not in subject_terms]
                        metric_groups = [[*s_terms, *y_extra]]
                    elif y_terms:
                        metric_groups = [y_terms]
                    else:
                        title_metric = _extract_terms(title, exclude_generic=True)
                        metric_groups = [title_metric] if title_metric else []
                    lbl_text = facts_text(lbl)
                    label_periods = extract_periods(lbl_text)
                    series_periods = _axis_periods(s_name, "", label_periods)
                    coordinate_periods = _axis_periods(lbl_text, x_label, series_periods | graph_periods)
                    if not subject_terms and metric_groups:
                        subject_terms = _title_subject(
                            title, metric_groups[0],
                            time_coordinate=(metric_groups[0] == y_terms and bool(
                                coordinate_periods or _RELATIVE_TIME_RE.fullmatch(lbl_text)
                            )),
                        )
                    item_periods = _resolve_scoped_periods(
                        extract_periods(str(val)),
                        series_periods,
                        coordinate_periods,
                        graph_periods,
                    )
                    relative_periods = _document_relative_periods(
                        (f"{s_name} {lbl_text}", series_periods | coordinate_periods),
                        (y_label, value_axis_periods),
                        (title, title_periods),
                    )
                    if relative_periods:
                        item_periods = {period for period in item_periods if period.kind != "calendar"}
                    finding = _compare_quantity(
                        {**qtys[0], "relative_periods": relative_periods},
                        item_periods, subject_terms, metric_groups, (), clauses,
                        subject_index=label_subject_index,
                        excluded_subject=row_subject,
                    )
                    if finding:
                        status, kind, ev_val, reason = finding
                        add_check(
                            section, status, kind,
                            f"{graph_prefix} · {title} ({s_name} / {lbl_text})",
                            qtys[0]["raw"], ev_val, reason, cue_ids, scene_ids,
                        )
            graph_text = " ".join([
                title, y_label, *(facts_text(lbl) for lbl in labels),
                *(facts_text(s.get("name")) for s in graph.get("series") or []),
            ])
            for tok, pair in _suspicious_terms(graph_text, speech_texts, ocr_texts):
                add_check(
                    section, "needs_check", "term",
                    f"{graph_prefix} · {title}", tok, pair,
                    "직접 연결된 대사와 화면 OCR의 용어 표기가 다릅니다",
                    cue_ids, scene_ids,
                )

        # 3. Check suspicious terms in blocks citing both speech and screen
        for block in section.get("blocks", []):
            cue_ids = block.get("cue_ids") or []
            scene_ids = block.get("scene_ids") or []
            if not cue_ids or not scene_ids:
                continue
            speech_texts, ocr_texts, _ = _gather_evidence(cue_ids, scene_ids, cache)
            for tok, pair in _suspicious_terms(block.get("text", ""), speech_texts, ocr_texts):
                add_check(
                    section, "needs_check", "term",
                    f"{body_prefix} · {block.get('id', section['id'])}", tok, pair,
                    "직접 연결된 대사와 화면 OCR의 용어 표기가 다릅니다",
                    cue_ids, scene_ids,
                )

    return checks
