"""Managed external yt-dlp lifecycle (safe version check/install/rollback) and YouTube downloader."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import suppress
from pathlib import Path
from threading import Lock, Thread
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse

from .config import ROOT
from .gui.jobs import VIDEO_EXTENSIONS, Jobs, checked_file, file_lock, read
from .gui.reuse import (
    find_reusable_youtube_video,
    list_reusable_sources,
    reuse_video_to_job,
)
from .media import executable
from .paths import default_assets
from .storage import write_json

DEFAULT_YTDLP_RELEASE_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"

ALLOWED_PROD_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
ALLOWED_YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtube-nocookie.com",
    }
)

MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_CHECKSUM_BYTES = 256 * 1024
MAX_BINARY_BYTES = 50 * 1024 * 1024
MIN_FREE_BYTES = 32 * 1024 * 1024

_SHA256_LINE_RE = re.compile(r"^(?P<digest>[0-9a-fA-F]{64})\s+\*?(?P<name>.+?)\s*$")
_VERSION_PART_RE = re.compile(r"\d+")
_UNSAFE_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_PROGRESS_RE = re.compile(r"^vrd:(?P<done>[^:]*):(?P<total>[^:]*):(?P<est>[^:]*)$")

_HELP_CACHE: dict[str, bool] = {}
_SYS_VERSION_CACHE: dict[tuple[str, int], str | None] = {}


def parse_ytdlp_version(raw: str) -> tuple[int, ...]:
    """Parse yt-dlp CalVer versions such as '2026.03.15' or '2026.03.15.1' into integer tuples."""
    text = str(raw or "").strip().lstrip("vV")
    if not text:
        raise ValueError(f"Invalid yt-dlp version: {raw!r}")
    # Strip trailing prerelease/dev markers for validation check.
    if re.search(r"(?:alpha|beta|rc|dev|nightly)", text, re.IGNORECASE):
        raise ValueError(f"Non-stable yt-dlp version is not allowed: {raw!r}")
    parts = [int(token) for token in _VERSION_PART_RE.findall(text)]
    if len(parts) < 3 or parts[0] < 2020:
        raise ValueError(f"Unrecognized yt-dlp version format: {raw!r}")
    return tuple(parts)


def is_newer_ytdlp(candidate: str, current: str) -> bool:
    """Return True when candidate is strictly newer than current."""
    cand = parse_ytdlp_version(candidate)
    curr = parse_ytdlp_version(current)
    max_len = max(len(cand), len(curr))
    cand_pad = cand + (0,) * (max_len - len(cand))
    curr_pad = curr + (0,) * (max_len - len(curr))
    return cand_pad > curr_pad


def managed_bin_dir(root: Path = ROOT) -> Path:
    return default_assets(root.resolve()) / "bin"


def managed_ytdlp_path(root: Path = ROOT) -> Path:
    return managed_bin_dir(root) / "yt-dlp"


def previous_ytdlp_path(root: Path = ROOT) -> Path:
    return managed_bin_dir(root) / "yt-dlp.prev"


def metadata_path(root: Path = ROOT) -> Path:
    return managed_bin_dir(root) / "yt-dlp-meta.json"


def _read_meta(root: Path) -> dict[str, Any]:
    path = metadata_path(root)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except OSError, json.JSONDecodeError:
        return {}


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        tmp_path.replace(path)
    except BaseException:
        with suppress(OSError):
            tmp_path.unlink()
        raise


def _probe_binary_version(
    cmd_prefix: list[str], *, timeout: float = 10.0
) -> str | None:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    try:
        proc = subprocess.run(  # nosec B603
            [*cmd_prefix, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            env=env,
        )
    except OSError, subprocess.SubprocessError:
        return None
    if proc.returncode != 0:
        return None
    line = (proc.stdout or "").strip().splitlines()
    return line[0].strip() if line else None


def _venv_package_version(venv_root: Path) -> str | None:
    """Read yt-dlp distribution version from venv_root without spawning a subprocess."""
    resolved_venv = venv_root.resolve()
    if Path(sys.prefix).resolve() == resolved_venv:
        try:
            return importlib.metadata.version("yt-dlp").strip() or None
        except importlib.metadata.PackageNotFoundError:
            return None

    site_paths = [
        str(path)
        for path in sorted((resolved_venv / "lib").glob("python*/site-packages"))
        if path.is_dir()
    ]
    if not site_paths:
        return None
    for dist in importlib.metadata.distributions(path=site_paths):
        name = str(dist.metadata.get("Name") or "").strip().lower()
        if name in {"yt-dlp", "yt_dlp"}:
            version = str(dist.version or "").strip()
            if version:
                return version
    return None


def _resolve_venv_ytdlp(root: Path) -> tuple[list[str] | None, str | None]:
    """Return ([python_exe, '-m', 'yt_dlp'], version) when the runtime environment provides yt-dlp."""
    resolved_root = root.resolve()
    venv_dir = resolved_root / ".venv"
    venv_py = venv_dir / "bin/python"
    if venv_py.is_file():
        # Keep the un-resolved .venv/bin/python path so Python honors .venv/pyvenv.cfg.
        venv_py_str = str(venv_py)
        version = _venv_package_version(venv_dir)
        if not version:
            try:
                mtime = int(venv_py.stat().st_mtime)
            except OSError:
                mtime = 0
            cache_key = (f"venv:{venv_py_str}", mtime)
            if cache_key not in _SYS_VERSION_CACHE:
                _SYS_VERSION_CACHE[cache_key] = _probe_binary_version(
                    [venv_py_str, "-m", "yt_dlp"]
                )
            version = _SYS_VERSION_CACHE[cache_key]
        if version:
            return [venv_py_str, "-m", "yt_dlp"], version
        return None, None

    if resolved_root == ROOT.resolve():
        try:
            version = importlib.metadata.version("yt-dlp").strip() or None
        except importlib.metadata.PackageNotFoundError:
            version = None
        if version:
            return [sys.executable, "-m", "yt_dlp"], version

    return None, None


def resolve_ytdlp_command(
    root: Path = ROOT,
) -> tuple[list[str] | None, str, str | None]:
    """Return (command_prefix, source, version) for yt-dlp."""
    override = os.environ.get("VIDEOKNOW_YTDLP_BIN", "").strip()
    if override:
        override_path = Path(override)
        if override_path.is_file():
            cmd = (
                [sys.executable, str(override_path)]
                if override_path.suffix == ".py"
                else [str(override_path)]
            )
            return cmd, "managed", _probe_binary_version(cmd)

    venv_cmd, venv_ver = _resolve_venv_ytdlp(root)

    managed = managed_ytdlp_path(root)
    managed_cmd: list[str] | None = None
    managed_ver: str | None = None
    if managed.is_file():
        meta = _read_meta(root)
        managed_ver = str(meta.get("version") or "").strip() or None
        py_bin = venv_cmd[0] if venv_cmd else sys.executable
        managed_cmd = [py_bin, str(managed)]
        if not managed_ver:
            managed_ver = _probe_binary_version(managed_cmd)

    if managed_cmd is not None and venv_cmd is not None:
        if venv_ver and managed_ver:
            try:
                if is_newer_ytdlp(venv_ver, managed_ver):
                    return venv_cmd, "venv", venv_ver
            except ValueError:
                pass
        elif venv_ver and not managed_ver:
            return venv_cmd, "venv", venv_ver
        return managed_cmd, "managed", managed_ver

    if managed_cmd is not None:
        return managed_cmd, "managed", managed_ver

    if venv_cmd is not None:
        return venv_cmd, "venv", venv_ver

    sys_bin = shutil.which("yt-dlp")
    if sys_bin:
        try:
            mtime = int(Path(sys_bin).stat().st_mtime)
        except OSError:
            mtime = 0
        cache_key = (sys_bin, mtime)
        if cache_key not in _SYS_VERSION_CACHE:
            _SYS_VERSION_CACHE[cache_key] = _probe_binary_version([sys_bin])
        return [sys_bin], "system", _SYS_VERSION_CACHE[cache_key]

    return None, "none", None


def _release_override_url() -> str:
    return os.environ.get("VIDEOKNOW_YTDLP_RELEASE_URL", "").strip()


def _validate_release_url(url: str, *, allow_local: bool) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https":
        if host in ALLOWED_PROD_HOSTS or (allow_local and host in ALLOWED_LOCAL_HOSTS):
            return
        raise ValueError(f"Disallowed HTTPS host for yt-dlp release: {host or url}")
    if allow_local and parsed.scheme == "http" and host in ALLOWED_LOCAL_HOSTS:
        return
    if allow_local and parsed.scheme == "file":
        return
    raise ValueError(f"Disallowed yt-dlp release URL: {url}")


def _open_url(req: urllib.request.Request, *, url: str, timeout: float) -> Any:
    host = (urlparse(url).hostname or "").lower()
    if host in ALLOWED_LOCAL_HOSTS:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec B310


def _fetch_bytes(
    url: str,
    *,
    allow_local: bool,
    timeout: float,
    max_bytes: int,
    headers: dict[str, str],
) -> bytes:
    _validate_release_url(url, allow_local=allow_local)
    parsed = urlparse(url)
    if parsed.scheme == "file":
        data = Path(urllib.request.url2pathname(parsed.path)).read_bytes()
        if len(data) > max_bytes:
            raise ValueError(
                f"Downloaded file exceeds maximum size ({max_bytes} bytes)"
            )
        return data

    req = urllib.request.Request(url, headers=headers)
    with _open_url(req, url=url, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url:
            _validate_release_url(final_url, allow_local=allow_local)
        chunks: list[bytes] = []
        total = 0
        while chunk := resp.read(65536):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(
                    f"Downloaded file exceeds maximum size ({max_bytes} bytes)"
                )
            chunks.append(chunk)
        return b"".join(chunks)


def _download_with_sha256(
    url: str,
    dest: Path,
    *,
    allow_local: bool,
    timeout: float,
    max_bytes: int,
    headers: dict[str, str],
) -> str:
    _validate_release_url(url, allow_local=allow_local)
    parsed = urlparse(url)
    hasher = hashlib.sha256()
    if parsed.scheme == "file":
        src = Path(urllib.request.url2pathname(parsed.path))
        total = 0
        with src.open("rb") as inp, dest.open("wb") as out:
            while chunk := inp.read(65536):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(
                        f"Downloaded binary exceeds maximum size ({max_bytes} bytes)"
                    )
                hasher.update(chunk)
                out.write(chunk)
        return hasher.hexdigest()

    req = urllib.request.Request(url, headers=headers)
    with _open_url(req, url=url, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url:
            _validate_release_url(final_url, allow_local=allow_local)
        total = 0
        with dest.open("wb") as out:
            while chunk := resp.read(65536):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(
                        f"Downloaded binary exceeds maximum size ({max_bytes} bytes)"
                    )
                hasher.update(chunk)
                out.write(chunk)
    return hasher.hexdigest()


def _parse_checksum_for(checksums_text: str, filename: str) -> str:
    for line in checksums_text.splitlines():
        match = _SHA256_LINE_RE.match(line.strip())
        if not match:
            continue
        if Path(match.group("name")).name == filename:
            return match.group("digest").lower()
    raise ValueError(f"Checksum file does not contain SHA-256 entry for {filename}")


def fetch_latest_safe_release(*, timeout: float = 8.0) -> dict[str, Any]:
    """Fetch the latest official stable yt-dlp release metadata."""
    override = _release_override_url()
    release_url = override or DEFAULT_YTDLP_RELEASE_API
    allow_local = bool(override)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "VideoReDoc/yt-dlp-manager",
    }
    raw = _fetch_bytes(
        release_url,
        allow_local=allow_local,
        timeout=timeout,
        max_bytes=MAX_JSON_BYTES,
        headers=headers,
    )
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise TypeError("Invalid yt-dlp release metadata payload")
    if payload.get("prerelease") or payload.get("draft"):
        raise ValueError(
            "Latest yt-dlp release is a prerelease or draft; refusing non-stable build"
        )
    tag_name = str(payload.get("tag_name") or "").strip()
    if not tag_name:
        raise ValueError("yt-dlp release metadata is missing tag_name")
    parse_ytdlp_version(tag_name)
    latest_version = tag_name.lstrip("vV")

    assets = payload.get("assets")
    binary_url = ""
    checksums_url = ""
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name") or "").strip()
            dl_url = str(asset.get("browser_download_url") or "").strip()
            if not name or not dl_url:
                continue
            if name == "yt-dlp":
                binary_url = dl_url
            elif name in {"SHA2-256SUMS", "SHA256SUMS.txt"}:
                checksums_url = dl_url

    if not binary_url or not checksums_url:
        raise ValueError(
            "Official yt-dlp release is missing yt-dlp or SHA2-256SUMS asset"
        )
    _validate_release_url(binary_url, allow_local=allow_local)
    _validate_release_url(checksums_url, allow_local=allow_local)

    return {
        "tag_name": tag_name,
        "latest_version": latest_version,
        "published_at": str(payload.get("published_at") or "").strip() or None,
        "html_url": str(payload.get("html_url") or "").strip() or None,
        "binary_url": binary_url,
        "checksums_url": checksums_url,
    }


def install_or_update_ytdlp(
    root: Path = ROOT,
    *,
    target_version: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Download, SHA-256 verify, smoke-test, and atomically install the safe yt-dlp binary."""
    release = fetch_latest_safe_release(timeout=min(timeout, 15.0))
    latest_version = str(release["latest_version"])
    if target_version and parse_ytdlp_version(target_version) != parse_ytdlp_version(
        latest_version
    ):
        raise ValueError(
            f"Requested yt-dlp version {target_version} does not match latest safe release {latest_version}"
        )

    allow_local = bool(_release_override_url())
    headers = {"User-Agent": "VideoReDoc/yt-dlp-manager"}
    bin_dir = managed_bin_dir(root)
    bin_dir.mkdir(parents=True, exist_ok=True)

    checksums_raw = _fetch_bytes(
        str(release["checksums_url"]),
        allow_local=allow_local,
        timeout=timeout,
        max_bytes=MAX_CHECKSUM_BYTES,
        headers=headers,
    )
    expected_sha = _parse_checksum_for(checksums_raw.decode("utf-8"), "yt-dlp")

    staged = bin_dir / f".yt-dlp.stage.{os.getpid()}.{int(time.time() * 1000)}"
    try:
        actual_sha = _download_with_sha256(
            str(release["binary_url"]),
            staged,
            allow_local=allow_local,
            timeout=timeout,
            max_bytes=MAX_BINARY_BYTES,
            headers=headers,
        )
        if actual_sha.lower() != expected_sha.lower():
            raise ValueError(
                f"SHA-256 checksum mismatch for yt-dlp (expected {expected_sha}, got {actual_sha})"
            )
        staged.chmod(0o755)

        smoke_ver = _probe_binary_version([sys.executable, str(staged)], timeout=10.0)
        if not smoke_ver:
            raise RuntimeError(
                "Downloaded yt-dlp binary failed '--version' smoke verification"
            )
        if parse_ytdlp_version(smoke_ver) != parse_ytdlp_version(latest_version):
            raise RuntimeError(
                f"yt-dlp smoke version mismatch (expected {latest_version}, got {smoke_ver})"
            )

        current_bin = managed_ytdlp_path(root)
        prev_bin = previous_ytdlp_path(root)
        old_meta = _read_meta(root)
        previous_version: str | None = None
        if current_bin.is_file():
            old_ver = str(
                old_meta.get("version") or ""
            ).strip() or _probe_binary_version([sys.executable, str(current_bin)])
            if old_ver and old_ver != latest_version:
                shutil.copy2(current_bin, prev_bin)
                previous_version = old_ver
            elif prev_bin.is_file():
                previous_version = (
                    str(old_meta.get("previous_version") or "").strip() or None
                )

        staged.replace(current_bin)
        _HELP_CACHE.clear()
        _atomic_write_json(
            metadata_path(root),
            {
                "version": latest_version,
                "sha256": actual_sha,
                "installed_at": int(time.time()),
                "previous_version": previous_version,
            },
        )
        return {
            "version": latest_version,
            "previous_version": previous_version,
            "sha256": actual_sha,
        }
    except BaseException:
        with suppress(OSError):
            staged.unlink()
        raise


