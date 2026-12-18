#!/usr/bin/env bash
# VideoReDoc one-click Linux / WSL2 bootstrapper.
# Provisions Python 3.14 (via uv), Node.js 22 LTS, and FFmpeg if missing,
# downloads and SHA-256 verifies the latest GitHub Release bundle into ~/VideoReDoc,
# and delegates installation to scripts/install.sh.
set -euo pipefail

export PATH="$HOME/.local/bin:$HOME/.local/share/videoredoc-tools/node/bin:$PATH"

INSTALL_DIR="${VRD_INSTALL_DIR:-$HOME/VideoReDoc}"
RELEASE_API_URL="${VRD_RELEASE_API_URL:-https://api.github.com/repos/rahoney/VideoReDoc/releases/latest}"
SKIP_PROVISION="${VRD_SKIP_SYSTEM_PROVISION:-0}"

info() { printf '\n==> %s\n' "$1"; }
warn() { printf 'Warning: %s\n' "$1" >&2; }
fail() { printf 'Error: %s\n' "$1" >&2; exit 1; }

if [[ "${VRD_ALLOW_MNT_INSTALL:-0}" != "1" && "$INSTALL_DIR" =~ ^/mnt/[a-zA-Z]/ ]]; then
    fail "Install directory must be on the Linux filesystem (not $INSTALL_DIR). Use ~/VideoReDoc."
fi

has_valid_node() {
    command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 || return 1
    node -e '
const [maj, min] = process.versions.node.split(".").map(Number);
const ok = (maj === 20 && min >= 19) || (maj === 22 && min >= 12) || maj > 22 || maj === 21;
process.exit(ok ? 0 : 1);
' >/dev/null 2>&1
}

has_valid_ffmpeg() {
    command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1 || return 1
    local enc
    enc="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
    [[ "$enc" == *libmp3lame* ]]
}

find_python314() {
    local candidate
    for candidate in "${VRD_PYTHON_BIN:-}" "$(command -v python3.14 2>/dev/null || true)" "$(command -v python3 2>/dev/null || true)"; do
        [[ -n "$candidate" && -x "$candidate" ]] || continue
        if "$candidate" -I -c 'import sys, ensurepip, venv; sys.exit(0 if sys.version_info[:2] == (3, 14) else 1)' >/dev/null 2>&1; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    if command -v uv >/dev/null 2>&1; then
        candidate="$(uv python find 3.14 2>/dev/null || true)"
        if [[ -n "$candidate" && -x "$candidate" ]] && "$candidate" -I -c 'import sys, ensurepip, venv; sys.exit(0 if sys.version_info[:2] == (3, 14) else 1)' >/dev/null 2>&1; then
            printf '%s\n' "$candidate"
            return 0
        fi
    fi
    return 1
}

install_local_node22() {
    local arch
    arch="$(uname -m)"
    if [[ "$arch" != "x86_64" && "$arch" != "amd64" ]]; then
        fail "Automatic Node.js 22 download supports Linux x86_64 only (found: $arch). Please install Node.js 22+ manually."
    fi
    info "Installing Node.js 22 LTS locally (SHA-256 verified, no sudo required)"
    local tmp_dir sums_file line expected tar_name tar_url actual tool_root
    tmp_dir="$(mktemp -d "${TMPDIR:-/tmp}/vrd-node.XXXXXX")"
    trap 'rm -rf "$tmp_dir"' RETURN
    sums_file="$tmp_dir/SHASUMS256.txt"
    curl -fsSL "https://nodejs.org/dist/latest-v22.x/SHASUMS256.txt" -o "$sums_file"
    line="$(grep -E 'node-v22\.[0-9]+\.[0-9]+-linux-x64\.tar\.xz$' "$sums_file" | head -n 1 || true)"
    [[ -n "$line" ]] || fail "Could not locate Linux x64 Node.js 22 LTS archive in SHASUMS256.txt."
    expected="$(awk '{print tolower($1)}' <<<"$line")"
    tar_name="$(awk '{print $2}' <<<"$line")"
    tar_url="https://nodejs.org/dist/latest-v22.x/$tar_name"
    curl -fsSL "$tar_url" -o "$tmp_dir/$tar_name"
    actual="$(sha256sum "$tmp_dir/$tar_name" | awk '{print tolower($1)}')"
    [[ "$actual" == "$expected" ]] || fail "SHA-256 mismatch for $tar_name (expected $expected, got $actual)."

    tool_root="$HOME/.local/share/videoredoc-tools"
    mkdir -p "$tool_root" "$HOME/.local/bin"
    rm -rf "$tool_root/node.new"
    mkdir -p "$tool_root/node.new"
    tar -xJf "$tmp_dir/$tar_name" -C "$tool_root/node.new" --strip-components=1
    rm -rf "$tool_root/node"
    mv "$tool_root/node.new" "$tool_root/node"
    ln -sf "$tool_root/node/bin/node" "$HOME/.local/bin/node"
    ln -sf "$tool_root/node/bin/npm" "$HOME/.local/bin/npm"
    ln -sf "$tool_root/node/bin/npx" "$HOME/.local/bin/npx"
    export PATH="$HOME/.local/bin:$tool_root/node/bin:$PATH"
}

