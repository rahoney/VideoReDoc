from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable

import pysrt

JSON_ARRAY_RE = re.compile(r"\[\s*\{.*?\}\s*\]", re.DOTALL)
LABEL_RE = re.compile(r"^(?:교정|수정|답변|결과|자막)\s*[:：]\s*", re.IGNORECASE)
DEFAULT_DICT_PATH = Path(__file__).resolve().parent / "dictionary" / "stock_ko.json"
NO_DICTIONARY_FINGERPRINT = "no_dictionary"

CHART_LINE_RE = re.compile(r"(?:11선|21선|61선|121선|1봉)")
# Matches \d+조 only in share/trading context (e.g. 80조 샀다, 49조 사졌네) or 천조/억조, avoiding normal market cap (시총 100조 원)
QUANTITY_ANOMALY_RE = re.compile(
    r"(?:[0-9만천억,]+|\b)\s*(?:천조|억조|\d+\s*조(?=\s*(?:사|매수|매도|팔|체결|주문|걸어|담|갖고|들고|보유|샀|판|담았|사졌|사줬|들어가)))"
)
# Matches amount expressions (e.g. 100만 원치) while excluding negative verb forms (원치 않는, 원치 않다)
AMOUNT_ANOMALY_RE = re.compile(r"(?:[0-9만천억조백십,]+)\s*원치(?!\s*않)")
UNSPACED_RUN_RE = re.compile(r"[가-힣]{11,}|[가-힣0-9]+[\.\?!][가-힣0-9]+")


def load_stock_dictionary(dict_path: Path | str | None = None) -> dict:
    """Load Korean stock terms and suspect patterns from dictionary JSON."""
    target_path = Path(dict_path) if dict_path else DEFAULT_DICT_PATH
    return json.loads(target_path.read_text(encoding="utf-8"))


def get_dictionary_fingerprint(dict_path: Path | str | None = None) -> str:
    """Compute a version and content hash for cache invalidation."""
    target_path = Path(dict_path) if dict_path else DEFAULT_DICT_PATH
    if not target_path.exists():
        return "missing_dictionary"
    try:
        raw_bytes = target_path.read_bytes()
        dict_data = json.loads(raw_bytes.decode("utf-8"))
        version = str(dict_data.get("version", "1.0")).strip()
        content_hash = hashlib.sha256(raw_bytes).hexdigest()[:8]
        return f"{version}:{content_hash}"
    except Exception:
        return "invalid_dictionary_json"


def _report_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().replace("\t", " ")


def _normalized(text: str) -> str:
    return re.sub(r"[\s\.,!?！？。、~…]+", "", text).lower()


def apply_rule_replacements(
    text: str,
    replacements: list[dict],
) -> tuple[str, list[str]]:
    """Apply deterministic rule-based replacements from dictionary."""
    modified = text
    applied: list[str] = []
    for item in replacements:
        if not isinstance(item, dict):
            continue
        wrong = item.get("wrong", "")
        correct = item.get("correct", "")
        if not wrong or not correct or wrong == correct:
            continue
        if wrong and wrong[0].isdigit():
            pattern = re.compile(rf"(?<!\d){re.escape(wrong)}")
            if pattern.search(modified):
                modified = pattern.sub(correct, modified)
                applied.append(f"{wrong}->{correct}")
        else:
            if wrong in modified:
                modified = modified.replace(wrong, correct)
                applied.append(f"{wrong}->{correct}")
    return modified, applied


def _repeated_token_reason(text: str) -> str | None:
    tokens = [token for token in re.split(r"\s+", text.strip()) if token]
    if len(tokens) >= 3:
        for left, right in zip(tokens, tokens[1:]):
            if len(left) >= 2 and left == right and not left.isdigit():
                return f"repeated_token:{left}"
    compact_ko = re.sub(r"[\s0-9,\.\?!~…]+", "", text)
    if compact_ko and re.search(r"([가-힣]{1,3})\1\1", compact_ko):
        return "repeated_syllable_run"
    return None


def detect_sentence_anomalies(
    text: str, suspect_terms: set[str], *, stock: bool = True
) -> list[str]:
    """Detect domain suspect terms, chart notation anomalies, and repetition artifacts."""
    reasons: list[str] = []
    compact = _normalized(text)

    for term in suspect_terms:
        if _normalized(term) in compact:
            reasons.append(f"suspect_term:{term}")

    if stock and CHART_LINE_RE.search(text):
        reasons.append("chart_line_anomaly")
    if stock and QUANTITY_ANOMALY_RE.search(text):
        reasons.append("quantity_unit_anomaly")
    if stock and AMOUNT_ANOMALY_RE.search(text):
        reasons.append("amount_unit_anomaly")
    if UNSPACED_RUN_RE.search(text):
        reasons.append("unspaced_run_anomaly")

    rep_reason = _repeated_token_reason(text)
    if rep_reason:
        reasons.append(rep_reason)

    return reasons


