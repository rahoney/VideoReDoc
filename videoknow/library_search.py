"""Local SQLite FTS5 natural-language search, persistent chat store, web search, artifacts, and streaming AI Q&A."""

from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import time
from typing import Iterator
import uuid

from .config import (
    DEFAULT_OUTPUT_LANGUAGE,
    DEFAULT_SYNTHESIS,
    chat_model,
    output_language_names,
)
from .custom_ai import CustomApiError, custom_provider_by_backend, stream_custom_api_text
from .delivery import manifest_role_files
from .plan_o.encoding import CACHE_BREAK
from .plan_o.route import Budget
from .plan_o.synthesis import cli_command, cli_result
from .storage import atomic_text
from .web_search import search_web

_STAMP_SUFFIX_RE = re.compile(r"\s*\(\d{4}-\d{2}-\d{2}_\d{4}(?:-\d+)?\)$")
_HASH_SUFFIX_RE = re.compile(r"-[0-9a-f]{16}$")
_KO_SUFFIX_RE = re.compile(
    r"(?:에서|에서는|에는|에도|으로|로는|부터|까지|처럼|보다|하고|이나|이며|"
    r"은|는|이|가|을|를|의|에|도|와|과|만|로|들|뭐야|뭔가|무엇|알려줘|설명해줘|요약해줘|찾아줘)$"
)
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "what", "how", "why",
    "who", "when", "where", "about", "into", "are", "was", "were", "can", "could",
    "would", "should", "tell", "me", "explain", "summarize", "summary", "find",
    "관련", "내용", "대해", "대해서", "알려줘", "설명해줘", "요약해줘", "정리해줘",
    "찾아줘", "무엇", "어떤", "어떻게", "어디", "언제", "왜", "영상", "문서", "부분",
})
_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9_.\-%+]+|[\u3040-\u30ff\u4e00-\u9fff\u0600-\u06ff]+")
_VALID_EFFORTS = frozenset({"low", "medium", "high"})
_VALID_WEB_MODES = frozenset({"auto", "on", "off"})

_GREETING_RE = re.compile(
    r"^(?:안녕\w*|반가\w*|하이|헬로|고마\w*|감사\w*|잘\s*알겠\w*|오케이|좋아\w*|"
    r"hi|hello|hey|thanks?|thank you|ok|okay|got it|nice|great)[!?.~\s]*$",
    re.I,
)
_TRANSFORM_ONLY_RE = re.compile(
    r"(?:방금|위(?:의|에)?|이전|앞(?:의|서)?)\s*(?:답변|내용|글|결과|코드|표).*(?:번역|바꿔|줄여|요약|다듬|수정|표로|코드로|html|css|svg|다이어그램|mermaid)|"
    r"^(?:translate|rewrite|shorten|format|convert)\s+(?:that|this|above|previous)",
    re.I,
)
_DOC_EXPLICIT_RE = re.compile(
    r"영상|문서|강의|자료|발표|화자|강사|아카이브|추출|정리된|저장된|video|document|lecture|slide|transcript|archived",
    re.I,
)
_WEB_TRIGGER_RE = re.compile(
    r"최신|현재|오늘|최근|뉴스|웹\s*검색|인터넷|검색해|사실\s*확인|팩트\s*체크|점검해|검증해|"
    r"주가|환율|시세|날씨|버전|출시|발표일|2025|2026|2027|"
    r"\b(?:latest|current|today|recent|news|web search|search online|fact[- ]?check|verify online|up[- ]to[- ]date|price|release)\b",
    re.I,
)
_ARTIFACT_BLOCK_RE = re.compile(
    r"```artifact:([^\s`\r\n]+)\s*\r?\n(.*?)```",
    re.S | re.I,
)
_ALLOWED_ARTIFACT_EXTS = frozenset({
    ".html", ".htm", ".css", ".js", ".svg", ".md", ".txt", ".json", ".csv", ".py", ".ts", ".sql", ".xml",
})
_WINDOWS_RESERVED_RE = re.compile(
    r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])",
    re.IGNORECASE,
)

_NATIVE_WEB_BACKENDS = frozenset({"codex", "agy", "claude"})
_MAX_SEARCH_HITS = 12
_MERMAID_BLOCK_RE = re.compile(r"```mermaid\s*\r?\n.*?```", re.S | re.I)
_CHART_BLOCK_RE = re.compile(r"```chart\s*\r?\n(.*?)```", re.S | re.I)
_KPI_BLOCK_RE = re.compile(r"```kpi\s*\r?\n.*?```", re.S | re.I)
_STEPS_BLOCK_RE = re.compile(r"```steps\s*\r?\n.*?```", re.S | re.I)


def _clock(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _section_heading(section: dict) -> str:
    blocks = section.get("blocks") or []
    if blocks:
        for line in str(blocks[0].get("text", "")).splitlines():
            clean = re.sub(r"^#+\s*", "", line.strip())
            if clean:
                return clean[:100]
    return _clock(float(section.get("start") or 0))


def _section_plain_text(section: dict, tables: list[dict]) -> str:
    parts = [str(blk.get("text", "")).strip() for blk in (section.get("blocks") or [])]
    for tidx in section.get("tables") or []:
        if isinstance(tidx, int) and 0 <= tidx < len(tables):
            tbl = tables[tidx]
            title = str(tbl.get("title") or "").strip()
            cols = " | ".join(str(c) for c in (tbl.get("columns") or []))
            rows = [
                " | ".join("" if v is None else str(v) for v in row)
                for row in (tbl.get("rows") or [])[:40]
            ]
            parts.append("\n".join(x for x in (title, cols, *rows) if x))
    return "\n\n".join(p for p in parts if p)


def _bundle_video_key(bundle_dir: Path, manifest: dict, data_path: Path) -> str:
    """Identify the logical source video so only the latest export per video is indexed."""
    for field in ("video_sha256", "source_video_sha256"):
        val = manifest.get(field)
        if isinstance(val, str) and val:
            return f"sha:{val}"
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
        meta = data.get("speech_metadata") or data.get("metadata") or {}
        if isinstance(meta, dict) and isinstance(meta.get("video_sha256"), str) and meta["video_sha256"]:
            return f"sha:{meta['video_sha256']}"
    except (OSError, ValueError, TypeError):
        pass
    stem = _STAMP_SUFFIX_RE.sub("", bundle_dir.name)
    stem = _HASH_SUFFIX_RE.sub("", stem).strip().casefold()
    return f"name:{stem or bundle_dir.name.casefold()}"


_HTML_TAG_RE = re.compile(r"</?(?:em|mark|strong|b|code|span|br)\b[^>]*>", re.I)
_TIME_PART_RE = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})")


