#!/bin/bash
# VideoReDoc macOS one-click installer launcher.
# Works inside a mounted .dmg (.payload/), a source/bundle folder, or standalone.
set -euo pipefail

HERE="$(cd -- "$(dirname -- "$0")" && pwd -P)"
STAGE=""
cleanup() {
    if [[ -n "$STAGE" && -d "$STAGE" ]]; then
        rm -rf "$STAGE"
    fi
}
trap cleanup EXIT

fail_and_pause() {
    echo ""
    echo "설치 실패 · 위 메시지를 확인한 후 다시 실행해 주세요." >&2
    echo "Installation failed. Review the message above and try again." >&2
    if [[ -t 0 ]]; then
        read -r -p "Enter 키로 닫기 (Press Enter to close) " || true
    fi
    exit 1
}

verify_and_extract_bundle() {
    local bundle_file="$1"
    local checksums_file="$2"
    local dest_dir="$3"
    local py_bin=""
    if command -v python3 >/dev/null 2>&1; then
        py_bin="$(command -v python3)"
    elif [[ -x /usr/bin/python3 ]]; then
        py_bin="/usr/bin/python3"
    fi

    if [[ -n "$py_bin" ]]; then
        "$py_bin" - "$bundle_file" "$checksums_file" "$dest_dir" <<'PYEOF'
import hashlib
import inspect
import os
import re
import sys
import tarfile
from pathlib import Path

bundle_path = Path(sys.argv[1]).resolve()
checksums_path = Path(sys.argv[2]).resolve()
dest_dir = Path(sys.argv[3]).resolve()

line_re = re.compile(r"^([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
expected = None
for raw in checksums_path.read_text(encoding="utf-8").splitlines():
    m = line_re.match(raw.strip())
    if m and Path(m.group(2)).name == bundle_path.name:
        expected = m.group(1).lower()
        break
if not expected:
    raise SystemExit(f"SHA256SUMS.txt does not list {bundle_path.name}")

h = hashlib.sha256()
with bundle_path.open("rb") as fh:
    while True:
        chunk = fh.read(65536)
        if not chunk:
            break
        h.update(chunk)
actual = h.hexdigest().lower()
if actual != expected:
    raise SystemExit(f"SHA-256 mismatch for {bundle_path.name}: expected {expected}, got {actual}")

dest_dir.mkdir(parents=True, exist_ok=True)
with tarfile.open(bundle_path, mode="r:gz") as tar:
    members = tar.getmembers()
    for member in members:
        rel = Path(member.name)
        if rel.is_absolute() or ".." in rel.parts:
            raise SystemExit(f"Unsafe archive entry: {member.name}")
        target = (dest_dir / rel).resolve()
        if target != dest_dir and not str(target).startswith(str(dest_dir) + os.sep):
            raise SystemExit(f"Archive path escape: {member.name}")
        if member.issym() or member.islnk():
            link_target = Path(member.linkname)
            if link_target.is_absolute() or ".." in link_target.parts:
                raise SystemExit(f"Unsafe archive link: {member.name}")
    if "filter" in inspect.signature(tar.extractall).parameters:
        tar.extractall(path=dest_dir, filter="data")
    else:
        tar.extractall(path=dest_dir, members=members)
PYEOF
        return
    fi

    # Shell fallback when python3 is not installed yet (macOS built-in shasum + tar).
    local expected actual bname
    bname="$(basename -- "$bundle_file")"
    expected="$(awk -v name="$bname" '{ gsub(/^\*/, "", $2); n = split($2, a, "/"); if (a[n] == name) { print tolower($1); exit } }' "$checksums_file")"
    if [[ -z "$expected" ]]; then
        echo "Error: SHA256SUMS.txt does not list $bname" >&2
        return 1
    fi
    if command -v shasum >/dev/null 2>&1; then
        actual="$(shasum -a 256 "$bundle_file" | awk '{print tolower($1)}')"
    else
        actual="$(sha256sum "$bundle_file" | awk '{print tolower($1)}')"
    fi
    if [[ "$actual" != "$expected" ]]; then
        echo "Error: SHA-256 mismatch for $bname" >&2
        return 1
    fi
    if tar -tzf "$bundle_file" | grep -Eq '(^/|^\.\./|/\.\./|/\.\.$)'; then
        echo "Error: Unsafe archive path detected in $bname" >&2
        return 1
    fi
    mkdir -p "$dest_dir"
    tar -xzf "$bundle_file" -C "$dest_dir"
}

download_latest_release() {
    local out_dir="$1"
    local py_bin=""
    if command -v python3 >/dev/null 2>&1; then
        py_bin="$(command -v python3)"
    elif [[ -x /usr/bin/python3 ]]; then
        py_bin="/usr/bin/python3"
    else
        echo "Error: python3 is required to fetch the latest VideoReDoc release." >&2
        return 1
    fi

    "$py_bin" - "$out_dir" <<'PYEOF'
import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

out_dir = Path(sys.argv[1]).resolve()
out_dir.mkdir(parents=True, exist_ok=True)
override = os.environ.get("VRD_RELEASE_API_URL", "").strip()
api_url = override or "https://api.github.com/repos/rahoney/VideoReDoc/releases/latest"
allow_local = bool(override)
allowed_prod = {
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
allowed_local = {"127.0.0.1", "localhost"}


def check_url(url: str) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and (host in allowed_prod or (allow_local and host in allowed_local)):
        return
    if allow_local and parsed.scheme == "http" and host in allowed_local:
        return
    raise SystemExit(f"Disallowed release download URL: {url}")


def open_url(url: str, headers: dict):
    check_url(url)
    req = urllib.request.Request(url, headers=headers)
    host = (urlparse(url).hostname or "").lower()
    if host in allowed_local:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=30)
    return urllib.request.urlopen(req, timeout=30)


headers = {"Accept": "application/vnd.github+json", "User-Agent": "VideoReDoc-macOS-Installer"}
with open_url(api_url, headers) as resp:
    payload = json.loads(resp.read().decode("utf-8"))

bundle_url = ""
bundle_name = ""
checksums_url = ""
for asset in payload.get("assets") or []:
    name = str(asset.get("name") or "").strip()
    dl = str(asset.get("browser_download_url") or "").strip()
    if name.endswith("-bundle.tar.gz") and not bundle_url:
        bundle_name = name
        bundle_url = dl
    elif name == "SHA256SUMS.txt":
        checksums_url = dl

if not bundle_url or not checksums_url:
    raise SystemExit("Latest GitHub release is missing bundle or SHA256SUMS.txt")

for url, dest in ((checksums_url, out_dir / "SHA256SUMS.txt"), (bundle_url, out_dir / bundle_name)):
    with open_url(url, {"User-Agent": "VideoReDoc-macOS-Installer"}) as resp:
        final = resp.geturl()
        if final:
            check_url(final)
        with dest.open("wb") as fh:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                fh.write(chunk)
PYEOF
}

INSTALL_ROOT=""
if [[ -f "$HERE/scripts/install-macos.sh" ]]; then
    INSTALL_ROOT="$HERE"
elif [[ -d "$HERE/.payload" && -f "$HERE/.payload/SHA256SUMS.txt" ]]; then
    BUNDLE_FILE=""
    for candidate in "$HERE/.payload"/videoredoc-v*-bundle.tar.gz; do
        if [[ -f "$candidate" ]]; then
            BUNDLE_FILE="$candidate"
            break
        fi
    done
    if [[ -z "$BUNDLE_FILE" ]]; then
        echo "Error: Release bundle missing inside .payload/" >&2
        fail_and_pause
    fi
    STAGE="$(mktemp -d "${TMPDIR:-/tmp}/videoredoc-dmg.XXXXXX")"
    echo "==> VideoReDoc 설치 패키지 무결성 확인 중..."
    verify_and_extract_bundle "$BUNDLE_FILE" "$HERE/.payload/SHA256SUMS.txt" "$STAGE/bundle" || fail_and_pause
    INSTALL_ROOT="$STAGE/bundle"
else
    STAGE="$(mktemp -d "${TMPDIR:-/tmp}/videoredoc-dl.XXXXXX")"
    echo "==> 최신 VideoReDoc 릴리스 패키지 다운로드 중..."
    download_latest_release "$STAGE/download" || fail_and_pause
    BUNDLE_FILE=""
    for candidate in "$STAGE/download"/videoredoc-v*-bundle.tar.gz; do
        if [[ -f "$candidate" ]]; then
            BUNDLE_FILE="$candidate"
            break
        fi
    done
    if [[ -z "$BUNDLE_FILE" ]]; then
        echo "Error: Downloaded release bundle not found." >&2
        fail_and_pause
    fi
    verify_and_extract_bundle "$BUNDLE_FILE" "$STAGE/download/SHA256SUMS.txt" "$STAGE/bundle" || fail_and_pause
    INSTALL_ROOT="$STAGE/bundle"
fi

if ! (cd "$INSTALL_ROOT" && /bin/bash scripts/install-macos.sh "$@"); then
    fail_and_pause
fi

SHOULD_OPEN=1
for arg in "$@"; do
    case "$arg" in
        --check|--no-shortcut|--help|-h) SHOULD_OPEN=0 ;;
    esac
done
if [[ "$SHOULD_OPEN" -eq 1 && "$(uname -s)" == "Darwin" && -z "${VRD_NO_AUTO_OPEN:-}" && -d "$HOME/Desktop/VideoReDoc.app" ]]; then
    /usr/bin/open "$HOME/Desktop/VideoReDoc.app" || true
fi
