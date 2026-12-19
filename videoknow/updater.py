"""Release bundle builder, update checker, and verified staging for VideoReDoc."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_GITHUB_REPO = "rahoney/VideoReDoc"
DEFAULT_RELEASE_API = (
    f"https://api.github.com/repos/{DEFAULT_GITHUB_REPO}/releases/latest"
)

ALLOWED_PROD_HOSTS = frozenset(
    {
        "api.github.com",
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
ALLOWED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})

MAX_CHECKSUM_BYTES = 64 * 1024
MAX_BUNDLE_BYTES = 200 * 1024 * 1024
MAX_JSON_BYTES = 2 * 1024 * 1024

BUNDLE_ROOT_FILES = (
    "pyproject.toml",
    "requirements.txt",
    "README.md",
    "README.ko.md",
    "LICENSE",
    ".env.example",
    "Start VideoReDoc.cmd",
    "Install VideoReDoc.command",
)
BUNDLE_DIRS = (
    "assets",
    "config",
    "schemas",
    "scripts",
    "videoknow",
)
BUNDLE_WEB_FILES = (
    "web/package.json",
    "web/package-lock.json",
    "web/index.html",
    "web/tsconfig.json",
    "web/vite.config.ts",
)
BUNDLE_WEB_DIRS = (
    "web/scripts",
    "web/src",
    "web/dist",
)
SKIP_DIR_NAMES = frozenset(
    {"__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"}
)
SKIP_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db"})
SKIP_REL_PATHS = frozenset({"scripts/docs.py"})

_VERSION_RE = re.compile(
    r"^[vV]?(?P<core>\d+(?:\.\d+){1,3})(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
_SHA256_LINE_RE = re.compile(r"^(?P<digest>[0-9a-fA-F]{64})\s+\*?(?P<name>.+?)\s*$")


@dataclass(frozen=True)
class ParsedVersion:
    core: tuple[int, ...]
    prerelease: tuple[tuple[int, int | str], ...] | None
    normalized: str

    def sort_key(
        self,
    ) -> tuple[tuple[int, ...], int, tuple[tuple[int, int | str], ...]]:
        # Stable releases (prerelease is None) sort higher than prereleases of the same core version.
        if self.prerelease is None:
            return (self.core, 1, ())
        return (self.core, 0, self.prerelease)


@dataclass(frozen=True)
class StagedUpdate:
    staging_dir: Path
    payload_dir: Path
    runner_script: Path
    target_version: str
    install_mode: str


def parse_version(raw: str) -> ParsedVersion:
    """Parse a semantic version string such as 'v1.4.2' or '1.5.0-rc.1'."""
    text = str(raw or "").strip()
    match = _VERSION_RE.fullmatch(text)
    if not match:
        raise ValueError(f"Invalid version string: {raw!r}")
    core_parts = [int(part) for part in match.group("core").split(".")]
    while len(core_parts) < 3:
        core_parts.append(0)
    pre_raw = match.group("pre")
    pre_key: tuple[tuple[int, int | str], ...] | None = None
    if pre_raw:
        items: list[tuple[int, int | str]] = []
        for token in pre_raw.split("."):
            if not token:
                raise ValueError(f"Invalid prerelease version: {raw!r}")
            if token.isdigit():
                items.append((0, int(token)))
            else:
                items.append((1, token.lower()))
        pre_key = tuple(items)
    normalized = ".".join(str(p) for p in core_parts[:3])
    if len(core_parts) > 3:
        normalized += "." + ".".join(str(p) for p in core_parts[3:])
    if pre_raw:
        normalized += f"-{pre_raw}"
    return ParsedVersion(
        core=tuple(core_parts), prerelease=pre_key, normalized=normalized
    )


def is_newer_version(
    candidate: str, current: str, *, allow_prerelease: bool = False
) -> bool:
    """Return True if candidate is strictly newer than current."""
    cand = parse_version(candidate)
    curr = parse_version(current)
    allow_pre = allow_prerelease or os.environ.get("VIDEOKNOW_ALLOW_PRERELEASE") == "1"
    if cand.prerelease is not None and not allow_pre:
        return False
    return cand.sort_key() > curr.sort_key()


def compute_deps_signature(root: Path) -> str:
    """Hash dependency definitions so unchanged environments can skip .venv reinstalls."""
    hasher = hashlib.sha256()
    for rel in ("requirements.txt", "scripts/install-deps.sh"):
        path = root / rel
        hasher.update(rel.encode("utf-8") + b"\0")
        if path.is_file():
            hasher.update(path.read_bytes())
        hasher.update(b"\0")
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        project = data.get("project", {})
        dep_spec = {
            "build-system": data.get("build-system", {}),
            "requires-python": project.get("requires-python", ""),
            "dependencies": project.get("dependencies", []),
            "scripts": project.get("scripts", {}),
        }
        hasher.update(json.dumps(dep_spec, sort_keys=True).encode("utf-8"))
    return hasher.hexdigest()


def _should_skip(rel_posix: str, name: str) -> bool:
    if name in SKIP_FILE_NAMES or name in SKIP_DIR_NAMES:
        return True
    if name.endswith((".pyc", ".pyo")):
        return True
    return rel_posix in SKIP_REL_PATHS


def _iter_tree_files(root: Path, rel_dir: str) -> list[tuple[Path, str]]:
    base = root / rel_dir
    if not base.is_dir():
        return []
    found: list[tuple[Path, str]] = []
    for current, dirs, files in os.walk(base):
        current_path = Path(current)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIR_NAMES)
        for fname in sorted(files):
            file_path = current_path / fname
            rel_posix = file_path.relative_to(root).as_posix()
            if _should_skip(rel_posix, fname):
                continue
            found.append((file_path, rel_posix))
    return found


def build_release_bundle(
    source_root: Path,
    out_dir: Path,
    *,
    version: str | None = None,
) -> tuple[Path, Path]:
    """Package runtime code and prebuilt web/dist into a verified .tar.gz bundle + SHA256SUMS.txt."""
    root = source_root.resolve()
    pyproject_path = root / "pyproject.toml"
    if not pyproject_path.is_file():
        raise FileNotFoundError(f"pyproject.toml not found under {root}")
    project_meta = tomllib.loads(pyproject_path.read_text(encoding="utf-8")).get(
        "project", {}
    )
    detected = str(project_meta.get("version") or "").strip()
    if not detected:
        raise ValueError("pyproject.toml is missing [project].version")
    target_version = parse_version(version or detected).normalized
    if version is not None and parse_version(detected).normalized != target_version:
        raise ValueError(
            f"Requested version {target_version} does not match pyproject.toml version {detected}"
        )
    if not (root / "web/dist/index.html").is_file():
        raise FileNotFoundError(
            "web/dist/index.html is missing; run 'npm ci --prefix web && npm run build --prefix web' first"
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    bundle_name = f"videoredoc-v{target_version}-bundle.tar.gz"
    bundle_path = out_dir / bundle_name
    checksums_path = out_dir / "SHA256SUMS.txt"

    ordered_files: list[tuple[Path, str]] = []
    for rel in BUNDLE_ROOT_FILES:
        candidate = root / rel
        if candidate.is_file():
            ordered_files.append((candidate, rel))
    for rel_dir in BUNDLE_DIRS:
        ordered_files.extend(_iter_tree_files(root, rel_dir))
    for rel in BUNDLE_WEB_FILES:
        candidate = root / rel
        if candidate.is_file():
            ordered_files.append((candidate, rel))
    for rel_dir in BUNDLE_WEB_DIRS:
        ordered_files.extend(_iter_tree_files(root, rel_dir))

    max_src_mtime = 0
    for file_path, rel_posix in ordered_files:
        if rel_posix.startswith("web/src/"):
            max_src_mtime = max(max_src_mtime, int(file_path.stat().st_mtime))
    dist_mtime = max(int(time.time()), max_src_mtime + 2)

    manifest_bytes = (
        json.dumps(
            {
                "version": target_version,
                "deps_sha256": compute_deps_signature(root),
                "built_at": int(time.time()),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")

    with tarfile.open(bundle_path, mode="w:gz") as tar:
        manifest_info = tarfile.TarInfo(name="release-manifest.json")
        manifest_info.size = len(manifest_bytes)
        manifest_info.mtime = dist_mtime
        manifest_info.mode = 0o644
        tar.addfile(manifest_info, fileobj=_BytesReader(manifest_bytes))

        for file_path, rel_posix in ordered_files:
            info = tar.gettarinfo(str(file_path), arcname=rel_posix)
            if not info.isreg():
                continue
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            if rel_posix.startswith("web/dist/"):
                info.mtime = dist_mtime
            with file_path.open("rb") as fh:
                tar.addfile(info, fileobj=fh)

    digest = _sha256_file(bundle_path)
    checksums_path.write_text(f"{digest}  {bundle_name}\n", encoding="utf-8")
    return bundle_path, checksums_path


class _BytesReader:
    """Minimal binary file-like object for tarfile.addfile."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            chunk = self._data[self._pos :]
            self._pos = len(self._data)
            return chunk
        chunk = self._data[self._pos : self._pos + size]
        self._pos += len(chunk)
        return chunk


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def _normalize_pipeline_export_dir(text: str) -> str:
    """Normalize [export].directory to '@downloads' so user folder choices don't look like code edits."""
    export = re.search(r"(?m)^\s*\[export\][ \t]*(?:#[^\n]*)?$", text)
    if export is None:
        return text
    next_table = re.search(r"(?m)^[ \t]*\[", text[export.end() :])
    end = export.end() + next_table.start() if next_table else len(text)
    section = text[export.end() : end]
    line = re.compile(
        r"""(?m)^([ \t]*directory[ \t]*=[ \t]*)(?:"(?:[^"\\\n]|\\.)*"|'[^'\n]*')([ \t]*(?:#[^\n]*)?)$"""
    )
    new_section, count = line.subn(r'\1"@downloads"\2', section)
    if count != 1:
        return text
    return text[: export.end()] + new_section + text[end:]