def _strip_inline_html(text: str) -> str:
    return _HTML_TAG_RE.sub("", str(text or "")).strip()


def _parse_visual_range(text: str) -> tuple[float, float]:
    parts = _TIME_PART_RE.findall(str(text or ""))
    if not parts:
        return (0.0, 0.0)
    vals = [(int(h) if h else 0) * 3600.0 + int(m) * 60.0 + int(s) for h, m, s in parts[:2]]
    return (vals[0], vals[1] if len(vals) > 1 else vals[0])


def _visual_sections_from_json(data: dict) -> list[tuple[str, str, float, float, str]]:
    """Extract searchable (section_id, heading, start_sec, stop_sec, body) tuples from visual.json."""
    out: list[tuple[str, str, float, float, str]] = []
    overview_parts: list[str] = []
    lead = _strip_inline_html(data.get("lead") or "")
    if lead:
        overview_parts.append(lead)
    goals = [_strip_inline_html(g) for g in (data.get("goals") or []) if str(g).strip()]
    if goals:
        overview_parts.append("\n".join(f"- {g}" for g in goals))
    prereq = data.get("prerequisites")
    if isinstance(prereq, dict):
        need = [str(x).strip() for x in (prereq.get("need") or []) if str(x).strip()]
        rel = [str(x).strip() for x in (prereq.get("related") or []) if str(x).strip()]
        if need or rel:
            overview_parts.append(" · ".join([*need, *rel]))
    terms = [
        f"{_strip_inline_html(pair[0])}: {_strip_inline_html(pair[1])}"
        for pair in (data.get("terms") or [])
        if isinstance(pair, (list, tuple)) and len(pair) >= 2 and str(pair[0]).strip()
    ]
    if terms:
        overview_parts.append("\n".join(terms))
    final_lines = [_strip_inline_html(x) for x in (data.get("final") or []) if str(x).strip()]
    if final_lines:
        overview_parts.append("\n".join(final_lines))
    if overview_parts:
        title = _strip_inline_html(data.get("title") or "Overview") or "Overview"
        out.append(("overview", title[:100], 0.0, 0.0, "\n\n".join(overview_parts)))

    for idx, sec in enumerate(data.get("sections") or [], start=1):
        if not isinstance(sec, dict):
            continue
        sec_id = str(sec.get("id") or f"s{idx}")
        heading = _strip_inline_html(sec.get("heading") or f"Section {idx}")[:100]
        start_sec, stop_sec = _parse_visual_range(str(sec.get("time_range") or ""))
        chunks: list[str] = []
        for blk in sec.get("blocks") or []:
            if not isinstance(blk, dict):
                continue
            btype = str(blk.get("type") or "").lower()
            if btype in {"p", "sm", "say", "vid", "key"}:
                txt = _strip_inline_html(blk.get("text") or "")
                lbl = _strip_inline_html(blk.get("label") or "")
                if txt:
                    chunks.append(f"{lbl}: {txt}" if lbl else txt)
            elif btype == "pts":
                items = [_strip_inline_html(x) for x in (blk.get("items") or []) if str(x).strip()]
                if items:
                    chunks.append("\n".join(f"- {i}" for i in items))
            elif btype == "fig":
                cap = _strip_inline_html(blk.get("caption") or "")
                if cap:
                    chunks.append(cap)
            elif btype == "table":
                headers = " | ".join(_strip_inline_html(c) for c in (blk.get("headers") or []))
                rows = [
                    " | ".join(_strip_inline_html(cell) for cell in r)
                    for r in (blk.get("rows") or [])[:40]
                    if isinstance(r, list) and r
                ]
                tbl_txt = "\n".join(x for x in (headers, *rows) if x)
                if tbl_txt:
                    chunks.append(tbl_txt)
            elif btype == "eq":
                tex = str(blk.get("tex") or "").strip()
                cap = _strip_inline_html(blk.get("caption") or "")
                if tex or cap:
                    chunks.append(" — ".join(x for x in (tex, cap) if x))
        body = "\n\n".join(c for c in chunks if c)
        if heading or body:
            out.append((sec_id, heading, start_sec, stop_sec, body))
    return out


def _is_searchable_bundle(path: Path) -> tuple[dict, Path, str] | None:
    manifest_path = path / "export_manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict) or manifest.get("status") != "final":
        return None
    if manifest.get("kind") == "visual":
        vjson = path / "visual.json"
        if vjson.is_file():
            return manifest, vjson, "visual"
        return None
    roles = manifest_role_files(manifest)
    data_rel = roles.get("data.json") or ("data.json" if (path / "data.json").is_file() else None)
    if not data_rel:
        return None
    data_path = path / data_rel
    if not data_path.is_file():
        return None
    return manifest, data_path, "document"


def discover_latest_knowledge_docs(
    export_roots: list[Path],
    dest_to_job_id: dict[str, str],
) -> list[dict]:
    """Scan export directories and return the latest Knowledge & Visual Document per (kind, video)."""
    by_video: dict[str, dict] = {}
    seen_paths: set[str] = set()
    for parent in export_roots:
        if not parent.is_dir():
            continue
        for child in sorted(parent.iterdir()):
            if not child.is_dir() or child.is_symlink() or child.name.startswith("."):
                continue
            resolved = str(child.resolve())
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            found = _is_searchable_bundle(child)
            if found is None:
                continue
            manifest, data_path, doc_kind = found
            manifest_path = child / "export_manifest.json"
            try:
                st = manifest_path.stat()
            except OSError:
                continue
            vkey = _bundle_video_key(child, manifest, data_path)
            dedup_key = f"{doc_kind}:{vkey}"
            doc_id = dest_to_job_id.get(str(child)) or dest_to_job_id.get(resolved) or (
                "existing-" + sha256(str(child).encode()).hexdigest()[:24]
            )
            title = str(manifest.get("title") or child.name).strip() or child.name
            entry = {
                "doc_path": resolved,
                "doc_id": doc_id,
                "doc_kind": doc_kind,
                "title": title,
                "video_key": dedup_key,
                "mtime_ns": st.st_mtime_ns,
                "manifest_size": st.st_size,
                "data_path": data_path,
                "output_language": str(manifest.get("output_language") or DEFAULT_OUTPUT_LANGUAGE),
            }
            prev = by_video.get(dedup_key)
            if prev is None or entry["mtime_ns"] > prev["mtime_ns"]:
                by_video[dedup_key] = entry
    docs = list(by_video.values())
    docs.sort(key=lambda item: item["mtime_ns"], reverse=True)
    return docs


