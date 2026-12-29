"""Persistent local job queue and worker ownership."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from threading import Lock
import time

from ..cancel import CancelToken, JobCancelled, cancellation_scope, check_cancelled
from ..config import (
    DEFAULT_OCR_LANGUAGE, DEFAULT_OUTPUT_LANGUAGE, DEFAULT_OUTPUT_MODE, DEFAULT_SYNTHESIS,
    EMPTY_DOCUMENT_TAGS, OCR_LANGUAGES, OUTPUT_LANGUAGES, OUTPUT_MODES, SPEECH_LANGUAGES,
    SUBTITLE_LANGUAGES, SYNTHESIS_MODELS, SYNTHESIS_PROFILE_UPDATES, all_synthesis_models,
    document_tag_prompt_hint, downloads_directory, export_directory, has_document_tags,
    normalize_document_tags, set_export_directory, synthesis_model,
)
from ..delivery import (
    LEGACY_MARKDOWN_EXPORT_FORMATS, VERSIONED_MARKDOWN_EXPORT_FORMATS, MarkdownExportUnavailable,
    _document_files, check_markdown_export_runtime, export, export_file_bytes, manifest_role_files,
)
from ..document import document, finish_document
from ..pipeline.synthesis import UsageLimit
from ..storage import file_hash, write_json
from ..subtitles import (
    export_subtitle_file, finish_subtitle, needs_translation, prepare_subtitle,
    resolve_subtitle_export_path, verify_subtitle_export,
)
from ..visual import export_visual, finish_visual, prepare_visual, verify_visual_export
from .reuse import load_reused_subtitle_srt, stage_reusable_artifacts

_WINDOWS_RESERVED_NAME_RE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.IGNORECASE)
_EXPORT_NAME_LENGTH = 100
ID = re.compile(r"[0-9a-f]{32}")
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".mts", ".m2ts"}
OPTIONS = {
    "output_mode": OUTPUT_MODES,
    "language": SPEECH_LANGUAGES,
    "output_language": OUTPUT_LANGUAGES,
    "ocr_language": OCR_LANGUAGES,
    "profile": ("general", "none", "stock"),
    "audio_preset": ("clean", "boost", "voice", "strong"),
    "sample_seconds": (None, 60, 120),
    "ko_correction": (False, True),
    "use_local_stt": (False, True),
    "prepare_only": (False, True),
    "synthesis_profile": tuple(SYNTHESIS_MODELS),
}
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
MODE_FOLDER_LABELS: dict[str, tuple[str, str]] = {
    "ko": ("지식화 문서", "시각화 문서"),
    "en": ("Knowledge Doc", "Visual Doc"),
    "ja": ("ナレッジ文書", "ビジュアル文書"),
    "zh-Hans": ("知识文档", "可视化文档"),
    "zh-Hant": ("知識文件", "視覺化文件"),
    "es": ("Conocimiento", "Visual"),
    "fr": ("Connaissances", "Visuel"),
    "de": ("Wissen", "Visuell"),
    "pt": ("Conhecimento", "Visual"),
    "id": ("Pengetahuan", "Visual"),
    "tr": ("Bilgi Belgesi", "Görsel Belge"),
    "ar": ("مستند معرفي", "مستند مرئي"),
}
LOCAL_STAGES = ("음성 전사", "화면 캡처", "OCR", "화면 분류", "화면 의미 분석")
VISUAL_LOCAL_STAGES = ("음성 전사", "화면 캡처", "OCR", "화면 분류")
DOCUMENT_STAGES = (*LOCAL_STAGES, "최종 문서 정리", "근거 확인", "최종 저장")
VISUAL_STAGES = (*VISUAL_LOCAL_STAGES, "시각화 문서 정리", "최종 저장")
SUBTITLE_LOCAL_STAGES = ("음성 전사", "최종 저장")
SUBTITLE_TRANSLATE_STAGES = ("음성 전사", "자막 번역", "최종 저장")
ACTIVE_STATES = frozenset({"queued", "running", "cloud_queued", "export_queued", "cleaning", "cancelling"})
LEGACY_LABELS = {
    "O안 합성": "최종 문서 정리",
    "로컬 화면 추출 및 O 경로 계획": "로컬 화면 추출 및 문서 구성 계획",
    "로컬 화면 추출 및 O 문서 작성": "로컬 화면 추출 및 문서 작성",
}


def stage_records(progress):
    return {LEGACY_LABELS.get(key, key): value for key, value in json.loads(progress).items()}


def quota_key(backend):
    return "quota" if backend == "codex" else f"quota:{backend}"


def subtitle_may_translate(options):
    if options.get("output_mode") != "subtitle":
        return False
    source = None if options.get("language", "auto") == "auto" else options.get("language")
    return needs_translation(source, options.get("output_language", "original"))


def progress_bars(stages, options, state):
    mode = options.get("output_mode", DEFAULT_OUTPUT_MODE)
    if mode == "subtitle":
        use_translate = (
            "자막 번역" in stages
            or state == "cloud_queued"
            or subtitle_may_translate(options)
        )
        steps = SUBTITLE_TRANSLATE_STAGES if use_translate else SUBTITLE_LOCAL_STAGES
    elif mode == "visual":
        steps = VISUAL_STAGES
    else:
        steps = LOCAL_STAGES if options.get("prepare_only") else DOCUMENT_STAGES
    complete = sum(stages.get(label, {}).get("state") == "done" for label in steps)
    active = next((label for label in steps if stages.get(label, {}).get("state") == "working"), None)
    waiting = next((label for label in steps if stages.get(label, {}).get("state") == "waiting"), None)
    current = active or waiting
    if current:
        step = stages[current]
        label = current if active else f"{current} 대기"
        return dict(complete=complete, total=len(steps), label=label, done=step["done"], count=step["total"])
    cloud_label = {
        "subtitle": "자막 번역 대기",
        "visual": "시각화 문서 정리 대기",
    }.get(mode, "최종 문서 정리 대기")
    label = {"cloud_queued": cloud_label, "export_queued": "최종 저장 대기"}.get(state, "단계 준비")
    return dict(complete=complete, total=len(steps), label=label, done=None, count=None)


@contextmanager
def file_lock(path, *, wait=True, shared=False):
    mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    with path.open("a+b") as lock:
        fcntl.flock(lock, mode | (0 if wait else fcntl.LOCK_NB))
        yield


@contextmanager
def installed_runtime(root):
    """Allow concurrent GUI users while excluding an installer, even before the DB exists."""
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / "install.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("VideoReDoc 설치가 끝난 뒤 다시 실행하세요.") from None
        yield


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def checked_file(root, relative):
    path = root / relative
    if path.resolve() != path or not path.is_relative_to(root) or not path.is_file():
        raise FileNotFoundError(f"파일을 열 수 없습니다: {relative}")
    return path


def verify_export(destination, manifest_hash=None, run=None):
    manifest_file = checked_file(destination, "export_manifest.json")
    if manifest_hash and file_hash(manifest_file) != manifest_hash:
        raise ValueError("최종 매니페스트가 변경되었습니다")
    manifest = read(manifest_file)
    if manifest["status"] != "final":
        raise ValueError("최종 내보내기가 필요합니다")
    files = manifest["files"]
    role_map = manifest_role_files(manifest)
    if not {"knowledge.md", "data.json", "evidence.jsonl"} <= role_map.keys():
        raise ValueError("최종 문서의 필수 파일이 없습니다")
    if not set(manifest.get("scene_images", {}).values()) <= files.keys():
        raise ValueError("최종 문서의 인용 이미지가 누락됐습니다")
    for name, checksum in files.items():
        if file_hash(checked_file(destination, name)) != checksum:
            raise ValueError(f"최종 파일이 변경되었습니다: {name}")
    if run:
        expected, metadata = _document_files(run)
        expected_names = {role_map.get(role, role) for role in expected}
        if expected_names != set(files) or any(manifest.get(k) != v for k, v in metadata.items()):
            raise ValueError("최종 묶음이 작업 결과와 다릅니다")
        if "markdown_format" in manifest:
            if manifest["markdown_format"] not in VERSIONED_MARKDOWN_EXPORT_FORMATS:
                raise ValueError("지원하지 않는 Markdown 내보내기 형식입니다")
            formats = (manifest["markdown_format"],)
        else:
            formats = LEGACY_MARKDOWN_EXPORT_FORMATS
        for role, rel in expected.items():
            actual = role_map.get(role, role)
            source_file = checked_file(run, rel)
            if role in {"knowledge.md", "review.md"}:
                formats = tuple(
                    version for version in formats
                    if sha256(export_file_bytes(role, source_file, role_map, markdown_format=version)).hexdigest()
                    == files[actual]
                )
                if not formats:
                    raise ValueError("최종 묶음의 해시가 작업 결과와 다릅니다")
                continue
            expected_hash = (
                sha256(export_file_bytes(role, source_file, role_map)).hexdigest()
                if role == "graphs.html" else file_hash(source_file)
            )
            if expected_hash != files[actual]:
                raise ValueError("최종 묶음의 해시가 작업 결과와 다릅니다")
    return file_hash(manifest_file)


def _canonical_tags(tags):
    normalized = normalize_document_tags(tags, allow_unknown=True)
    return {
        "topics": sorted(normalized["topics"]),
        "format": normalized["format"],
        "screens": sorted(normalized["screens"]),
    }


def submission_options(options, *, default_profile, has_srt, saved_options=None):
    """Apply the same option contract before copying files and during registration."""
    if not isinstance(options, dict) or set(options) - (set(OPTIONS) | {"document_tags"}):
        raise ValueError("지원하지 않는 작업 옵션입니다")
    saved = json.loads(saved_options) if saved_options is not None else None
    if saved is not None:
        default_profile = saved.setdefault("synthesis_profile", DEFAULT_SYNTHESIS)
    clean = {name: options.get(name, choices[0]) for name, choices in OPTIONS.items()}
    clean["synthesis_profile"] = options.get("synthesis_profile", default_profile)
    for name, choices in OPTIONS.items():
        if name == "output_language" and clean["output_mode"] == "subtitle":
            allowed = SUBTITLE_LANGUAGES
        elif name == "synthesis_profile":
            allowed = tuple(all_synthesis_models())
        else:
            allowed = choices
        if not any(type(clean[name]) is type(choice) and clean[name] == choice for choice in allowed):
            raise ValueError(f"지원하지 않는 옵션입니다: {name}")
    if has_srt:
        for name in ("language", "profile", "audio_preset", "ko_correction", "use_local_stt"):
            clean[name] = OPTIONS[name][0]
    if clean["output_mode"] == "subtitle":
        clean["prepare_only"] = False
        clean["sample_seconds"] = None
        clean["ocr_language"] = DEFAULT_OCR_LANGUAGE
        clean["ko_correction"] = False
    elif clean["output_mode"] == "visual":
        clean["prepare_only"] = False
        clean["ko_correction"] = False
    if clean["profile"] == "stock" and clean["language"] not in ("en", "ko"):
        raise ValueError("주식 프로필은 영어 또는 한국어와 함께 선택하세요")
    if clean["prepare_only"]:
        clean["ko_correction"] = False
    raw_tags = options.get("document_tags")
    if saved is None:
        return dict(clean, document_tags=normalize_document_tags(raw_tags))

    saved.setdefault("output_mode", DEFAULT_OUTPUT_MODE)
    saved.setdefault("use_local_stt", False)
    saved.setdefault("output_language", DEFAULT_OUTPUT_LANGUAGE)
    saved.setdefault("ocr_language", DEFAULT_OCR_LANGUAGE)
    saved.setdefault("document_tags", dict(EMPTY_DOCUMENT_TAGS))
    saved_cmp = {k: v for k, v in saved.items() if k != "tag_hint"}
    saved_cmp["document_tags"] = _canonical_tags(saved_cmp["document_tags"])
    if saved_cmp != dict(clean, document_tags=_canonical_tags(raw_tags)):
        raise ValueError("같은 요청 ID로 작업 옵션을 바꿀 수 없습니다")
    return saved


class CloudPaused(RuntimeError):
    pass


def _stream_checksum(stream, size, copy=None):
    checksum = sha256()
    remaining = size
    while remaining:
        chunk = stream.read(min(remaining, 1024 * 1024))
        if not chunk:
            raise ValueError("복사가 중단됐습니다")
        if copy is not None:
            copy.write(chunk)
        checksum.update(chunk)
        remaining -= len(chunk)
    return checksum.hexdigest()


def _verify_input(saved, metadata, stream):
    if any(saved[key] != value for key, value in metadata.items()):
        raise ValueError("이미 등록한 파일과 이름 또는 크기가 다릅니다. 새 행으로 추가하세요")
    if saved["sha256"] != _stream_checksum(stream, metadata["size"]):
        raise ValueError("입력 내용이 다릅니다. 새 행으로 추가하세요")
    return saved


def _check_srt_selection(expected, attached):
    if expected is not None and (type(expected) is not bool or expected != attached):
        raise ValueError("업로드한 자막과 선택한 자막 구성이 다릅니다. 새 행으로 추가하세요")


def _windows_reserved_name(name):
    return _WINDOWS_RESERVED_NAME_RE.fullmatch(name.partition(".")[0].rstrip(" ")) is not None


def _export_name_byte_limit(directory):
    parent = next((path for path in (directory, *directory.parents) if path.is_dir()), None)
    try:
        limit = os.pathconf(parent, "PC_NAME_MAX") if parent is not None else -1
    except (OSError, ValueError):
        limit = -1
    return limit if limit > 0 else 255


CHAT_INSTRUCTIONS_MAX = 2000


class Jobs:
    def __init__(self, root, config):
        self.root = root.resolve()
        self.config = config.resolve()
        self.data = self.root / "jobs"
        self.cleanup_locks = self.root / "cleanup-locks"
        with installed_runtime(self.root), self.db() as db:
            self.data.mkdir(exist_ok=True)
            self.cleanup_locks.mkdir(exist_ok=True)
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, name TEXT, options TEXT, state TEXT,
                created REAL, updated REAL, started REAL, progress TEXT DEFAULT '{}',
                error TEXT, destination TEXT, manifest_hash TEXT, cleaned INTEGER DEFAULT 0
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS job_submission (
                id TEXT PRIMARY KEY, options TEXT NOT NULL, has_srt INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS job_input_receipt (
                id TEXT NOT NULL, role TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(id, role)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS hidden_exports (
                destination TEXT PRIMARY KEY
            )""")
            db.execute("CREATE TABLE IF NOT EXISTS setting (name TEXT PRIMARY KEY, value TEXT)")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.root / "queue.sqlite", timeout=15)) as conn, conn:
            conn.row_factory = sqlite3.Row
            yield conn

    def all(self):
        with self.db() as db:
            return [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY rowid DESC")]

    def get(self, key):
        with self.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id = ?", (key,)).fetchone()
        if row is None:
            raise FileNotFoundError("작업을 찾을 수 없습니다")
        return dict(row)

    def synthesis_profile(self):
        with self.db() as db:
            row = db.execute("SELECT value FROM setting WHERE name='synthesis_profile'").fetchone()
        valid = all_synthesis_models()
        profile = row["value"] if row and row["value"] in valid else DEFAULT_SYNTHESIS
        return SYNTHESIS_PROFILE_UPDATES.get(profile, profile)

    def set_synthesis_profile(self, profile):
        synthesis_model(profile)
        profile = SYNTHESIS_PROFILE_UPDATES.get(profile, profile)
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO setting VALUES('synthesis_profile', ?)", (profile,))

    def chat_instructions(self):
        with self.db() as db:
            row = db.execute("SELECT value FROM setting WHERE name='chat_instructions'").fetchone()
        return row["value"] if row else ""

    def set_chat_instructions(self, text):
        """The user's own instructions for every AI chat, kept short enough to leave the model room."""
        if not isinstance(text, str):
            raise ValueError("대화 지침은 글자로 입력하세요")
        text = text.replace("\r\n", "\n").strip()
        if len(text) > CHAT_INSTRUCTIONS_MAX:
            raise ValueError(f"대화 지침은 {CHAT_INSTRUCTIONS_MAX:,}자 이내로 입력하세요")
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO setting VALUES('chat_instructions', ?)", (text,))
        return text

    def audio_settings(self):
        """The engine chosen for audio overviews ('local' or 'api') and the signature of the API connection that last
        passed its check; the API is used only while the saved connection still has that signature."""
        with self.db() as db:
            rows = {row["name"]: row["value"] for row in db.execute(
                "SELECT name, value FROM setting WHERE name IN ('audio_engine', 'audio_api_checked')")}
        return {"engine": "api" if rows.get("audio_engine") == "api" else "local", "checked": rows.get("audio_api_checked", "")}

    def set_audio_settings(self, *, engine=None, checked=None):
        with self.db() as db:
            if engine is not None:
                if engine not in ("local", "api"):
                    raise ValueError("오디오 엔진은 local 또는 api입니다")
                db.execute("INSERT OR REPLACE INTO setting VALUES('audio_engine', ?)", (engine,))
            if checked is not None:
                db.execute("INSERT OR REPLACE INTO setting VALUES('audio_api_checked', ?)", (checked,))

    def update(self, key, *, expected=None, allow_overwrite_cancelling=False, **values):
        with self.db() as db:
            sql = ", ".join(f"{name} = ?" for name in values)
            params = (*values.values(), time.time(), key)
            where = "id = ?"
            if expected is not None:
                where += " AND state = ? AND destination IS ?"
                params += expected
            elif "state" in values and not allow_overwrite_cancelling:
                where += " AND state NOT IN ('cancelling', 'cancelled')"
            db.execute(f"UPDATE jobs SET {sql}, updated = ? WHERE {where}", params)

    def cancel(self, key):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id = ?", (key,)).fetchone()
            if row is None:
                raise FileNotFoundError("작업을 찾을 수 없습니다")
            state = row["state"]
            if state in {"cancelled", "cancelling"}:
                return dict(row)
            now = time.time()
            if state in {"queued", "cloud_queued", "export_queued", "cloud_wait"}:
                db.execute(
                    "UPDATE jobs SET state = 'cancelled', error = ?, updated = ? WHERE id = ?",
                    ("사용자가 작업을 중단했습니다.", now, key),
                )
            elif state == "running":
                db.execute(
                    "UPDATE jobs SET state = 'cancelling', error = ?, updated = ? WHERE id = ?",
                    ("작업 중단을 요청했습니다...", now, key),
                )
            else:
                raise ValueError("현재 상태에서는 작업을 중단할 수 없습니다")
        return self.get(key)

    def is_cancelling(self, key):
        with self.db() as db:
            row = db.execute("SELECT state FROM jobs WHERE id = ?", (key,)).fetchone()
        return row is not None and row["state"] in {"cancelling", "cancelled"}

    def folder(self, key):
        if not isinstance(key, str) or not ID.fullmatch(key):
            raise ValueError("작업 ID 형식 오류")
        return self.data / key

    def upload(self, key, role, name, stream, size):
        folder = self.folder(key)
        extension = Path(name).suffix.lower()
        allowed = {"video": VIDEO_EXTENSIONS, "srt": {".srt"}}
        if role not in allowed or extension not in allowed[role] or len(name) > 255:
            raise ValueError("지원하지 않는 파일 확장자 또는 이름입니다")
        if size < 1:
            raise ValueError("빈 파일입니다")
        metadata = {"name": name, "size": size, "file": role + extension}
        with self.db() as db:
            registration = db.execute(
                """SELECT job_input_receipt.receipt FROM jobs
                   LEFT JOIN job_input_receipt ON jobs.id = job_input_receipt.id AND job_input_receipt.role = ?
                   WHERE jobs.id = ?""",
                (role, key),
            ).fetchone()
        if registration is None:
            folder.mkdir(exist_ok=True)
        elif registration["receipt"] is not None:
            return _verify_input(json.loads(registration["receipt"]), metadata, stream)
        elif not folder.is_dir():
            raise ValueError("이전 작업의 입력 파일을 확인할 수 없습니다. 새 행으로 추가하세요")

        with file_lock(folder / "inputs.lock", wait=False):
            target = folder / metadata["file"]
            receipt = folder / f"{role}.json"
            saved = read(receipt) if receipt.exists() else None
            if saved is not None:
                _verify_input(saved, metadata, stream)
                if checked_file(folder, target.name).stat().st_size != size:
                    raise ValueError("입력 내용이 다릅니다. 새 행으로 추가하세요")
                return saved
            with self.db() as db:
                if db.execute("SELECT 1 FROM jobs WHERE id=?", (key,)).fetchone():
                    raise ValueError("등록된 작업의 입력은 변경할 수 없습니다")
            if size > shutil.disk_usage(folder).free:
                raise ValueError("작업 디스크 여유 공간이 부족합니다")
            temporary = folder / f".{role}.partial"
            try:
                with temporary.open("wb") as copy:
                    saved = dict(metadata, sha256=_stream_checksum(stream, size, copy))
                    copy.flush()
                    os.fsync(copy.fileno())
                temporary.replace(target)
                write_json(receipt, saved)
                return saved
            finally:
                temporary.unlink(missing_ok=True)

    def replay_submission(self, key, options, *, expected_srt=None):
        """Acknowledge a matching registered request without requiring its files or runtime."""
        folder = self.folder(key)
        with self.db() as db:
            row = db.execute(
                """SELECT jobs.*, job_submission.options AS submitted_options, job_submission.has_srt,
                          EXISTS(SELECT 1 FROM job_input_receipt WHERE id = jobs.id AND role = 'srt') AS retained_srt
                   FROM jobs LEFT JOIN job_submission USING(id) WHERE jobs.id = ?""",
                (key,),
            ).fetchone()
        if row is None:
            return None
        job = dict(row)
        submitted_options = job.pop("submitted_options")
        attached = job.pop("has_srt")
        retained_srt = job.pop("retained_srt")
        has_srt = bool(retained_srt or (folder / "srt.json").is_file()) if attached is None else bool(attached)
        _check_srt_selection(expected_srt, has_srt)
        submission_options(
            options, default_profile=DEFAULT_SYNTHESIS, has_srt=has_srt,
            saved_options=submitted_options if submitted_options is not None else job["options"],
        )
        return job

    def submit(self, key, options, *, expected_srt=None, check_resources=None):
        if (job := self.replay_submission(key, options, expected_srt=expected_srt)) is not None:
            return job
        folder = self.folder(key)
        with file_lock(folder / "inputs.lock"):
            if (job := self.replay_submission(key, options, expected_srt=expected_srt)) is not None:
                return job
            video = read(folder / "video.json")
            checked_file(folder, video["file"])
            has_srt = (folder / "srt.json").exists()
            _check_srt_selection(expected_srt, has_srt)
            receipts = {"video": video}
            if has_srt:
                srt = read(folder / "srt.json")
                checked_file(folder, srt["file"])
                receipts["srt"] = srt
            clean = submission_options(options, default_profile=self.synthesis_profile(), has_srt=has_srt)
            if check_resources is not None:
                check_resources(clean)
            if clean["output_mode"] in {"document", "visual"} and has_document_tags(clean["document_tags"]):
                clean["tag_hint"] = document_tag_prompt_hint(
                    clean["document_tags"], output_language=clean["output_language"]
                )
            value = json.dumps(clean, sort_keys=True)
            now = time.time()
            with self.db() as db:
                db.execute("""INSERT INTO jobs(id,name,options,state,created,updated)
                              VALUES(?,?,?,'queued',?,?)""", (key, video["name"], value, now, now))
                db.execute(
                    "INSERT INTO job_submission(id, options, has_srt) VALUES(?,?,?)",
                    (key, value, has_srt),
                )
                db.executemany(
                    "INSERT INTO job_input_receipt(id, role, receipt) VALUES(?,?,?)",
                    [(key, role, json.dumps(receipt)) for role, receipt in receipts.items()],
                )
        return self.get(key)

    def discard(self, key):
        folder = self.folder(key)
        if not folder.exists():
            return
        with file_lock(folder / "inputs.lock", wait=False), self.db() as db:
            if db.execute("SELECT 1 FROM jobs WHERE id=?", (key,)).fetchone():
                raise ValueError("등록된 작업은 완료 작업 정리에서 관리합니다")
            for file in folder.iterdir():
                if file.name != "inputs.lock" and file.is_file() and not file.is_symlink():
                    file.unlink()

    def action(self, key, action, name=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
            if row is None:
                raise FileNotFoundError("작업을 찾을 수 없습니다")
            if action == "resume" and row["state"] in {"prepared", "interrupted", "failed", "quota", "cloud_wait", "cancelled"}:
                options = json.loads(row["options"])
                if options.get("output_mode") == "subtitle":
                    plan_file = self.folder(key) / "run/subtitle_plan.json"
                    plan = read(plan_file) if plan_file.is_file() else None
                    ready = "cloud_queued" if plan and plan.get("needs_translation") else "queued"
                else:
                    if row["state"] == "prepared":
                        # Capture submissions from older databases before changing execution options.
                        db.execute(
                            "INSERT OR IGNORE INTO job_submission(id, options, has_srt) VALUES(?,?,?)",
                            (key, row["options"], (self.folder(key) / "srt.json").is_file()),
                        )
                        options["prepare_only"] = False
                    ready = "cloud_queued" if (self.folder(key) / "run/plan.json").is_file() and not options["prepare_only"] else "queued"
                db.execute("UPDATE jobs SET state=?, options=?, error=NULL, updated=? WHERE id=?",
                           (ready, json.dumps(options, sort_keys=True), time.time(), key))
                if row["state"] in {"quota", "cloud_wait"}:
                    _, backend, _, _ = synthesis_model(options.get("synthesis_profile", DEFAULT_SYNTHESIS))
                    if ready != "cloud_queued" and options.get("ko_correction"):
                        backend = "codex"
                    db.execute("DELETE FROM setting WHERE name=?", (quota_key(backend),))
                    compatible = []
                    for waiting in db.execute("SELECT id, options FROM jobs WHERE state='cloud_wait'"):
                        profile = json.loads(waiting["options"]).get("synthesis_profile", DEFAULT_SYNTHESIS)
                        if synthesis_model(profile)[1] == backend:
                            compatible.append((waiting["id"],))
                    db.executemany("UPDATE jobs SET state='cloud_queued', error=NULL WHERE id=?", compatible)
            elif action == "export" and row["state"] in {"document", "export_failed"}:
                options = json.loads(row["options"])
                previous = Path(row["destination"]) if row["destination"] else None
                if options.get("output_mode") == "subtitle":
                    plan_file = self.folder(key) / "run/subtitle_plan.json"
                    lang_tag = read(plan_file).get("lang_tag") if plan_file.is_file() else options.get("output_language")
                    directory = export_directory(self.config, create_default=True)
                    destination = str(resolve_subtitle_export_path(
                        directory, row["name"], lang_tag, custom_name=name or None,
                    ))
                else:
                    destination = (
                        str(previous)
                        if not name and previous and (previous / "export_manifest.json").is_file()
                        else str(self.destination(row, name or (previous.name if previous else None)))
                    )
                db.execute("UPDATE jobs SET state='export_queued', destination=?, error=NULL, updated=? WHERE id=?",
                           (destination, time.time(), key))
            else:
                raise ValueError("현재 상태에서 실행할 수 없는 작업입니다")
        return self.get(key)

    def destination(self, row, name=None):
        directory = export_directory(self.config, create_default=True)
        byte_limit = _export_name_byte_limit(directory)
        if name is None:
            stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(row["name"]).stem)
            stem = stem.strip(" .") or "video"
            if _windows_reserved_name(stem):
                stem = "_" + stem
            raw_options = row["options"] if "options" in row.keys() else None
            try:
                opts = (
                    json.loads(raw_options or "{}")
                    if isinstance(raw_options, str)
                    else (raw_options if isinstance(raw_options, dict) else {})
                )
            except (TypeError, ValueError):
                opts = {}
            mode = opts.get("output_mode")
            out_lang = opts.get("output_language") or DEFAULT_OUTPUT_LANGUAGE
            doc_label, visual_label = MODE_FOLDER_LABELS.get(out_lang, MODE_FOLDER_LABELS["en"])
            prefix = f"[{visual_label if mode == 'visual' else doc_label}] "
            base_stem = stem if stem.startswith(prefix) else f"{prefix}{stem}"

            def _fit(base: str, suffix: str = "") -> str:
                max_chars = max(1, _EXPORT_NAME_LENGTH - len(suffix))
                trimmed = base[:max_chars]
                while trimmed and len(os.fsencode(trimmed + suffix)) > byte_limit:
                    trimmed = trimmed[:-1]
                trimmed = trimmed.rstrip(" .") or "video"
                if _windows_reserved_name(trimmed + suffix):
                    trimmed = "_" + trimmed
                    while len(trimmed) + len(suffix) > _EXPORT_NAME_LENGTH or len(os.fsencode(trimmed + suffix)) > byte_limit:
                        trimmed = trimmed[:-1]
                return trimmed + suffix

            row_id = row["id"] if "id" in row.keys() else ""
            with self.db() as db:
                taken = {
                    Path(r["destination"]).name.casefold()
                    for r in db.execute(
                        "SELECT destination FROM jobs WHERE id != ? AND destination IS NOT NULL",
                        (row_id,),
                    )
                    if Path(r["destination"]).parent == directory
                }
            candidate_name = _fit(base_stem)
            if not (directory / candidate_name).exists() and candidate_name.casefold() not in taken:
                name = candidate_name
            else:
                stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
                candidate_name = _fit(base_stem, f" ({stamp})")
                idx = 2
                while (directory / candidate_name).exists() or candidate_name.casefold() in taken:
                    candidate_name = _fit(base_stem, f" ({stamp}-{idx})")
                    idx += 1
                name = candidate_name
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= _EXPORT_NAME_LENGTH
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name != name.strip(" .")
            or _windows_reserved_name(name)
            or len(os.fsencode(name)) > byte_limit
        ):
            raise ValueError("Windows에 저장할 수 있는 폴더 이름을 입력하세요")
        return directory / name

    def export_roots(self):
        with self.db() as db:
            previous = db.execute("SELECT value FROM setting WHERE name='export_roots'").fetchone()
        paths = [Path(path) for path in json.loads(previous["value"])] if previous else []
        legacy = downloads_directory() / "videoData_Result_Extract"
        return list(dict.fromkeys([export_directory(self.config), *paths, legacy]))

    def change_export_directory(self, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("저장할 폴더의 전체 경로를 입력하세요")
        value = value.strip()
        if re.match(r"^[A-Za-z]:[\\/]", value):
            drive, path = value[0].lower(), value[3:].replace("\\", "/")
            directory = Path(f"/mnt/{drive}") / path.lstrip("/")
        else:
            directory = Path(value).expanduser()
        if not directory.is_absolute():
            raise ValueError("저장할 폴더의 전체 경로를 입력하세요")
        directory = directory.resolve()
        if not directory.is_dir() or not os.access(directory, os.W_OK | os.X_OK):
            raise ValueError("쓰기 가능한 기존 폴더를 선택하세요")
        if directory.is_relative_to(self.root):
            raise ValueError("최종 저장 폴더는 작업 공간 밖에 지정하세요")
        with file_lock(self.root / "export-config.lock"):
            previous = [str(path) for path in self.export_roots()]
            if directory != export_directory(self.config):
                with self.db() as db:
                    db.execute("INSERT OR REPLACE INTO setting VALUES('export_roots', ?)", (json.dumps(previous),))
                set_export_directory(self.config, directory)
        return directory

    def cleanup(self, key):
        folder = self.folder(key)
        with file_lock(self.cleanup_locks / key, wait=False):
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
                if not row or row["state"] not in {"saved", "cleanup_failed", "cleaning"}:
                    raise ValueError("최종 저장이 완료된 작업을 선택하세요")
                if row["cleaned"]:
                    return
                db.execute("UPDATE jobs SET state='cleaning', error=NULL WHERE id=?", (key,))
            try:
                destination = Path(row["destination"])
                if destination == folder or folder in destination.parents or folder.resolve() != folder:
                    raise ValueError("작업 파일과 최종 저장 경로를 분리하세요")
                if not row["manifest_hash"]:
                    raise ValueError("검증한 최종 매니페스트 해시가 없습니다")
                options = json.loads(row["options"])
                mode = options.get("output_mode", DEFAULT_OUTPUT_MODE)
                if mode == "subtitle":
                    verify_subtitle_export(destination, row["manifest_hash"])
                elif mode == "visual":
                    verify_visual_export(destination, row["manifest_hash"])
                else:
                    verify_export(destination, row["manifest_hash"])
                with file_lock(folder / "inputs.lock") if folder.exists() else nullcontext():
                    if folder.exists():
                        with self.db() as db:
                            for role in ("video", "srt"):
                                try:
                                    receipt = read(folder / f"{role}.json")
                                except (OSError, ValueError):
                                    continue
                                if isinstance(receipt, dict) and {"name", "size", "file", "sha256"} <= receipt.keys():
                                    db.execute(
                                        "INSERT OR IGNORE INTO job_input_receipt(id, role, receipt) VALUES(?,?,?)",
                                        (key, role, json.dumps(receipt)),
                                    )
                        shutil.rmtree(folder)
            except Exception as exc:
                self.update(key, state="cleanup_failed", error=str(exc))
                raise
            self.update(key, state="saved", cleaned=1, error=None)

    def recover_cleanup(self, key):
        try:
            with file_lock(self.cleanup_locks / key, wait=False):
                with self.db() as db:
                    db.execute("""UPDATE jobs SET state='cleanup_failed', error=?
                                  WHERE id=? AND state='cleaning'""",
                               ("정리가 중단되었습니다. 남은 작업 파일을 다시 정리할 수 있습니다.", key))
        except BlockingIOError:
            pass

    def hidden_exports(self):
        with self.db() as db:
            return {row["destination"] for row in db.execute("SELECT destination FROM hidden_exports")}

    def hide_export(self, destination):
        if not destination:
            return
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO hidden_exports(destination) VALUES(?)", (str(destination),))

    def remove(self, key):
        folder = self.folder(key)
        with file_lock(self.cleanup_locks / key, wait=False):
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
                if not row:
                    raise FileNotFoundError("작업을 찾을 수 없습니다")
                if row["state"] in ACTIVE_STATES:
                    raise ValueError("진행 중이거나 대기 중인 작업은 삭제할 수 없습니다")
                destination = Path(row["destination"]) if row["destination"] else None
                if folder.exists() and folder.resolve() != folder:
                    raise ValueError("작업 폴더 경로가 올바르지 않습니다")
                if destination and (destination == folder or folder in destination.parents):
                    raise ValueError("작업 파일과 최종 저장 경로를 분리하세요")
                with file_lock(folder / "inputs.lock") if folder.exists() else nullcontext():
                    if folder.exists():
                        shutil.rmtree(folder)
                db.execute("DELETE FROM job_input_receipt WHERE id=?", (key,))
                db.execute("DELETE FROM job_submission WHERE id=?", (key,))
                db.execute("DELETE FROM jobs WHERE id=?", (key,))
                if row["destination"]:
                    db.execute(
                        "INSERT OR IGNORE INTO hidden_exports(destination) VALUES(?)",
                        (row["destination"],),
                    )

    def claim(self, ready):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE state IN (?,?) ORDER BY rowid LIMIT 1", ready).fetchone()
            if row:
                now = time.time()
                local = row["state"] == "queued"
                db.execute("UPDATE jobs SET state='running', updated=?, started=?, progress=? WHERE id=?",
                           (now, now if local else row["started"] or now,
                            "{}" if local else row["progress"], row["id"]))
                return dict(row)


def boot_identifier():
    if sys.platform == "darwin":
        return subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], text=True).strip()
    return BOOT_ID.read_text().strip()


