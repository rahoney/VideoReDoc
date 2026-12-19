#!/usr/bin/env bash
set -euo pipefail

# VideoReDoc one-command installer for Linux / WSL2 (x86_64)
# Usage:
#   ./scripts/install.sh                # Full install (.venv, vrd CLI, YouTube engine, local AI assets, TTS, web UI, WSL shortcut)
#   ./scripts/install.sh --check        # Check prerequisites only (no changes)
#   ./scripts/install.sh --skip-assets  # Skip downloading ~6.4 GB local AI assets (and TTS weights)
#   ./scripts/install.sh --no-shortcut  # Skip creating the Windows Desktop shortcut on WSL2
#   ./scripts/install.sh --python PATH  # Use a specific Python 3.14 executable

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
ROOT="$(pwd -P)"

if [[ "$(uname -s)" == Darwin ]]; then
    exec /bin/bash scripts/install-macos.sh "$@"
fi

CHECK_ONLY=0
SKIP_ASSETS=0
NO_SHORTCUT=0
PYTHON_BIN=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --check)
            CHECK_ONLY=1
            shift
            ;;
        --skip-assets)
            SKIP_ASSETS=1
            shift
            ;;
        --with-audio)
            # Local TTS is now included by default.
            shift
            ;;
        --no-shortcut)
            NO_SHORTCUT=1
            shift
            ;;
        --python)
            if [[ $# -lt 2 ]]; then
                echo "Error: --python requires a path argument" >&2
                exit 2
            fi
            PYTHON_BIN="$2"
            shift 2
            ;;
        -h|--help)
            sed -n '4,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Unknown option: $1 (use --help for usage)" >&2
            exit 2
            ;;
    esac
done

info() { printf '\n==> %s\n' "$1"; }
warn() { printf 'Warning: %s\n' "$1" >&2; }
fail() { printf 'Error: %s\n' "$1" >&2; exit 1; }

# Warn if cloned on a Windows-mounted WSL drive
if [[ "$ROOT" =~ ^/mnt/[a-zA-Z]/ ]]; then
    warn "Repository is on a Windows-mounted drive ($ROOT)."
    warn "For much faster I/O and fewer permission/lock issues on WSL, clone under a Linux native path (e.g., ~/projects/VideoReDoc)."
fi

# 1. Resolve Python 3.14
info "Checking prerequisites"
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python3.14 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3.14)"
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3)"
    else
        fail "Python 3.14 is required but was not found on PATH."
    fi
fi

"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 14) else 1)' \
    || fail "Python 3.14 is required (found: $("$PYTHON_BIN" --version 2>&1)). Pass --python /path/to/python3.14 if installed elsewhere."
printf '  [OK] Python:  %s (%s)\n' "$("$PYTHON_BIN" --version 2>&1)" "$PYTHON_BIN"

# 2. Check FFmpeg / ffprobe + WebP encoder
command -v ffmpeg >/dev/null 2>&1 || fail "ffmpeg is required on PATH."
command -v ffprobe >/dev/null 2>&1 || fail "ffprobe is required on PATH."
ffmpeg_encoders="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
if [[ "$ffmpeg_encoders" != *libwebp* ]]; then
    warn "ffmpeg does not report the libwebp encoder; WebP frame extraction may fail."
fi
if [[ "$ffmpeg_encoders" != *libmp3lame* ]]; then
    fail "ffmpeg with libmp3lame is required for MP3 audio overviews."
fi
ffmpeg_line="$(ffmpeg -version 2>/dev/null || true)"
printf '  [OK] FFmpeg:  %s\n' "${ffmpeg_line%%$'\n'*}"

# 3. Check Node.js 20.19+ / 22.12+ and npm
command -v node >/dev/null 2>&1 || fail "Node.js 20.19+ (or 22.12+) is required on PATH."
command -v npm >/dev/null 2>&1 || fail "npm is required on PATH."
node -e '
const [maj, min] = process.versions.node.split(".").map(Number);
const ok = (maj === 20 && min >= 19) || (maj === 22 && min >= 12) || maj > 22 || maj === 21;
process.exit(ok ? 0 : 1);
' || fail "Node.js ^20.19.0 or >=22.12.0 is required (found: $(node -v))."
printf '  [OK] Node.js: %s (npm %s)\n' "$(node -v)" "$(npm -v)"

# 4. Detect NVIDIA GPU (informational; CPU fallback is supported)
if command -v nvidia-smi >/dev/null 2>&1 && gpu_list="$(nvidia-smi -L 2>/dev/null)" && [[ -n "$gpu_list" ]]; then
    printf '  [OK] GPU:     %s\n' "${gpu_list%%$'\n'*}"
else
    printf '  [--] GPU:     Not detected (CPU fallback will be used)\n'
fi

# 5. Detect available remote synthesis CLIs (informational)
found_clis=()
for cli in codex claude agy; do
    if command -v "$cli" >/dev/null 2>&1; then
        found_clis+=("$cli")
    fi
done
if [[ ${#found_clis[@]} -gt 0 ]]; then
    printf '  [OK] AI CLIs: %s\n' "${found_clis[*]}"
else
    printf '  [--] AI CLIs: None found (install/sign in to codex, claude, or agy for remote synthesis; --prepare-only works offline)\n'
fi

# Keep the worker and queue locked across every modifying step, including --skip-assets.
args=("$PYTHON_BIN" "$SKIP_ASSETS" "$NO_SHORTCUT" "${#found_clis[@]}" "$CHECK_ONLY")
if [[ "$CHECK_ONLY" -eq 1 ]]; then
    exec /bin/bash scripts/install-linux.sh "${args[@]}"
fi
exec "$PYTHON_BIN" scripts/install_guard.py "${args[@]}"
