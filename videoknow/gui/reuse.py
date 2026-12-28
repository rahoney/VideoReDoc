"""Safe original-video reuse and hash-verified intermediate artifact staging."""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess  # nosec B404
import tempfile
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Any

from .. import pipeline
from ..config import (
    DEFAULT_OCR_LANGUAGE,
    DEFAULT_OUTPUT_MODE,
    normalize_document_tags,
)
from ..media import probe, probe_media
from ..paths import DEFAULT_ASSETS, resolve_stt_model
from ..pipeline.local import build_local_identity, comparable_local_identity
from ..storage import digest, file_hash, write_json
from ..stt import STT as STT_PACKAGE_DIR
from ..stt import (
    _embedded_meta,
    _valid_embedded_subtitle,
    extract_embedded_subtitle,
    select_embedded_candidate,
)
from ..stt import worker as stt_worker
from ..stt import worker_python as stt_worker_python
from ..visual import build_visual_local_identity

_MODE_ORDER = ("document", "visual", "subtitle")


def link_or_copy_file(src: Path, dst: Path) -> str:
    """Place src at dst atomically using a hardlink when possible, else full copy.

    Returns 'hardlink' or 'copy'. Hardlinks avoid extra disk usage while keeping
    dst completely independent if src is later unlinked during cleanup().
    """
    src = Path(src)
    dst = Path(dst)
    if not src.is_file():
        raise FileNotFoundError(f"원본 파일을 찾을 수 없습니다: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=dst.parent)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.unlink(missing_ok=True)
        try:
            os.link(src, tmp_path)
            tmp_path.replace(dst)
            return "hardlink"
        except OSError as exc:
            if exc.errno not in {errno.EXDEV, errno.EMLINK, errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.EOPNOTSUPP}:
                raise
            with src.open("rb") as inp, tmp_path.open("wb") as out:
                shutil.copyfileobj(inp, out, length=1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
            tmp_path.replace(dst)
            return "copy"
    finally:
        with suppress(OSError):
            tmp_path.unlink(missing_ok=True)


def can_hardlink_same_fs(src_dir: Path, dst_dir: Path) -> bool:
    """Return True when src_dir and dst_dir appear to live on the same filesystem."""
    try:
        src_parent = next((p for p in (src_dir, *src_dir.parents) if p.exists()), None)
        dst_parent = next((p for p in (dst_dir, *dst_dir.parents) if p.exists()), None)
        if src_parent is None or dst_parent is None:
            return False
        return src_parent.stat().st_dev == dst_parent.stat().st_dev
    except OSError:
        return False


def _read_json_safe(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _checked_video_in_folder(folder: Path, *, verify_hash: bool = False) -> tuple[Path, dict[str, Any]] | None:
    """Return (video_path, receipt) when folder has a valid video.json and matching video file."""
    receipt = _read_json_safe(folder / "video.json")
    if not receipt:
        return None
    if not {"name", "size", "file", "sha256"} <= receipt.keys():
        return None
    rel = receipt.get("file")
    size = receipt.get("size")
    sha = receipt.get("sha256")
    if not isinstance(rel, str) or not isinstance(size, int) or size < 1 or not isinstance(sha, str):
        return None
    try:
        video_path = folder / rel
        if video_path.resolve() != video_path or not video_path.is_relative_to(folder) or not video_path.is_file():
            return None
        if video_path.stat().st_size != size:
            return None
        if verify_hash and file_hash(video_path) != sha:
            return None
        return video_path, receipt
    except OSError:
        return None


def _candidate_job_rows(queue: Any) -> list[dict[str, Any]]:
    """Return non-cleaned, non-cleaning job rows ordered newest first."""
    return [
        row
        for row in queue.all()
        if not row.get("cleaned") and row.get("state") != "cleaning"
    ]


def _job_artifact_flags(folder: Path) -> set[str]:
    flags: set[str] = set()
    stt = folder / "run/stt"
    if (stt / "input.json").is_file() and (stt / "completed.json").is_file():
        flags.add("stt")
    local = folder / "run/local"
    if (local / "scene_data.json").is_file() and (local / "extraction.json").is_file():
        extraction = _read_json_safe(local / "extraction.json") or {}
        if (local / "local-input.json").is_file() and not extraction.get("fast_visual"):
            flags.add("document_local")
        elif (local / "visual-input.json").is_file():
            flags.add("visual_local")
    return flags


def find_reusable_youtube_video(
    queue: Any,
    video_id: str | None,
    canonical_url: str | None,
    *,
    verify_hash: bool = True,
) -> dict[str, Any] | None:
    """Find a valid, non-cleaned existing job video matching a YouTube video_id or canonical_url."""
    from .jobs import file_lock

    vid = (video_id or "").strip()
    url = (canonical_url or "").strip()
    if not vid and not url:
        return None

    for row in _candidate_job_rows(queue):
        key = row["id"]
        folder = queue.folder(key)
        if not folder.is_dir():
            continue
        try:
            with file_lock(queue.cleanup_locks / key, wait=False, shared=True):
                found = _checked_video_in_folder(folder, verify_hash=False)
                if found is None:
                    continue
                video_path, receipt = found
                source = receipt.get("source")
                if not isinstance(source, dict) or source.get("kind") != "youtube":
                    continue
                src_vid = str(source.get("video_id") or "").strip()
                src_url = str(source.get("canonical_url") or "").strip()
                if not ((vid and src_vid and src_vid == vid) or (url and src_url and src_url == url)):
                    continue
                if verify_hash and file_hash(video_path) != receipt["sha256"]:
                    continue
                return {
                    "job_id": key,
                    "video_path": video_path,
                    "receipt": receipt,
                }
        except (BlockingIOError, OSError, ValueError):
            continue
    return None


def list_reusable_sources(queue: Any) -> list[dict[str, Any]]:
    """List unique original videos (deduped by sha256) that still exist on disk for rework.

    Jobs whose original video was cleaned up or deleted are excluded.
    Each unique video summarizes all past output modes run on it (document/visual/subtitle).
    """
    from .jobs import file_lock

    grouped: dict[str, dict[str, Any]] = {}
    for row in _candidate_job_rows(queue):
        key = row["id"]
        folder = queue.folder(key)
        if not folder.is_dir():
            continue
        try:
            with file_lock(queue.cleanup_locks / key, wait=False, shared=True):
                found = _checked_video_in_folder(folder, verify_hash=False)
                if found is None:
                    continue
                _, receipt = found
                flags = _job_artifact_flags(folder)
        except (BlockingIOError, OSError, ValueError):
            continue

        sha = str(receipt["sha256"])
        try:
            opts = json.loads(row.get("options") or "{}")
            mode = str(opts.get("output_mode") or DEFAULT_OUTPUT_MODE)
        except (TypeError, ValueError):
            mode = DEFAULT_OUTPUT_MODE
        if mode not in _MODE_ORDER:
            mode = DEFAULT_OUTPUT_MODE

        raw_source = receipt.get("source")
        source = raw_source if isinstance(raw_source, dict) else {}
        source_kind = "youtube" if source.get("kind") == "youtube" else "upload"
        youtube_url = str(source.get("canonical_url") or "").strip() or None
        updated = float(row.get("updated") or row.get("created") or 0.0)

        entry = grouped.get(sha)
        if entry is None:
            grouped[sha] = {
                "source_job_id": key,
                "name": str(receipt["name"]),
                "size": int(receipt["size"]),
                "sha256": sha,
                "source_kind": source_kind,
                "youtube_url": youtube_url,
                "last_mode": mode,
                "last_updated": updated,
                "past_modes": [mode],
                "available_artifacts": sorted(flags),
                "_modes_set": {mode},
                "_flags_set": set(flags),
            }
        else:
            entry["_modes_set"].add(mode)
            entry["_flags_set"].update(flags)
            if not entry["youtube_url"] and youtube_url:
                entry["source_kind"] = "youtube"
                entry["youtube_url"] = youtube_url

    result: list[dict[str, Any]] = []
    for entry in grouped.values():
        modes_set = entry.pop("_modes_set")
        flags_set = entry.pop("_flags_set")
        entry["past_modes"] = [m for m in _MODE_ORDER if m in modes_set]
        entry["available_artifacts"] = sorted(flags_set)
        result.append(entry)
    result.sort(key=lambda item: item["last_updated"], reverse=True)
    return result


def reuse_video_to_job(
    queue: Any,
    target_job_id: str,
    source_job_id: str,
    *,
    display_name: str | None = None,
) -> dict[str, Any]:
    """Verify source_job_id's original video and link/copy it into target_job_id safely."""
    from .jobs import file_lock

    if target_job_id == source_job_id:
        raise ValueError("같은 작업 ID로 재작업할 수 없습니다.")
    src_folder = queue.folder(source_job_id)
    dst_folder = queue.folder(target_job_id)

    with queue.db() as db:
        if db.execute("SELECT 1 FROM jobs WHERE id = ?", (target_job_id,)).fetchone():
            raise ValueError("이미 등록된 작업 ID입니다.")

    dst_folder.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        try:
            stack.enter_context(file_lock(queue.cleanup_locks / source_job_id, wait=False, shared=True))
        except BlockingIOError:
            raise ValueError("선택한 원본 작업이 정리 중입니다. 잠시 후 다시 시도하세요.") from None
        if not src_folder.is_dir():
            raise FileNotFoundError("선택한 작업의 원본 영상이 이미 정리되었거나 존재하지 않습니다.")
        if (src_folder / "inputs.lock").exists():
            stack.enter_context(file_lock(src_folder / "inputs.lock", wait=False, shared=True))
        stack.enter_context(file_lock(dst_folder / "inputs.lock", wait=False))

        found = _checked_video_in_folder(src_folder, verify_hash=True)
        if found is None:
            raise FileNotFoundError("선택한 작업의 원본 영상 파일을 확인할 수 없습니다.")
        src_video, src_receipt = found

        # Idempotent replay if target already received the exact same video.
        existing = _checked_video_in_folder(dst_folder, verify_hash=False)
        if existing is not None and existing[1]["sha256"] == src_receipt["sha256"]:
            return existing[1]

        with queue.db() as db:
            if db.execute("SELECT 1 FROM jobs WHERE id = ?", (target_job_id,)).fetchone():
                raise ValueError("이미 등록된 작업 ID입니다.")

        if (
            not can_hardlink_same_fs(src_folder, dst_folder)
            and int(src_receipt["size"]) > shutil.disk_usage(dst_folder).free
        ):
            raise OSError("작업 디스크 여유 공간이 부족합니다.")

        ext = src_video.suffix.lower()
        final_file = f"video{ext}"
        dst_video = dst_folder / final_file
        link_or_copy_file(src_video, dst_video)

        raw_name = (display_name or "").strip() or str(src_receipt["name"])
        final_name = Path(raw_name).stem + ext if Path(raw_name).suffix.lower() != ext else raw_name
        receipt: dict[str, Any] = {
            "name": final_name,
            "size": int(src_receipt["size"]),
            "file": final_file,
            "sha256": str(src_receipt["sha256"]),
            "reused_from": source_job_id,
        }
        if isinstance(src_receipt.get("source"), dict):
            receipt["source"] = dict(src_receipt["source"])
        write_json(dst_folder / "video.json", receipt)
        return receipt


def _copy_stt_dir(src_stt: Path, dst_stt: Path, saved_receipt: dict[str, Any]) -> None:
    """Link/copy only verified STT contract, receipt, and listed files into dst_stt."""
    dst_stt.mkdir(parents=True, exist_ok=True)
    try:
        link_or_copy_file(src_stt / "input.json", dst_stt / "input.json")
        for rel in saved_receipt["files"]:
            src_file = src_stt / rel
            if not src_file.is_file() or not src_file.resolve().is_relative_to(src_stt.resolve()):
                raise FileNotFoundError(f"STT 파일 누락: {rel}")
            link_or_copy_file(src_file, dst_stt / rel)
        link_or_copy_file(src_stt / "completed.json", dst_stt / "completed.json")
    except BaseException:
        shutil.rmtree(dst_stt, ignore_errors=True)
        raise


def _verify_scene_frames_exist(local_dir: Path, scene_data: dict[str, Any]) -> list[Path]:
    """Collect verified frame paths required by scene_data and existing frames directory."""
    frames_dir = local_dir / "frames"
    if not frames_dir.is_dir():
        if scene_data.get("scenes"):
            raise FileNotFoundError("화면 프레임 폴더가 없습니다")
        return []
    frame_files = [p for p in sorted(frames_dir.iterdir()) if p.is_file() and not p.is_symlink()]
    frame_names = {p.name for p in frame_files}
    for scene in scene_data.get("scenes") or []:
        t = scene.get("time_seconds")
        if isinstance(t, (int, float)):
            expected = f"t{float(t):07.1f}.webp"
            if expected not in frame_names:
                raise FileNotFoundError(f"장면 이미지 누락: {expected}")
    return frame_files


def _copy_local_dir(
    src_local: Path,
    dst_local: Path,
    *,
    contract_name: str,
    frame_files: list[Path],
) -> None:
    """Link/copy verified local extraction contract, receipt, scene_data, and frames."""
    dst_local.mkdir(parents=True, exist_ok=True)
    try:
        for name in (contract_name, "extraction.json", "scene_data.json"):
            src_file = src_local / name
            if src_file.is_file():
                link_or_copy_file(src_file, dst_local / name)
        if frame_files:
            dst_frames = dst_local / "frames"
            dst_frames.mkdir(parents=True, exist_ok=True)
            for frame in frame_files:
                link_or_copy_file(frame, dst_frames / frame.name)
    except BaseException:
        shutil.rmtree(dst_local, ignore_errors=True)
        raise


def _build_stt_settings(options: dict[str, Any], *, has_srt: bool) -> tuple[dict[str, Any], bool]:
    mode = options.get("output_mode", DEFAULT_OUTPUT_MODE)
    normalized_tags = normalize_document_tags(options.get("document_tags"), allow_unknown=True)
    if has_srt:
        settings: dict[str, Any] = {
            "language": "auto",
            "profile": "general",
            "audio_preset": "clean",
            "ko_correction": False,
            "o_model": "gpt-6.1-sol",
            "effort": "low",
        }
        use_local_stt = False
    else:
        ko_correction = bool(options.get("ko_correction", False)) if mode == "document" else False
        settings = {
            "language": options.get("language", "auto"),
            "profile": options.get("profile", "general"),
            "audio_preset": options.get("audio_preset", "clean"),
            "ko_correction": ko_correction,
            "o_model": "gpt-6.1-sol",
            "effort": "low",
        }
        use_local_stt = bool(options.get("use_local_stt", False))
    if settings["profile"] == "general" and normalized_tags["topics"]:
        settings["topics"] = list(normalized_tags["topics"])
    return settings, use_local_stt


def verify_reusable_stt_dir(
    stt_dir: Path,
    video: Path,
    duration: float,
    srt: Path | None,
    settings: dict[str, Any],
    stt_python: Path | None,
    stt_model: str,
    *,
    video_sha256: str | None = None,
    media: dict[str, Any] | None = None,
    use_local_stt: bool = False,
    allow_source_topics: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return (saved_contract, saved_receipt) iff stt_dir is a hash-verified match for reuse.

    Kept outside videoknow/stt/ so edits to reuse verification never change the
    STT implementation digest. When allow_source_topics=True (used only by subtitle
    mode when no topics are set), a prior generated STT that matches every other
    setting, runtime, and implementation hash except additional topic hints is accepted.
    """
    stt_dir = Path(stt_dir)
    contract = stt_dir / "input.json"
    receipt = stt_dir / "completed.json"
    if not contract.is_file() or not receipt.is_file():
        return None
    saved_contract = _read_json_safe(contract)
    saved_receipt = _read_json_safe(receipt)
    if not saved_contract or not saved_receipt:
        return None

    expected_video_sha = video_sha256 or file_hash(video)
    if saved_contract.get("video") != expected_video_sha or saved_contract.get("duration") != duration:
        return None

    saved_mode = saved_contract.get("mode")
    has_audio = False
    audio_stream_index = None
    if srt is not None:
        if saved_mode != "provided" or saved_contract.get("srt") != file_hash(srt):
            return None
        expected_identity: dict[str, Any] = {
            "video": expected_video_sha,
            "duration": duration,
            "mode": "provided",
            "srt": saved_contract["srt"],
        }
    else:
        info = media if media is not None else probe_media(video)
        has_audio = bool(info.get("has_audio"))
        audio_language = info.get("primary_audio_language")
        audio_streams = info.get("audio_streams") or []
        if len(audio_streams) == 1:
            audio_stream_index = audio_streams[0].get("index")
        elif len(audio_streams) > 1:
            defaults = [a for a in audio_streams if a.get("default")]
            if len(defaults) == 1:
                audio_stream_index = defaults[0].get("index")
        allow_embedded = (
            not use_local_stt
            and settings["profile"] in ("general", "none")
            and settings["audio_preset"] == "clean"
            and not settings["ko_correction"]
        )
        candidate = (
            select_embedded_candidate(
                info.get("subtitle_streams", []),
                settings["language"],
                audio_language=audio_language,
                has_audio=has_audio,
            )
            if allow_embedded
            else None
        )
        if saved_mode == "embedded":
            if (
                not allow_embedded
                or candidate is None
                or saved_contract.get("embedded_subtitle") != _embedded_meta(candidate)
            ):
                return None
            expected_identity = saved_contract
        elif saved_mode == "no_audio":
            if has_audio or candidate is not None:
                return None
            expected_identity = {"video": expected_video_sha, "duration": duration, "mode": "no_audio"}
        elif saved_mode == "generated":
            if not has_audio:
                return None
            saved_settings = saved_contract.get("settings")
            if not isinstance(saved_settings, dict):
                return None
            if saved_settings == settings:
                expected_settings = settings
            elif (
                allow_source_topics
                and "topics" not in settings
                and isinstance(saved_settings.get("topics"), list)
                and bool(saved_settings["topics"])
                and {k: v for k, v in saved_settings.items() if k != "topics"} == settings
            ):
                expected_settings = saved_settings
            else:
                return None
            if (
                candidate is not None
                and extract_embedded_subtitle(
                    video, candidate, duration, has_audio, audio_stream_index=audio_stream_index
                )
                is not None
            ):
                return None
            python = stt_worker_python(stt_python)
            model = Path(stt_model)
            model_name = str(model.resolve()) if model.is_dir() else stt_model
            expected_identity = {
                "video": expected_video_sha,
                "duration": duration,
                "mode": "generated",
                "settings": expected_settings,
                "runtime": json.loads(stt_worker(python, "inspect", model_name)),
                "implementation": {
                    str(p.relative_to(STT_PACKAGE_DIR)): file_hash(p)
                    for p in sorted(STT_PACKAGE_DIR.rglob("*"))
                    if p.suffix in (".py", ".json", ".txt")
                },
            }
            if settings["ko_correction"]:
                pipeline_dir = Path(pipeline.__file__).parent
                expected_identity["correction_runtime"] = {
                    p.name: file_hash(p) for p in sorted(pipeline_dir.glob("*.py"))
                }
        else:
            return None

    if saved_contract != expected_identity:
        return None
    files = saved_receipt.get("files")
    transcript_rel = saved_receipt.get("transcript")
    if (
        saved_receipt.get("input_sha256") != digest(saved_contract)
        or not isinstance(files, dict)
        or not isinstance(transcript_rel, str)
        or transcript_rel not in files
    ):
        return None
    for name, checksum in files.items():
        path = stt_dir / name
        if not path.is_file() or not path.resolve().is_relative_to(stt_dir.resolve()):
            return None
        if file_hash(path) != checksum:
            return None
    if saved_mode == "embedded":
        saved_srt = stt_dir / transcript_rel
        if file_hash(saved_srt) != saved_contract.get("srt"):
            return None
        if not _valid_embedded_subtitle(
            saved_srt, video, duration, has_audio, audio_stream_index=audio_stream_index
        ):
            return None
    return saved_contract, saved_receipt


def _copy_reused_subtitle_srt(
    src_stt: Path,
    dst_reused: Path,
    *,
    source_job_id: str,
    saved_contract: dict[str, Any],
    saved_receipt: dict[str, Any],
) -> Path:
    """Stage a verified prior topic-hinted SRT into run/reused-stt/ without altering stt/input.json."""
    src_srt = src_stt / str(saved_receipt["transcript"])
    if not src_srt.is_file():
        raise FileNotFoundError(f"STT 자막 파일 누락: {src_srt}")
    dst_reused.mkdir(parents=True, exist_ok=True)
    try:
        dst_srt = dst_reused / "transcript.srt"
        link_or_copy_file(src_srt, dst_srt)
        meta: dict[str, Any] = {
            "source_job_id": source_job_id,
            "source_topics": list((saved_contract.get("settings") or {}).get("topics") or []),
            "srt": "transcript.srt",
            "srt_sha256": file_hash(dst_srt),
        }
        src_quality = src_srt.parent / "quality.json"
        if src_quality.is_file():
            dst_quality = dst_reused / "quality.json"
            link_or_copy_file(src_quality, dst_quality)
            meta["quality"] = "quality.json"
            meta["quality_sha256"] = file_hash(dst_quality)
        write_json(dst_reused / "meta.json", meta)
        return dst_srt
    except BaseException:
        shutil.rmtree(dst_reused, ignore_errors=True)
        raise


def load_reused_subtitle_srt(run_dir: Path) -> tuple[Path, Path | None] | None:
    """Return verified (srt_path, quality_json_path) staged in run/reused-stt/, if present."""
    reused_dir = Path(run_dir) / "reused-stt"
    meta = _read_json_safe(reused_dir / "meta.json")
    if not meta:
        return None
    srt_rel = meta.get("srt")
    expected_sha = meta.get("srt_sha256")
    if not isinstance(srt_rel, str) or not isinstance(expected_sha, str):
        return None
    srt_path = reused_dir / srt_rel
    if not srt_path.is_file() or not srt_path.resolve().is_relative_to(reused_dir.resolve()):
        return None
    if file_hash(srt_path) != expected_sha:
        return None
    quality_path: Path | None = None
    q_rel = meta.get("quality")
    q_sha = meta.get("quality_sha256")
    if isinstance(q_rel, str) and isinstance(q_sha, str):
        cand_q = reused_dir / q_rel
        if cand_q.is_file() and cand_q.resolve().is_relative_to(reused_dir.resolve()) and file_hash(cand_q) == q_sha:
            quality_path = cand_q
    return srt_path, quality_path


def _try_stage_stt(
    queue: Any,
    job_id: str,
    candidates: list[tuple[str, Path]],
    *,
    video: Path,
    video_sha256: str,
    duration: float,
    media: dict[str, Any] | None,
    srt: Path | None,
    options: dict[str, Any],
    assets: Path,
    dst_run: Path,
) -> tuple[str | None, Path | None, dict[str, Any] | None, str | None]:
    """Find and stage the first hash-verified matching STT directory."""
    from .jobs import file_lock

    dst_stt = dst_run / "stt"
    if dst_stt.exists() and any(p.name != ".writer.lock" for p in dst_stt.iterdir()):
        return None, None, None, None

    settings, use_local_stt = _build_stt_settings(options, has_srt=srt is not None)
    stt_model = resolve_stt_model(assets, "large-v3")

    # 1. Exact contract match (works for all modes).
    for cand_id, cand_folder in candidates:
        cand_stt = cand_folder / "run/stt"
        if not (cand_stt / "completed.json").is_file():
            continue
        try:
            with file_lock(queue.cleanup_locks / cand_id, wait=False, shared=True):
                verified = verify_reusable_stt_dir(
                    cand_stt,
                    video,
                    duration,
                    srt,
                    settings,
                    None,
                    stt_model,
                    video_sha256=video_sha256,
                    media=media,
                    use_local_stt=use_local_stt,
                    allow_source_topics=False,
                )
                if verified is None:
                    continue
                saved_contract, saved_receipt = verified
                _copy_stt_dir(cand_stt, dst_stt, saved_receipt)
                staged_srt = dst_stt / saved_receipt["transcript"]
                return cand_id, staged_srt, saved_contract, "exact"
        except (BlockingIOError, OSError, ValueError, RuntimeError):
            shutil.rmtree(dst_stt, ignore_errors=True)
            continue

    # 2. Subtitle-mode fallback: reuse a prior generated STT that differs only by extra topic hints.
    output_mode = str(options.get("output_mode", DEFAULT_OUTPUT_MODE))
    if output_mode == "subtitle" and srt is None and "topics" not in settings:
        dst_reused = dst_run / "reused-stt"
        if not dst_reused.exists():
            for cand_id, cand_folder in candidates:
                cand_stt = cand_folder / "run/stt"
                if not (cand_stt / "completed.json").is_file():
                    continue
                try:
                    with file_lock(queue.cleanup_locks / cand_id, wait=False, shared=True):
                        verified = verify_reusable_stt_dir(
                            cand_stt,
                            video,
                            duration,
                            None,
                            settings,
                            None,
                            stt_model,
                            video_sha256=video_sha256,
                            media=media,
                            use_local_stt=use_local_stt,
                            allow_source_topics=True,
                        )
                        if verified is None:
                            continue
                        saved_contract, saved_receipt = verified
                        staged_srt = _copy_reused_subtitle_srt(
                            cand_stt,
                            dst_reused,
                            source_job_id=cand_id,
                            saved_contract=saved_contract,
                            saved_receipt=saved_receipt,
                        )
                        return cand_id, staged_srt, saved_contract, "subtitle_from_topic_stt"
                except (BlockingIOError, OSError, ValueError, RuntimeError):
                    shutil.rmtree(dst_reused, ignore_errors=True)
                    continue

    return None, None, None, None


def _speech_language_from_stt(stt_contract: dict[str, Any], options: dict[str, Any], srt_path: Path) -> str | None:
    mode = stt_contract.get("mode")
    if mode == "embedded" and isinstance(stt_contract.get("embedded_subtitle"), dict):
        lang = stt_contract["embedded_subtitle"].get("language")
        return str(lang) if lang else None
    if mode == "generated":
        quality = _read_json_safe(srt_path.parent / "quality.json")
        if quality and quality.get("language"):
            return str(quality["language"])
    opt_lang = options.get("language", "auto")
    return None if opt_lang == "auto" else str(opt_lang)


def _try_stage_local(
    queue: Any,
    candidates: list[tuple[str, Path]],
    *,
    output_mode: str,
    video: Path,
    video_sha256: str,
    staged_srt: Path,
    stt_contract: dict[str, Any],
    duration: float,
    options: dict[str, Any],
    assets: Path,
    dst_run: Path,
) -> str | None:
    """Find and stage the first hash-verified compatible local extraction directory.

    Safety rule: visual's fast_visual extraction (empty local_meaning) is NEVER
    staged into a 'document' job.
    """
    from .jobs import file_lock

    if output_mode not in {"document", "visual"}:
        return None
    dst_local = dst_run / "local"
    if dst_local.exists() and any(p.name != ".writer.lock" for p in dst_local.iterdir()):
        return None

    sample_seconds = options.get("sample_seconds")
    ocr_language = options.get("ocr_language", DEFAULT_OCR_LANGUAGE)
    speech_lang = _speech_language_from_stt(stt_contract, options, staged_srt)
    srt_sha256 = file_hash(staged_srt)

    def _try_document_candidate(cand_id: str, cand_local: Path) -> bool:
        contract_path = cand_local / "local-input.json"
        extraction_path = cand_local / "extraction.json"
        scene_path = cand_local / "scene_data.json"
        if not (contract_path.is_file() and extraction_path.is_file() and scene_path.is_file()):
            return False
        saved_contract = _read_json_safe(contract_path)
        extraction = _read_json_safe(extraction_path)
        scene_data = _read_json_safe(scene_path)
        if not saved_contract or not extraction or not scene_data:
            return False
        # Never treat fast_visual as full document extraction.
        if extraction.get("fast_visual"):
            return False
        if saved_contract.get("video") != video_sha256 or saved_contract.get("srt") != srt_sha256:
            return False
        if saved_contract.get("sample_seconds") != sample_seconds:
            return False
        expected, _, _, _ = build_local_identity(
            video,
            staged_srt,
            duration,
            assets,
            sample_seconds,
            captured=saved_contract.get("captured_seconds"),
            ocr_language=ocr_language,
            speech_language=speech_lang,
            video_sha256=video_sha256,
            srt_sha256=srt_sha256,
        )
        if comparable_local_identity(saved_contract) != comparable_local_identity(expected):
            return False
        if digest(scene_data) != extraction.get("sha256"):
            return False
        frame_files = _verify_scene_frames_exist(cand_local, scene_data)
        _copy_local_dir(cand_local, dst_local, contract_name="local-input.json", frame_files=frame_files)
        return True

    def _try_visual_candidate(cand_id: str, cand_local: Path) -> bool:
        contract_path = cand_local / "visual-input.json"
        extraction_path = cand_local / "extraction.json"
        scene_path = cand_local / "scene_data.json"
        if not (contract_path.is_file() and extraction_path.is_file() and scene_path.is_file()):
            return False
        saved_contract = _read_json_safe(contract_path)
        extraction = _read_json_safe(extraction_path)
        scene_data = _read_json_safe(scene_path)
        if not saved_contract or not extraction or not scene_data:
            return False
        if saved_contract.get("video") != video_sha256 or saved_contract.get("srt") != srt_sha256:
            return False
        if saved_contract.get("sample_seconds") != sample_seconds:
            return False
        expected = build_visual_local_identity(
            video,
            staged_srt,
            duration,
            assets,
            sample_seconds=sample_seconds,
            ocr_language=ocr_language,
            speech_language=speech_lang,
            video_sha256=video_sha256,
            srt_sha256=srt_sha256,
        )
        if saved_contract != expected:
            return False
        if digest(scene_data) != extraction.get("sha256"):
            return False
        frame_files = _verify_scene_frames_exist(cand_local, scene_data)
        _copy_local_dir(cand_local, dst_local, contract_name="visual-input.json", frame_files=frame_files)
        return True

    # For visual mode, prefer an exact visual_fast match first, then fall back to full document local extraction.
    matchers = (
        (_try_visual_candidate, _try_document_candidate)
        if output_mode == "visual"
        else (_try_document_candidate,)
    )
    for matcher in matchers:
        for cand_id, cand_folder in candidates:
            cand_local = cand_folder / "run/local"
            if not cand_local.is_dir():
                continue
            try:
                with file_lock(queue.cleanup_locks / cand_id, wait=False, shared=True):
                    if matcher(cand_id, cand_local):
                        return cand_id
            except (BlockingIOError, OSError, ValueError, RuntimeError):
                shutil.rmtree(dst_local, ignore_errors=True)
                continue
    return None


def stage_reusable_artifacts(
    queue: Any,
    job_id: str,
    options: dict[str, Any],
    *,
    video: Path,
    srt: Path | None,
    assets: Path = DEFAULT_ASSETS,
    progress: Any = None,
) -> dict[str, str]:
    """Best-effort, hash-verified staging of prior STT and local extraction artifacts.

    Never raises on cache miss or verification mismatch — simply leaves the new
    run directory clean so the normal pipeline runs from scratch.
    """
    folder = queue.folder(job_id)
    dst_run = folder / "run"
    video_receipt = _read_json_safe(folder / "video.json")
    if not video_receipt or not isinstance(video_receipt.get("sha256"), str):
        return {}
    video_sha256 = str(video_receipt["sha256"])

    # Collect sibling job folders that share the exact same original video sha256.
    candidates: list[tuple[str, Path]] = []
    for row in _candidate_job_rows(queue):
        cand_id = row["id"]
        if cand_id == job_id:
            continue
        cand_folder = queue.folder(cand_id)
        if not (cand_folder / "run").is_dir():
            continue
        cand_video = _read_json_safe(cand_folder / "video.json")
        if cand_video and cand_video.get("sha256") == video_sha256:
            candidates.append((cand_id, cand_folder))

    if not candidates:
        return {}

    try:
        if srt is not None:
            duration = probe(video)
            media = None
        else:
            media = probe_media(video)
            duration = media["duration"]
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return {}

    reused: dict[str, str] = {}
    dst_run.mkdir(parents=True, exist_ok=True)
    stt_source, staged_srt, stt_contract, stt_reuse_kind = _try_stage_stt(
        queue,
        job_id,
        candidates,
        video=video,
        video_sha256=video_sha256,
        duration=duration,
        media=media,
        srt=srt,
        options=options,
        assets=assets,
        dst_run=dst_run,
    )
    if stt_source and staged_srt is not None and stt_contract is not None:
        reused["stt"] = stt_source
        if stt_reuse_kind == "exact":
            output_mode = str(options.get("output_mode", DEFAULT_OUTPUT_MODE))
            local_source = _try_stage_local(
                queue,
                candidates,
                output_mode=output_mode,
                video=video,
                video_sha256=video_sha256,
                staged_srt=staged_srt,
                stt_contract=stt_contract,
                duration=duration,
                options=options,
                assets=assets,
                dst_run=dst_run,
            )
            if local_source:
                reused["local"] = local_source

    if reused:
        audit_payload: dict[str, Any] = {"video_sha256": video_sha256, "reused": reused}
        if stt_reuse_kind:
            audit_payload["stt_mode"] = stt_reuse_kind
        write_json(dst_run / "reuse-audit.json", audit_payload)
        if progress is not None:
            if "local" in reused:
                progress("이전 작업의 음성 전사·화면 분석 산출물 재활용")
            else:
                progress("이전 작업의 음성 전사 산출물 재활용")
    return reused