def rollback_ytdlp(root: Path = ROOT) -> dict[str, Any]:
    """Restore the previously working managed yt-dlp binary or fall back to the .venv baseline."""
    prev_bin = previous_ytdlp_path(root)
    current_bin = managed_ytdlp_path(root)
    if not prev_bin.is_file():
        if current_bin.is_file():
            _, venv_ver = _resolve_venv_ytdlp(root)
            if venv_ver:
                with suppress(OSError):
                    current_bin.unlink()
                with suppress(OSError):
                    metadata_path(root).unlink()
                _HELP_CACHE.clear()
                return {"version": venv_ver}
        raise ValueError("복원할 이전 yt-dlp 버전이 없습니다.")
    prev_ver = _probe_binary_version([sys.executable, str(prev_bin)], timeout=10.0)
    if not prev_ver:
        raise RuntimeError("이전 yt-dlp 백업 파일 검증에 실패했습니다.")

    staged = managed_bin_dir(root) / f".yt-dlp.restore.{os.getpid()}"
    try:
        shutil.copy2(prev_bin, staged)
        staged.chmod(0o755)
        staged.replace(current_bin)
    except BaseException:
        with suppress(OSError):
            staged.unlink()
        raise

    with suppress(OSError):
        prev_bin.unlink()
    _HELP_CACHE.clear()
    _atomic_write_json(
        metadata_path(root),
        {
            "version": prev_ver,
            "sha256": _sha256_file(current_bin),
            "installed_at": int(time.time()),
            "previous_version": None,
        },
    )
    return {"version": prev_ver}


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def validate_youtube_url(raw_url: str) -> str:
    """Strictly validate and normalize a single-video YouTube URL."""
    text = str(raw_url or "").strip()
    if not text or len(text) > 2048 or text.startswith("-"):
        raise ValueError("올바른 YouTube 영상 주소를 입력하세요.")
    if "://" not in text and re.match(
        r"^(?:(?:www|m|music)\.)?youtube\.com/|^(?:www\.)?youtu\.be/|^(?:www\.)?youtube-nocookie\.com/",
        text,
        re.IGNORECASE,
    ):
        text = "https://" + text
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("http 또는 https 형식의 YouTube 주소를 입력하세요.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_YOUTUBE_HOSTS:
        raise ValueError("YouTube 영상 주소(youtube.com, youtu.be)만 지원합니다.")
    path = parsed.path or ""
    clean_path = path.rstrip("/")
    if path.startswith("/playlist"):
        raise ValueError("재생목록 전체 대신 개별 영상 주소를 입력하세요.")
    if host == "youtu.be":
        video_slug = path.strip("/").split("/", 1)[0]
        if not video_slug:
            raise ValueError("유효한 youtu.be 영상 주소가 아닙니다.")
    elif clean_path == "":
        raise ValueError("개별 YouTube 영상 주소를 입력하세요.")
    elif clean_path == "/watch":
        qs = parse_qs(parsed.query)
        if not qs.get("v", [""])[0].strip():
            raise ValueError("YouTube 영상 ID(v=...)를 찾을 수 없습니다.")
    elif not path.startswith(("/shorts/", "/live/", "/embed/", "/v/")):
        raise ValueError(
            "지원하지 않는 YouTube 페이지 주소입니다. 개별 영상 주소를 입력하세요."
        )

    normalized = parsed._replace(scheme="https", fragment="")
    return urlunparse(normalized)


def extract_youtube_video_id(canonical_url: str) -> str | None:
    """Extract the YouTube video ID from a validated YouTube URL, if determinable."""
    parsed = urlparse(canonical_url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    candidate = ""
    if host == "youtu.be":
        candidate = path.strip("/").split("/", 1)[0]
    elif path.rstrip("/") == "/watch":
        candidate = parse_qs(parsed.query).get("v", [""])[0].strip()
    else:
        for prefix in ("/shorts/", "/live/", "/embed/", "/v/"):
            if path.startswith(prefix):
                candidate = path[len(prefix) :].split("/", 1)[0]
                break
    return candidate if candidate and _VIDEO_ID_RE.fullmatch(candidate) else None


def _supports_js_runtimes(cmd_prefix: list[str]) -> bool:
    cache_key = " ".join(cmd_prefix)
    if cache_key in _HELP_CACHE:
        return _HELP_CACHE[cache_key]
    try:
        proc = subprocess.run(  # nosec B603
            [*cmd_prefix, "--help"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        supported = "--js-runtimes" in (proc.stdout or "")
    except OSError, subprocess.SubprocessError:
        supported = False
    _HELP_CACHE[cache_key] = supported
    return supported


def _extra_runtime_args(cmd_prefix: list[str]) -> list[str]:
    args: list[str] = []
    ffmpeg_path: str | None = None
    try:
        ffmpeg_path = executable("ffmpeg")
    except OSError, ValueError, RuntimeError:
        ffmpeg_path = shutil.which("ffmpeg")
    if ffmpeg_path:
        args.extend(["--ffmpeg-location", str(Path(ffmpeg_path).resolve().parent)])
    if (
        shutil.which("node")
        and not shutil.which("deno")
        and _supports_js_runtimes(cmd_prefix)
    ):
        args.extend(["--js-runtimes", "node"])
    return args


def _sanitize_display_name(title: str, video_id: str, ext: str = ".mp4") -> str:
    clean = _UNSAFE_FILENAME_RE.sub("_", str(title or "").strip())
    clean = re.sub(r"\s+", " ", clean).strip(" .")
    if not clean:
        clean = video_id if video_id and _VIDEO_ID_RE.fullmatch(video_id) else "youtube_video"
    clean = clean[:90].rstrip(" .")
    return f"{clean}{ext}"


def _estimate_size_bytes(info: dict[str, Any]) -> int:
    for key in ("filesize", "filesize_approx"):
        val = info.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    formats = info.get("formats")
    if isinstance(formats, list):
        best_v = 0
        best_a = 0
        for fmt in formats:
            if not isinstance(fmt, dict):
                continue
            height = fmt.get("height")
            size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
            if not isinstance(size, (int, float)) or size <= 0:
                continue
            vcodec = fmt.get("vcodec") or "none"
            acodec = fmt.get("acodec") or "none"
            if vcodec != "none" and (
                not isinstance(height, (int, float)) or height <= 1080
            ):
                best_v = max(best_v, int(size))
            elif acodec != "none" and vcodec == "none":
                best_a = max(best_a, int(size))
        if best_v > 0:
            return best_v + best_a
    duration = info.get("duration")
    if isinstance(duration, (int, float)) and duration > 0:
        return max(25_000_000, int(duration * 350_000))
    return 100_000_000


def probe_youtube_video(
    url: str, *, root: Path = ROOT, timeout: float = 25.0
) -> dict[str, Any]:
    """Fetch single-video YouTube metadata via managed yt-dlp without downloading."""
    canonical = validate_youtube_url(url)
    cmd, _, _ = resolve_ytdlp_command(root)
    if not cmd:
        raise ValueError("유튜브 다운로더(yt-dlp)를 먼저 설치하세요.")

    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    proc = subprocess.run(  # nosec B603
        [
            *cmd,
            "--dump-single-json",
            "--no-playlist",
            "--no-warnings",
            "--no-color",
            "--skip-download",
            *_extra_runtime_args(cmd),
            "--",
            canonical,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        env=env,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = err[-1].strip() if err else f"exit code {proc.returncode}"
        raise RuntimeError(f"유튜브 영상 정보를 가져오지 못했습니다: {detail}")

    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"yt-dlp 메타데이터 형식을 읽지 못했습니다: {exc}") from None
    if not isinstance(info, dict):
        raise TypeError("유튜브 영상 메타데이터가 올바르지 않습니다.")
    if info.get("is_live") is True or info.get("live_status") == "is_live":
        raise ValueError("실시간 방송 중인 영상은 방송 종료 후 다운로드할 수 있습니다.")

    video_id = str(info.get("id") or "").strip()
    title = str(info.get("title") or video_id or "YouTube Video").strip()
    raw_duration = info.get("duration")
    duration = (
        int(raw_duration)
        if isinstance(raw_duration, (int, float)) and raw_duration >= 0
        else None
    )
    uploader = str(info.get("channel") or info.get("uploader") or "").strip() or None
    estimated_size = _estimate_size_bytes(info)
    display_name = _sanitize_display_name(title, video_id, ".mp4")

    return {
        "canonical_url": canonical,
        "video_id": video_id,
        "title": title,
        "display_name": display_name,
        "duration": duration,
        "uploader": uploader,
        "estimated_size": estimated_size,
    }


def _parse_int_or_none(raw: str) -> int | None:
    text = raw.strip()
    if not text or text.lower() in {"na", "none"}:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


class YouTubeManager:
    """Coordinate safe yt-dlp updates and asynchronous downloads into Jobs input folders."""

    def __init__(self, queue: Jobs, root: Path = ROOT) -> None:
        self.queue = queue
        self.root = root.resolve()
        self._lock = Lock()
        self._update_lock = Lock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._procs: dict[str, subprocess.Popen[str]] = {}
        self._cancelled: set[str] = set()
        self._cached_release: dict[str, Any] | None = None
        self._last_check_error: str | None = None
        self._checked_at: int | None = None

    def is_available(self) -> bool:
        return resolve_ytdlp_command(self.root)[0] is not None

    def has_active_downloads(self) -> bool:
        if self._update_lock.locked():
            return True
        with self._lock:
            return any(
                task["state"] in {"starting", "downloading", "merging"}
                for task in self._tasks.values()
            )

    def status(self) -> dict[str, Any]:
        cmd, source, current_version = resolve_ytdlp_command(self.root)
        meta = _read_meta(self.root)
        prev_exists = previous_ytdlp_path(self.root).is_file()
        previous_version = (
            str(meta.get("previous_version") or "").strip() or None
            if prev_exists
            else None
        )
        can_rollback = bool(prev_exists and previous_version)
        if (
            not can_rollback
            and source == "managed"
            and managed_ytdlp_path(self.root).is_file()
        ):
            _, venv_ver = _resolve_venv_ytdlp(self.root)
            if venv_ver and venv_ver != current_version:
                previous_version = venv_ver
                can_rollback = True

        with self._lock:
            cached = (
                dict(self._cached_release) if self._cached_release is not None else None
            )
            checked_at = self._checked_at
            error = self._last_check_error
            active_count = sum(
                1
                for task in self._tasks.values()
                if task["state"] in {"starting", "downloading", "merging"}
            )

        latest_version = str(cached["latest_version"]) if cached else None
        update_available = False
        if latest_version:
            if not current_version:
                update_available = True
            else:
                with suppress(ValueError):
                    update_available = is_newer_ytdlp(latest_version, current_version)

        return {
            "installed": cmd is not None,
            "source": source,
            "current_version": current_version,
            "previous_version": previous_version,
            "can_rollback": can_rollback,
            "checked": checked_at is not None,
            "checked_at": checked_at,
            "latest_version": latest_version,
            "update_available": update_available,
            "published_at": cached.get("published_at") if cached else None,
            "html_url": cached.get("html_url") if cached else None,
            "active_downloads": active_count,
            "error": error,
        }

    def check_update(self, *, timeout: float = 8.0) -> dict[str, Any]:
        try:
            release = fetch_latest_safe_release(timeout=timeout)
            with self._lock:
                self._cached_release = release
                self._last_check_error = None
                self._checked_at = int(time.time())
        except (
            OSError,
            ValueError,
            TypeError,
            urllib.error.URLError,
            json.JSONDecodeError,
        ) as exc:
            with self._lock:
                self._last_check_error = str(exc)
                self._checked_at = int(time.time())
        return self.status()

    def check_update_in_background(self) -> None:
        with suppress(OSError, ValueError, TypeError, RuntimeError):
            self.check_update(timeout=3.5)

    def update_binary(self, *, target_version: str | None = None) -> dict[str, Any]:
        if self.has_active_downloads():
            raise BlockingIOError(
                "유튜브 다운로드가 진행 중일 때는 yt-dlp를 업데이트할 수 없습니다."
            )
        if not self._update_lock.acquire(blocking=False):
            raise BlockingIOError("yt-dlp 업데이트가 이미 진행 중입니다.")
        try:
            install_or_update_ytdlp(self.root, target_version=target_version)
            with self._lock:
                self._last_check_error = None
                self._checked_at = int(time.time())
            return self.status()
        finally:
            self._update_lock.release()

    def rollback_binary(self) -> dict[str, Any]:
        if self.has_active_downloads():
            raise BlockingIOError(
                "유튜브 다운로드가 진행 중일 때는 yt-dlp를 복원할 수 없습니다."
            )
        if not self._update_lock.acquire(blocking=False):
            raise BlockingIOError("yt-dlp 작업이 이미 진행 중입니다.")
        try:
            rollback_ytdlp(self.root)
            with self._lock:
                self._last_check_error = None
            return self.status()
        finally:
            self._update_lock.release()

    def probe(self, url: str, *, timeout: float = 25.0) -> dict[str, Any]:
        """Probe YouTube metadata and annotate whether a verified local copy can be reused."""
        info = probe_youtube_video(url, root=self.root, timeout=timeout)
        match = find_reusable_youtube_video(
            self.queue,
            info.get("video_id"),
            info.get("canonical_url"),
            verify_hash=False,
        )
        if match is not None:
            receipt = match["receipt"]
            past_modes: list[str] = []
            for item in list_reusable_sources(self.queue):
                if item["sha256"] == receipt["sha256"]:
                    past_modes = list(item["past_modes"])
                    break
            info["reusable_job_id"] = match["job_id"]
            info["reusable_size"] = int(receipt["size"])
            info["reusable_past_modes"] = past_modes
        else:
            info["reusable_job_id"] = None
            info["reusable_size"] = None
            info["reusable_past_modes"] = []
        return info

    def start_download(
        self, job_id: str, url: str, display_name: str
    ) -> dict[str, Any]:
        folder = self.queue.folder(job_id)
        canonical = validate_youtube_url(url)
        video_id = extract_youtube_video_id(canonical)

        receipt_path = folder / "video.json"
        if receipt_path.is_file():
            try:
                saved = read(receipt_path)
                checked_file(folder, saved["file"])
                snapshot = {
                    "id": job_id,
                    "state": "done",
                    "done_bytes": int(saved["size"]),
                    "total_bytes": int(saved["size"]),
                    "percent": 100.0,
                    "name": str(saved["name"]),
                    "error": None,
                    "reused": bool(saved.get("reused_from")),
                    "reused_from": saved.get("reused_from"),
                }
                with self._lock:
                    self._tasks[job_id] = snapshot
                return dict(snapshot)
            except OSError, ValueError, KeyError:
                pass

        with self.queue.db() as db:
            if db.execute("SELECT 1 FROM jobs WHERE id=?", (job_id,)).fetchone():
                raise ValueError("이미 등록된 작업 ID입니다.")

        safe_name = display_name.strip() or _sanitize_display_name(
            "youtube_video", "", ".mp4"
        )

        # Reuse an existing verified download for the same YouTube video without invoking yt-dlp.
        reusable = find_reusable_youtube_video(
            self.queue, video_id, canonical, verify_hash=True
        )
        if reusable is not None:
            try:
                saved = reuse_video_to_job(
                    self.queue,
                    job_id,
                    reusable["job_id"],
                    display_name=safe_name,
                )
                snapshot = {
                    "id": job_id,
                    "state": "done",
                    "done_bytes": int(saved["size"]),
                    "total_bytes": int(saved["size"]),
                    "percent": 100.0,
                    "name": str(saved["name"]),
                    "error": None,
                    "reused": True,
                    "reused_from": reusable["job_id"],
                }
                with self._lock:
                    self._tasks[job_id] = snapshot
                return dict(snapshot)
            except (OSError, ValueError, KeyError):
                pass

        cmd, _, _ = resolve_ytdlp_command(self.root)
        if not cmd:
            raise ValueError("유튜브 다운로더(yt-dlp)를 먼저 설치하세요.")
        with self._lock:
            existing = self._tasks.get(job_id)
            if existing and existing["state"] in {"starting", "downloading", "merging"}:
                return dict(existing)
            self._cancelled.discard(job_id)
            task = {
                "id": job_id,
                "state": "starting",
                "done_bytes": 0,
                "total_bytes": 0,
                "percent": 0.0,
                "name": safe_name,
                "error": None,
            }
            self._tasks[job_id] = task

        Thread(
            target=self._download_worker,
            args=(job_id, canonical, safe_name, cmd),
            daemon=True,
        ).start()
        return dict(task)

    def get_download(self, job_id: str) -> dict[str, Any]:
        folder = self.queue.folder(job_id)
        with self._lock:
            task = self._tasks.get(job_id)
            if task is not None:
                return dict(task)
        receipt_path = folder / "video.json"
        if receipt_path.is_file():
            try:
                saved = read(receipt_path)
                checked_file(folder, saved["file"])
                return {
                    "id": job_id,
                    "state": "done",
                    "done_bytes": int(saved["size"]),
                    "total_bytes": int(saved["size"]),
                    "percent": 100.0,
                    "name": str(saved["name"]),
                    "error": None,
                }
            except OSError, ValueError, KeyError:
                pass
        raise FileNotFoundError("다운로드 상태를 찾을 수 없습니다.")

    def cancel_download(self, job_id: str) -> dict[str, Any]:
        with self._lock:
            self._cancelled.add(job_id)
            proc = self._procs.get(job_id)
            task = self._tasks.get(job_id)
            if task and task["state"] in {"starting", "downloading", "merging"}:
                task["state"] = "cancelled"
                task["error"] = "사용자가 다운로드를 취소했습니다."
        if proc is not None and proc.poll() is None:
            with suppress(ProcessLookupError, OSError):
                os.killpg(proc.pid, signal.SIGTERM)
        with self._lock:
            return dict(
                self._tasks.get(
                    job_id,
                    {
                        "id": job_id,
                        "state": "cancelled",
                        "done_bytes": 0,
                        "total_bytes": 0,
                        "percent": 0.0,
                        "name": "",
                        "error": None,
                    },
                )
            )

    def _set_task(self, job_id: str, **patch: Any) -> None:
        with self._lock:
            task = self._tasks.get(job_id)
            if task is not None:
                task.update(patch)

    def _is_cancelled(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._cancelled

    def _download_worker(
        self,
        job_id: str,
        canonical_url: str,
        display_name: str,
        cmd: list[str],
    ) -> None:
        folder = self.queue.folder(job_id)
        folder.mkdir(parents=True, exist_ok=True)
        work_dir = folder / ".ytdlp-work"

        try:
            with file_lock(folder / "inputs.lock", wait=False):
                if shutil.disk_usage(folder).free < MIN_FREE_BYTES:
                    raise OSError("작업 디스크 여유 공간이 부족합니다.")
                shutil.rmtree(work_dir, ignore_errors=True)
                work_dir.mkdir(parents=True, exist_ok=True)

                output_template = str(work_dir / "media.%(ext)s")
                dl_cmd = [
                    *cmd,
                    "--no-playlist",
                    "--no-part",
                    "--newline",
                    "--no-color",
                    "--concurrent-fragments",
                    "4",
                    "--http-chunk-size",
                    "10M",
                    "--progress-template",
                    "download:vrd:%(progress.downloaded_bytes)s:%(progress.total_bytes)s:%(progress.total_bytes_estimate)s",
                    "-f",
                    "bv*[height<=1080][fps<=30][ext=mp4]+ba[ext=m4a]/bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/bv*[height<=1080][fps<=30]+ba/bv*[height<=1080]+ba/b[height<=1080]/b",
                    "--merge-output-format",
                    "mp4/mkv",
                    "-o",
                    output_template,
                    *_extra_runtime_args(cmd),
                    "--",
                    canonical_url,
                ]

                env = dict(os.environ)
                env["NO_COLOR"] = "1"
                self._set_task(job_id, state="downloading")
                tail_lines: list[str] = []
                with subprocess.Popen(  # nosec B603
                    dl_cmd,
                    cwd=str(work_dir),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    start_new_session=True,
                    close_fds=True,
                ) as proc:
                    with self._lock:
                        self._procs[job_id] = proc

                    if proc.stdout is None:
                        raise RuntimeError("yt-dlp stdout pipe unavailable")
                    for raw_line in proc.stdout:
                        if self._is_cancelled(job_id):
                            with suppress(ProcessLookupError, OSError):
                                os.killpg(proc.pid, signal.SIGTERM)
                            break
                        line = raw_line.strip()
                        if not line:
                            continue
                        match = _PROGRESS_RE.match(line)
                        if match:
                            done_b = _parse_int_or_none(match.group("done")) or 0
                            total_b = (
                                _parse_int_or_none(match.group("total"))
                                or _parse_int_or_none(match.group("est"))
                                or 0
                            )
                            pct = (
                                (min(100.0, done_b * 100.0 / total_b))
                                if total_b > 0
                                else 0.0
                            )
                            self._set_task(
                                job_id,
                                state="downloading",
                                done_bytes=done_b,
                                total_bytes=total_b,
                                percent=round(pct, 1),
                            )
                            continue
                        if "[Merger]" in line or "Merging formats" in line:
                            self._set_task(job_id, state="merging")
                        tail_lines.append(line)
                        if len(tail_lines) > 12:
                            tail_lines.pop(0)

                    if self._is_cancelled(job_id):
                        try:
                            returncode = proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            with suppress(ProcessLookupError, OSError):
                                os.killpg(proc.pid, signal.SIGKILL)
                            returncode = proc.wait(timeout=5)
                    else:
                        returncode = proc.wait(timeout=30)
                if self._is_cancelled(job_id):
                    self._set_task(
                        job_id,
                        state="cancelled",
                        error="사용자가 다운로드를 취소했습니다.",
                    )
                    return
                if returncode != 0:
                    detail = tail_lines[-1] if tail_lines else f"exit code {returncode}"
                    raise RuntimeError(f"유튜브 다운로드 실패: {detail}")

                candidates = [
                    p
                    for p in sorted(work_dir.iterdir())
                    if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
                ]
                if not candidates:
                    raise RuntimeError("다운로드된 영상 파일을 찾을 수 없습니다.")
                downloaded = max(candidates, key=lambda p: p.stat().st_size)
                size = downloaded.stat().st_size
                if size < 1:
                    raise RuntimeError("다운로드된 영상 파일이 비어 있습니다.")

                ext = downloaded.suffix.lower()
                final_file = f"video{ext}"
                target = folder / final_file
                digest = _sha256_file(downloaded)
                downloaded.replace(target)
                final_name = Path(display_name).stem + ext
                video_id = extract_youtube_video_id(canonical_url)
                receipt_payload: dict[str, Any] = {
                    "name": final_name,
                    "size": size,
                    "file": final_file,
                    "sha256": digest,
                    "source": {
                        "kind": "youtube",
                        "video_id": video_id,
                        "canonical_url": canonical_url,
                    },
                }
                write_json(folder / "video.json", receipt_payload)
                self._set_task(
                    job_id,
                    state="done",
                    done_bytes=size,
                    total_bytes=size,
                    percent=100.0,
                    name=final_name,
                    error=None,
                )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            if not self._is_cancelled(job_id):
                self._set_task(job_id, state="failed", error=str(exc))
        finally:
            with self._lock:
                self._procs.pop(job_id, None)
            shutil.rmtree(work_dir, ignore_errors=True)


def ensure_safe_ytdlp(root: Path = ROOT, *, timeout: float = 15.0) -> int:
    """Ensure a working safe yt-dlp exists, upgrading to the latest stable release when newer."""
    cmd, source, current_ver = resolve_ytdlp_command(root)
    try:
        release = fetch_latest_safe_release(timeout=min(timeout, 10.0))
        latest_ver = str(release["latest_version"])
        needs_install = cmd is None or not current_ver
        if not needs_install and current_ver:
            try:
                needs_install = is_newer_ytdlp(latest_ver, current_ver)
            except ValueError:
                needs_install = True
        if needs_install:
            install_or_update_ytdlp(root, target_version=latest_ver, timeout=timeout)
            print(f"  [OK] yt-dlp:  v{latest_ver} (safe release installed)")
        else:
            print(f"  [OK] yt-dlp:  v{current_ver} ({source}, up to date)")
        return 0
    except (
        OSError,
        ValueError,
        TypeError,
        RuntimeError,
        urllib.error.URLError,
        json.JSONDecodeError,
    ) as exc:
        if cmd is not None and current_ver:
            print(
                f"  [OK] yt-dlp:  v{current_ver} ({source}; online check skipped: {exc})"
            )
            return 0
        print(
            f"Error: yt-dlp is unavailable and safe download failed: {exc}",
            file=sys.stderr,
        )
        return 1


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="VideoReDoc yt-dlp lifecycle utilities"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    ensure_cmd = sub.add_parser(
        "ensure-safe",
        help="Verify bundled/managed yt-dlp and upgrade to latest official stable release if newer",
    )
    ensure_cmd.add_argument("--root", type=Path, default=ROOT)
    ensure_cmd.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args(argv)
    if args.command == "ensure-safe":
        return ensure_safe_ytdlp(args.root, timeout=args.timeout)
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli_main())
