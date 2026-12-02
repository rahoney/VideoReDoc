import re
from dataclasses import dataclass

import pysrt

JA_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")

HALLUCINATION_PATTERNS = [
    "ご視聴ありがとうございました",
    "ご清聴ありがとうございました",
    "お疲れ様でした",
    "おやすみなさい",
    "おはようございます",
    "チャンネル登録",
    "高評価",
    "概要欄",
    "字幕",
    "提供",
    "次回予告",
    "株式会社",
    "作詞",
    "作曲",
    "編曲",
    "山口 博",
    "スポンサー",
    "ニュース",
    "番組",
    "早送り",
    "次の動画",
    "日本語の会話音声",
]

SUSPECT_PATTERNS = [
    "年間",
    "この年間",
    "こんな年間",
    "ご覧のスポンサー",
    "ご覧の",
    "概要欄",
    "チャンネル",
    "登録",
    "広告",
    "配信",
]

VOCALIZATION_TOKENS = [
    "あ",
    "あっ",
    "ああ",
    "う",
    "うう",
    "うぅ",
    "ん",
    "んっ",
    "んん",
    "はぁ",
    "はぁっ",
    "はあ",
    "いや",
    "だめ",
    "そこ",
    "もっと",
]


@dataclass
class QualityDecision:
    action: str
    reason: str
    text: str


def report_text(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().replace("\t", " ")


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def is_vocalization_like(text: str) -> bool:
    compact = re.sub(r"[\s、。,.!?！？ー～~…]+", "", text)
    if not compact:
        return False
    token_pattern = "|".join(
        re.escape(t) for t in sorted(VOCALIZATION_TOKENS, key=len, reverse=True)
    )
    return bool(re.fullmatch(f"(?:{token_pattern})+", compact))


def compress_excessive_repeats(text: str, max_run: int = 3) -> tuple[str, bool]:
    tokens = normalize_text(text).split()
    if len(tokens) < max_run + 2:
        return text, False
    out = []
    run_token = ""
    run_len = 0
    changed = False
    for token in tokens:
        if token == run_token:
            run_len += 1
        else:
            run_token = token
            run_len = 1
        if run_len <= max_run:
            out.append(token)
        elif run_len == max_run + 1:
            out.append("…")
            changed = True
        else:
            changed = True
    return " ".join(out), changed


def assess_text(text: str, compress_repeats: bool = True) -> QualityDecision:
    cleaned = normalize_text(text)
    if not cleaned:
        return QualityDecision("drop", "empty", "")
    if any(pattern in cleaned for pattern in HALLUCINATION_PATTERNS):
        return QualityDecision("drop", "hallucination_phrase", cleaned)
    if compress_repeats and is_vocalization_like(cleaned):
        compressed, changed = compress_excessive_repeats(cleaned)
        if changed:
            return QualityDecision("keep", "compressed_vocal_repeat", compressed)
        return QualityDecision("keep", "preserve_vocalization", cleaned)
    if any(pattern in cleaned for pattern in SUSPECT_PATTERNS):
        return QualityDecision("suspect", "suspect_context_term", cleaned)
    return QualityDecision("keep", "ok", cleaned)


def audit_srt(
    subs: pysrt.SubRipFile,
    drop_hallucinations: bool = True,
    compress_repeats: bool = True,
) -> tuple[pysrt.SubRipFile, list[str]]:
    out = pysrt.SubRipFile()
    rows = ["index\tstart\tend\tduration_sec\taction\treason\ttext\tnew_text"]
    for sub in subs:
        dur_s = (sub.end.ordinal - sub.start.ordinal) / 1000.0
        decision = assess_text(sub.text, compress_repeats=compress_repeats)
        rows.append(
            f"{sub.index}\t{sub.start}\t{sub.end}\t{dur_s:.3f}"
            f"\t{decision.action}\t{decision.reason}\t{report_text(sub.text)}\t{report_text(decision.text)}"
        )
        if decision.action == "drop" and drop_hallucinations:
            continue
        item = pysrt.SubRipItem(
            index=0,
            start=sub.start,
            end=sub.end,
            text=decision.text,
        )
        out.append(item)
    out.clean_indexes()
    return out, rows


def audit_srt_file(
    srt_path,
    report_path,
    drop_hallucinations: bool = True,
    compress_repeats: bool = True,
    language: str = "ja",
) -> None:
    if language == "ko":
        from .stt_quality_ko import audit_srt_file_ko

        audit_srt_file_ko(srt_path, report_path)
        return

    subs = pysrt.open(str(srt_path), encoding="utf-8")
    cleaned, rows = audit_srt(
        subs,
        drop_hallucinations=drop_hallucinations,
        compress_repeats=compress_repeats,
    )
    # Suspect words can be genuine technical vocabulary. The audit is read-only.
    report_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