def cluster_suspect_indices(
    suspect_indices: list[int],
    max_gap: int = 4,
    max_cluster_size: int = 8,
) -> list[list[int]]:
    """Group suspect cue indices into contiguous or closely located clusters.

    This ensures that when suspect cues are sent to the LLM, they are surrounded
    by their actual local dialogue context rather than bundling disconnected lines.
    """
    if not suspect_indices:
        return []

    clusters: list[list[int]] = []
    current_cluster: list[int] = [suspect_indices[0]]

    for idx in suspect_indices[1:]:
        if (idx - current_cluster[-1] <= max_gap) and (
            len(current_cluster) < max_cluster_size
        ):
            current_cluster.append(idx)
        else:
            clusters.append(current_cluster)
            current_cluster = [idx]
    if current_cluster:
        clusters.append(current_cluster)
    return clusters


def get_relevant_protected_terms(
    targets: list[dict],
    context_cues: list[dict],
    all_protected: list[str],
) -> list[str]:
    """Extract protected terms relevant to the current dialogue context."""
    combined = " ".join([c["text"] for c in targets + context_cues])
    present = [p for p in all_protected if p in combined]
    core_terms = [
        "전고점",
        "전저점",
        "눌림목",
        "돌파매매",
        "이동평균선",
        "양봉",
        "음봉",
        "도지",
        "코스피",
        "코스닥",
        "평단가",
        "예수금",
    ]
    merged = list(
        dict.fromkeys(present + [t for t in core_terms if t in all_protected])
    )
    return merged[:25]


