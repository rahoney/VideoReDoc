"""
Korean STT Subtitle Quality Audit Module.
"""

from pathlib import Path

import pysrt

from .korean_correct import detect_sentence_anomalies, load_stock_dictionary


def audit_srt_file_ko(
    srt_path: Path | str, report_path: Path | str | None = None, *, stock: bool = False
) -> dict:
    p = Path(srt_path)
    if not p.exists():
        return {"error": "file_not_found"}

    subs = pysrt.open(str(p), encoding="utf-8")
    rep_p = Path(report_path) if report_path else p.with_suffix(".quality.tsv")

    dict_data = load_stock_dictionary() if stock else {}
    suspect_terms = set(dict_data.get("suspect_terms", []))

    issues = []
    prev_sub = None
    report_lines = ["# quality_report", "index\tstart\tend\ttext\tstatus\treasons"]

    for idx, sub in enumerate(subs, 1):
        reasons = []
        text = sub.text.strip()

        # Check overlap with previous cue
        if prev_sub is not None and sub.start < prev_sub.end:
            reasons.append("overlap_previous")

        duration_ms = sub.end.ordinal - sub.start.ordinal
        if duration_ms < 200:
            reasons.append("too_short")
        elif duration_ms > 15000:
            reasons.append("too_long")

        # Sentence anomalies
        anomalies = detect_sentence_anomalies(text, suspect_terms, stock=stock)
        if anomalies:
            reasons.extend(anomalies)

        status = "suspect" if reasons else "ok"
        report_lines.append(
            f"{idx}\t{sub.start}\t{sub.end}\t{text}\t{status}\t{','.join(reasons) if reasons else 'none'}"
        )
        if reasons:
            issues.append({"index": idx, "text": text, "reasons": reasons})

        prev_sub = sub

    rep_p.write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    return {"total_cues": len(subs), "issues_count": len(issues), "issues": issues}