if [[ "$SKIP_PROVISION" != "1" ]]; then
    info "Checking WSL / Linux system prerequisites"
    if ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1 || ! command -v xz >/dev/null 2>&1 || ! has_valid_ffmpeg; then
        if command -v apt-get >/dev/null 2>&1; then
            info "Installing required system tools (ffmpeg, curl, tar, xz-utils)"
            sudo apt-get update
            sudo apt-get install -y ca-certificates curl tar xz-utils ffmpeg
        else
            fail "Please install ffmpeg (with libwebp and libmp3lame), ffprobe, curl, tar, and xz first."
        fi
    fi

    nvm_script="${NVM_DIR:-$HOME/.nvm}/nvm.sh"
    if ! has_valid_node && [[ -s "$nvm_script" ]]; then
        set +u
        source "$nvm_script" --no-use || true
        nvm use --silent default || true
        set -u
    fi
    if ! has_valid_node; then
        install_local_node22
    fi
fi

PYTHON_BIN=""
if PYTHON_BIN="$(find_python314)"; then
    :
elif [[ "$SKIP_PROVISION" != "1" ]]; then
    info "Installing Python 3.14 via uv"
    if ! command -v uv >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
        export PATH="$HOME/.local/bin:$PATH"
    fi
    uv python install 3.14
    PYTHON_BIN="$(find_python314)" || fail "Python 3.14 installation via uv did not produce a usable interpreter."
else
    fail "Python 3.14 with venv and ensurepip is required (set VRD_PYTHON_BIN)."
fi

info "Downloading and verifying the latest VideoReDoc release bundle"
"$PYTHON_BIN" - "$INSTALL_DIR" "$RELEASE_API_URL" <<'PYEOF'
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlparse

install_dir = Path(sys.argv[1]).expanduser().resolve()
api_url = sys.argv[2].strip()
allow_local = bool(os.environ.get("VRD_RELEASE_API_URL", "").strip())

ALLOWED_PROD = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
ALLOWED_LOCAL = frozenset({"127.0.0.1", "localhost"})
SHA256_RE = re.compile(r"^(?P<digest>[0-9a-fA-F]{64})\s+\*?(?P<name>.+?)\s*$")
REPLACE_TARGETS = (
    "videoknow",
    "scripts",
    "schemas",
    "assets",
    "web/dist",
    "web/src",
    "web/scripts",
    "web/package.json",
    "web/package-lock.json",
    "web/index.html",
    "web/tsconfig.json",
    "web/vite.config.ts",
    "pyproject.toml",
    "requirements.txt",
    "README.md",
    "README.ko.md",
    "LICENSE",
    ".env.example",
    "Start VideoReDoc.cmd",
    "Install VideoReDoc.command",
    "release-manifest.json",
)


def validate_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (host in ALLOWED_PROD or (allow_local and host in ALLOWED_LOCAL)):
        return
    if allow_local and parsed.scheme == "http" and host in ALLOWED_LOCAL:
        return
    raise SystemExit(f"Disallowed release URL: {url}")


def open_url(url: str, headers: dict[str, str]):
    validate_url(url)
    req = urllib.request.Request(url, headers=headers)
    host = (urlparse(url).hostname or "").lower()
    if host in ALLOWED_LOCAL:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=30)
    return urllib.request.urlopen(req, timeout=30)


def fetch_bytes(url: str, headers: dict[str, str], max_bytes: int) -> bytes:
    with open_url(url, headers) as resp:
        final = resp.geturl()
        if final:
            validate_url(final)
        chunks = []
        total = 0
        while chunk := resp.read(65536):
            total += len(chunk)
            if total > max_bytes:
                raise SystemExit(f"Download exceeded {max_bytes} bytes")
            chunks.append(chunk)
        return b"".join(chunks)