def _extract_json_array(raw: str) -> list[dict]:
    """Extract a JSON array from a strict or markdown-wrapped LLM response."""
    cleaned = raw.strip()
    if "```" in cleaned:
        cleaned = re.sub(r"```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = cleaned.replace("```", "").strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        match = JSON_ARRAY_RE.search(cleaned)
        if not match:
            return []
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []


def _clean_candidate(text: object) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = text.strip()
    cleaned = LABEL_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _validate_candidate(
    source: str, candidate: str, protected_terms: list[str]
) -> bool:
    """Reject obvious LLM leakage, length explosions, or mutated protected terms."""
    if not candidate or "```" in candidate:
        return False
    if any(
        token in candidate
        for token in ("<think>", "</think>", "원문:", "교정문:", "답변:")
    ):
        return False
    max_len = max(80, len(source.strip()) * 4 + 24)
    if len(candidate) > max_len:
        return False

    # Ensure protected terms present in source are preserved in candidate
    for p in protected_terms:
        if p in source and p not in candidate:
            return False

    return True


def get_source_fingerprint(source_path: Path | str) -> str:
    """Compute a content hash for the source input SRT for cache invalidation."""
    target_path = Path(source_path)
    if not target_path.exists() or target_path.stat().st_size == 0:
        return "none"
    try:
        raw_bytes = target_path.read_bytes()
        return hashlib.sha256(raw_bytes).hexdigest()[:8]
    except Exception:
        return "unknown"


def _build_prompt(
    targets: list[dict],
    dialogue_context: list[dict],
    protected_terms: list[str] | None = None,
    *,
    is_general: bool = False,
) -> str:
    protected_info = ""
    if protected_terms:
        protected_info = (
            f"\n[보호 단어 (종목명/전문용어 - 임의 변경 금지)]\n"
            f"{', '.join(protected_terms)}\n"
        )

    if is_general:
        task = """너는 한국어 영상 음성인식(STT) 자막 교정 전문가다.

아래 자막은 실제 대화 음성을 받아쓴 결과라 동음이의어 오인식, 발음 뭉개짐, 잘못된 띄어쓰기가 있을 수 있다.
[주변 대화 문맥]과 교정 대상 앞뒤 문장을 참고해 [교정 대상]의 명백한 오인식, 맞춤법, 띄어쓰기만 고쳐라.
원문의 정보, 고유명사, 숫자와 자막별 문장 범위를 유지하라."""
    else:
        task = """너는 한국어 주식/트레이딩 영상 음성인식(STT) 자막 교정 전문가다.

아래 자막은 실제 대화 음성을 받아쓴 결과라 동음이의어 오인식, 발음 뭉개짐, 잘못된 띄어쓰기, 주식 용어 왜곡이 있을 수 있다.
[주변 대화 문맥]의 전체 흐름(앞뒤 및 중간 문장)을 참고하여 [교정 대상]에 해당하는 자막만 자연스럽고 정확한 주식 대화로 교정하라."""

    return f"""{task}
{protected_info}
규칙:
1. 반드시 [교정 대상]에 주어진 모든 자막 ID에 대해 교정 결과를 빠짐없이 반환하라.
2. [주변 대화 문맥]은 대화 흐름 파악용이며 결과 JSON에 절대 포함하지 마라.
3. 화자의 원래 의미, 어투(존댓말/반말/구어체/감정)를 그대로 유지하라.
4. 확실하지 않은 문장은 원문을 그대로 유지하라.
5. 설명, 해설, 마크다운 없이 오직 순수한 JSON 배열만 반환하라.

[주변 대화 문맥 (참고용, 결과에 포함 금지)]
{json.dumps(dialogue_context, ensure_ascii=False)}

[교정 대상 (반드시 아래 모든 id를 포함하여 반환)]
{json.dumps(targets, ensure_ascii=False)}

반드시 다음 형식의 JSON 배열로만 응답하라:
[{{"id": 1, "text": "교정된 문장"}}]
"""


def correct_korean_srt(
    input_srt: Path | str,
    output_srt: Path | str,
    report_tsv: Path | str | None = None,
    *,
    dict_path: Path | str | None = None,
    profile: str | None = None,
    max_gap: int = 4,
    max_cluster_size: int | None = None,
    context_window: int = 3,
    review: Callable[[str], str] | None = None,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> Path:
    """Review general subtitles in batches, or use stock rules and targeted AI review."""
    source_path = Path(input_srt)
    output_path = Path(output_srt)
    report_path = Path(report_tsv) if report_tsv else None
    source_fp = get_source_fingerprint(source_path) if report_path else ""

    subs = pysrt.open(str(source_path), encoding="utf-8")
    if not subs:
        raise ValueError(f"자막 파일이 비어있습니다: {source_path}")

    is_general = profile in ("general", "none")
    if is_general:
        dict_data = {}
        dict_fp = NO_DICTIONARY_FINGERPRINT
    else:
        dict_data = load_stock_dictionary(dict_path)
        dict_fp = get_dictionary_fingerprint(dict_path)
    replacements = dict_data.get("replacements", [])
    protected_terms = dict_data.get("protected_terms", [])
    suspect_terms_raw = dict_data.get("suspect_terms", [])

    suspect_term_strings: set[str] = set()
    for item in suspect_terms_raw:
        if isinstance(item, dict) and "term" in item:
            suspect_term_strings.add(str(item["term"]).strip())
        elif isinstance(item, str):
            suspect_term_strings.add(item.strip())
    suspect_term_strings = {t for t in suspect_term_strings if t}

    # 2. Rule replacements and anomaly tracking
    cues_orig: list[dict] = [
        {"id": sub.index, "text": sub.text.replace("\n", " ").strip()} for sub in subs
    ]
    cues_working: list[dict] = []
    rule_applied_map: dict[int, list[str]] = {}
    suspect_map: dict[int, list[str]] = {}

    for cue in cues_orig:
        cid = cue["id"]
        orig_text = cue["text"]
        replaced_text, applied_rules = apply_rule_replacements(orig_text, replacements)
        cues_working.append({"id": cid, "text": replaced_text})
        if applied_rules:
            rule_applied_map[cid] = applied_rules

        if is_general:
            anomalies = ["general_review"] if replaced_text else []
        else:
            anomalies = detect_sentence_anomalies(replaced_text, suspect_term_strings)
        if anomalies:
            suspect_map[cid] = anomalies

    # Track final corrected texts, statuses, and reasons
    final_texts: dict[int, str] = {cue["id"]: cue["text"] for cue in cues_working}
    final_status: dict[int, str] = {}
    final_reason: dict[int, str] = {}

    for cue in cues_orig:
        cid = cue["id"]
        if cid in rule_applied_map:
            final_status[cid] = "rule_corrected"
            final_reason[cid] = f"rule:{','.join(rule_applied_map[cid])}"
        else:
            final_status[cid] = "kept"
            final_reason[cid] = "unchanged"

    # 3. Group review targets by proximity
    suspect_indices = [
        idx for idx, cue in enumerate(cues_working) if cue["id"] in suspect_map
    ]
    review_label = "범용" if is_general else "의심구간"
    if max_cluster_size is None:
        max_cluster_size = 24 if is_general else 8
    clusters = cluster_suspect_indices(
        suspect_indices, max_gap=max_gap, max_cluster_size=max_cluster_size
    )
    total_clusters = len(clusters)

    if review is not None and total_clusters > 0:
        for cluster_no, cluster_idxs in enumerate(clusters, 1):
            targets = [cues_working[i] for i in cluster_idxs]
            expected_ids = {t["id"] for t in targets}

            start_idx = cluster_idxs[0]
            end_idx = cluster_idxs[-1]

            ctx_start = max(0, start_idx - context_window)
            ctx_end = min(len(cues_working), end_idx + 1 + context_window)

            # Full continuous dialogue context around and between targets
            dialogue_context = [
                cues_orig[i]
                for i in range(ctx_start, ctx_end)
                if cues_orig[i]["id"] not in expected_ids
            ]

            relevant_protected = get_relevant_protected_terms(
                targets, dialogue_context, protected_terms
            )

            if progress_callback:
                progress_callback(
                    cluster_no,
                    total_clusters,
                    f"한국어 AI {review_label} 교정 ({cluster_no}/{total_clusters})",
                )

            by_id: dict[int, str] = {}
            reason = "ok"

            for _attempt in range(3):
                try:
                    prompt = _build_prompt(
                        targets,
                        dialogue_context,
                        protected_terms=relevant_protected,
                        is_general=is_general,
                    )
                    raw = review(prompt)
                    parsed = _extract_json_array(raw)

                    candidate_map: dict[int, str] = {}
                    for item in parsed:
                        try:
                            cid = int(item.get("id"))
                        except (AttributeError, TypeError, ValueError):
                            continue
                        candidate = _clean_candidate(item.get("text"))
                        source_cue = next(
                            (c["text"] for c in targets if c["id"] == cid), ""
                        )
                        if source_cue and _validate_candidate(
                            source_cue, candidate, relevant_protected
                        ):
                            candidate_map[cid] = candidate

                    # Strict check: Require ALL target IDs to be returned and valid
                    if set(candidate_map.keys()) == expected_ids:
                        by_id = candidate_map
                        break
                except (OSError, RuntimeError):
                    raise
                except Exception as exc:  # noqa: BLE001
                    reason = f"llm_error:{type(exc).__name__}"

            if not by_id:
                reason = reason if reason != "ok" else "missing_or_invalid_target_ids"

            for target in targets:
                cid = target["id"]
                before_ai = target["text"]
                after_ai = by_id.get(cid, before_ai)
                final_texts[cid] = after_ai

                reasons_str = ";".join(suspect_map.get(cid, ["suspect"]))
                if after_ai != before_ai:
                    if cid in rule_applied_map:
                        final_status[cid] = "changed"
                        final_reason[cid] = (
                            f"rule_and_llm:{','.join(rule_applied_map[cid])};ai({reasons_str})"
                        )
                    else:
                        final_status[cid] = "changed"
                        final_reason[cid] = f"llm_correction({reasons_str})"
                else:
                    if not by_id:
                        final_status[cid] = "fallback"
                        final_reason[cid] = reason
                    else:
                        if cid not in rule_applied_map:
                            final_status[cid] = "kept"
                            final_reason[cid] = f"llm_kept({reasons_str})"

    # 4. Save corrected SRT preserving timings
    for sub in subs:
        if is_general and final_status[sub.index] != "changed":
            continue
        sub.text = final_texts.get(sub.index, sub.text)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = output_path.with_name(f".{output_path.name}.tmp")
    try:
        subs.save(str(temp_path), encoding="utf-8")
        temp_path.replace(output_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()

    # 5. Write the TSV report with dictionary, input and model metadata.
    if report_path:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"# dict_fingerprint: {dict_fp}",
            f"# source_fingerprint: {source_fp}",
            f"# review: {'model' if review else 'rules'}",
            "id\tsource\tcorrected\tstatus\treason",
        ]
        for cue in cues_orig:
            cid = cue["id"]
            orig = cue["text"]
            corr = final_texts.get(cid, orig)
            st = final_status.get(cid, "kept")
            rs = final_reason.get(cid, "unchanged")
            lines.append(
                f"{cid}\t{_report_text(orig)}\t{_report_text(corr)}\t{st}\t{rs}"
            )
        report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return output_path
