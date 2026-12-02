"""Search saved observations and export a reviewed, self-contained snapshot."""
import json
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
from decimal import Decimal
import tempfile
from urllib.parse import quote

from .assemble import _build, read_srt
from .config import ROOT, export_directory
from .legacy_markdown_export import FORMAT_V6, FORMAT_V7
from .storage import document_contract, file_hash, output_lock, write_json

AI_NAMED_ROLES = ("knowledge.md", "data.json", "evidence.jsonl")
MARKDOWN_EXPORT_FORMAT = "commonmark-gfm-2"
VERSIONED_MARKDOWN_EXPORT_FORMATS = (MARKDOWN_EXPORT_FORMAT, "commonmark-gfm-1")
LEGACY_MARKDOWN_EXPORT_FORMATS = (FORMAT_V7, FORMAT_V6)
_VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".mts", ".m2ts"}
_HTML_HREF_RE = re.compile(
    r'(<a\b[^>]*\bhref=")(?:\./)?(knowledge\.md|data\.json|evidence\.jsonl)(#[^"]*)?(")'
)

def clean_export_title(raw_title):
    if not isinstance(raw_title, str) or not raw_title.strip():
        return ""
    text = raw_title.strip()
    path = Path(text)
    if path.suffix.lower() in _VIDEO_SUFFIXES:
        text = path.stem
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:30].strip(" .")


def ai_export_filename(role, title):
    if role not in AI_NAMED_ROLES or not title:
        return role
    stem, suffix = Path(role).stem, Path(role).suffix
    return f"{stem} - {title}{suffix}"


def manifest_role_files(manifest):
    """Map logical bundle roles (and safe actual filenames) to stored paths."""
    if not isinstance(manifest, dict):
        return {}
    files = manifest.get("files")
    if not isinstance(files, dict):
        return {}
    declared = manifest.get("role_files")
    roles = {}
    if isinstance(declared, dict):
        for role, actual in declared.items():
            if role in AI_NAMED_ROLES and isinstance(actual, str) and actual in files:
                roles[role] = actual
    for role in AI_NAMED_ROLES:
        if role not in roles and role in files:
            roles[role] = role
    for optional in ("graphs.html", "review.md"):
        if optional in files:
            roles[optional] = optional
    for name in files:
        if isinstance(name, str) and re.fullmatch(r"images/t[0-9.]+\.webp", name):
            roles[name] = name
    return roles


class MarkdownExportUnavailable(ValueError):
    """The title-based Markdown transformation cannot run in this environment."""


def check_markdown_export_runtime():
    _rewrite_markdown_links("", {}, markdown_format=MARKDOWN_EXPORT_FORMAT, timeout=5)