def download_with_sha256(url: str, dest: Path, headers: dict[str, str], max_bytes: int) -> str:
    hasher = hashlib.sha256()
    with open_url(url, headers) as resp:
        final = resp.geturl()
        if final:
            validate_url(final)
        total = 0
        with dest.open("wb") as out:
            while chunk := resp.read(65536):
                total += len(chunk)
                if total > max_bytes:
                    raise SystemExit(f"Bundle exceeded {max_bytes} bytes")
                hasher.update(chunk)
                out.write(chunk)
    return hasher.hexdigest().lower()


def replace_path(src: Path, dest: Path) -> None:
    if dest.exists() or dest.is_symlink():
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    if src.is_dir():
        shutil.copytree(src, dest, symlinks=True)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def copy_missing_config(src_dir: Path, dst_dir: Path) -> None:
    if not src_dir.is_dir():
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    for src in src_dir.rglob("*"):
        if not src.is_file():
            continue
        dest = dst_dir / src.relative_to(src_dir)
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)


headers = {"Accept": "application/vnd.github+json", "User-Agent": "VideoReDoc-WSL-Bootstrap"}
manifest = json.loads(fetch_bytes(api_url, headers, 2 * 1024 * 1024).decode("utf-8"))
tag = str(manifest.get("tag_name") or "").strip()
bundle_url = ""
bundle_name = ""
checksums_url = ""
for asset in manifest.get("assets") or []:
    if not isinstance(asset, dict):
        continue
    name = str(asset.get("name") or "").strip()
    dl_url = str(asset.get("browser_download_url") or "").strip()
    if not name or not dl_url:
        continue
    if name.endswith("-bundle.tar.gz") and not bundle_url:
        bundle_name = name
        bundle_url = dl_url
    elif name == "SHA256SUMS.txt":
        checksums_url = dl_url

if not bundle_url or not checksums_url:
    raise SystemExit("Latest GitHub release is missing bundle or SHA256SUMS.txt")

dl_headers = {"User-Agent": "VideoReDoc-WSL-Bootstrap"}
checksums_text = fetch_bytes(checksums_url, dl_headers, 256 * 1024).decode("utf-8")
expected_sha = None
for line in checksums_text.splitlines():
    match = SHA256_RE.match(line.strip())
    if match and Path(match.group("name")).name == bundle_name:
        expected_sha = match.group("digest").lower()
        break
if not expected_sha:
    raise SystemExit(f"SHA256SUMS.txt does not contain an entry for {bundle_name}")

with tempfile.TemporaryDirectory(prefix="vrd-bootstrap-") as tmp:
    stage = Path(tmp)
    bundle_file = stage / bundle_name
    actual_sha = download_with_sha256(bundle_url, bundle_file, dl_headers, 200 * 1024 * 1024)
    if actual_sha != expected_sha:
        raise SystemExit(f"SHA-256 mismatch for {bundle_name}: expected {expected_sha}, got {actual_sha}")

    payload_dir = stage / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(bundle_file, mode="r:gz") as tar:
        tar.extractall(path=payload_dir, filter="data")

    if not (payload_dir / "pyproject.toml").is_file():
        children = [p for p in payload_dir.iterdir() if p.is_dir()]
        if len(children) == 1 and (children[0] / "pyproject.toml").is_file():
            payload_dir = children[0]
    if not (payload_dir / "pyproject.toml").is_file():
        raise SystemExit("Extracted release bundle is missing pyproject.toml")

    install_dir.mkdir(parents=True, exist_ok=True)
    lock_path = install_dir / "logs/gui-launch.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    # Hold the launch lock only while staging files; release before scripts/install.sh runs install_guard.py.
    with lock_path.open("a") as lock_fh:
        try:
            fcntl.flock(lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("VideoReDoc 서버가 실행 중입니다. 서버를 종료한 뒤 다시 설치하세요.") from None

        for rel in REPLACE_TARGETS:
            src = payload_dir / rel
            if src.exists():
                replace_path(src, install_dir / rel)
        copy_missing_config(payload_dir / "config", install_dir / "config")
        dist_index = install_dir / "web/dist/index.html"
        if dist_index.is_file():
            with suppress(OSError):
                os.utime(dist_index, None)

print(f"  [OK] Verified and staged VideoReDoc {tag or bundle_name} -> {install_dir}")
PYEOF

info "Running VideoReDoc installer in $INSTALL_DIR"
cd "$INSTALL_DIR"
bash scripts/install.sh --python "$PYTHON_BIN" "$@"