def live_session(session):
    if sys.platform == "darwin":
        # A crashed supervisor may leave a child holding the writer lock.
        rows = subprocess.check_output(["/bin/ps", "-ax", "-o", "pid=,stat="], text=True)
        for row in rows.splitlines():
            pid, state = row.split()
            try:
                if not state.startswith("Z") and os.getsid(int(pid)) == session:
                    return True
            except (ProcessLookupError, PermissionError):
                continue
        return False
    for proc in Path("/proc").glob("[0-9]*/stat"):
        try:
            state, _, _, sid, *_ = proc.read_text().rsplit(") ", 1)[1].split()
            if int(sid) == session and state not in {"Z", "X"}:
                return True
        except (OSError, ValueError, IndexError):
            continue
    return False


def recover(jobs, owner):
    for row in jobs.all():
        key = row["id"]
        running = row["state"] in {"running", "cancelling"}
        cancelling = row["state"] == "cancelling"
        options = json.loads(row["options"])
        is_subtitle = options.get("output_mode") == "subtitle"
        destination = Path(row["destination"]) if row["destination"] else None
        if not running and (
            row["state"] not in {"document", "export_failed"}
            or destination is None
            or (not destination.is_file() if is_subtitle else not (destination / "export_manifest.json").is_file())
        ):
            continue
        run = jobs.folder(key) / "run"
        expected = (row["state"], row["destination"])
        if running:
            for folder in (run, run / "stt"):
                lock = folder / ".writer.lock"
                if lock.is_file() and lock.read_text() == str(owner.get("session")):
                    lock.unlink()
        if cancelling:
            jobs.update(
                key,
                expected=expected,
                allow_overwrite_cancelling=True,
                state="cancelled",
                error="사용자가 작업을 중단했습니다.",
            )
            continue
        if is_subtitle:
            result_file = run / "subtitle_result.json"
            if destination and destination.is_file() and result_file.is_file():
                try:
                    expected_hash = read(result_file).get("sha256")
                    checksum = verify_subtitle_export(destination, expected_hash)
                    jobs.update(key, expected=expected, state="saved", manifest_hash=checksum, error=None)
                    continue
                except (ValueError, KeyError, OSError):
                    pass
            if running:
                state = "export_failed" if result_file.is_file() else "interrupted"
                jobs.update(key, expected=expected, state=state, error="이전 실행이 중단되었습니다")
            continue
        if options.get("output_mode") == "visual":
            if destination and (destination / "export_manifest.json").is_file():
                try:
                    checksum = verify_visual_export(destination)
                    jobs.update(key, expected=expected, state="saved", manifest_hash=checksum, error=None)
                    continue
                except (ValueError, KeyError, OSError):
                    pass
            if running:
                state = "export_failed" if (run / "visual/result.json").is_file() else "interrupted"
                jobs.update(key, expected=expected, state=state, error="이전 실행이 중단되었습니다")
            continue
        if destination:
            try:
                checksum = verify_export(destination, run=run)
                jobs.update(key, expected=expected, state="saved", manifest_hash=checksum, error=None)
                continue
            except MarkdownExportUnavailable as exc:
                jobs.update(key, expected=expected, state="document", error=f"저장 묶음 확인 대기. {exc}")
                continue
            except (ValueError, KeyError, OSError):
                if not running and row["state"] == "document":
                    jobs.update(key, expected=expected, state="export_failed", error="기존 저장 묶음과 작업 결과를 확인하세요")
        if running:
            state = "export_failed" if (run / "result.json").exists() else "interrupted"
            jobs.update(key, expected=expected, state=state, error="이전 실행이 중단되었습니다")