def _query_terms(query: str) -> list[str]:
    raw_tokens = _TOKEN_RE.findall(query.strip())
    terms: list[str] = []
    seen: set[str] = set()
    for tok in raw_tokens:
        low = tok.casefold()
        if len(low) < 2 or low in _STOPWORDS:
            continue
        candidates = [low]
        if re.fullmatch(r"[가-힣]+", low) and len(low) >= 3:
            stripped = _KO_SUFFIX_RE.sub("", low)
            if len(stripped) >= 2 and stripped != low:
                candidates.insert(0, stripped)
        for cand in candidates:
            if cand and cand not in _STOPWORDS and cand not in seen:
                seen.add(cand)
                terms.append(cand)
    return terms[:16]


def _make_snippet(body: str, terms: list[str], *, max_len: int = 240) -> str:
    clean = re.sub(r"\s+", " ", body).strip()
    if not clean:
        return ""
    low = clean.casefold()
    pos = -1
    for term in terms:
        idx = low.find(term)
        if idx != -1 and (pos == -1 or idx < pos):
            pos = idx
    if pos == -1:
        return clean[:max_len] + ("…" if len(clean) > max_len else "")
    start = max(0, pos - 70)
    end = min(len(clean), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return prefix + clean[start:end] + suffix


def _compact_whitespace(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def sanitize_artifact_name(raw_name: str) -> str | None:
    base = Path(raw_name.strip().replace("\\", "/")).name
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    if not base or len(base) > 120:
        return None
    ext = Path(base).suffix.lower()
    if ext not in _ALLOWED_ARTIFACT_EXTS:
        return None
    stem = base[:-len(ext)].strip(" .") or "output"
    if _WINDOWS_RESERVED_RE.fullmatch(stem):
        stem = "_" + stem
    return stem + ext


def save_chat_artifacts(text: str, export_dir: Path) -> list[dict]:
    """Extract ```artifact:<filename> blocks and save them safely to export_dir root."""
    matches = _ARTIFACT_BLOCK_RE.findall(text or "")
    if not matches:
        return []
    export_dir.mkdir(parents=True, exist_ok=True)
    saved: list[dict] = []
    for raw_name, content in matches[:5]:
        safe_name = sanitize_artifact_name(raw_name)
        if not safe_name:
            continue
        candidate = export_dir / safe_name
        if candidate.exists():
            stem = Path(safe_name).stem
            ext = Path(safe_name).suffix
            idx = 2
            while (export_dir / f"{stem}-{idx}{ext}").exists():
                idx += 1
            safe_name = f"{stem}-{idx}{ext}"
            candidate = export_dir / safe_name
        atomic_text(candidate, content.strip() + "\n")
        ext = Path(safe_name).suffix.lower()
        saved.append({
            "name": safe_name,
            "path": str(candidate),
            "url": f"/api/library/artifacts/{safe_name}",
            "previewable": ext in {".html", ".htm", ".svg"},
            "size": os.path.getsize(candidate),
        })
    return saved


def classify_chat_intent(
    query: str,
    *,
    doc_ids: list[str] | None,
    has_history: bool,
    web_mode: str,
) -> dict[str, bool]:
    """Fast local intent router: skip document search for pure conversational/transform turns."""
    cleaned = (query or "").strip()
    use_web = (
        True if web_mode == "on"
        else False if web_mode == "off"
        else bool(_WEB_TRIGGER_RE.search(cleaned))
    )
    if doc_ids:
        return {"check_docs": True, "require_docs": True, "use_web": use_web}
    if _GREETING_RE.fullmatch(cleaned):
        return {"check_docs": False, "require_docs": False, "use_web": False}
    if has_history and _TRANSFORM_ONLY_RE.search(cleaned):
        return {"check_docs": False, "require_docs": False, "use_web": use_web}
    explicit_doc = bool(_DOC_EXPLICIT_RE.search(cleaned))
    return {"check_docs": True, "require_docs": explicit_doc, "use_web": use_web}


def _mask_history_observations(text: str) -> str:
    """Observation masking: strip bulky generated artifacts/diagrams from older turns to save tokens."""
    if not text:
        return ""
    masked = _ARTIFACT_BLOCK_RE.sub(
        lambda m: f"[Generated file saved to export folder: {m.group(1)}]",
        text,
    )
    masked = _MERMAID_BLOCK_RE.sub("[Mermaid diagram omitted from history]", masked)

    def _summarize_chart(match: re.Match) -> str:
        try:
            obj = json.loads(match.group(1))
            title = str(obj.get("title") or "").strip()
            ctype = str(obj.get("type") or "chart").strip()
            return f"[Chart ({ctype}): {title or 'untitled'}]"
        except ValueError:
            return "[Chart omitted from history]"

    masked = _CHART_BLOCK_RE.sub(_summarize_chart, masked)
    masked = _KPI_BLOCK_RE.sub("[KPI summary cards omitted from history]", masked)
    masked = _STEPS_BLOCK_RE.sub("[Visual step cards omitted from history]", masked)
    return _compact_whitespace(masked)


def _compress_history(history: list[dict], existing_summary: str = "") -> tuple[str, list[dict]]:
    """Tiered memory optimization (no turn limit): keep last 6 turns verbatim (with observation masking)
    and roll older turns into a deduplicated episodic memory digest."""
    clean = [
        {"role": m["role"], "content": str(m.get("content") or "").strip()}
        for m in (history or [])
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and str(m.get("content") or "").strip()
    ]
    if len(clean) <= 6:
        recent = [
            {
                "role": m["role"],
                "content": _mask_history_observations(m["content"]) if m["role"] == "assistant" else m["content"],
            }
            for m in clean
        ]
        return existing_summary, recent

    older = clean[:-6]
    recent = [
        {
            "role": m["role"],
            "content": _mask_history_observations(m["content"]) if m["role"] == "assistant" else m["content"],
        }
        for m in clean[-6:]
    ]
    digest_lines: list[str] = []
    seen_lines: set[str] = set()
    if existing_summary:
        for line in existing_summary.splitlines():
            s = line.strip()
            if s and s not in seen_lines:
                seen_lines.add(s)
                digest_lines.append(s)
    for m in older:
        body = _mask_history_observations(m["content"]) if m["role"] == "assistant" else m["content"]
        snippet = re.sub(r"\s+", " ", body).strip()[:260]
        prefix = "U" if m["role"] == "user" else "A"
        entry = f"- {prefix}: {snippet}"
        if entry not in seen_lines:
            seen_lines.add(entry)
            digest_lines.append(entry)
    summary = "\n".join(digest_lines[-24:])
    return summary, recent


class ChatStore:
    """Persistent multi-thread conversation history in SQLite."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS chat_threads (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                profile TEXT NOT NULL,
                effort TEXT NOT NULL,
                scope TEXT NOT NULL DEFAULT 'all',
                web_mode TEXT NOT NULL DEFAULT 'auto',
                summary TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL,
                updated REAL NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS chat_messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                web_sources TEXT NOT NULL DEFAULT '[]',
                artifacts TEXT NOT NULL DEFAULT '[]',
                route TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_chat_msg_thread ON chat_messages(thread_id, created)")

    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return closing(conn)

    def list_threads(self) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                """SELECT t.*, (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.id) AS message_count
                   FROM chat_threads t ORDER BY t.updated DESC"""
            ).fetchall()
        return [dict(r) for r in rows]

    def get_thread(self, thread_id: str) -> dict:
        with self._conn() as conn:
            thread = conn.execute("SELECT * FROM chat_threads WHERE id = ?", (thread_id,)).fetchone()
            if thread is None:
                raise FileNotFoundError("대화를 찾을 수 없습니다")
            msgs = conn.execute(
                "SELECT * FROM chat_messages WHERE thread_id = ? ORDER BY created ASC",
                (thread_id,),
            ).fetchall()
        messages = []
        for m in msgs:
            d = dict(m)
            for col in ("sources", "web_sources", "artifacts"):
                try:
                    d[col] = json.loads(d[col] or "[]")
                except ValueError:
                    d[col] = []
            messages.append(d)
        return {**dict(thread), "messages": messages}

    def ensure_thread(
        self,
        thread_id: str | None,
        *,
        title: str,
        profile: str,
        effort: str,
        scope: str,
        web_mode: str,
    ) -> dict:
        now = time.time()
        with self._conn() as conn, conn:
            if thread_id:
                existing = conn.execute("SELECT * FROM chat_threads WHERE id = ?", (thread_id,)).fetchone()
                if existing is not None:
                    conn.execute(
                        "UPDATE chat_threads SET profile=?, effort=?, scope=?, web_mode=?, updated=? WHERE id=?",
                        (profile, effort, scope, web_mode, now, thread_id),
                    )
                    return dict(existing)
            tid = thread_id or uuid.uuid4().hex
            clean_title = re.sub(r"\s+", " ", title).strip()[:60] or "New Chat"
            conn.execute(
                """INSERT INTO chat_threads(id, title, profile, effort, scope, web_mode, summary, created, updated)
                   VALUES(?,?,?,?,?,?,'',?,?)""",
                (tid, clean_title, profile, effort, scope, web_mode, now, now),
            )
            return {
                "id": tid,
                "title": clean_title,
                "profile": profile,
                "effort": effort,
                "scope": scope,
                "web_mode": web_mode,
                "summary": "",
                "created": now,
                "updated": now,
            }

    def append_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str,
        sources: list[dict] | None = None,
        web_sources: list[dict] | None = None,
        artifacts: list[dict] | None = None,
        route: str = "",
        summary: str | None = None,
    ) -> str:
        msg_id = uuid.uuid4().hex
        now = time.time()
        with self._conn() as conn, conn:
            conn.execute(
                """INSERT INTO chat_messages(id, thread_id, role, content, sources, web_sources, artifacts, route, created)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    msg_id,
                    thread_id,
                    role,
                    content,
                    json.dumps(sources or [], ensure_ascii=False),
                    json.dumps(web_sources or [], ensure_ascii=False),
                    json.dumps(artifacts or [], ensure_ascii=False),
                    route,
                    now,
                ),
            )
            if summary is not None:
                conn.execute(
                    "UPDATE chat_threads SET summary=?, updated=? WHERE id=?",
                    (summary, now, thread_id),
                )
            else:
                conn.execute("UPDATE chat_threads SET updated=? WHERE id=?", (now, thread_id))
        return msg_id

    def delete_thread(self, thread_id: str) -> None:
        with self._conn() as conn, conn:
            conn.execute("DELETE FROM chat_messages WHERE thread_id = ?", (thread_id,))
            cur = conn.execute("DELETE FROM chat_threads WHERE id = ?", (thread_id,))
            if cur.rowcount == 0:
                raise FileNotFoundError("대화를 찾을 수 없습니다")


