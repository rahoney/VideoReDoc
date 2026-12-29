"""Serve the compiled workspace and the local jobs API on loopback."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import lru_cache
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from threading import Lock, Thread
import time
from urllib.parse import parse_qs, quote, unquote, urlsplit
import zipfile

from .. import __version__, attachments as attach
from ..audio import AudioMaker, podcast_keys_in_text
from .. import tts_api
from .. import updater
from .. import ytdlp
from ..config import (
    DEFAULT_SYNTHESIS, ROOT, SYNTHESIS_PROFILE_UPDATES, all_chat_models,
    all_synthesis_models, document_tag_catalog, export_directory, short_model_label,
    synthesis_model, synthesis_provider_label,
)
from ..custom_ai import (
    custom_provider_by_backend, custom_providers, delete_custom_provider,
    discover_local_models, list_custom_provider_configs, save_custom_provider,
)
from ..delivery import MarkdownExportUnavailable, _document_files, check_markdown_export_runtime, manifest_role_files
from ..document_notes import reader_note
from ..embedding import Embedder
from ..library_search import CHAT_TASKS, ChatStore, LibraryIndex, ask_chat_model, sanitize_artifact_name, stream_library_chat
from ..media import executable
from ..paths import DEFAULT_ASSETS
from ..pipeline.local import ocr_cuda_available, ocr_files, runtime_files
from ..pipeline.synthesis import CLI_HEALTH_PROBES, ping_cli
from ..share import TARGETS as SHARE_TARGETS, ShareError, ShareSettings, check as share_check, send as share_send
from . import DEFAULT_STATE
from .jobs import (
    ACTIVE_STATES, Jobs, checked_file, installed_runtime, progress_bars, read, stage_records, submission_options,
    subtitle_may_translate,
)
from .reuse import (
    can_hardlink_same_fs, find_reusable_youtube_video, list_reusable_sources, reuse_video_to_job,
)


def _to_windows_path(path: Path, wslpath: str) -> str:
    """Convert a WSL path to a Windows path without spawning wslpath for /mnt/<drive> paths."""
    raw = str(path)
    m = re.fullmatch(r"/mnt/([a-zA-Z])(?:/(.*))?", raw)
    if m:
        drive = m.group(1).upper()
        rest = (m.group(2) or "").replace("/", "\\")
        return f"{drive}:\\{rest}"
    return subprocess.check_output([wslpath, "-w", raw], text=True).strip()


def _open_local_directory(path: Path) -> None:
    """Open a local directory in Windows Explorer (under WSL) or the OS file manager."""
    target = path.resolve()
    target.mkdir(parents=True, exist_ok=True)
    wslpath = shutil.which("wslpath")
    explorer = shutil.which("explorer.exe")
    if wslpath and explorer:
        win_path = _to_windows_path(target, wslpath)
        subprocess.Popen(
            [explorer, win_path],
            cwd=str(Path(explorer).parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    if sys.platform == "darwin" and shutil.which("open"):
        subprocess.Popen(["open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    if shutil.which("xdg-open"):
        subprocess.Popen(["xdg-open", str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    raise RuntimeError(f"폴더를 열 수 있는 파일 관리자를 찾지 못했습니다: {target}")


@lru_cache(maxsize=128)
def folder_size(folder):
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file() and not p.is_symlink())


@lru_cache(maxsize=256)
def cached_manifest_roles(manifest_path, modified, size):
    try:
        manifest = read(manifest_path)
        if not isinstance(manifest, dict):
            return None, {}
        return manifest.get("status"), manifest_role_files(manifest)
    except (OSError, ValueError, TypeError, KeyError):
        return None, {}


def _already_copied_bytes(queue, key, has_srt):
    try:
        folder = queue.folder(key)
    except ValueError:
        return 0
    if not folder.is_dir():
        return 0
    copied = 0
    for role in ("video", "srt") if has_srt else ("video",):
        receipt = folder / f"{role}.json"
        if not receipt.is_file():
            continue
        try:
            saved = read(receipt)
            target = checked_file(folder, saved["file"])
            if isinstance(saved.get("size"), int) and target.stat().st_size == saved["size"]:
                copied += saved["size"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return copied


def export_bundle_kind(path):
    manifest_file = path / "export_manifest.json"
    if not manifest_file.is_file():
        return None
    if (path / "visual.html").is_file():
        try:
            manifest = read(manifest_file)
            if isinstance(manifest, dict) and manifest.get("status") == "final" and manifest.get("kind") == "visual":
                return "visual"
        except (OSError, ValueError, TypeError):
            pass
    if (path / "data.json").is_file() and (path / "evidence.jsonl").is_file():
        return "document"
    try:
        st = manifest_file.stat()
    except OSError:
        return None
    status, roles = cached_manifest_roles(manifest_file, st.st_mtime_ns, st.st_size)
    if status != "final":
        return None
    if (
        "data.json" in roles
        and "evidence.jsonl" in roles
        and (path / roles["data.json"]).is_file()
        and (path / roles["evidence.jsonl"]).is_file()
    ):
        return "document"
    return None


def is_export_bundle(path):
    return export_bundle_kind(path) is not None


def require_cli(profile):
    label, backend, _, _ = synthesis_model(profile)
    if backend.startswith("custom:"):
        if custom_provider_by_backend(backend) is None:
            raise ValueError(f".env에서 커스텀 API 모델({backend}) 설정을 찾을 수 없습니다.")
        return
    if not shutil.which(backend):
        raise ValueError(f"실행 환경에서 {label.split(' · ')[0]} CLI({backend})를 찾을 수 없습니다. "
                         "설치와 실행 경로를 확인한 뒤 VideoReDoc을 다시 시작하세요.")


def check_subtitle_resources():
    errors = []
    for tool in ("ffmpeg", "ffprobe"):
        try:
            executable(tool)
        except ValueError as exc:
            errors.append(str(exc))
    return errors


def code_stamp(root=ROOT) -> float:
    """The newest change to the app's Python code or built screen. A server older than this runs old code while the
    browser may already load the new screen, whose requests the old server does not know."""
    paths = [*(root / "videoknow").rglob("*.py"), root / "web/dist/index.html"]
    return max((p.stat().st_mtime for p in paths if p.is_file()), default=0.0)


def check_local_resources(assets=DEFAULT_ASSETS):
    errors = []
    for tool in ("ffmpeg", "ffprobe"):
        try:
            executable(tool)
        except ValueError as exc:
            errors.append(str(exc))
    missing = [str(f.relative_to(assets)) for f in runtime_files(assets) if not f.is_file()]
    if missing:
        errors.append(f"로컬 화면 분석 모델/런타임이 없습니다: {', '.join(missing)}")
    try:
        ocr_files()
    except (ImportError, ValueError, OSError) as exc:
        errors.append(str(exc))
    return errors


def check_destination_warning(config):
    try:
        destination = export_directory(config)
    except ValueError as exc:
        return str(exc)
    existing = next((p for p in (destination, *destination.parents) if p.exists()), None)
    if existing is None or not existing.is_dir() or not os.access(existing, os.W_OK | os.X_OK):
        return (f"최종 저장 경로에 쓸 수 없습니다 ({destination}). "
                "로컬 준비 후 저장 위치를 변경하거나 저장을 다시 시도할 수 있습니다.")
    return None


class Workspace:
    def __init__(self, queue):
        self.queue = queue
        self.worker = None
        self._cli_lock = Lock()
        self._cli_checked = False
        self._cli_status: dict[str, dict] = {}
        self._update_lock = Lock()
        self._update_cache: dict | None = None
        self.embedder = Embedder()
        self.gpu_embedder = Embedder(gpu=True) if self.embedder.installed and ocr_cuda_available() else None
        self.search_index = LibraryIndex(queue.root / "search.sqlite", self.embedder)
        self.chat_store = ChatStore(queue.root / "chats.sqlite")
        self.share = ShareSettings(queue.root / "share.json")
        self.started_code = code_stamp()
        self._code_checked = (0.0, False)
        self.audio = AudioMaker(queue.root / "audio", busy=self.processing_videos, engine=self.audio_engine)
        self.youtube = ytdlp.YouTubeManager(queue, ROOT)
        # Drop orphaned audio files and leftover temp folders from deleted chats or prior crashes.
        self.audio.prune(self.chat_store.referenced_audio_keys(), clean_temp=True)

    def _dest_to_job_id(self):
        return {
            job["destination"]: job["id"]
            for job in self.queue.all()
            if job.get("destination")
        }

    def library_search(self, query, *, doc_ids=None, limit=12):
        res = self.search_index.search(
            query,
            export_roots=self.queue.export_roots(),
            dest_to_job_id=self._dest_to_job_id(),
            doc_ids=doc_ids,
            limit=limit,
        )
        return {
            "documents": res["documents"],
            "hits": [
                {k: v for k, v in h.items() if k != "body"}
                for h in res["hits"]
            ],
        }

    def _sync_active_profile(self):
        """Switch stored synthesis profile to a verified provider when the current one is unavailable."""
        with self._cli_lock:
            ok_backends = {
                backend for backend, info in self._cli_status.items() if info.get("ok")
            }
        if not ok_backends:
            return
        current = self.queue.synthesis_profile()
        _, current_backend, _, _ = synthesis_model(current)
        if current_backend in ok_backends:
            return
        for key, (_, backend, _, _) in all_synthesis_models().items():
            if key not in SYNTHESIS_PROFILE_UPDATES and backend in ok_backends:
                self.queue.set_synthesis_profile(key)
                return

    def check_all_clis(self, *, probe=ping_cli):
        customs = custom_providers()
        backends = (*CLI_HEALTH_PROBES, *(p.backend for p in customs.values()))
        with ThreadPoolExecutor(max_workers=max(1, len(backends))) as pool:
            results = dict(zip(backends, pool.map(probe, backends)))
        with self._cli_lock:
            self._cli_status.update(results)
            self._cli_checked = True
        self._sync_active_profile()
        return results

    def check_cli(self, backend, *, probe=ping_cli):
        if backend not in CLI_HEALTH_PROBES and custom_provider_by_backend(backend) is None:
            raise ValueError("지원하지 않는 AI CLI 또는 커스텀 API입니다")
        result = probe(backend)
        if backend in CLI_HEALTH_PROBES:
            summary = "OK" if result["ok"] else result.get("error") or result["status"]
            print(f"AI CLI 수동 연결 확인 ({backend}): {summary}", file=sys.stderr, flush=True)
        with self._cli_lock:
            self._cli_status[backend] = result
            self._cli_checked = True
        self._sync_active_profile()
        return {"result": result, "settings": self.settings()}

    def attach_to(self, thread_id, options, **attachment):
        """Attach to a conversation; to 'new', open one first; to 'temp', return extracted text without saving."""
        if thread_id == "temp":
            text = str(attachment.get("text") or "")
            return {
                "num": 0,
                "kind": str(attachment.get("kind") or "file"),
                "name": str(attachment.get("name") or "")[:200],
                "url": str(attachment.get("url") or ""),
                "chars": len(text),
                "preview": re.sub(r"\s+", " ", text[:280]).strip(),
                "text": text,
                "thread": None,
            }
        thread = None
        if thread_id == "new":
            thread = self.chat_store.create_thread(
                title=attachment["name"], profile=str(options.get("profile") or ""),
                effort=str(options.get("effort") or "medium"), scope=str(options.get("scope") or "all")[:4000],
                folder_id=str(options.get("folder_id") or "") or None,
            )
            thread_id = thread["id"]
        return {**self.chat_store.add_attachment(thread_id, **attachment), "thread": thread}

    def audio_engine(self):
        """('api', its settings) while the user chose the speech API and its saved connection passed its check;
        otherwise ('local', None)."""
        chosen = self.queue.audio_settings()
        if chosen["engine"] == "api":
            config = tts_api.load_config()
            if config is not None and config.signature() == chosen["checked"]:
                return "api", config
        return "local", None

    def audio_settings(self):
        chosen = self.queue.audio_settings()
        config = tts_api.load_config()
        checked = config is not None and config.signature() == chosen["checked"]
        return {
            "engine": chosen["engine"] if checked else "local",
            "local_available": self.audio.local_available(),
            "api": tts_api.public_config(config),
            "api_checked": checked,
            "defaults": {kind: {"model": d["model"], "base_url": d["base_url"], "voices": d["voices"]}
                         for kind, d in tts_api.DEFAULTS.items()},
        }

    def save_audio_api(self, body, *, check=tts_api.check):
        """Save the speech API connection and check it at once, as the chat models are. A connection that passes
        can be switched on; one that fails, or a change after the check, leaves audio on the local voices."""
        if not isinstance(body, dict):
            raise TypeError("잘못된 요청 형식입니다")
        config = tts_api.save_config(body)
        return self.check_audio_api(check=check, config=config)

    def check_audio_api(self, *, check=tts_api.check, config=None):
        config = config or tts_api.load_config()
        if config is None:
            raise ValueError("먼저 음성 API 연결 정보를 저장하세요")
        result = check(config)
        # Checking a new connection unlocks the switch. Only the user can turn it on.
        signature = config.signature() if result["ok"] else ""
        keep_engine = signature and signature == self.queue.audio_settings()["checked"]
        self.queue.set_audio_settings(engine=None if keep_engine else "local", checked=signature)
        return {"result": result, "settings": self.settings()}

    def delete_audio_api(self):
        tts_api.delete_config()
        self.queue.set_audio_settings(engine="local", checked="")
        return self.settings()

    def set_audio_engine(self, engine):
        if engine == "api":
            config = tts_api.load_config()
            if config is None or config.signature() != self.queue.audio_settings()["checked"]:
                raise ValueError("음성 API 연결을 확인한 뒤에 켤 수 있습니다")
        self.queue.set_audio_settings(engine=engine)

    def save_custom_ai(self, body, *, probe=ping_cli):
        if not isinstance(body, dict):
            raise ValueError("잘못된 요청 형식입니다")
        slot = int(body.get("slot", 1))
        provider = save_custom_provider(
            slot,
            name=str(body.get("name") or ""),
            base_url=str(body.get("base_url") or ""),
            model=str(body.get("model") or ""),
            api_key=str(body.get("api_key") or ""),
            api_format=str(body.get("api_format") or "openai"),
            effort=str(body.get("effort") or ""),
            is_local=bool(body.get("is_local", False)),
            keep_existing_key=bool(body.get("keep_existing_key", False)),
        )
        result = probe(provider.backend)
        with self._cli_lock:
            self._cli_status[provider.backend] = result
            self._cli_checked = True
        self._sync_active_profile()
        return {"result": result, "settings": self.settings()}

    def delete_custom_ai(self, slot):
        slot_num = int(slot)
        backend = f"custom:{slot_num}"
        delete_custom_provider(slot_num)
        with self._cli_lock:
            self._cli_status.pop(backend, None)
        if self.queue.synthesis_profile() == f"custom-{slot_num}":
            self.queue.set_synthesis_profile(DEFAULT_SYNTHESIS)
            self._sync_active_profile()
        return {"settings": self.settings()}

    def kick(self):
        self.worker = subprocess.Popen(
            [sys.executable, "-m", "videoknow.gui.jobs", str(self.queue.root), str(self.queue.config)],
            cwd=ROOT, stdin=subprocess.DEVNULL, start_new_session=True,
        )

    def watch(self):
        first = True
        while True:
            if self.worker is None or self.worker.poll() is not None:
                if first or any(row["state"] in {"queued", "cloud_queued", "export_queued", "running", "cancelling"}
                                for row in self.queue.all()):
                    self.kick()
            first = False
            time.sleep(2)

    def index_library(self):
        """Keep the library searchable by meaning: finished documents are indexed here, not while someone asks."""
        failed = None
        while True:
            try:
                self.search_index.sync(self.queue.export_roots(), self._dest_to_job_id())
                gpu = self.gpu_embedder
                if gpu is not None and not self.processing_videos():
                    try:
                        self.search_index.embed_missing(gpu, stop=self.processing_videos)
                    except Exception as exc:  # the CPU makes the same vectors
                        self.gpu_embedder = None
                        print(f"GPU로 문서를 색인하지 못해 CPU를 사용합니다: {exc}", file=sys.stderr, flush=True)
                    finally:
                        gpu.unload()  # its memory goes back to video processing at once
                # The rest, and everything while videos are processed, on the CPU.
                self.search_index.embed_missing()
                self.embedder.rest()
                failed = None
            except Exception as exc:  # the chat still finds documents by words
                if str(exc) != failed:
                    failed = str(exc)
                    print(f"문서 의미 색인 실패: {exc}", file=sys.stderr, flush=True)
            time.sleep(20)

    def processing_videos(self):
        return any(row["state"] in {"queued", "cloud_queued", "export_queued", "running", "cancelling"} for row in self.queue.all())

    def describe_videos_after(self, events, profile):
        """Pass on a chat's events. If it used the library, let the same AI describe videos that have no note yet."""
        used = finished = False
        for event in events:
            if event["type"] == "route":
                used = "docs" in event["route"]
            finished = finished or event["type"] == "done"
            yield event
        if used and finished:
            Thread(target=self._describe_videos, args=(profile,), daemon=True).start()

    def _describe_videos(self, profile):
        try:
            self.search_index.write_missing_notes(lambda system, text: ask_chat_model(profile, system, text))
        except Exception as exc:  # the chat works without notes
            print(f"영상 정보표 작성 실패: {exc}", file=sys.stderr, flush=True)

    def exports(self):
        return {
            "existing-" + sha256(str(path).encode()).hexdigest()[:24]: path
            for parent in self.queue.export_roots() if parent.is_dir()
            for path in sorted(parent.iterdir()) if path.is_dir() and not path.is_symlink()
            and not path.name.startswith(".") and is_export_bundle(path)
        }

    def preflight(self, items, *, assets=DEFAULT_ASSETS):
        if not isinstance(items, list) or not items:
            raise ValueError("점검할 작업 목록이 필요합니다")
        has_doc_items = any(
            not isinstance(item, dict) or item.get("options", {}).get("output_mode", "document") != "subtitle"
            for item in items
        )
        common_errors = check_local_resources(assets) if has_doc_items else check_subtitle_resources()
        subtitle_errors = check_subtitle_resources()
        warning = check_destination_warning(self.queue.config)
        warnings = [warning] if warning else []
        work_free = shutil.disk_usage(self.queue.root).free
        available = {cli: bool(shutil.which(cli)) for cli in ("codex", "agy", "claude")}
        for prov in custom_providers().values():
            available[prov.backend] = True
        default_profile = self.queue.synthesis_profile()
        results = {}
        runtime_checked = False
        export_error = None
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise ValueError("점검 항목 형식을 확인하세요")
            key = item["id"]
            requested_mode = item.get("options", {}).get("output_mode", "document") if isinstance(item.get("options"), dict) else "document"
            item_errors = list(subtitle_errors if requested_mode == "subtitle" else common_errors)
            selected_srt = item.get("has_srt")
            has_srt = selected_srt is True
            try:
                if selected_srt is not None and type(selected_srt) is not bool:
                    raise ValueError("선택한 자막 구성을 확인하세요")
                requested = item.get("options", {})
                if self.queue.replay_submission(key, requested, expected_srt=selected_srt) is not None:
                    results[key] = {"ok": True, "registered": True, "errors": [], "warnings": []}
                    continue
                options = submission_options(
                    requested, default_profile=default_profile, has_srt=has_srt,
                )
            except ValueError as exc:
                options = None
                item_errors.append(str(exc))
            if options is not None and options.get("output_mode") == "subtitle":
                if subtitle_may_translate(options):
                    label, backend, _, _ = synthesis_model(options["synthesis_profile"])
                    if not available[backend]:
                        item_errors.append(f"실행 환경에서 {label.split(' · ')[0]} CLI({backend})를 찾을 수 없습니다.")
            elif options is not None:
                if options.get("ocr_language") == "multi":
                    try:
                        ocr_files("multi")
                    except ValueError as exc:
                        item_errors.append(
                            f"다국어 OCR 모델이 없습니다 ({exc}). python3 scripts/setup_assets.py를 실행하세요."
                        )
                if not options["prepare_only"]:
                    if options.get("output_mode") != "visual":
                        if not runtime_checked:
                            try:
                                check_markdown_export_runtime()
                            except MarkdownExportUnavailable as exc:
                                export_error = str(exc)
                            runtime_checked = True
                        if export_error:
                            item_errors.append(export_error)
                    label, backend, _, _ = synthesis_model(options["synthesis_profile"])
                    if not available[backend]:
                        item_errors.append(f"실행 환경에서 {label.split(' · ')[0]} CLI({backend})를 찾을 수 없습니다.")
                    if options["ko_correction"] and not available["codex"]:
                        item_errors.append("한국어 AI 교정에는 Codex CLI(codex)가 필요합니다.")
            is_reused = bool(item.get("is_reused"))
            source_job_id = str(item.get("source_job_id") or "").strip() or None
            reusable_ready = False
            if is_reused:
                if not source_job_id:
                    item_errors.append("재작업 원본 작업 정보를 찾을 수 없습니다.")
                else:
                    try:
                        src_folder = self.queue.folder(source_job_id)
                        src_video_meta = read(src_folder / "video.json")
                        checked_file(src_folder, src_video_meta["file"])
                        reusable_ready = True
                    except (OSError, ValueError, KeyError):
                        item_errors.append("선택한 작업의 원본 영상이 이미 정리되었거나 존재하지 않습니다.")
            if bool(item.get("is_youtube")):
                try:
                    has_video = (self.queue.folder(key) / "video.json").is_file()
                except ValueError:
                    has_video = False
                yt_url = str(item.get("youtube_url") or "").strip()
                if not has_video and yt_url:
                    try:
                        canonical = ytdlp.validate_youtube_url(yt_url)
                        vid = ytdlp.extract_youtube_video_id(canonical)
                        if find_reusable_youtube_video(self.queue, vid, canonical, verify_hash=False) is not None:
                            has_video = True
                            reusable_ready = True
                    except ValueError:
                        pass
                if not has_video and not self.youtube.is_available():
                    item_errors.append("유튜브 다운로더(yt-dlp)를 먼저 설치하세요.")
            size = item.get("size")
            if type(size) is not int or size < 1:
                item_errors.append("영상 파일 크기를 확인할 수 없습니다.")
            elif not item_errors:
                if reusable_ready and can_hardlink_same_fs(self.queue.data, self.queue.data):
                    needed = 0
                else:
                    needed = max(0, size - _already_copied_bytes(self.queue, key, has_srt))
                if needed > work_free:
                    item_errors.append("작업 디스크 여유 공간이 부족합니다.")
                else:
                    work_free -= needed
            results[key] = {"ok": not item_errors, "errors": item_errors, "warnings": warnings}
        return {"common_errors": common_errors, "warnings": warnings, "items": results}

    def outdated(self) -> bool:
        """Whether the code changed after this server started; looked at no more than every 20 seconds."""
        checked_at, value = self._code_checked
        if time.monotonic() - checked_at > 20:
            value = code_stamp() > self.started_code + 1
            self._code_checked = (time.monotonic(), value)
        return value

    def is_busy_for_lifecycle(self) -> bool:
        return bool(
            self.audio.has_pending_audio()
            or self.youtube.has_active_downloads()
            or any(row["state"] in ACTIVE_STATES for row in self.queue.all())
        )

    def _youtube_status(self) -> dict:
        youtube = getattr(self, "youtube", None)
        if isinstance(youtube, ytdlp.YouTubeManager):
            return youtube.status()
        return {
            "installed": False,
            "source": "none",
            "current_version": None,
            "previous_version": None,
            "can_rollback": False,
            "checked": False,
            "checked_at": None,
            "latest_version": None,
            "update_available": False,
            "published_at": None,
            "html_url": None,
            "active_downloads": 0,
            "error": None,
        }

    def check_update(self, *, timeout: float = 6.0) -> dict:
        youtube = getattr(self, "youtube", None)
        if isinstance(youtube, ytdlp.YouTubeManager):
            with ThreadPoolExecutor(max_workers=2) as pool:
                app_fut = pool.submit(
                    updater.check_for_update,
                    ROOT,
                    current_version=__version__,
                    timeout=timeout,
                )
                yt_fut = pool.submit(youtube.check_update, timeout=timeout)
                result = app_fut.result()
                with suppress(Exception):
                    yt_fut.result()
        else:
            result = updater.check_for_update(ROOT, current_version=__version__, timeout=timeout)
        with self._update_lock:
            self._update_cache = dict(result)
        return self.update_status()

    def check_update_in_background(self) -> None:
        with suppress(Exception):
            self.check_update(timeout=3.5)

    def update_status(self) -> dict:
        runtime = updater.inspect_runtime(ROOT)
        last_result = updater.read_last_update_status(ROOT)
        busy = self.is_busy_for_lifecycle()
        yt_status = self._youtube_status()
        yt_update_available = bool(yt_status.get("update_available"))
        with self._update_lock:
            cached = dict(self._update_cache) if self._update_cache is not None else None
        if cached is not None:
            has_assets = bool(cached.get("bundle_url") and cached.get("checksums_url"))
            block_reason = runtime["block_reason"]
            if cached.get("newer_release_exists") and not has_assets and block_reason is None:
                block_reason = "no_bundle_asset"
            can_apply = bool(runtime["can_apply"] and has_assets)
            app_update_available = bool(cached.get("update_available"))
            return {
                **cached,
                "current_version": __version__,
                "install_mode": runtime["install_mode"],
                "can_apply": can_apply,
                "block_reason": block_reason,
                "branch": runtime["branch"],
                "busy": busy,
                "last_result": last_result,
                "ytdlp": yt_status,
                "ytdlp_update_available": yt_update_available,
                "any_update_available": bool(app_update_available or yt_update_available),
                "can_apply_any": bool((app_update_available and can_apply) or yt_update_available),
            }
        return {
            "checked": False,
            "checked_at": None,
            "current_version": __version__,
            "latest_version": None,
            "tag_name": None,
            "update_available": False,
            "newer_release_exists": False,
            "release_notes": "",
            "published_at": None,
            "html_url": None,
            "bundle_name": None,
            "bundle_url": None,
            "checksums_url": None,
            "install_mode": runtime["install_mode"],
            "can_apply": False,
            "block_reason": runtime["block_reason"],
            "branch": runtime["branch"],
            "busy": busy,
            "last_result": last_result,
            "error": None,
            "ytdlp": yt_status,
            "ytdlp_update_available": yt_update_available,
            "any_update_available": yt_update_available,
            "can_apply_any": yt_update_available,
        }

    def settings(self):
        destination = export_directory(self.queue.config)
        disk = next((p for p in (destination, *destination.parents) if p.is_dir()), None)
        installed = {cli: bool(shutil.which(cli)) for cli in CLI_HEALTH_PROBES}
        customs = custom_providers()
        with self._cli_lock:
            checked = self._cli_checked
            snapshot = {k: dict(v) for k, v in self._cli_status.items()}
        providers = []
        for backend, (label, model, _) in CLI_HEALTH_PROBES.items():
            entry = snapshot.get(backend)
            if entry is None:
                entry = {
                    "backend": backend,
                    "label": label,
                    "model": model,
                    "installed": installed[backend],
                    "ok": False,
                    "status": "unchecked" if installed[backend] else "not_installed",
                    "elapsed_ms": None,
                    "error": None if installed[backend] else "CLI가 설치되지 않았습니다.",
                }
            providers.append(entry)
        for prov in customs.values():
            entry = snapshot.get(prov.backend)
            if entry is None:
                entry = {
                    "backend": prov.backend,
                    "label": prov.name,
                    "model": prov.model,
                    "installed": True,
                    "ok": False,
                    "status": "unchecked",
                    "elapsed_ms": None,
                    "error": None,
                }
            providers.append(entry)
        provider_ok = {
            p["backend"]: (p["ok"] if checked else p["installed"]) for p in providers
        }
        audio = self.audio_settings()
        yt_status = self._youtube_status()
        with self._update_lock:
            cached_update = dict(self._update_cache) if self._update_cache is not None else None
        app_update_available = bool(cached_update and cached_update.get("update_available"))
        yt_update_available = bool(yt_status.get("update_available"))
        return {
            "version": __version__,
            "update_checked": cached_update is not None,
            "update_available": app_update_available,
            "latest_version": cached_update.get("latest_version") if cached_update else None,
            "ytdlp_installed": bool(yt_status.get("installed")),
            "ytdlp_version": yt_status.get("current_version"),
            "ytdlp_latest_version": yt_status.get("latest_version"),
            "ytdlp_update_available": yt_update_available,
            "any_update_available": bool(app_update_available or yt_update_available),
            "destination": str(destination),
            "destination_free": shutil.disk_usage(disk).free if disk else None,
            "work_directory": str(self.queue.root),
            "work_free": shutil.disk_usage(self.queue.root).free,
            "codex_available": provider_ok["codex"],
            "cli_checked": checked,
            "cli_ready": any(provider_ok.values()),
            "cli_providers": providers,
            "custom_providers": list_custom_provider_configs(),
            "synthesis_profile": self.queue.synthesis_profile(),
            "chat_instructions": self.queue.chat_instructions(),
            "audio_available": audio["engine"] == "api" or audio["local_available"],
            "audio": audio,
            "server_outdated": self.outdated(),
            "synthesis_models": [
                {
                    "id": key,
                    "label": short_model_label(key),
                    "provider_label": synthesis_provider_label(key),
                    "backend": backend,
                    "available": provider_ok.get(backend, False),
                }
                for key, (_, backend, _, _) in all_synthesis_models().items()
                if key not in SYNTHESIS_PROFILE_UPDATES
            ],
            "chat_models": [
                {
                    "id": key,
                    "label": short_model_label(key),
                    "provider_label": synthesis_provider_label(key),
                    "backend": backend,
                    "available": provider_ok.get(backend, False),
                }
                for key, (_, backend, _, _) in all_chat_models().items()
            ],
            "document_tags": document_tag_catalog(),
        }

    def rows(self):
        jobs = self.queue.all()
        for job in jobs:
            if job["state"] == "cleaning":
                self.queue.recover_cleanup(job["id"])
        destinations = {job["destination"] for job in jobs} | self.queue.hidden_exports()
        for key, path in self.exports().items():
            if str(path) not in destinations:
                kind = export_bundle_kind(path) or "document"
                jobs.append(dict(id=key, name=path.name, state="existing", destination=str(path), output_mode=kind))
        with self.queue.db() as db:
            heartbeat = db.execute("SELECT value FROM setting WHERE name='heartbeat'").fetchone()
        result = []
        for job in jobs:
            row = {k: v for k, v in job.items() if k not in {"manifest_hash", "options"}}
            row["progress"] = stage_records(row.get("progress", "{}"))
            if "options" in job:
                options = json.loads(job["options"])
                profile = options.get("synthesis_profile")
                row["output_mode"] = options.get("output_mode", "document")
                if profile:
                    try:
                        row["synthesis_label"] = short_model_label(profile)
                    except ValueError:
                        row["synthesis_label"] = str(profile)
                else:
                    row["synthesis_label"] = "GPT-6.2 Sol"
                row["prepare_only"] = options.get("prepare_only", False)
                row["language"] = options.get("language", "auto")
                row["output_language"] = options.get("output_language", "ko")
                row["ocr_language"] = options.get("ocr_language", "auto")
                if isinstance(options.get("document_tags"), dict):
                    row["document_tags"] = options["document_tags"]
                if row["output_mode"] == "subtitle" and row.get("destination"):
                    row["subtitle_filename"] = Path(row["destination"]).name
            else:
                row.setdefault("output_mode", "document")
            if row["state"] in {"running", "cancelling", "cloud_queued", "export_queued"}:
                row["bars"] = progress_bars(row["progress"], options, row["state"])
            if heartbeat and row["state"] in {"running", "cancelling"}:
                row["heartbeat"] = float(heartbeat["value"])
            if job["state"] in {"saved", "cleanup_failed"} and not job["cleaned"]:
                folder = self.queue.folder(job["id"])
                if folder.is_dir() and folder.resolve() == folder:
                    row["work_directory"] = str(folder)
                    try:
                        row["bytes"] = folder_size(folder)
                    except OSError:
                        row["bytes"] = None
            result.append(row)
        return result

    def subtitle_file(self, key):
        row = self.queue.get(key)
        options = json.loads(row["options"])
        if options.get("output_mode") != "subtitle":
            raise FileNotFoundError("자막 작업이 아닙니다")
        if row["state"] in {"saved", "cleaning", "cleanup_failed"} and row["destination"]:
            path = Path(row["destination"])
            if path.is_file():
                return path
        result_file = self.queue.folder(key) / "run/subtitle_result.json"
        if result_file.is_file():
            path = Path(read(result_file)["srt"])
            if path.is_file():
                return path
        raise FileNotFoundError("생성된 자막 파일을 찾을 수 없습니다")

    def visual_asset(self, key, relative="visual.html"):
        if key.startswith("existing-"):
            root = self.exports().get(key)
            if root is None or export_bundle_kind(root) != "visual":
                raise FileNotFoundError("내보낸 시각화 문서를 찾을 수 없습니다")
            return checked_file(root, relative)
        row = self.queue.get(key)
        options = json.loads(row["options"])
        if options.get("output_mode") != "visual":
            raise FileNotFoundError("시각화 문서 작업이 아닙니다")
        if row["state"] in {"saved", "cleaning", "cleanup_failed"} and row["destination"]:
            root = Path(row["destination"])
            if root.is_dir():
                return checked_file(root, relative)
        visual_dir = self.queue.folder(key) / "run/visual"
        if relative.startswith("images/"):
            return checked_file(self.queue.folder(key) / "run/local", relative)
        return checked_file(visual_dir, relative)

    def reader(self, key):
        if key.startswith("existing-"):
            root = self.exports().get(key)
            if root is None:
                raise FileNotFoundError("내보낸 문서를 찾을 수 없습니다")
        else:
            row = self.queue.get(key)
            if row["state"] in {"saved", "cleaning", "cleanup_failed"}:
                root = Path(row["destination"])
            elif row["state"] in {"document", "export_queued", "export_failed"}:
                root = self.queue.folder(key) / "run"
                files, details = _document_files(root)
                return root, files, details["scene_images"]
            else:
                raise ValueError("최종 문서가 준비되면 열 수 있습니다")
        manifest = read(checked_file(root, "export_manifest.json"))
        if manifest["status"] != "final":
            raise ValueError("최종 저장된 묶음만 열 수 있습니다")
        roles = manifest_role_files(manifest)
        files = dict(roles)
        for actual in roles.values():
            files.setdefault(actual, actual)
        return root, files, {k: v for k, v in manifest.get("scene_images", {}).items() if v in files}


