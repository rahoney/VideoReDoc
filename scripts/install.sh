#!/usr/bin/env bash
set -euo pipefail

# VideoReDoc one-command installer for Linux / WSL2 (x86_64)
# Usage:
#   ./scripts/install.sh                # Full install (.venv, vrd CLI, local AI assets, web UI, WSL shortcut)
#   ./scripts/install.sh --with-audio   # Also install local TTS (.venv-tts + Qwen3-TTS) for Audio Overview
#   ./scripts/install.sh --check        # Check prerequisites only (no changes)
#   ./scripts/install.sh --skip-assets  # Skip downloading ~6.4 GB local AI assets (and TTS weights)
#   ./scripts/install.sh --no-shortcut  # Skip creating the Windows Desktop shortcut on WSL2
#   ./scripts/install.sh --python PATH  # Use a specific Python 3.14+ executable

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
ROOT="$(pwd -P)"

CHECK_ONLY=0
SKIP_ASSETS=0
WITH_AUDIO=0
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
            WITH_AUDIO=1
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

# 1. Resolve Python 3.14+
info "Checking prerequisites"
if [[ -z "$PYTHON_BIN" ]]; then
    if command -v python3.14 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3.14)"
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="$(command -v python3)"
    else
        fail "Python 3.14+ is required but was not found on PATH."
    fi
fi

"$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 14) else 1)' \
    || fail "Python 3.14+ is required (found: $("$PYTHON_BIN" --version 2>&1)). Pass --python /path/to/python3.14 if installed elsewhere."
printf '  [OK] Python:  %s (%s)\n' "$("$PYTHON_BIN" --version 2>&1)" "$PYTHON_BIN"

# 2. Check FFmpeg / ffprobe + WebP encoder
command -v ffmpeg >/dev/null 2>&1 || fail "ffmpeg is required on PATH."
command -v ffprobe >/dev/null 2>&1 || fail "ffprobe is required on PATH."
ffmpeg_encoders="$(ffmpeg -hide_banner -encoders 2>/dev/null || true)"
if [[ "$ffmpeg_encoders" != *libwebp* ]]; then
    warn "ffmpeg does not report the libwebp encoder; WebP frame extraction may fail."
fi
if [[ "$WITH_AUDIO" -eq 1 && "$ffmpeg_encoders" != *libmp3lame* ]]; then
    warn "ffmpeg does not report the libmp3lame encoder; MP3 audio overview encoding may fail."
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

# 6. Check optional Audio Overview TTS runtime prerequisites (--with-audio)
if [[ "$WITH_AUDIO" -eq 1 ]]; then
    if [[ -x .venv-tts/bin/python ]]; then
        printf '  [OK] Audio:   Existing .venv-tts (%s)\n' "$(.venv-tts/bin/python --version 2>&1)"
    elif command -v python3.12 >/dev/null 2>&1; then
        printf '  [OK] Audio:   %s (%s)\n' "$(python3.12 --version 2>&1)" "$(command -v python3.12)"
    elif command -v uv >/dev/null 2>&1; then
        printf '  [OK] Audio:   uv will provision Python 3.12 for .venv-tts (%s)\n' "$(uv --version 2>&1)"
    else
        fail "--with-audio requires Python 3.12 (python3.12 on PATH) or uv to create .venv-tts."
    fi
fi

if [[ "$CHECK_ONLY" -eq 1 ]]; then
    info "Prerequisite check complete."
    exit 0
fi

# Step 1: Python virtual environment + dependencies + vrd / videoredoc CLI
info "Setting up Python virtual environment (.venv) and CLI commands"
if [[ ! -x .venv/bin/python ]]; then
    "$PYTHON_BIN" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install --no-deps -e .
.venv/bin/python -m pip check

# Step 2: Local AI models (screen reading, library search), RapidOCR, llama-server, Whisper (~6.4 GB)
if [[ "$SKIP_ASSETS" -eq 0 ]]; then
    info "Downloading and verifying local AI assets (~6.4 GB)"
    .venv/bin/python scripts/setup_assets.py
else
    info "Skipping local AI asset download (--skip-assets)"
fi

# Step 3: Build local web workspace & document reader
info "Building local web workspace & document reader"
npm ci --prefix web
npm run build --prefix web

# Step 4 (optional): Local TTS environment (.venv-tts) & Qwen3-TTS model for Audio Overview
if [[ "$WITH_AUDIO" -eq 1 ]]; then
    info "Setting up local TTS environment (.venv-tts) for Audio Overview"
    if [[ ! -x .venv-tts/bin/python ]]; then
        if command -v python3.12 >/dev/null 2>&1 && python3.12 -m venv .venv-tts 2>/dev/null; then
            :
        elif command -v uv >/dev/null 2>&1; then
            rm -rf .venv-tts
            uv venv --python 3.12 --seed .venv-tts
        else
            fail "Could not create .venv-tts. Install python3.12-venv or uv, then re-run with --with-audio."
        fi
    fi
    .venv-tts/bin/python -m pip install --upgrade pip
    .venv-tts/bin/python -m pip install torch torchaudio qwen-tts soundfile
    .venv-tts/bin/python -c 'import torch, qwen_tts, soundfile'
    if [[ "$SKIP_ASSETS" -eq 0 ]]; then
        info "Downloading Qwen3-TTS model weights (Qwen/Qwen3-TTS-12Hz-0.6B-Base, voice cloning)"
        .venv-tts/bin/python -c 'from huggingface_hub import snapshot_download; snapshot_download("Qwen/Qwen3-TTS-12Hz-0.6B-Base")'
    else
        info "Skipping Qwen3-TTS model download (--skip-assets)"
    fi
fi

# Step 5 (WSL2): Create Windows Desktop shortcut pointing to wsl.exe (no UNC security warning)
if [[ "$NO_SHORTCUT" -eq 0 ]] && command -v powershell.exe >/dev/null 2>&1 && command -v wslpath >/dev/null 2>&1; then
    info "Creating Windows Desktop shortcut (VideoReDoc)"
    if ! bash scripts/create-shortcut.sh; then
        warn "Could not create Windows Desktop shortcut; you can re-run ./scripts/create-shortcut.sh later."
    fi
fi

info "VideoReDoc installation complete!"
cat <<'EOF'

Next steps:
  1. Web GUI (Windows / WSL): Double-click the "VideoReDoc" Desktop icon (or "Start VideoReDoc.cmd")
  2. Web GUI (Terminal):      source .venv/bin/activate && vrd gui
  3. CLI Quick Start:         source .venv/bin/activate && vrd "lecture.mp4" --out library/sample

EOF
if [[ ${#found_clis[@]} -eq 0 ]]; then
    echo "Note: For full document synthesis, sign in to one of: codex, claude, or agy."
    echo "      You can still run local extraction offline via --prepare-only."
fi