def _rewrite_markdown_links(text, renamed, *, markdown_format, timeout=60):
    node = shutil.which("node")
    if not node:
        raise MarkdownExportUnavailable("Markdown 링크를 내보내려면 Node.js가 필요합니다")
    payload = {
        "text": text,
        "names": {name: quote(actual, safe="-_.~") for name, actual in renamed.items()},
        "legacyOffsets": markdown_format == "commonmark-gfm-1",
    }
    try:
        result = subprocess.run(
            [node, str(ROOT / "web/scripts/rewrite-export-links.mjs")],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            check=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise MarkdownExportUnavailable(
            "Markdown 링크 변환을 실행하지 못했습니다. Node.js와 npm ci --prefix web 설치를 확인하세요"
        ) from exc
    return result.stdout.decode("utf-8")


def rewrite_export_bytes(role, raw_bytes, role_map, *, markdown_format=MARKDOWN_EXPORT_FORMAT):
    """Rewrite relative links to renamed AI-facing files while preserving anchors."""
    renamed = {k: v for k, v in role_map.items() if k in AI_NAMED_ROLES and k != v}
    if not renamed or role not in {"knowledge.md", "graphs.html", "review.md"}:
        return raw_bytes
    text = raw_bytes.decode("utf-8")
    if role == "graphs.html":
        def replace_href(match):
            prefix, target, anchor, suffix = match.groups()
            actual = renamed.get(target, target)
            return f'{prefix}{quote(actual, safe="-_.~")}{anchor or ""}{suffix}'
        updated = _HTML_HREF_RE.sub(replace_href, text)
    elif markdown_format in VERSIONED_MARKDOWN_EXPORT_FORMATS:
        updated = _rewrite_markdown_links(text, renamed, markdown_format=markdown_format)
    elif markdown_format in LEGACY_MARKDOWN_EXPORT_FORMATS:
        from .legacy_markdown_export import rewrite_markdown_links

        updated = rewrite_markdown_links(text, renamed, markdown_format)
    else:
        raise ValueError("지원하지 않는 Markdown 내보내기 형식입니다")
    return updated.encode("utf-8")


def export_file_bytes(role, source_path, role_map, *, markdown_format=MARKDOWN_EXPORT_FORMAT):
    return rewrite_export_bytes(role, source_path.read_bytes(), role_map, markdown_format=markdown_format)


def search(folder, query):
    root = Path(folder).resolve()
    if not query.strip():
        raise ValueError('검색어가 비었습니다')
    with output_lock(root):
        _build(root, ROOT / 'config/pipeline.toml')
        screens = [json.loads(line) for line in (root / 'screens.jsonl').read_text().splitlines()]
        rows = []
        for screen in screens:
            for role, obs in screen['roles'].items():
                for e in obs['evidence']:
                    rows.append(dict(t=screen['t'], kind='screen', role=role, frame_id=screen['frame_id'],
                                     image=screen['image'], source_path=e['source_path'], text=e['raw_text']))
        speech = next((root / n for n in ('speech.ko.corrected.srt','speech.ko.supplied.srt') if (root / n).exists()), None)
        focused=json.loads((root/'relevance_plan.json').read_text()) if (root/'focused_run.json').exists() else None
        if speech and focused:
            from .relevance import unit_quote
            cues=read_srt(speech)
            rows.extend(dict(t=u['start'],kind='speech',unit_id=u['unit_id'],text=unit_quote(u,cues)) for u in focused['speech_units'] if u['classification']=='informational')
        elif speech:
            rows.extend(dict(t=r['t'], kind='speech', text=r['text']) for r in read_srt(speech))
        by_frame={s['frame_id']:s for s in screens}
        for fact in map(json.loads,(root/'facts.jsonl').read_text().splitlines()):
            resolution=fact.get('resolution')
            if not fact.get('knowledge_excluded') and fact.get('verified') and resolution and resolution['decision']=='verify':
                chosen=resolution['chosen'];screen=by_frame[fact['frame_id']]
                text=' / '.join(str(chosen[k]) for k in ('entity','region','label_key','data_time','raw_value','unit_kind'))
                normalized=chosen['value']
                text += ' / '+(' / '.join(normalized) if isinstance(normalized,list) else normalized)
                if chosen.get('value_type')=='number_list':normalized=' / '.join(format(Decimal(v),',f') for v in normalized)
                elif chosen.get('value_type','number')=='number':normalized=format(Decimal(normalized),',f')
                text += ' / '+normalized
                rows.append(dict(t=screen['t'],kind='original_review',frame_id=screen['frame_id'],image=screen['image'],
                                 fact_id=fact['fact_id'],record_id=resolution['record_id'],reviewer_kind=resolution['reviewer_kind'],text=text))
        # Rebuildable local index; one- and two-character queries remain supported.
        dbpath = root / 'work' / 'search.sqlite'
        dbpath.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS observations (text_folded TEXT NOT NULL, payload TEXT NOT NULL)')
            db.execute('DELETE FROM observations')
            db.executemany('INSERT INTO observations VALUES (?,?)',
                           ((row['text'].casefold(),json.dumps(row,ensure_ascii=False)) for row in rows))
            matches=[json.loads(r[0]) for r in db.execute('SELECT payload FROM observations WHERE instr(text_folded,?)>0',(query.casefold(),))]
        return dict(status='complete', query=query, matches=sorted(matches,key=lambda x:x['t']), model_calls=0)


def _document_files(root):
    result_path = root / "result.json"
    if not result_path.is_file():
        raise ValueError("완료된 영상 문서가 없습니다")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if result.get("plan") not in {"document", "O"} or result.get("status") != "complete":
        raise ValueError("완료된 영상 문서가 없습니다")

    required = {"data.json", "evidence.jsonl", "knowledge.md"}
    data = json.loads((root / "document/data.json").read_text(encoding="utf-8"))
    if data["graphs"]:
        required.add("graphs.html")
    declared = result["output"]
    expected = {f"document/{name}" for name in required}
    if set(declared) != expected or len(declared) != len(expected):
        raise ValueError("영상 문서 목록이 완료 기록과 일치하지 않습니다")
    paths = {Path(name).name: Path(name) for name in sorted(expected)}
    if (root / "review.md").is_file():
        paths["review.md"] = Path("review.md")

    blocks = [block for section in data["sections"] for block in section["blocks"]]
    cited = {scene for row in blocks + data["tables"] + data["graphs"]
             for scene in row.get("scene_ids", [])}
    frames = {}
    with (root / "document/evidence.jsonl").open(encoding="utf-8") as evidence:
        for line in evidence:
            row = json.loads(line)
            if row.get("kind") == "scene" and row["scene_id"] in cited:
                scene = row["scene_id"]
                if scene in frames:
                    raise ValueError(f"중복된 장면 ID: {scene}")
                frames[scene] = Path("local/frames") / f't{row["time_seconds"]:07.1f}.webp'
    if set(frames) != cited:
        raise ValueError("문서에 인용된 장면이 근거 원장에 없습니다")
    images = {}
    if (root / "local/frames").is_dir():
        for scene, path in frames.items():
            images[scene] = f"images/{path.name}"
            paths[images[scene]] = path
    return paths, {"source_sha256": result["source_sha256"], "scene_images": images}


def _document_title(root, explicit=None):
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    for candidate in (root / "result.json", document_contract(root)):
        if candidate.is_file():
            try:
                value = json.loads(candidate.read_text(encoding="utf-8")).get("video_name")
                if isinstance(value, str) and value.strip():
                    return value.strip()
            except (OSError, ValueError):
                pass
    return None


def export(folder, destination=None, *, config=None, partial=False, title=None):
    root = Path(folder).resolve()
    if destination is None:
        directory = export_directory(config or ROOT / "config/pipeline.toml", create_default=True)
        destination = directory / root.name
    dest = Path(destination).expanduser().absolute()
    if dest.exists() or dest.is_symlink():
        raise ValueError('내보내기 위치가 이미 존재합니다')
    dest = dest.resolve()
    if dest == root or dest in root.parents or root in dest.parents:
        raise ValueError('내보내기 위치는 원본 폴더와 분리되어야 합니다')
    if not dest.parent.is_dir():
        raise ValueError('내보내기 상위 폴더가 없습니다')
    with output_lock(root):
        is_document = document_contract(root).is_file()
        role_map = {}
        if is_document:
            paths, metadata = _document_files(root)
            title_raw = _document_title(root, title)
            clean_title = clean_export_title(title_raw)
            if clean_title:
                role_map = {
                    role: ai_export_filename(role, clean_title)
                    for role in paths
                    if role in AI_NAMED_ROLES
                }
                metadata["role_files"] = dict(role_map)
                metadata["markdown_format"] = MARKDOWN_EXPORT_FORMAT
                metadata["title"] = clean_title
                metadata["title_raw"] = title_raw
        else:
            checks = _build(root, ROOT / 'config/pipeline.toml')
            if not partial and not checks['ready_for_export']:
                raise ValueError('최종 검수 미통과: 부분 결과는 --partial을 명시하세요')
            metadata = {key: checks[key] for key in ('ready_for_export', 'review_snapshot')}
            paths = {}
            for path in root.rglob('*'):
                rel = path.relative_to(root)
                if rel.parts[0] in ('work', 'qa', 'qa-compact', 'qa-unit-notice', 'usage-probe') or rel.name == '.writer.lock':
                    continue
                if path.is_symlink():
                    raise ValueError(f'심볼릭 링크는 내보낼 수 없습니다: {rel}')
                if path.is_file():
                    paths[str(rel)] = rel

        export_status = 'partial' if partial else 'final'
        stage = Path(tempfile.mkdtemp(prefix='.videoknow-export-',dir=dest.parent))
        try:
            files = {}
            for role, rel in paths.items():
                path = root / rel
                if path.resolve() != path:
                    raise ValueError(f'심볼릭 링크는 내보낼 수 없습니다: {rel}')
                if not path.is_file():
                    raise ValueError(f'내보내기 파일이 없습니다: {rel}')
                actual_name = role_map.get(role, role)
                out = stage / actual_name
                out.parent.mkdir(parents=True, exist_ok=True)
                if role_map and role in {"knowledge.md", "graphs.html", "review.md"}:
                    payload = export_file_bytes(role, path, role_map)
                    out.write_bytes(payload)
                    expected_hash = sha256(payload).hexdigest()
                    checksum = file_hash(out)
                    if checksum != expected_hash:
                        raise ValueError(f'복사 해시 불일치: {rel}')
                else:
                    shutil.copy2(path, out)
                    checksum = file_hash(out)
                    if file_hash(path) != checksum:
                        raise ValueError(f'복사 해시 불일치: {rel}')
                files[actual_name] = checksum
            write_json(stage / 'export_manifest.json', dict(status=export_status, files=files, **metadata))
            if dest.exists() or dest.is_symlink():
                raise ValueError('내보내기 위치가 이미 존재합니다')
            os.rename(stage,dest)
        finally:
            if stage.exists(): shutil.rmtree(stage)
    return dict(status='complete', export_status=export_status, destination=str(dest), files=len(files), model_calls=0)