@lru_cache(maxsize=6)
def evidence_rows(path, modified):
    rows = {}
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            key = row.get(row["kind"] + "_id")
            if row["kind"] in {"scene", "cue"} and key is not None:
                rows[row["kind"], str(key)] = row
    return rows


class Server(ThreadingHTTPServer):
    def __init__(self, address, workspace, assets):
        super().__init__(address, Handler)
        self.workspace = workspace
        self.assets = assets
        self.post_lock = Lock()
        self.active_posts = 0
        self.stopping = False

    def begin_shutdown(self):
        with self.post_lock:
            if self.stopping or self.active_posts or self.workspace.audio.has_pending_audio():
                return False
            youtube = getattr(self.workspace, "youtube", None)
            if isinstance(youtube, ytdlp.YouTubeManager) and youtube.has_active_downloads():
                return False
            if any(row["state"] in ACTIVE_STATES for row in self.workspace.queue.all()):
                return False
            self.stopping = True
            return True


class Handler(BaseHTTPRequestHandler):
    _QUIET_GET_PATHS = frozenset(
        {"/api/health", "/api/jobs", "/api/settings", "/api/library/chats", "/api/update/status", "/api/youtube/status", "/api/reusable-sources"}
    )

    def log_request(self, code="-", size="-"):
        # Skip routine 200/304 polling requests so logs/gui-server.log stays small over long sessions.
        path = urlsplit(getattr(self, "path", "")).path
        if (
            getattr(self, "command", "") == "GET"
            and str(code) in {"200", "304"}
            and (
                path in self._QUIET_GET_PATHS
                or path.startswith("/api/library/audio/")
                or path.startswith("/api/youtube/download/")
            )
        ):
            return
        super().log_request(code, size)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def setup(self):
        self.request.settimeout(120)
        super().setup()

    def dispatch(self, method):
        host = self.headers.get("Host", "")
        if not re.fullmatch(r"(localhost|127\.0\.0\.1)(:\d{1,5})?", host):
            self.connection.close()
            return
        if method == "POST" and self.headers.get("Origin") != f"http://{host}":
            self.send_json({"error": "로컬 GUI에서 요청하세요"}, 403)
            return
        try:
            target = urlsplit(self.path)
            if not target.path.startswith("/api/"):
                if method != "GET":
                    raise FileNotFoundError
                relative = unquote(target.path.lstrip("/")) or "index.html"
                if relative == "favicon.ico":
                    self.send_file(ROOT / "assets/videoredoc.ico")
                    return
                self.send_file(checked_file(self.server.assets, relative))
                return
            parts = [unquote(part) for part in target.path[5:].split("/")]
            query = parse_qs(target.query)
            if method == "POST":
                self.dispatch_post(parts, query)
            else:
                self.api(method, parts, query)
        except (BrokenPipeError, ConnectionResetError):
            return
        except FileNotFoundError as exc:
            self.send_json({"error": str(exc) or "파일 또는 작업을 찾을 수 없습니다"}, 404)
        except BlockingIOError:
            self.send_json({"error": "이 작업을 처리 중입니다. 잠시 뒤 다시 시도하세요"}, 409)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            self.send_json({"error": str(exc)}, 400)

    def dispatch_post(self, parts, query):
        server = self.server
        if parts == ["shutdown"]:
            self.read_json()
            if not server.begin_shutdown():
                self.send_json({"error": "shutdown_busy"}, 409)
                return
            try:
                self.send_json({"ok": True})
            finally:
                # This handler runs in a request thread, separate from serve_forever.
                server.shutdown()
            return
        if parts == ["update", "apply"]:
            body = self.read_json()
            target_version = str(body.get("target_version") or "").strip()
            ytdlp_target = str(body.get("ytdlp_target_version") or "").strip() or None
            explicit_ytdlp = body.get("update_ytdlp")
            if explicit_ytdlp is not None and not isinstance(explicit_ytdlp, bool):
                self.send_json({"error": "잘못된 update_ytdlp 값입니다"}, 400)
                return
            if not target_version and explicit_ytdlp is not True and not ytdlp_target:
                self.send_json({"error": "업데이트할 버전을 지정하세요"}, 400)
                return
            if server.workspace.is_busy_for_lifecycle():
                self.send_json({"error": "update_busy"}, 409)
                return

            if not target_version:
                youtube = getattr(server.workspace, "youtube", None)
                if not isinstance(youtube, ytdlp.YouTubeManager):
                    self.send_json({"error": "유튜브 엔진 관리자를 사용할 수 없습니다"}, 400)
                    return
                with server.post_lock:
                    if server.stopping:
                        self.send_json({"error": "서버가 종료 중입니다."}, 503)
                        return
                    server.active_posts += 1
                try:
                    yt_info = youtube.check_update(timeout=10.0)
                    if yt_info.get("error"):
                        self.send_json({"error": str(yt_info["error"])}, 502)
                        return
                    if ytdlp_target and yt_info.get("latest_version") != ytdlp_target:
                        self.send_json({"error": "요청한 yt-dlp 버전이 최신 안전 버전과 일치하지 않습니다"}, 409)
                        return
                    try:
                        yt_updated = youtube.update_binary(
                            target_version=ytdlp_target or yt_info.get("latest_version")
                        )
                    except BlockingIOError:
                        self.send_json({"error": "update_busy"}, 409)
                        return
                    except (ValueError, RuntimeError) as exc:
                        self.send_json({"error": str(exc)}, 400)
                        return
                    except OSError as exc:
                        self.send_json({"error": str(exc)}, 502)
                        return
                    self.send_json({
                        "ok": True,
                        "target_version": None,
                        "ytdlp_updated": True,
                        "ytdlp_version": yt_updated.get("current_version"),
                        "restarting": False,
                        "status": server.workspace.update_status(),
                    })
                finally:
                    with server.post_lock:
                        server.active_posts -= 1
                return

            info = server.workspace.check_update(timeout=10.0)
            if info.get("error"):
                self.send_json({"error": str(info["error"])}, 502)
                return
            if not info.get("update_available") or info.get("latest_version") != target_version:
                self.send_json({"error": "요청한 버전이 최신 릴리스와 일치하지 않습니다"}, 409)
                return
            if not info.get("can_apply"):
                self.send_json({"error": str(info.get("block_reason") or "update_blocked")}, 409)
                return
            try:
                staged = updater.stage_verified_bundle(ROOT, info)
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            except OSError as exc:
                self.send_json({"error": str(exc)}, 502)
                return

            yt_info = info.get("ytdlp") if isinstance(info.get("ytdlp"), dict) else {}
            want_ytdlp = (explicit_ytdlp is True) or (
                explicit_ytdlp is None and bool(yt_info.get("update_available"))
            )
            yt_updated = None
            youtube = getattr(server.workspace, "youtube", None)
            if want_ytdlp and isinstance(youtube, ytdlp.YouTubeManager):
                try:
                    yt_updated = youtube.update_binary(
                        target_version=ytdlp_target or yt_info.get("latest_version")
                    )
                except BlockingIOError:
                    shutil.rmtree(staged.staging_dir, ignore_errors=True)
                    self.send_json({"error": "update_busy"}, 409)
                    return
                except (ValueError, RuntimeError) as exc:
                    shutil.rmtree(staged.staging_dir, ignore_errors=True)
                    self.send_json({"error": str(exc)}, 400)
                    return
                except OSError as exc:
                    shutil.rmtree(staged.staging_dir, ignore_errors=True)
                    self.send_json({"error": str(exc)}, 502)
                    return

            if not server.begin_shutdown():
                shutil.rmtree(staged.staging_dir, ignore_errors=True)
                self.send_json({"error": "update_busy"}, 409)
                return
            try:
                updater.spawn_detached_updater(
                    staged,
                    root=ROOT,
                    server_pid=os.getpid(),
                    port=server.server_port,
                    from_version=__version__,
                    state_dir=server.workspace.queue.root,
                )
            except (OSError, ValueError, RuntimeError) as exc:
                shutil.rmtree(staged.staging_dir, ignore_errors=True)
                with server.post_lock:
                    server.stopping = False
                self.send_json({"error": str(exc)}, 500)
                return
            try:
                self.send_json({
                    "ok": True,
                    "target_version": target_version,
                    "ytdlp_updated": yt_updated is not None,
                    "ytdlp_version": (
                        yt_updated.get("current_version")
                        if yt_updated is not None
                        else yt_info.get("current_version")
                    ),
                    "restarting": True,
                })
            finally:
                server.shutdown()
            return
        with server.post_lock:
            if server.stopping:
                self.send_json({"error": "서버가 종료 중입니다."}, 503)
                return
            server.active_posts += 1
        try:
            self.api("POST", parts, query)
        finally:
            with server.post_lock:
                server.active_posts -= 1

    def api(self, method, parts, query):
        ws = self.server.workspace
        queue = ws.queue
        if method == "GET" and parts == ["health"]:
            body = str(ROOT).encode("utf-8")
            self.headers_for(200, "text/plain; charset=utf-8", len(body))
            self.wfile.write(body)
        elif parts == ["settings"]:
            if method == "POST":
                body = self.read_json()
                if body.keys() == {"directory"}:
                    queue.change_export_directory(body["directory"])
                elif body.keys() == {"synthesis_profile"}:
                    queue.set_synthesis_profile(body["synthesis_profile"])
                elif body.keys() == {"audio_engine"}:
                    ws.set_audio_engine(body["audio_engine"])
                elif body.keys() == {"chat_instructions"}:
                    queue.set_chat_instructions(body["chat_instructions"])
                else:
                    raise ValueError("저장 위치 또는 최종 정리 모델을 지정하세요")
            self.send_json(ws.settings())
        elif method == "GET" and parts == ["update", "status"]:
            self.send_json(ws.update_status())
        elif method == "POST" and parts == ["update", "check"]:
            if int(self.headers.get("Content-Length") or "0") > 0:
                self.read_json()
            self.send_json(ws.check_update(timeout=8.0))
        elif method == "POST" and parts == ["update", "dismiss"]:
            if int(self.headers.get("Content-Length") or "0") > 0:
                self.read_json()
            updater.dismiss_update_status(ROOT)
            self.send_json({"ok": True})
        elif method == "GET" and parts == ["youtube", "status"]:
            self.send_json(ws.youtube.status())
        elif method == "POST" and parts == ["youtube", "check-update"]:
            if int(self.headers.get("Content-Length") or "0") > 0:
                self.read_json()
            self.send_json(ws.youtube.check_update(timeout=8.0))
        elif method == "POST" and parts == ["youtube", "update"]:
            body = self.read_json() if int(self.headers.get("Content-Length") or "0") > 0 else {}
            target_version = str(body.get("target_version") or "").strip() or None
            self.send_json(ws.youtube.update_binary(target_version=target_version))
        elif method == "POST" and parts == ["youtube", "rollback"]:
            if int(self.headers.get("Content-Length") or "0") > 0:
                self.read_json()
            self.send_json(ws.youtube.rollback_binary())
        elif method == "POST" and parts == ["youtube", "probe"]:
            body = self.read_json()
            self.send_json(ws.youtube.probe(str(body.get("url") or "")))
        elif method == "POST" and parts == ["youtube", "download"]:
            body = self.read_json()
            self.send_json(
                ws.youtube.start_download(
                    str(body.get("id") or ""),
                    str(body.get("url") or ""),
                    str(body.get("name") or ""),
                )
            )
        elif method == "GET" and len(parts) == 3 and parts[:2] == ["youtube", "download"]:
            self.send_json(ws.youtube.get_download(parts[2]))
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["youtube", "download"] and parts[3] == "cancel":
            if int(self.headers.get("Content-Length") or "0") > 0:
                self.read_json()
            self.send_json(ws.youtube.cancel_download(parts[2]))
        elif method == "POST" and parts == ["open-export-dir"]:
            body = self.read_json() if int(self.headers.get("Content-Length") or "0") > 0 else {}
            target = export_directory(queue.config, create_default=True)
            job_id = str(body.get("job_id") or "").strip()
            if job_id:
                try:
                    row = next((r for r in ws.rows() if r["id"] == job_id), None)
                    dest = Path(row["destination"]) if row and row.get("destination") else None
                    if dest and dest.is_dir():
                        target = dest
                    elif dest and dest.is_file() and dest.parent.is_dir():
                        target = dest.parent
                except (OSError, KeyError, TypeError):
                    pass
            _open_local_directory(target)
            self.send_json({"ok": True, "path": str(target)})
        elif method == "POST" and parts == ["cli", "test"]:
            self.send_json(ws.check_cli(self.read_json().get("backend")))
        elif method == "POST" and parts == ["custom-ai", "save"]:
            self.send_json(ws.save_custom_ai(self.read_json()))
        elif method == "POST" and parts == ["custom-ai", "delete"]:
            self.send_json(ws.delete_custom_ai(self.read_json().get("slot")))
        elif method == "GET" and parts == ["library", "search"]:
            q = query.get("q", [""])[0]
            doc_ids = [d for d in query.get("doc", []) if d] or None
            self.send_json(ws.library_search(q, doc_ids=doc_ids))
        elif method == "GET" and parts == ["library", "chats"]:
            self.send_json(ws.chat_store.list_threads())
        elif method == "GET" and len(parts) == 3 and parts[:2] == ["library", "chats"]:
            self.send_json(ws.chat_store.get_thread(parts[2]))
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "delete":
            removed_audio = ws.chat_store.thread_audio_keys(parts[2])
            ws.chat_store.delete_thread(parts[2])
            ws.audio.prune(ws.chat_store.referenced_audio_keys(), cancel=removed_audio)
            self.send_json({"ok": True})
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "attach":
            if self.headers.get("Content-Type") != "application/octet-stream" or self.headers.get("Transfer-Encoding"):
                raise ValueError("파일의 크기와 바이너리 입력이 필요합니다")
            name = Path(query.get("name", [""])[0]).name
            length = int(self.headers.get("Content-Length") or "0")
            if not name or not 0 < length <= attach.MAX_FILE_BYTES:
                raise ValueError(f"파일이 비었거나 너무 큽니다 (최대 {attach.MAX_FILE_BYTES // 1024 // 1024} MB)")
            text = attach.file_text(name, self.rfile.read(length), language=query.get("ocr", ["ko"])[0])
            self.send_json(ws.attach_to(parts[2], {k: v[0] for k, v in query.items()}, kind="file", name=name, text=text))
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "link":
            body = self.read_json()
            url = str(body.get("url") or "").strip()
            title, text = attach.link_text(url, language=str(body.get("ocr") or "ko"))
            self.send_json(ws.attach_to(parts[2], body, kind="link", name=title, text=text, url=url))
        elif (method == "POST" and len(parts) == 6 and parts[:2] == ["library", "chats"] and parts[3] == "attachments"
              and parts[5] == "delete" and parts[4].isdigit()):
            ws.chat_store.remove_attachment(parts[2], int(parts[4]))
            self.send_json({"ok": True})
        elif method == "GET" and parts == ["local-models"]:
            refresh = query.get("refresh", ["0"])[0] == "1"
            self.send_json(discover_local_models(force=refresh))
        elif method == "GET" and parts == ["library", "folders"]:
            self.send_json(ws.chat_store.list_folders())
        elif method == "POST" and parts == ["library", "folders"]:
            body = self.read_json()
            self.send_json(
                ws.chat_store.save_folder(
                    str(body.get("id") or "") or None,
                    name=str(body.get("name") or ""),
                    color=int(body.get("color") or 0),
                    instructions=str(body.get("instructions") or ""),
                    default_scope=str(body.get("default_scope") or ""),
                )
            )
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "folders"] and parts[3] == "delete":
            ws.chat_store.delete_folder(parts[2])
            self.send_json({"ok": True})
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "move":
            body = self.read_json()
            self.send_json(ws.chat_store.move_thread(parts[2], str(body.get("folder_id") or "") or None))
        elif method == "GET" and parts == ["library", "bundles"]:
            self.send_json(ws.chat_store.list_bundles())
        elif method == "POST" and parts == ["library", "bundles"]:
            body = self.read_json()
            members = body.get("members") if isinstance(body.get("members"), list) else []
            raw_color = body.get("color")
            self.send_json(
                ws.chat_store.save_bundle(
                    str(body.get("id") or "") or None,
                    name=str(body.get("name") or ""),
                    members=members,
                    color=int(raw_color) if raw_color is not None else None,
                )
            )
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "bundles"] and parts[3] == "delete":
            ws.chat_store.delete_bundle(parts[2])
            self.send_json({"ok": True})
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "bundles"] and parts[3] == "prune":
            gone = self.read_json().get("gone")
            self.send_json(ws.chat_store.drop_members(parts[2], gone if isinstance(gone, list) else []))
        elif method == "GET" and parts == ["library", "doc-folders"]:
            self.send_json(ws.chat_store.list_doc_folders())
        elif method == "POST" and parts == ["library", "doc-folders"]:
            body = self.read_json()
            raw_members = body.get("members")
            self.send_json(
                ws.chat_store.save_doc_folder(
                    str(body.get("id") or "") or None,
                    name=str(body.get("name") or ""),
                    color=int(body.get("color") or 0),
                    members=raw_members if isinstance(raw_members, list) else None,
                )
            )
        elif method == "POST" and parts == ["library", "doc-folders", "move"]:
            body = self.read_json()
            self.send_json(
                ws.chat_store.move_doc_to_folder(
                    str(body.get("member") or ""),
                    str(body.get("folder_id") or "") or None,
                )
            )
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "doc-folders"] and parts[3] == "delete":
            ws.chat_store.delete_doc_folder(parts[2])
            self.send_json({"ok": True})
        elif method == "GET" and parts == ["share"]:
            self.send_json(ws.share.summary())
        elif method == "POST" and parts == ["share", "save"]:
            body = self.read_json()
            self.send_json(ws.share.save(str(body.get("target") or ""), body))
        elif method == "POST" and parts == ["share", "remove"]:
            self.send_json(ws.share.remove(str(self.read_json().get("target") or "")))
        elif method == "POST" and parts == ["share", "test"]:
            body = self.read_json()
            target = str(body.get("target") or "")
            conf = ws.share.get(target) if target in SHARE_TARGETS else {}
            if not conf:
                raise ValueError("보낼 곳의 연결 정보를 먼저 저장하세요")
            try:
                self.send_json(share_check(target, conf, message=str(body.get("message") or "VideoReDoc")[:500]))
            except ShareError as exc:
                raise RuntimeError(str(exc)) from None
        elif method == "POST" and parts == ["share", "send"]:
            body = self.read_json(limit=2_000_000)
            target = str(body.get("target") or "")
            conf = ws.share.get(target) if target in SHARE_TARGETS else {}
            if not conf:
                raise ValueError("보낼 곳의 연결 정보를 먼저 저장하세요")
            markdown = str(body.get("markdown") or "").strip()
            if not markdown:
                raise ValueError("보낼 내용이 없습니다")
            # The answer's own audio goes with it where the service takes files.
            audio = None
            for key in podcast_keys_in_text(str(body.get("raw") or "")):
                found = ws.audio.find(key)
                if found is not None:
                    audio = found
                    break
            try:
                self.send_json(share_send(target, conf, title=str(body.get("title") or ""), markdown=markdown, audio=audio))
            except ShareError as exc:
                raise RuntimeError(str(exc)) from None
        elif method == "POST" and parts == ["library", "chats", "save-temp"]:
            body = self.read_json(limit=8_000_000)
            saved = ws.chat_store.save_ephemeral_thread(
                title=str(body.get("title") or ""),
                profile=str(body.get("profile") or queue.synthesis_profile()),
                effort=str(body.get("effort") or "medium").lower(),
                scope=str(body.get("scope") or "all"),
                web_mode=str(body.get("web_mode") or "auto").lower(),
                messages=body.get("messages") if isinstance(body.get("messages"), list) else [],
                attachments=body.get("attachments") if isinstance(body.get("attachments"), list) else None,
                folder_id=str(body.get("folder_id") or "") or None,
            )
            self.send_json(saved)
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "undo":
            before_audio = ws.chat_store.thread_audio_keys(parts[2])
            kept = ws.chat_store.undo_question(parts[2], str(self.read_json().get("message_id") or ""))
            keep_audio = ws.chat_store.referenced_audio_keys()
            ws.audio.prune(keep_audio, cancel=before_audio - keep_audio)
            self.send_json({"thread_exists": kept})
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "rename":
            body = self.read_json()
            self.send_json(ws.chat_store.rename_thread(parts[2], str(body.get("title") or "")))
        elif method == "POST" and len(parts) == 4 and parts[:2] == ["library", "chats"] and parts[3] == "replace":
            body = self.read_json()
            before_audio = ws.chat_store.thread_audio_keys(parts[2])
            result = ws.chat_store.replace_from(
                parts[2],
                str(body.get("message_id") or ""),
                keep_copy=bool(body.get("keep_copy")),
                copy_suffix=str(body.get("copy_suffix") or "(수정 전)"),
            )
            keep_audio = ws.chat_store.referenced_audio_keys()
            ws.audio.prune(keep_audio, cancel=before_audio - keep_audio)
            self.send_json(result)
        elif method == "POST" and parts == ["library", "audio"]:
            body = self.read_json(limit=131_072)
            self.send_json(ws.audio.request(body.get("script"), engine="local" if body.get("engine") == "local" else None))
        elif method == "POST" and parts == ["audio-api", "save"]:
            self.send_json(ws.save_audio_api(self.read_json()))
        elif method == "POST" and parts == ["audio-api", "test"]:
            self.send_json(ws.check_audio_api())
        elif method == "POST" and parts == ["audio-api", "delete"]:
            self.send_json(ws.delete_audio_api())
        elif method == "GET" and len(parts) == 3 and parts[:2] == ["library", "audio"] and parts[2].endswith(".mp3"):
            target = ws.audio.path(parts[2][:-4])
            if ws.audio.status(parts[2][:-4])["state"] != "done":
                raise FileNotFoundError("오디오가 아직 없습니다")
            self.send_file(target)
        elif method == "GET" and len(parts) == 3 and parts[:2] == ["library", "audio"]:
            self.send_json(ws.audio.status(parts[2]))
        elif method == "GET" and len(parts) == 3 and parts[:2] == ["library", "artifacts"]:
            safe = sanitize_artifact_name(parts[2])
            if not safe:
                raise FileNotFoundError("파일을 열 수 없습니다")
            export_dir = export_directory(queue.config)
            target = checked_file(export_dir, safe)
            download_flag = query.get("download", ["0"])[0] == "1"
            previewable = target.suffix.lower() in {".html", ".htm", ".svg"}
            self.send_file(
                target,
                artifact=(download_flag or not previewable),
                visual=(previewable and not download_flag),
            )
        elif method == "POST" and parts == ["library", "chat"]:
            body = self.read_json(limit=8_000_000)
            q = str(body.get("query") or "").strip()
            if not q:
                raise ValueError("질문 내용을 입력하세요")
            profile = str(body.get("profile") or queue.synthesis_profile())
            effort = str(body.get("effort") or "medium").lower()
            web_mode = str(body.get("web_mode") or "auto").lower()
            ephemeral = bool(body.get("ephemeral"))
            thread_id = None if ephemeral else (str(body.get("thread_id") or "").strip() or None)
            history = body.get("history") if isinstance(body.get("history"), list) else []
            doc_ids = body.get("doc_ids") if isinstance(body.get("doc_ids"), list) else None
            output_language = str(body.get("output_language") or "en")
            task = str(body.get("task") or "")
            if task and task not in CHAT_TASKS:
                raise ValueError("알 수 없는 만들기 항목입니다")
            extra_attachments: list[dict] = []
            if ephemeral and isinstance(body.get("attachments"), list):
                for idx, raw_att in enumerate(body["attachments"][:attach.MAX_PER_THREAD], start=1):
                    if not isinstance(raw_att, dict):
                        continue
                    att_text = str(raw_att.get("text") or "")[:attach.MAX_TEXT_CHARS]
                    att_name = str(raw_att.get("name") or "").strip()[:200]
                    if not att_name or not att_text:
                        continue
                    att_num = raw_att.get("num")
                    extra_attachments.append({
                        "num": att_num if isinstance(att_num, int) and att_num > 0 else idx,
                        "kind": "link" if raw_att.get("kind") == "link" else "file",
                        "name": att_name,
                        "url": str(raw_att.get("url") or "")[:2000],
                        "text": att_text,
                    })
            scope_val = str(body.get("scope") or "") or None
            export_dir = export_directory(queue.config, create_default=True)
            events = stream_library_chat(
                ws.search_index,
                query=q,
                export_roots=queue.export_roots(),
                dest_to_job_id=ws._dest_to_job_id(),
                export_dir=export_dir,
                chat_store=None if ephemeral else ws.chat_store,
                thread_id=thread_id,
                history=history,
                profile=profile,
                effort=effort,
                doc_ids=doc_ids,
                web_mode=web_mode,
                output_language=output_language,
                task=task,
                instructions=queue.chat_instructions(),
                scope=scope_val,
                extra_attachments=extra_attachments or None,
                folder_id=str(body.get("folder_id") or "") or None,
            )
            # A chat about chosen documents (or explicitly without documents) must not scan the library in the background.
            self.send_sse(events if (doc_ids or scope_val == "none") else ws.describe_videos_after(events, profile))
        elif method == "GET" and parts == ["reusable-sources"]:
            self.send_json(list_reusable_sources(queue))
        elif method == "POST" and parts == ["preflight"]:
            self.send_json(ws.preflight(self.read_json().get("items")))
        elif method == "GET" and parts == ["jobs"]:
            self.send_json(ws.rows())
        elif method == "POST" and parts == ["jobs"]:
            body = self.read_json()

            def check_resources(options):
                if options.get("output_mode") == "subtitle":
                    if subtitle_may_translate(options):
                        require_cli(options["synthesis_profile"])
                    return
                if not options["prepare_only"]:
                    if options.get("output_mode") != "visual":
                        check_markdown_export_runtime()
                    require_cli(options["synthesis_profile"])
                    if options["ko_correction"]:
                        require_cli(DEFAULT_SYNTHESIS)

            self.send_json(
                queue.submit(body["id"], body["options"], expected_srt=body.get("has_srt"),
                             check_resources=check_resources),
                202,
            )
        elif method == "POST" and parts == ["inputs"]:
            if self.headers.get("Content-Type") != "application/octet-stream" or self.headers.get("Transfer-Encoding"):
                raise ValueError("파일의 크기와 바이너리 입력이 필요합니다")
            key, role, name = (query[field][0] for field in ("id", "role", "name"))
            self.send_json(queue.upload(key, role, name, self.rfile, int(self.headers["Content-Length"])))
        elif method == "POST" and parts == ["inputs", "reuse"]:
            body = self.read_json()
            self.send_json(
                reuse_video_to_job(
                    queue,
                    str(body.get("id") or ""),
                    str(body.get("source_job_id") or ""),
                    display_name=str(body.get("name") or "") or None,
                )
            )
        elif method == "POST" and parts == ["inputs", "discard"]:
            discard_id = self.read_json()["id"]
            ws.youtube.cancel_download(discard_id)
            queue.discard(discard_id)
            self.send_json({})
        elif method == "POST" and parts == ["jobs", "cleanup"]:
            ids = self.read_json()["ids"]
            if not isinstance(ids, list) or not ids or any(not isinstance(key, str) for key in ids):
                raise ValueError("선택한 작업 목록을 확인하세요")
            results = {}
            for key in dict.fromkeys(ids):
                try:
                    queue.cleanup(key)
                    folder_size.cache_clear()
                    results[key] = None
                except (OSError, RuntimeError, ValueError, KeyError) as exc:
                    results[key] = str(exc)
            self.send_json(results)
        elif method == "POST" and parts == ["jobs", "delete"]:
            ids = self.read_json()["ids"]
            if not isinstance(ids, list) or not ids or any(not isinstance(key, str) for key in ids):
                raise ValueError("삭제할 작업 목록을 확인하세요")
            exports = ws.exports()
            results = {}
            for key in dict.fromkeys(ids):
                try:
                    if key.startswith("existing-"):
                        path = exports.get(key)
                        if path is None:
                            raise FileNotFoundError("작업을 찾을 수 없습니다")
                        queue.hide_export(str(path))
                    else:
                        queue.remove(key)
                        folder_size.cache_clear()
                    results[key] = None
                except (OSError, RuntimeError, ValueError, KeyError) as exc:
                    results[key] = str(exc)
            self.send_json(results)
        elif len(parts) >= 2 and parts[0] == "jobs":
            key = parts[1]
            if method == "GET" and len(parts) == 2:
                row = next((row for row in ws.rows() if row["id"] == key), None)
                if row is None:
                    raise FileNotFoundError("작업을 찾을 수 없습니다")
                self.send_json(row)
            elif method == "POST" and len(parts) == 3 and parts[2] == "cancel":
                if int(self.headers.get("Content-Length") or "0") > 0:
                    self.read_json()
                self.send_json(queue.cancel(key), 202)
            elif method == "POST" and len(parts) == 3 and parts[2] in {"resume", "export"}:
                if parts[2] == "resume":
                    job = queue.get(key)
                    options = json.loads(job["options"])
                    if options.get("output_mode") == "subtitle":
                        plan_file = queue.folder(key) / "run/subtitle_plan.json"
                        if not plan_file.is_file():
                            local_errors = check_subtitle_resources()
                            if local_errors:
                                raise ValueError(" · ".join(local_errors))
                            if subtitle_may_translate(options):
                                require_cli(options.get("synthesis_profile", DEFAULT_SYNTHESIS))
                        elif read(plan_file).get("needs_translation"):
                            require_cli(options.get("synthesis_profile", DEFAULT_SYNTHESIS))
                    else:
                        plan_ready = (queue.folder(key) / "run/plan.json").is_file()
                        if not plan_ready:
                            local_errors = check_local_resources()
                            if local_errors:
                                raise ValueError(" · ".join(local_errors))
                        if job["state"] == "prepared" or not options.get("prepare_only"):
                            if options.get("output_mode") != "visual":
                                check_markdown_export_runtime()
                            require_cli(options.get("synthesis_profile", DEFAULT_SYNTHESIS))
                            if options.get("ko_correction") and not plan_ready and not (queue.folder(key) / "srt.json").exists():
                                require_cli(DEFAULT_SYNTHESIS)
                self.send_json(queue.action(key, parts[2], self.read_json().get("name")), 202)
            elif method == "GET" and len(parts) == 3 and parts[2] == "subtitle":
                self.send_file(ws.subtitle_file(key), artifact=True)
            elif method == "GET" and len(parts) >= 3 and parts[2] == "visual":
                rel = "/".join(parts[3:]) or "visual.html"
                download_flag = query.get("download", ["0"])[0] == "1"
                self.send_file(
                    ws.visual_asset(key, rel),
                    artifact=download_flag,
                    visual=(rel == "visual.html" and not download_flag),
                )
            elif method == "GET":
                self.serve_reader(key, parts[2:], query)
            else:
                raise FileNotFoundError
        else:
            raise FileNotFoundError

    def serve_reader(self, key, parts, query):
        root, files, images = self.server.workspace.reader(key)
        if parts == ["document"]:
            result = read(checked_file(root, files["data.json"]))
            result["uncertainties"] = [reader_note(note) for note in result.get("uncertainties", [])]
            name = root.name if key.startswith("existing-") else self.server.workspace.queue.get(key)["name"]
            self.send_json(dict(data=result, graphs="graphs.html" in files, review="review.md" in files, name=name))
        elif parts == ["bundle.zip"]:
            name = root.name if key.startswith("existing-") else self.server.workspace.queue.get(key)["name"]
            stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).stem).strip(" .") or "document"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for fname in ("knowledge.md", "data.json", "evidence.jsonl"):
                    rel = files.get(fname)
                    if not rel:
                        continue
                    fp = checked_file(root, rel)
                    if fp.is_file():
                        zf.write(fp, arcname=fp.name)
            payload = buf.getvalue()
            zip_name = f"{stem}.zip"
            self.headers_for(200, "application/zip", len(payload), download=zip_name)
            self.wfile.write(payload)
        elif parts == ["evidence"]:
            path = checked_file(root, files["evidence.jsonl"])
            rows = evidence_rows(path, path.stat().st_mtime_ns)
            sources = []
            for kind in ("cue", "scene"):
                for ref in query.get(kind, []):
                    row = rows.get((kind, ref))
                    if row:
                        sources.append(dict(row, image=ref in images if kind == "scene" else False))
            self.send_json(sources)
        elif len(parts) == 2 and parts[0] == "files" and parts[1] in files:
            self.send_file(checked_file(root, files[parts[1]]), artifact=True)
        elif len(parts) == 2 and parts[0] == "image" and parts[1] in images:
            self.send_file(checked_file(root, files[images[parts[1]]]), artifact=True)
        else:
            raise FileNotFoundError

    def read_json(self, limit=65_536):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= limit or self.headers.get_content_type() != "application/json":
            raise ValueError("JSON 요청을 확인하세요")
        body = json.loads(self.rfile.read(length))
        if not isinstance(body, dict):
            raise ValueError("JSON 객체가 필요합니다")
        return body

    def send_sse(self, events):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            for event in events:
                payload = f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(payload)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            self.headers_for(status, "application/json; charset=utf-8", len(body))
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def headers_for(self, status, kind, size, *, graph=False, visual=False, download=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        csp = (
            "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; font-src 'self' data:"
            if visual else
            "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'"
            if graph else
            # media-src: the chat's audio overview plays a fetched MP3 through a blob: URL.
            "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
            "frame-ancestors 'self'; object-src 'none'"
        )
        self.send_header("Content-Security-Policy", csp)
        if download:
            ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", download).strip() or "download"
            encoded = quote(download, safe="")
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded}',
            )
        self.end_headers()

    def send_file(self, path, *, artifact=False, visual=False):
        graph = artifact and path.name == "graphs.html"
        download = path.name if artifact and not graph and not visual and path.suffix != ".webp" else None
        with path.open("rb") as stream:
            size = path.stat().st_size
            self.headers_for(200, mimetypes.guess_type(path)[0] or "application/octet-stream",
                             size, graph=graph, visual=visual, download=download)
            shutil.copyfileobj(stream, self.wfile)