@contextmanager
def _acquire_slot(lock):
    if lock is None:
        yield
        return
    while not lock.acquire(timeout=0.2):
        check_cancelled()
    try:
        check_cancelled()
        yield
    finally:
        lock.release()


def execute_job(jobs, row, slots, token=None):
    key = row["id"]
    folder = jobs.folder(key)
    run = folder / "run"
    options = json.loads(row["options"])
    _, backend, _, _ = synthesis_model(options.get("synthesis_profile", DEFAULT_SYNTHESIS))
    states = {} if row["state"] == "queued" else stage_records(row["progress"])
    guard = Lock()
    active_token = token or CancelToken(key, poll=lambda: jobs.is_cancelling(key))

    def progress(label, state="working", done=None, total=None):
        active_token.check()
        with guard:
            previous = states.get(label, {})
            now = time.time()
            states[label] = dict(state=state, done=done, total=total, at=now,
                                 started=now if state == "working" and previous.get("state") == "waiting"
                                 else previous.get("started", now))
            jobs.update(key, progress=json.dumps(states, ensure_ascii=False))

    def mark_finished(labels):
        for label in labels:
            if states.get(label, {}).get("state") != "done":
                progress(label, "done")

    def engine_progress(label):
        if label in {"제공 자막 사용", "내장 자막 사용", "음성 트랙 없음", "검증한 자막 재사용"}:
            mark_finished(("음성 전사",))
        progress(label, "info")

    @contextmanager
    def stage(label, resource):
        active_token.check()
        progress(label, "waiting")
        with _acquire_slot(slots.get(resource)):
            limit = quota_key(backend if label in {"최종 문서 정리", "자막 번역", "시각화 문서 정리"} else "codex")
            if resource == "cloud":
                with jobs.db() as db:
                    if db.execute("SELECT 1 FROM setting WHERE name=?", (limit,)).fetchone():
                        raise CloudPaused("선택한 서비스의 사용량 한도 해제를 기다리는 중입니다")
            progress(label)
            def report(done, total):
                active_token.check()
                if done == total or time.time() - states[label]["at"] >= 0.4:
                    progress(label, "working", done, total)

            try:
                yield report
            except UsageLimit:
                with jobs.db() as db:
                    db.execute("INSERT OR REPLACE INTO setting VALUES(?,'paused')", (limit,))
                raise
            else:
                finished = states[label]
                progress(label, "done", finished["done"], finished["total"])

    with cancellation_scope(active_token):
        try:
            active_token.check()
            if row["state"] == "queued":
                video_input = checked_file(folder, read(folder / "video.json")["file"])
                srt_input = checked_file(folder, read(folder / "srt.json")["file"]) if (folder / "srt.json").exists() else None
                stage_reusable_artifacts(
                    jobs,
                    key,
                    options,
                    video=video_input,
                    srt=srt_input,
                    progress=engine_progress,
                )
                active_token.check()

            if options.get("output_mode") == "subtitle":
                if row["state"] == "queued":
                    video = checked_file(folder, read(folder / "video.json")["file"])
                    srt = checked_file(folder, read(folder / "srt.json")["file"]) if (folder / "srt.json").exists() else None
                    reused_quality = None
                    if srt is None:
                        reused_sub = load_reused_subtitle_srt(run)
                        if reused_sub is not None:
                            srt, reused_quality = reused_sub
                    plan = prepare_subtitle(
                        video,
                        run,
                        srt=srt,
                        language=options["language"],
                        output_language=options["output_language"],
                        profile=options["profile"],
                        audio_preset=options["audio_preset"],
                        use_local_stt=options["use_local_stt"],
                        synthesis_profile=options["synthesis_profile"],
                        document_tags=options.get("document_tags"),
                        quality_hint_json=reused_quality,
                        progress=engine_progress,
                        stage=stage,
                    )
                    mark_finished(("음성 전사",))
                    if plan.get("needs_translation"):
                        jobs.update(key, state="cloud_queued")
                        return
                    final_srt, plan = finish_subtitle(run, stage=stage)
                elif row["state"] == "cloud_queued":
                    mark_finished(("음성 전사",))
                    final_srt, plan = finish_subtitle(run, stage=stage)
                    mark_finished(("자막 번역",))
                else:
                    result_meta = read(run / "subtitle_result.json")
                    final_srt = Path(result_meta["srt"])
                    plan = read(run / "subtitle_plan.json")
                active_token.check()
                progress("최종 저장")
                try:
                    if row["destination"]:
                        destination = Path(row["destination"])
                    else:
                        directory = export_directory(jobs.config, create_default=True)
                        destination = resolve_subtitle_export_path(directory, row["name"], plan.get("lang_tag"))
                    jobs.update(key, destination=str(destination))
                    checksum = export_subtitle_file(final_srt, destination)
                    verify_subtitle_export(destination, checksum)
                except Exception as exc:
                    jobs.update(key, state="export_failed", error=str(exc))
                    return
                progress("최종 저장", "done")
                jobs.update(key, state="saved", manifest_hash=checksum)
                return

            if options.get("output_mode") == "visual":
                if row["state"] == "queued":
                    video = checked_file(folder, read(folder / "video.json")["file"])
                    srt = checked_file(folder, read(folder / "srt.json")["file"]) if (folder / "srt.json").exists() else None
                    doc_options = {k: v for k, v in options.items() if k != "output_mode"}
                    prepare_visual(video, run, srt=srt, stage=stage,
                                   progress=engine_progress, **doc_options)
                    mark_finished(VISUAL_LOCAL_STAGES)
                    jobs.update(key, state="cloud_queued")
                    return
                if row["state"] == "cloud_queued":
                    mark_finished(VISUAL_LOCAL_STAGES)
                    finish_visual(run, stage=stage)
                active_token.check()
                mark_finished(VISUAL_STAGES[:-1])
                progress("최종 저장")
                try:
                    destination = Path(row["destination"]) if row["destination"] else jobs.destination(row)
                    jobs.update(key, destination=str(destination))
                    if (destination / "export_manifest.json").is_file():
                        checksum = verify_visual_export(destination)
                    else:
                        checksum = export_visual(run, destination, title=row["name"])
                        verify_visual_export(destination, checksum)
                except Exception as exc:
                    jobs.update(key, state="export_failed", error=str(exc))
                    return
                progress("최종 저장", "done")
                jobs.update(key, state="saved", manifest_hash=checksum)
                return

            if row["state"] == "queued":
                video = checked_file(folder, read(folder / "video.json")["file"])
                srt = checked_file(folder, read(folder / "srt.json")["file"]) if (folder / "srt.json").exists() else None
                doc_options = {k: v for k, v in options.items() if k != "output_mode"}
                document(video, run, srt=srt, stage=stage, defer_synthesis=True,
                         progress=engine_progress, **doc_options)
                mark_finished(LOCAL_STAGES)
                jobs.update(key, state="prepared" if options["prepare_only"] else "cloud_queued")
                return
            if row["state"] == "cloud_queued":
                check_markdown_export_runtime()
                mark_finished(LOCAL_STAGES)
                finish_document(run, stage=stage)
            active_token.check()
            mark_finished(DOCUMENT_STAGES[:-1])
            progress("최종 저장")
            try:
                destination = Path(row["destination"]) if row["destination"] else jobs.destination(row)
                jobs.update(key, destination=str(destination))
                if (destination / "export_manifest.json").is_file():
                    checksum = verify_export(destination, run=run)
                else:
                    export(run, destination, title=row["name"])
                    checksum = verify_export(destination)
            except MarkdownExportUnavailable as exc:
                jobs.update(key, state="document", error=f"저장 묶음 확인 대기. {exc}")
                return
            except Exception as exc:
                jobs.update(key, state="export_failed", error=str(exc))
                return
            progress("최종 저장", "done")
            jobs.update(key, state="saved", manifest_hash=checksum)
        except JobCancelled:
            jobs.update(
                key,
                allow_overwrite_cancelling=True,
                state="cancelled",
                error="사용자가 작업을 중단했습니다.",
            )
        except UsageLimit as exc:
            jobs.update(key, state="quota", error=str(exc))
        except CloudPaused as exc:
            jobs.update(key, state="cloud_wait" if row["state"] == "cloud_queued" else "quota", error=str(exc))
        except Exception as exc:
            if active_token.is_cancelled() or jobs.is_cancelling(key):
                jobs.update(
                    key,
                    allow_overwrite_cancelling=True,
                    state="cancelled",
                    error="사용자가 작업을 중단했습니다.",
                )
            else:
                jobs.update(key, state="failed", error=str(exc))