class LibraryIndex:
    """Incremental SQLite FTS5 search index over exported Knowledge Documents."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS docs (
                doc_path TEXT PRIMARY KEY,
                doc_id TEXT NOT NULL,
                doc_kind TEXT NOT NULL DEFAULT 'document',
                title TEXT NOT NULL,
                video_key TEXT NOT NULL,
                mtime_ns INTEGER NOT NULL,
                manifest_size INTEGER NOT NULL,
                section_count INTEGER NOT NULL,
                output_language TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS sections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_path TEXT NOT NULL,
                doc_id TEXT NOT NULL,
                doc_kind TEXT NOT NULL DEFAULT 'document',
                doc_title TEXT NOT NULL,
                section_id TEXT NOT NULL,
                heading TEXT NOT NULL,
                start_sec REAL NOT NULL,
                stop_sec REAL NOT NULL,
                body TEXT NOT NULL
            )""")
            # Safe schema upgrade for existing search.sqlite databases created before visual indexing
            for tbl in ("docs", "sections"):
                cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})")}
                if "doc_kind" not in cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN doc_kind TEXT NOT NULL DEFAULT 'document'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_sections_doc ON sections(doc_path)")
            conn.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS sections_fts USING fts5(
                doc_title, heading, body,
                content='sections', content_rowid='id',
                tokenize='unicode61 remove_diacritics 2'
            )""")

    def _conn(self):
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return closing(conn)

    def sync(self, export_roots: list[Path], dest_to_job_id: dict[str, str]) -> list[dict]:
        latest = discover_latest_knowledge_docs(export_roots, dest_to_job_id)
        latest_by_path = {d["doc_path"]: d for d in latest}
        with self._conn() as conn, conn:
            existing = {
                row["doc_path"]: dict(row)
                for row in conn.execute("SELECT * FROM docs")
            }
            removed = [p for p in existing if p not in latest_by_path]
            for path in removed:
                self._delete_doc(conn, path)

            for path, entry in latest_by_path.items():
                prev = existing.get(path)
                if (
                    prev is not None
                    and prev["mtime_ns"] == entry["mtime_ns"]
                    and prev["manifest_size"] == entry["manifest_size"]
                    and prev["doc_id"] == entry["doc_id"]
                    and prev.get("doc_kind", "document") == entry.get("doc_kind", "document")
                ):
                    continue
                if prev is not None:
                    self._delete_doc(conn, path)
                self._index_doc(conn, entry)

            rows = [
                {
                    "doc_id": r["doc_id"],
                    "doc_kind": r["doc_kind"] if "doc_kind" in r.keys() else "document",
                    "title": r["title"],
                    "section_count": r["section_count"],
                    "output_language": r["output_language"],
                    "mtime": r["mtime_ns"] / 1e9,
                }
                for r in conn.execute("SELECT * FROM docs ORDER BY mtime_ns DESC")
            ]
        return rows

    def _delete_doc(self, conn: sqlite3.Connection, doc_path: str) -> None:
        conn.execute(
            """INSERT INTO sections_fts(sections_fts, rowid, doc_title, heading, body)
               SELECT 'delete', id, doc_title, heading, body FROM sections WHERE doc_path = ?""",
            (doc_path,),
        )
        conn.execute("DELETE FROM sections WHERE doc_path = ?", (doc_path,))
        conn.execute("DELETE FROM docs WHERE doc_path = ?", (doc_path,))

    def _index_doc(self, conn: sqlite3.Connection, entry: dict) -> None:
        try:
            data = json.loads(entry["data_path"].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        doc_kind = entry.get("doc_kind", "document")
        if doc_kind == "visual":
            extracted = _visual_sections_from_json(data)
        else:
            tables = data.get("tables") or []
            extracted = [
                (
                    str(sec.get("id") or ""),
                    _section_heading(sec),
                    float(sec.get("start") or 0.0),
                    float(sec.get("stop") or 0.0),
                    _section_plain_text(sec, tables),
                )
                for sec in (data.get("sections") or [])
            ]
        conn.execute(
            """INSERT INTO docs(doc_path, doc_id, doc_kind, title, video_key, mtime_ns, manifest_size, section_count, output_language)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (
                entry["doc_path"],
                entry["doc_id"],
                doc_kind,
                entry["title"],
                entry["video_key"],
                entry["mtime_ns"],
                entry["manifest_size"],
                len(extracted),
                entry["output_language"],
            ),
        )
        for sec_id, heading, start_sec, stop_sec, body in extracted:
            cur = conn.execute(
                """INSERT INTO sections(doc_path, doc_id, doc_kind, doc_title, section_id, heading, start_sec, stop_sec, body)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    entry["doc_path"],
                    entry["doc_id"],
                    doc_kind,
                    entry["title"],
                    sec_id,
                    heading,
                    start_sec,
                    stop_sec,
                    body,
                ),
            )
            conn.execute(
                """INSERT INTO sections_fts(rowid, doc_title, heading, body)
                   VALUES(?,?,?,?)""",
                (cur.lastrowid, entry["title"], heading, body),
            )

    def search(
        self,
        query: str,
        *,
        export_roots: list[Path],
        dest_to_job_id: dict[str, str],
        doc_ids: list[str] | None = None,
        limit: int = 12,
    ) -> dict:
        docs = self.sync(export_roots, dest_to_job_id)
        cleaned = (query or "").strip()
        if not cleaned:
            return {"documents": docs, "hits": []}
        terms = _query_terms(cleaned)
        if not terms:
            terms = [cleaned.casefold()]

        allowed = set(doc_ids) if doc_ids else None
        scored: dict[int, tuple[float, dict]] = {}

        with self._conn() as conn:
            fts_tokens = [f'"{t.replace(chr(34), "")}"*' for t in terms if len(t) >= 2]
            if fts_tokens:
                fts_query = " OR ".join(fts_tokens)
                try:
                    for row in conn.execute(
                        """SELECT s.*, -bm25(sections_fts, 4.0, 3.0, 1.0) AS rank_score
                           FROM sections_fts
                           JOIN sections s ON s.id = sections_fts.rowid
                           WHERE sections_fts MATCH ?
                           ORDER BY rank_score DESC
                           LIMIT 60""",
                        (fts_query,),
                    ):
                        if allowed is not None and row["doc_id"] not in allowed:
                            continue
                        scored[row["id"]] = (float(row["rank_score"]) + 2.0, dict(row))
                except sqlite3.OperationalError:
                    pass

            if allowed is not None:
                placeholders = ",".join("?" for _ in allowed)
                sql = f"SELECT * FROM sections WHERE doc_id IN ({placeholders})"
                params: tuple = tuple(allowed)
            else:
                sql = "SELECT * FROM sections"
                params = ()
            for row in conn.execute(sql, params):
                title_l = row["doc_title"].casefold()
                head_l = row["heading"].casefold()
                body_l = row["body"].casefold()
                bonus = 0.0
                matched = 0
                for t in terms:
                    hit_here = False
                    if t in title_l:
                        bonus += 3.0
                        hit_here = True
                    if t in head_l:
                        bonus += 2.5
                        hit_here = True
                    if t in body_l:
                        bonus += 1.2 + min(body_l.count(t), 5) * 0.25
                        hit_here = True
                    if hit_here:
                        matched += 1
                if matched == 0:
                    continue
                coverage = matched / max(len(terms), 1)
                total = bonus * (0.6 + coverage)
                prev = scored.get(row["id"])
                if prev is None:
                    scored[row["id"]] = (total, dict(row))
                else:
                    scored[row["id"]] = (prev[0] + total, prev[1])

        ranked = sorted(scored.values(), key=lambda item: item[0], reverse=True)[:limit]
        hits = [
            {
                "doc_id": r["doc_id"],
                "doc_kind": r.get("doc_kind", "document"),
                "doc_title": r["doc_title"],
                "section_id": r["section_id"],
                "heading": r["heading"],
                "start": r["start_sec"],
                "stop": r["stop_sec"],
                "time_label": _clock(r["start_sec"]),
                "snippet": _make_snippet(r["body"], terms),
                "body": r["body"],
                "score": round(score, 3),
            }
            for score, r in ranked
        ]
        return {"documents": docs, "hits": hits}

    def fallback_sections(
        self,
        *,
        doc_ids: list[str] | None = None,
        limit: int = 6,
    ) -> list[dict]:
        with self._conn() as conn:
            if doc_ids:
                placeholders = ",".join("?" for _ in doc_ids)
                rows = conn.execute(
                    f"SELECT * FROM sections WHERE doc_id IN ({placeholders}) ORDER BY doc_id, start_sec LIMIT ?",
                    (*doc_ids, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sections ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            {
                "doc_id": r["doc_id"],
                "doc_kind": r["doc_kind"] if "doc_kind" in r.keys() else "document",
                "doc_title": r["doc_title"],
                "section_id": r["section_id"],
                "heading": r["heading"],
                "start": r["start_sec"],
                "stop": r["stop_sec"],
                "time_label": _clock(r["start_sec"]),
                "snippet": _make_snippet(r["body"], []),
                "body": r["body"],
                "score": 0.1,
            }
            for r in rows
        ]


def _resolve_model_for_effort(backend: str, model: str, effort: str) -> str:
    if backend == "agy":
        return re.sub(r"-(low|medium|high)$", f"-{effort}", model)
    return model


def _static_system_prompt(output_language: str, *, native_web: bool) -> str:
    """Bit-identical static prefix for optimal provider KV/prompt caching across turns."""
    try:
        en_name, _, native_name = output_language_names(output_language)
    except ValueError:
        en_name, native_name = "English", "English"
    script_note = ""
    if output_language == "zh-Hans":
        script_note = " Respond strictly in Simplified Chinese (简体中文)."
    elif output_language == "zh-Hant":
        script_note = " Respond strictly in Traditional Chinese (繁體中文)."

    web_rule = (
        "- Native web search is enabled for you: use it ONLY when checking recent/live facts, verifying claims, "
        "or answering questions beyond the provided video documents. Cite web sources with clean markdown links `[Title](https://...)`."
        if native_web
        else "- When live web search snippets (`[W1]`, `[W2]`) are provided below, cite them inline as `[W1]`, `[W2]` and clearly distinguish web updates from archived video content."
    )

    return "\n".join([
        f"You are VideoReDoc's expert knowledge & visual communication AI assistant. Respond in {en_name} ({native_name}).{script_note}",
        "",
        "## Grounding & Citations",
        "- When video document excerpts (`[1]`, `[2]`, ...) are provided, cite them inline accurately and never fabricate facts from documents.",
        web_rule,
        "- Never invoke local shell commands, file system tools, or code execution tools.",
        "",
        "## Visual Excellence & Default Structure for Summaries / Analyses",
        "- For trivial greetings or 1-line factual questions, reply briefly in plain text — NEVER force unnecessary visuals.",
        "- Whenever summarizing a document, explaining a concept/strategy, or comparing options, craft a scannable, visually rich brief:",
        "  1. Start with a high-signal executive callout (`> [!IMPORTANT]` or `> [!TIP]`).",
        "  2. Include at least one native visual block matched to the material (choose the best fit — do NOT skip visuals on summaries):",
        "     - 2–4 key figures, targets, dates, or verdicts → ```kpi stat cards.",
        "     - Numeric comparisons, trends, timelines with values, or proportions → ```chart JSON SVG chart.",
        "     - Multi-step workflows, roadmaps, or frameworks → ```steps visual cards (or ```mermaid for branching/architecture).",
        "  3. Use a crisp Markdown table for multi-item comparisons (format deltas like `+12.4%`, `-3.2%` and clean numbers like `1,250억원` for auto-alignment & green/red delta color).",
        "  4. Use GitHub-style colored callouts purposefully (`> [!IMPORTANT]`, `> [!TIP]`, `> [!WARNING]`, `> [!NOTE]`) and `==highlighted phrase==` sparingly for key takeaways.",
        "",
        "## Native Visual Blocks (```kpi, ```steps, ```chart)",
        "- **KPI Stat Cards (`kpi`)**: JSON array of 2–4 concise highlight cards (`tone`: `teal` | `indigo` | `amber` | `rose` | `emerald` | `slate`):",
        '  ```kpi',
        '  [{"label":"목표가","value":"120,000원","delta":"+24.5%","tone":"teal","note":"2027년 기준"},{"label":"손절 기준","value":"-3.0%","tone":"rose","note":"전저점 이탈 시"}]',
        '  ```',
        "- **Visual Flow / Roadmap Cards (`steps`)**: JSON object for clean numbered processes/stages (zero parse errors):",
        '  ```steps',
        '  {"title":"핵심 실행 3단계","items":[{"step":"01","title":"지표 점검","desc":"거시·금리 추세 확인","tone":"teal"},{"step":"02","title":"종목 선별","desc":"실적 성장률 비교","tone":"indigo"},{"step":"03","title":"분할 대응","desc":"리스크 관리 원칙 준수","tone":"amber"}]}',
        '  ```',
        "- **Interactive Quantitative Charts (`chart`)**: ALWAYS prefer ```chart over Mermaid xychart for numbers:",
        '  ```chart',
        '  {"type":"bar|horizontal-bar|line|area|donut|grouped-bar","title":"Chart Title","subtitle":"Optional unit/period","unit":"%","labels":["A","B","C"],"series":[{"name":"Series 1","values":[10,25,18]}]}',
        '  ```',
        "- Keep all JSON strictly valid (double quotes, numeric values only in chart `values`, no comments or trailing commas).",
        "",
        "## Zero-Error Mermaid Diagrams (```mermaid)",
        "- Use ```mermaid for processes, architectures, decision flows, hierarchies, or sequence interactions (`flowchart TD`, `flowchart LR`, `sequenceDiagram`, `stateDiagram-v2`).",
        "- STRICT SYNTAX RULES (Mermaid 12.x):",
        "  1. NEVER put a literal newline inside double quotes. Always use `<br/>` on ONE line: `F[\"2027년 목표<br/>매출 2배\"]`.",
        "  2. NEVER nest double quotes `\"` inside `[\"...\"]`; use single quotes `'` inside labels instead.",
        "  3. ALWAYS wrap node labels in double quotes `[\"...\"]` whenever they contain Korean, spaces, numbers, parentheses `()`, slashes `/`, colons `:`, or `%`.",
        "  4. ALWAYS wrap edge labels with punctuation in quotes: `A -->|\"조건 충족\"| B`.",
        "  5. For color hierarchy, define subtle editorial classes at the bottom (never harsh neon colors):",
        "     `classDef primary fill:#e6f6f3,stroke:#0d9488,color:#0f172a,stroke-width:1.5px`",
        "     `classDef accent fill:#eef2ff,stroke:#4f46e5,color:#0f172a,stroke-width:1.5px`",
        "     `classDef warn fill:#fef3c7,stroke:#d97706,color:#0f172a,stroke-width:1.5px`",
        "     `classDef muted fill:#f1f5f9,stroke:#64748b,color:#334155`",
        "",
        "## Standalone File Generation (```artifact:filename.ext)",
        "- When the user asks to create a standalone file (HTML page, CSS, interactive web app, SVG illustration, Markdown report, Python/JS code), wrap the full file inside ```artifact:filename.ext (e.g. ```artifact:dashboard.html or ```artifact:infographic.svg). It saves automatically to the user's export folder.",
    ])


def _build_chat_messages(
    query: str,
    hits: list[dict],
    web_hits: list[dict],
    history: list[dict],
    existing_summary: str,
    output_language: str,
    *,
    native_web: bool = False,
    suggest_web: bool = False,
) -> tuple[str, list[dict], str]:
    # Full lossless deduplicated excerpts (no artificial context truncation)
    context_blocks: list[str] = []
    seen_keys: set[tuple[str, str]] = set()
    for idx, hit in enumerate(hits, start=1):
        key = (hit["doc_id"], hit["section_id"])
        if key in seen_keys:
            continue
        seen_keys.add(key)
        body = _compact_whitespace(hit.get("body", ""))
        context_blocks.append(
            f"[{idx}] Document: {hit['doc_title']} | Section: {hit['heading']} | Time: {hit['time_label']}\n"
            f"{body}\n"
        )

    web_blocks: list[str] = []
    for idx, wh in enumerate(web_hits, start=1):
        web_blocks.append(
            f"[W{idx}] {wh['title']} ({wh['domain']}) — {wh['url']}\n{wh['snippet']}\n"
        )

    summary, recent_messages = _compress_history(history, existing_summary)
    static_system = _static_system_prompt(output_language, native_web=native_web)

    # Keep dynamic per-turn context out of the static system prefix to maximize KV prompt cache hits
    dynamic_parts: list[str] = []
    if summary:
        dynamic_parts.append("=== EARLIER CONVERSATION MEMORY ===\n" + summary)
    if context_blocks:
        dynamic_parts.append("=== RETRIEVED VIDEO DOCUMENT EXCERPTS ===\n" + "\n".join(context_blocks))
    if web_blocks:
        dynamic_parts.append("=== LIVE WEB SEARCH RESULTS ===\n" + "\n".join(web_blocks))
    if native_web and suggest_web:
        dynamic_parts.append(
            "=== WEB VERIFICATION HINT ===\n"
            "The user appears to be asking about current/latest facts or verification. "
            "Use your built-in web search tool to verify up-to-date information and include source links."
        )

    user_content = query.strip()
    if dynamic_parts:
        user_content = "\n\n".join(dynamic_parts) + "\n\n=== USER QUESTION ===\n" + user_content

    messages = [*recent_messages, {"role": "user", "content": user_content}]
    return static_system, messages, summary


def _smooth_chunks(text: str) -> Iterator[str]:
    parts = re.findall(r"\S+\s*|\n+", text)
    buf = ""
    for part in parts:
        buf += part
        if len(buf) >= 14 or "\n" in part:
            yield buf
            buf = ""
            time.sleep(0.012)
    if buf:
        yield buf


def _detect_cli_stage(backend: str, line: str) -> str | None:
    """Inspect a live JSONL stdout line from codex/agy/claude to emit real-time progress stages."""
    raw = line.strip()
    if not raw or not raw.startswith("{"):
        return None
    try:
        ev = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(ev, dict):
        return None
    if backend == "claude":
        ev_type = ev.get("type")
        if ev_type == "assistant":
            for blk in (ev.get("message") or {}).get("content") or []:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "tool_use" and str(blk.get("name") or "") in ("WebSearch", "WebFetch"):
                    return "searching_web"
                if btype == "thinking":
                    return "reasoning"
                if btype == "text" and blk.get("text"):
                    return "writing"
        elif ev_type == "result":
            return "writing"
    elif backend == "agy":
        if ev.get("event") == "step_update":
            stype = str((ev.get("step_update") or {}).get("step_type") or "").lower()
            if "search" in stype or "url" in stype or "web" in stype:
                return "searching_web"
            if stype in ("thinking", "reasoning"):
                return "reasoning"
            if stype == "agent_response":
                return "writing"
    else:
        # Codex --json events
        ev_type = str(ev.get("type") or "")
        raw_item = ev.get("item")
        item: dict = raw_item if isinstance(raw_item, dict) else {}
        itype = str(item.get("type") or "").lower()
        if "search" in itype or "web" in itype:
            return "searching_web"
        if itype == "reasoning":
            return "reasoning"
        if itype == "agent_message" or ev_type == "turn.completed":
            return "writing"
    return None


def _stream_cli_once(
    backend: str,
    cmd: list[str],
    stdin_text: str,
    isolated: str,
) -> Iterator[tuple[str, object]]:
    """Run CLI with Popen, yielding ('stage', name) live and ('done', (rc, stdout, stderr)) at exit."""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=isolated,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    try:
        proc.stdin.write(stdin_text)
        proc.stdin.close()
    except OSError:
        pass

    stdout_lines: list[str] = []
    last_stage: str | None = None
    for line in proc.stdout:
        stdout_lines.append(line)
        stage = _detect_cli_stage(backend, line)
        if stage and stage != last_stage:
            last_stage = stage
            yield ("stage", stage)
    stderr_text = proc.stderr.read()
    rc = proc.wait(timeout=240)
    yield ("done", (rc, "".join(stdout_lines), stderr_text))


def _stream_cli_events(
    backend: str,
    model: str,
    effort: str,
    system: str,
    messages: list[dict],
    *,
    allow_web: bool = False,
) -> Iterator[dict]:
    """Stream live status stages from CLI execution, then emit text deltas."""
    effective_model = _resolve_model_for_effort(backend, model, effort)
    convo_lines = ["=== CONVERSATION ==="]
    for msg in messages:
        prefix = "User" if msg["role"] == "user" else "Assistant"
        convo_lines.append(f"{prefix}: {msg['content']}")
    convo_lines.append("Assistant:")
    prompt = system + CACHE_BREAK + "\n\n".join(convo_lines)

    with tempfile.TemporaryDirectory(prefix="videoredoc-chat-") as isolated:
        answer = Path(isolated) / "chat-answer.txt"
        cmd, stdin_text = cli_command(
            backend, isolated, answer, Budget(), effective_model, effort, prompt, allow_web=allow_web
        )
        rc = 1
        stdout_text = ""
        stderr_text = ""
        for kind, payload in _stream_cli_once(backend, cmd, stdin_text, isolated):
            if kind == "stage":
                yield {"type": "status", "stage": str(payload)}
            elif kind == "done":
                rc, stdout_text, stderr_text = payload  # type: ignore[misc]

        if rc != 0 and backend == "agy" and effective_model != model:
            cmd, stdin_text = cli_command(
                backend, isolated, answer, Budget(), model, effort, prompt, allow_web=allow_web
            )
            for kind, payload in _stream_cli_once(backend, cmd, stdin_text, isolated):
                if kind == "stage":
                    yield {"type": "status", "stage": str(payload)}
                elif kind == "done":
                    rc, stdout_text, stderr_text = payload  # type: ignore[misc]

        text, _usage, errors, _unexpected = cli_result(backend, stdout_text, rc)
        final_answer: str | None = None
        if backend == "codex" and answer.is_file():
            out_text = answer.read_text(encoding="utf-8", errors="replace").strip()
            if out_text:
                final_answer = out_text
        if final_answer is None and rc == 0 and isinstance(text, str) and text.strip():
            final_answer = text.strip()
        if final_answer is None:
            detail = (
                json.dumps(errors, ensure_ascii=False)
                if errors
                else (stderr_text or stdout_text or "CLI 응답을 받지 못했습니다.")
            )
            raise RuntimeError(detail[:240])
        yield {"type": "status", "stage": "writing"}
        for chunk in _smooth_chunks(final_answer):
            yield {"type": "delta", "text": chunk}


def _run_cli_text(
    backend: str,
    model: str,
    effort: str,
    system: str,
    messages: list[dict],
    *,
    allow_web: bool = False,
) -> str:
    parts: list[str] = []
    for ev in _stream_cli_events(backend, model, effort, system, messages, allow_web=allow_web):
        if ev.get("type") == "delta":
            parts.append(str(ev.get("text") or ""))
    return "".join(parts)


def stream_library_chat(
    index: LibraryIndex,
    *,
    query: str,
    export_roots: list[Path],
    dest_to_job_id: dict[str, str],
    export_dir: Path | None = None,
    chat_store: ChatStore | None = None,
    thread_id: str | None = None,
    history: list[dict] | None = None,
    profile: str = DEFAULT_SYNTHESIS,
    effort: str = "medium",
    doc_ids: list[str] | None = None,
    web_mode: str = "auto",
    output_language: str = DEFAULT_OUTPUT_LANGUAGE,
    web_search_fn=search_web,
) -> Iterator[dict]:
    """Yield SSE events: thread -> route -> sources -> web_sources -> delta... -> artifacts -> done."""
    eff = effort if effort in _VALID_EFFORTS else "medium"
    wmode = web_mode if web_mode in _VALID_WEB_MODES else "auto"
    _, backend, model, _ = chat_model(profile)
    is_native_web = backend in _NATIVE_WEB_BACKENDS

    existing_summary = ""
    stored_history = list(history or [])
    thread_meta: dict | None = None
    if chat_store is not None:
        scope_val = doc_ids[0] if doc_ids and len(doc_ids) == 1 else "all"
        thread_meta = chat_store.ensure_thread(
            thread_id,
            title=query,
            profile=profile,
            effort=eff,
            scope=scope_val,
            web_mode=wmode,
        )
        if thread_id and not stored_history:
            try:
                loaded = chat_store.get_thread(thread_meta["id"])
                existing_summary = loaded.get("summary", "")
                stored_history = [
                    {"role": m["role"], "content": m["content"]}
                    for m in loaded.get("messages", [])
                ]
            except FileNotFoundError:
                pass
        else:
            existing_summary = thread_meta.get("summary", "")
        chat_store.append_message(thread_meta["id"], role="user", content=query.strip())
        yield {"type": "thread", "thread": thread_meta}

    intent = classify_chat_intent(
        query,
        doc_ids=doc_ids,
        has_history=bool(stored_history),
        web_mode=wmode,
    )
    hits: list[dict] = []
    docs_count = 0
    if intent["check_docs"]:
        yield {"type": "status", "stage": "searching_docs"}
        search_res = index.search(
            query,
            export_roots=export_roots,
            dest_to_job_id=dest_to_job_id,
            doc_ids=doc_ids,
            limit=_MAX_SEARCH_HITS,
        )
        docs_count = len(search_res["documents"])
        hits = search_res["hits"]
        if not hits and intent["require_docs"] and docs_count > 0:
            hits = index.fallback_sections(doc_ids=doc_ids, limit=8)
        elif hits and not intent["require_docs"] and hits[0]["score"] < 1.2:
            hits = []

    # Built-in CLIs (codex/agy/claude) use their native web search tools directly;
    # Custom API & Local LLM backends use the universal server-side web search fallback.
    web_hits: list[dict] = []
    if not is_native_web and intent["use_web"]:
        yield {"type": "status", "stage": "searching_web"}
        web_hits = web_search_fn(query, lang=output_language, limit=5)

    route_tags = []
    if hits:
        route_tags.append("docs")
    if web_hits or (is_native_web and intent["use_web"] and wmode != "off"):
        route_tags.append("web")
    if not route_tags:
        route_tags.append("fast")
    route_label = "+".join(route_tags)
    yield {"type": "route", "route": route_label, "doc_count": docs_count}

    public_sources = [
        {
            "index": idx,
            "doc_id": h["doc_id"],
            "doc_kind": h.get("doc_kind", "document"),
            "doc_title": h["doc_title"],
            "section_id": h["section_id"],
            "heading": h["heading"],
            "time_label": h["time_label"],
            "snippet": h["snippet"],
        }
        for idx, h in enumerate(hits, start=1)
    ]
    yield {"type": "sources", "sources": public_sources, "doc_count": docs_count}

    public_web = [
        {
            "index": idx,
            "title": w["title"],
            "url": w["url"],
            "domain": w["domain"],
            "snippet": w["snippet"],
        }
        for idx, w in enumerate(web_hits, start=1)
    ]
    if public_web:
        yield {"type": "web_sources", "web_sources": public_web}

    system, messages, new_summary = _build_chat_messages(
        query,
        hits,
        web_hits,
        stored_history,
        existing_summary,
        output_language,
        native_web=(is_native_web and wmode != "off"),
        suggest_web=intent["use_web"],
    )

    full_chunks: list[str] = []
    try:
        yield {"type": "status", "stage": "thinking"}
        if backend.startswith("custom:"):
            provider = custom_provider_by_backend(backend)
            if provider is None:
                raise RuntimeError("설정된 커스텀 API 모델을 찾을 수 없습니다.")
            started_writing = False
            for delta in stream_custom_api_text(provider, messages, system=system, effort=eff):
                if not started_writing:
                    started_writing = True
                    yield {"type": "status", "stage": "writing"}
                full_chunks.append(delta)
                yield {"type": "delta", "text": delta}
        else:
            for ev in _stream_cli_events(
                backend, model, eff, system, messages, allow_web=(wmode != "off")
            ):
                if ev.get("type") == "delta":
                    full_chunks.append(str(ev.get("text") or ""))
                yield ev

        final_text = "".join(full_chunks)
        artifacts = save_chat_artifacts(final_text, export_dir) if export_dir is not None else []
        if artifacts:
            yield {"type": "artifacts", "files": artifacts}
        if chat_store is not None and thread_meta is not None:
            chat_store.append_message(
                thread_meta["id"],
                role="assistant",
                content=final_text,
                sources=public_sources,
                web_sources=public_web,
                artifacts=artifacts,
                route=route_label,
                summary=new_summary,
            )
        yield {"type": "done"}
    except (CustomApiError, RuntimeError, OSError, ValueError) as exc:
        yield {"type": "error", "error": str(exc)}