_LOG_MAX_BYTES = 1_048_576  # 1 MiB cap for redirected server log files
_LOG_KEEP_BYTES = 524_288   # keep newest 512 KiB when trimming


def _trim_log_file(path: Path, fd: int, max_bytes: int, keep_bytes: int) -> None:
    """Trim a regular log file in place to at most `keep_bytes`, aligned to a newline.

    Opens the same inode without O_APPEND so shell `>>` writers keep appending cleanly at EOF.
    """
    st_fd = os.fstat(fd)
    if not stat.S_ISREG(st_fd.st_mode) or st_fd.st_size <= max_bytes:
        return
    try:
        st_path = os.stat(path)
    except OSError:
        return
    if (st_path.st_dev, st_path.st_ino) != (st_fd.st_dev, st_fd.st_ino):
        return
    keep = max(1, min(keep_bytes, max_bytes))
    rw = os.open(path, os.O_RDWR)
    try:
        size = os.fstat(rw).st_size
        if size <= max_bytes:
            return
        os.lseek(rw, max(0, size - keep), os.SEEK_SET)
        chunks = []
        while chunk := os.read(rw, 65536):
            chunks.append(chunk)
        tail = b"".join(chunks)
        cut = tail.find(b"\n")
        if 0 <= cut < len(tail) - 1:
            tail = tail[cut + 1 :]
        os.lseek(rw, 0, os.SEEK_SET)
        view = memoryview(tail)
        written = 0
        while written < len(view):
            written += os.write(rw, view[written:])
        os.ftruncate(rw, len(tail))
    finally:
        os.close(rw)