def supervise(root, config):
    jobs = Jobs(root, config)
    with file_lock(root / "worker.lock", wait=False):
        owner_file = root / "worker.json"
        boot = boot_identifier()
        owner = read(owner_file) if owner_file.exists() else {}
        if owner.get("boot") == boot and live_session(owner["session"]):
            return
        recover(jobs, owner)
        write_json(owner_file, dict(boot=boot, session=os.getsid(0)))
        slots = {name: Lock() for name in ("gpu", "cpu", "cloud", "verify")}
        tokens: dict[str, CancelToken] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            lanes = {
                ("queued", "queued"): (set(), 3),
                ("cloud_queued", "export_queued"): (set(), 1),
            }
            idle = time.monotonic()
            heartbeat = 0
            while True:
                for ready, (active, limit) in lanes.items():
                    for item in tuple(active):
                        job_id, future = item
                        if future.done():
                            active.remove(item)
                            tokens.pop(job_id, None)
                            future.result()
                    if len(active) < limit:
                        row = jobs.claim(ready)
                        if row:
                            job_id = row["id"]
                            tok = CancelToken(job_id, poll=lambda jid=job_id: jobs.is_cancelling(jid))
                            tokens[job_id] = tok
                            active.add((job_id, pool.submit(execute_job, jobs, row, slots, tok)))
                # Propagate DB cancellation requests to the specific running job's CancelToken only.
                with jobs.db() as db:
                    cancelling_ids = [
                        r["id"] for r in db.execute("SELECT id FROM jobs WHERE state = 'cancelling'")
                    ]
                for cid in cancelling_ids:
                    tok = tokens.get(cid)
                    if tok is not None:
                        tok.trigger()
                    else:
                        jobs.update(
                            cid,
                            allow_overwrite_cancelling=True,
                            state="cancelled",
                            error="사용자가 작업을 중단했습니다.",
                        )
                if any(active for active, _ in lanes.values()):
                    idle = time.monotonic()
                    if idle - heartbeat >= 3:
                        with jobs.db() as db:
                            db.execute("INSERT OR REPLACE INTO setting VALUES('heartbeat',?)", (str(time.time()),))
                        heartbeat = idle
                elif time.monotonic() - idle > 4:
                    owner_file.unlink(missing_ok=True)
                    return
                time.sleep(0.15)


if __name__ == "__main__":
    try:
        supervise(Path(sys.argv[1]), Path(sys.argv[2]))
    except BlockingIOError:
        pass