def _run_git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    git_bin = shutil.which("git")
    if not git_bin:
        raise FileNotFoundError("git executable not found")
    return subprocess.run(  # nosec B603
        [git_bin, "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )


def _is_only_export_dir_modified(root: Path) -> bool:
    current_path = root / "config/pipeline.toml"
    if not current_path.is_file():
        return False
    head_proc = _run_git(root, "show", "HEAD:config/pipeline.toml")
    if head_proc.returncode != 0:
        return False
    try:
        current_text = current_path.read_text(encoding="utf-8")
    except OSError:
        return False
    return _normalize_pipeline_export_dir(
        current_text
    ) == _normalize_pipeline_export_dir(head_proc.stdout)


def inspect_runtime(root: Path) -> dict[str, Any]:
    """Inspect whether this runtime directory can safely auto-update."""
    resolved = root.resolve()
    if not (resolved / ".git").exists():
        return {
            "install_mode": "release_bundle",
            "can_apply": True,
            "block_reason": None,
            "branch": None,
        }
    if os.environ.get("VIDEOKNOW_ALLOW_DEV_UPDATE") == "1":
        return {
            "install_mode": "git_main",
            "can_apply": True,
            "block_reason": None,
            "branch": "override",
        }
    if not shutil.which("git"):
        return {
            "install_mode": "release_bundle",
            "can_apply": True,
            "block_reason": None,
            "branch": None,
        }

    branch_proc = _run_git(resolved, "symbolic-ref", "--short", "-q", "HEAD")
    branch = branch_proc.stdout.strip() if branch_proc.returncode == 0 else ""
    if branch:
        if branch != "main":
            return {
                "install_mode": "blocked_dev",
                "can_apply": False,
                "block_reason": "dev_branch",
                "branch": branch,
            }
    else:
        tag_proc = _run_git(resolved, "describe", "--tags", "--exact-match", "HEAD")
        tag = tag_proc.stdout.strip() if tag_proc.returncode == 0 else ""
        if not tag.startswith("v"):
            return {
                "install_mode": "blocked_dev",
                "can_apply": False,
                "block_reason": "dev_branch",
                "branch": "detached",
            }
        branch = tag

    status_proc = _run_git(resolved, "status", "--porcelain", "--untracked-files=no")
    if status_proc.returncode != 0:
        return {
            "install_mode": "blocked_dev",
            "can_apply": False,
            "block_reason": "dirty_worktree",
            "branch": branch,
        }
    dirty_paths: list[str] = []
    for raw_line in status_proc.stdout.splitlines():
        if not raw_line.strip():
            continue
        rel = raw_line[3:].strip()
        if " -> " in rel:
            rel = rel.split(" -> ", 1)[1].strip()
        dirty_paths.append(rel)

    if dirty_paths:
        if dirty_paths == ["config/pipeline.toml"] and _is_only_export_dir_modified(
            resolved
        ):
            pass
        else:
            return {
                "install_mode": "blocked_dev",
                "can_apply": False,
                "block_reason": "dirty_worktree",
                "branch": branch,
            }

    return {
        "install_mode": "git_main",
        "can_apply": True,
        "block_reason": None,
        "branch": branch,
    }


def status_file_path(root: Path) -> Path:
    return root.resolve() / "logs/update-status.json"


def read_last_update_status(root: Path) -> dict[str, Any] | None:
    path = status_file_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or data.get("dismissed"):
        return None
    return data


def dismiss_update_status(root: Path) -> None:
    path = status_file_path(root)
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data["dismissed"] = True
            path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            return
    except OSError, json.JSONDecodeError:
        pass
    with suppress(OSError):
        path.unlink()


def _manifest_override_url() -> str:
    return os.environ.get("VIDEOKNOW_UPDATE_MANIFEST_URL", "").strip()


def _validate_download_url(url: str, *, allow_local: bool) -> None:
    parsed = urlparse(url)
    if parsed.scheme == "https":
        host = (parsed.hostname or "").lower()
        if host in ALLOWED_PROD_HOSTS:
            return
        if allow_local and host in ALLOWED_LOCAL_HOSTS:
            return
        raise ValueError(f"Disallowed HTTPS host for update download: {host or url}")
    if allow_local and parsed.scheme == "http":
        host = (parsed.hostname or "").lower()
        if host in ALLOWED_LOCAL_HOSTS:
            return
    if allow_local and parsed.scheme == "file":
        return
    raise ValueError(f"Disallowed update URL: {url}")


def _open_url(req: urllib.request.Request, *, url: str, timeout: float) -> Any:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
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
    _validate_download_url(url, allow_local=allow_local)
    parsed = urlparse(url)
    if parsed.scheme == "file":
        local_path = Path(urllib.request.url2pathname(parsed.path))
        data = local_path.read_bytes()
        if len(data) > max_bytes:
            raise ValueError(
                f"Downloaded file exceeds maximum size ({max_bytes} bytes)"
            )
        return data

    req = urllib.request.Request(url, headers=headers)
    with _open_url(req, url=url, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url:
            _validate_download_url(final_url, allow_local=allow_local)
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


def _download_to_file_with_sha256(
    url: str,
    dest: Path,
    *,
    allow_local: bool,
    timeout: float,
    max_bytes: int,
    headers: dict[str, str],
) -> str:
    _validate_download_url(url, allow_local=allow_local)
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
                        f"Update bundle exceeds maximum size ({max_bytes} bytes)"
                    )
                hasher.update(chunk)
                out.write(chunk)
        return hasher.hexdigest()

    req = urllib.request.Request(url, headers=headers)
    with _open_url(req, url=url, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url:
            _validate_download_url(final_url, allow_local=allow_local)
        total = 0
        with dest.open("wb") as out:
            while chunk := resp.read(65536):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(
                        f"Update bundle exceeds maximum size ({max_bytes} bytes)"
                    )
                hasher.update(chunk)
                out.write(chunk)
    return hasher.hexdigest()


def check_for_update(
    root: Path,
    *,
    current_version: str,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Query the latest GitHub Release (or test override) and evaluate runtime eligibility."""
    runtime = inspect_runtime(root)
    last_result = read_last_update_status(root)
    override = _manifest_override_url()
    manifest_url = override or DEFAULT_RELEASE_API
    allow_local = bool(override)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"VideoReDoc/{current_version or '0.0.0'}",
    }

    try:
        raw = _fetch_bytes(
            manifest_url,
            allow_local=allow_local,
            timeout=timeout,
            max_bytes=MAX_JSON_BYTES,
            headers=headers,
        )
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise TypeError("Invalid release metadata payload")
        tag_name = str(payload.get("tag_name") or "").strip()
        if not tag_name:
            raise ValueError("Release metadata is missing tag_name")
        parsed_latest = parse_version(tag_name)
        latest_version = parsed_latest.normalized
        assets = payload.get("assets")
        bundle_url = ""
        bundle_name = ""
        checksums_url = ""
        expected_bundle = f"videoredoc-v{latest_version}-bundle.tar.gz"
        if isinstance(assets, list):
            for asset in assets:
                if not isinstance(asset, dict):
                    continue
                name = str(asset.get("name") or "").strip()
                dl_url = str(asset.get("browser_download_url") or "").strip()
                if not name or not dl_url:
                    continue
                if name == expected_bundle or (
                    not bundle_url and name.endswith("-bundle.tar.gz")
                ):
                    bundle_name = name
                    bundle_url = dl_url
                elif name == "SHA256SUMS.txt":
                    checksums_url = dl_url

        if bundle_url:
            _validate_download_url(bundle_url, allow_local=allow_local)
        if checksums_url:
            _validate_download_url(checksums_url, allow_local=allow_local)

        is_prerelease = (
            bool(payload.get("prerelease")) or parsed_latest.prerelease is not None
        )
        newer = is_newer_version(
            latest_version,
            current_version,
            allow_prerelease=bool(override and is_prerelease),
        )
        has_assets = bool(bundle_url and checksums_url)
        block_reason = runtime["block_reason"]
        if newer and not has_assets and block_reason is None:
            block_reason = "no_bundle_asset"

        return {
            "checked": True,
            "checked_at": int(time.time()),
            "current_version": current_version,
            "latest_version": latest_version,
            "tag_name": tag_name,
            "update_available": newer and has_assets,
            "newer_release_exists": newer,
            "release_notes": str(payload.get("body") or "").strip()[:8000],
            "published_at": str(payload.get("published_at") or "").strip() or None,
            "html_url": str(payload.get("html_url") or "").strip() or None,
            "bundle_name": bundle_name or None,
            "bundle_url": bundle_url or None,
            "checksums_url": checksums_url or None,
            "install_mode": runtime["install_mode"],
            "can_apply": bool(runtime["can_apply"] and has_assets),
            "block_reason": block_reason,
            "branch": runtime["branch"],
            "last_result": last_result,
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and manifest_url.rstrip("/").endswith("/releases/latest"):
            return {
                "checked": True,
                "checked_at": int(time.time()),
                "current_version": current_version,
                "latest_version": current_version,
                "tag_name": f"v{current_version}" if current_version else None,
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
                "last_result": last_result,
                "error": None,
            }
        return {
            "checked": True,
            "checked_at": int(time.time()),
            "current_version": current_version,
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
            "last_result": last_result,
            "error": f"GitHub API HTTP {exc.code}",
        }
    except (
        OSError,
        ValueError,
        TypeError,
        urllib.error.URLError,
        json.JSONDecodeError,
    ) as exc:
        return {
            "checked": True,
            "checked_at": int(time.time()),
            "current_version": current_version,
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
            "last_result": last_result,
            "error": str(exc),
        }


def _parse_checksum_for(checksums_text: str, filename: str) -> str:
    for line in checksums_text.splitlines():
        match = _SHA256_LINE_RE.match(line.strip())
        if not match:
            continue
        listed = Path(match.group("name")).name
        if listed == filename:
            return match.group("digest").lower()
    raise ValueError(f"SHA256SUMS.txt does not contain a checksum for {filename}")


def resolve_base_python() -> Path:
    """Resolve the underlying Python 3.14 interpreter outside .venv so .venv can be swapped safely."""
    base_bin = Path(sys.base_prefix) / "bin"
    candidates = [
        base_bin / f"python{sys.version_info.major}.{sys.version_info.minor}",
        base_bin / "python3",
        base_bin / "python",
        Path(sys.executable),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return Path(sys.executable)


def _prune_stale_staging(staging_root: Path) -> None:
    if not staging_root.is_dir():
        return
    cutoff = time.time() - 3600
    for entry in staging_root.iterdir():
        if not entry.name.startswith("run-"):
            continue
        with suppress(OSError):
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)


def stage_verified_bundle(
    root: Path,
    release_info: dict[str, Any],
    *,
    timeout: float = 30.0,
) -> StagedUpdate:
    """Download, SHA-256 verify, and safely unpack the release bundle before stopping the server."""
    resolved = root.resolve()
    allow_local = bool(_manifest_override_url())
    target_version = parse_version(
        str(release_info.get("latest_version") or "")
    ).normalized
    bundle_url = str(release_info.get("bundle_url") or "").strip()
    checksums_url = str(release_info.get("checksums_url") or "").strip()
    bundle_name = str(
        release_info.get("bundle_name") or f"videoredoc-v{target_version}-bundle.tar.gz"
    ).strip()
    if not bundle_url or not checksums_url:
        raise ValueError(
            "Release does not provide both bundle and SHA256SUMS.txt assets"
        )

    headers = {
        "User-Agent": f"VideoReDoc/{release_info.get('current_version') or '0.0.0'}"
    }
    staging_root = resolved / "logs/update-staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    _prune_stale_staging(staging_root)
    staging_dir = staging_root / f"run-{int(time.time() * 1000)}-{os.getpid()}"
    staging_dir.mkdir(parents=True, exist_ok=False)

    try:
        checksum_bytes = _fetch_bytes(
            checksums_url,
            allow_local=allow_local,
            timeout=timeout,
            max_bytes=MAX_CHECKSUM_BYTES,
            headers=headers,
        )
        expected_sha = _parse_checksum_for(checksum_bytes.decode("utf-8"), bundle_name)

        bundle_file = staging_dir / bundle_name
        actual_sha = _download_to_file_with_sha256(
            bundle_url,
            bundle_file,
            allow_local=allow_local,
            timeout=timeout,
            max_bytes=MAX_BUNDLE_BYTES,
            headers=headers,
        )
        if actual_sha.lower() != expected_sha.lower():
            raise ValueError(
                f"SHA-256 checksum mismatch for {bundle_name} (expected {expected_sha}, got {actual_sha})"
            )

        payload_dir = staging_dir / "payload"
        payload_dir.mkdir(parents=True, exist_ok=True)
        with tarfile.open(bundle_file, mode="r:gz") as tar:
            tar.extractall(path=payload_dir, filter="data")

        # Support optional single top-level wrapper folder if present.
        if not (payload_dir / "pyproject.toml").is_file():
            children = [p for p in payload_dir.iterdir() if p.is_dir()]
            if len(children) == 1 and (children[0] / "pyproject.toml").is_file():
                payload_dir = children[0]

        pyproject = payload_dir / "pyproject.toml"
        if not pyproject.is_file():
            raise ValueError("Extracted update bundle is missing pyproject.toml")
        meta = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project", {})
        if meta.get("name") != "videoredoc":
            raise ValueError("Extracted update bundle is not a VideoReDoc package")
        extracted_ver = parse_version(str(meta.get("version") or "")).normalized
        if extracted_ver != target_version:
            raise ValueError(
                f"Bundle version mismatch: expected {target_version}, found {extracted_ver}"
            )
        if not (payload_dir / "web/dist/index.html").is_file():
            raise ValueError(
                "Extracted update bundle is missing prebuilt web/dist/index.html"
            )

        runner_dir = staging_dir / "runner"
        runner_dir.mkdir(parents=True, exist_ok=True)
        for helper in ("apply_update.py", "install_guard.py"):
            payload_helper = payload_dir / "scripts" / helper
            src_helper = (
                payload_helper
                if payload_helper.is_file()
                else resolved / "scripts" / helper
            )
            if not src_helper.is_file():
                raise FileNotFoundError(
                    f"Required updater helper missing: {src_helper}"
                )
            shutil.copy2(src_helper, runner_dir / helper)

        return StagedUpdate(
            staging_dir=staging_dir,
            payload_dir=payload_dir,
            runner_script=runner_dir / "apply_update.py",
            target_version=target_version,
            install_mode=str(release_info.get("install_mode") or "release_bundle"),
        )
    except BaseException:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def spawn_detached_updater(
    staged: StagedUpdate,
    *,
    root: Path,
    server_pid: int,
    port: int,
    from_version: str,
    state_dir: Path,
    verify_python: Path | None = None,
    restart_cmd: list[str] | None = None,
) -> subprocess.Popen[bytes]:
    """Launch apply_update.py in an independent session using the base Python interpreter."""
    resolved = root.resolve()
    log_path = resolved / "logs/gui-update.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        str(resolve_base_python()),
        str(staged.runner_script),
        "--root",
        str(resolved),
        "--payload",
        str(staged.payload_dir),
        "--staging",
        str(staged.staging_dir),
        "--server-pid",
        str(server_pid),
        "--port",
        str(port),
        "--from-version",
        from_version,
        "--target-version",
        staged.target_version,
        "--install-mode",
        staged.install_mode,
        "--state-dir",
        str(state_dir.resolve()),
    ]
    effective_verify_python = verify_python
    if (
        effective_verify_python is None
        and not (resolved / ".venv/bin/python").is_file()
    ):
        effective_verify_python = Path(sys.executable)
    if effective_verify_python is not None:
        cmd.extend(["--verify-python", str(effective_verify_python)])

    env_restart = os.environ.get("VIDEOKNOW_UPDATE_RESTART_CMD_JSON", "").strip()
    if restart_cmd is not None:
        cmd.extend(["--restart-cmd-json", json.dumps(restart_cmd)])
    elif env_restart:
        cmd.extend(["--restart-cmd-json", env_restart])

    launcher_pid = os.getppid()
    if (
        sys.platform == "darwin"
        and (resolved / ".videoredoc-install").is_file()
        and launcher_pid > 1
    ):
        cmd.extend(["--launcher-pid", str(launcher_pid)])

    with log_path.open("ab") as log_file:
        return subprocess.Popen(  # nosec B603
            cmd,
            cwd=str(resolved),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            start_new_session=True,
            close_fds=True,
        )


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VideoReDoc release bundle utilities")
    sub = parser.add_subparsers(dest="command", required=True)
    pack = sub.add_parser(
        "pack", help="Build videoredoc-v<version>-bundle.tar.gz and SHA256SUMS.txt"
    )
    pack.add_argument("--source", type=Path, default=Path.cwd())
    pack.add_argument("--out", type=Path, required=True)
    pack.add_argument("--version", type=str, default=None)
    args = parser.parse_args(argv)
    if args.command == "pack":
        bundle, checksums = build_release_bundle(
            args.source, args.out, version=args.version
        )
        print(f"Built {bundle}")
        print(f"Wrote {checksums}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli_main())