class _BoundedLogStream:
    """Wraps a redirected regular-file stderr stream so it never grows past `max_bytes`."""

    def __init__(self, stream, *, max_bytes: int = _LOG_MAX_BYTES, keep_bytes: int = _LOG_KEEP_BYTES):
        self._stream = stream
        self._max_bytes = max_bytes
        self._keep_bytes = keep_bytes
        self._lock = Lock()
        self._since_check = 0
        self._check_every = max(1, min(32_768, max_bytes // 4))
        self._fd, self._path = self._resolve_file(stream)
        if self._path is not None and self._fd is not None:
            with suppress(OSError):
                _trim_log_file(self._path, self._fd, self._max_bytes, self._keep_bytes)

    @staticmethod
    def _resolve_file(stream) -> tuple[int | None, Path | None]:
        try:
            fd = stream.fileno()
            st = os.fstat(fd)
        except (AttributeError, OSError, io.UnsupportedOperation, ValueError):
            return None, None
        if not stat.S_ISREG(st.st_mode):
            return None, None
        candidates = []
        name = getattr(stream, "name", None)
        if isinstance(name, str) and not name.startswith("<"):
            candidates.append(Path(name))
        proc_link = Path(f"/proc/self/fd/{fd}")
        if proc_link.exists():
            with suppress(OSError):
                candidates.append(proc_link.resolve())
        for candidate in candidates:
            with suppress(OSError):
                st_path = os.stat(candidate)
                if (st_path.st_dev, st_path.st_ino) == (st.st_dev, st.st_ino):
                    return fd, candidate
        return None, None

    def write(self, data):
        with self._lock:
            written = self._stream.write(data)
            if self._path is not None and self._fd is not None:
                self._since_check += len(data)
                if self._since_check >= self._check_every:
                    self._since_check = 0
                    self._stream.flush()
                    with suppress(OSError):
                        _trim_log_file(self._path, self._fd, self._max_bytes, self._keep_bytes)
            return written

    def flush(self):
        with self._lock:
            return self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def serve(port, state, config):
    # Direct CLI launches (including --state overrides) share the installed code.
    with installed_runtime(DEFAULT_STATE):
        _serve(port, state, config)


def _serve(port, state, config):
    if not isinstance(sys.stderr, _BoundedLogStream):
        sys.stderr = _BoundedLogStream(sys.stderr)
    assets = ROOT / "web/dist"
    if not (assets / "index.html").is_file():
        raise ValueError("Build the web interface first: npm ci --prefix web && npm run build --prefix web")
    export_directory(config, create_default=True)
    workspace = Workspace(Jobs(state, config))
    print("Checking AI connections...", file=sys.stderr, flush=True)
    results = workspace.check_all_clis()
    for backend, info in results.items():
        summary = (
            f"OK ({info['elapsed_ms']}ms)"
            if info["ok"]
            else (info.get("error") or info["status"])
        )
        print(f"  - {info['label']} ({backend}): {summary}", file=sys.stderr, flush=True)
    with Server(("127.0.0.1", port), workspace, assets) as server:
        Thread(target=workspace.watch, daemon=True).start()
        Thread(target=workspace.index_library, daemon=True).start()
        if os.environ.get("VIDEOKNOW_DISABLE_AUTO_UPDATE_CHECK") != "1":
            Thread(target=workspace.check_update_in_background, daemon=True).start()
        if not workspace.embedder.installed:
            print("The document search model is unavailable. Search will use keywords. "
                  "Run python3 scripts/setup_assets.py to install the model.", file=sys.stderr, flush=True)
        print(f"http://localhost:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
