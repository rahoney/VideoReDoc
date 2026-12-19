#!/usr/bin/env bash
# Internal Linux/WSL2 steps. Enter via scripts/install.sh.
set -euo pipefail
PYTHON_BIN=$1
SKIP_ASSETS=$2
NO_SHORTCUT=$3
CLI_COUNT=$4
CHECK_ONLY=$5

info() { printf '\n==> %s\n' "$1"; }
warn() { printf 'Warning: %s\n' "$1" >&2; }
fail() { printf 'Error: %s\n' "$1" >&2; exit 1; }

python=.venv/bin/python
if [[ -L .venv || ( -e .venv && ! -f .venv/pyvenv.cfg ) ]]; then
    fail "Expected a local virtual environment in .venv. Preserve or move the existing path before installing."
fi
if [[ -x "$python" ]]; then
    "$python" -I -c 'import sys; sys.exit(sys.version_info[:2] != (3, 14) or sys.prefix == sys.base_prefix)' ||
        fail "The existing .venv must use Python 3.14."
fi
if [[ ! -x "$python" ]] || ! "$python" -I -m pip --version >/dev/null 2>&1; then
    "$PYTHON_BIN" -I -c 'import ensurepip, venv; ensurepip.version()' ||
        fail "Install Python 3.14 with venv and ensurepip support."
    if [[ "$CHECK_ONLY" == 0 ]]; then
        "$PYTHON_BIN" -m venv .venv
    fi
fi
if [[ "$CHECK_ONLY" == 1 ]]; then
    info "Prerequisite check complete."
    exit 0
fi

info "Installing VideoReDoc in .venv (Python 3.14)"
if "$python" -m pip show qwen-tts >/dev/null 2>&1; then
    fail "qwen-tts conflicts with qwen-tts-compat. Move the existing .venv aside and reinstall."
fi
"$python" -m pip install --upgrade pip
bash scripts/install-deps.sh "$((1 - SKIP_ASSETS))" "$python" -m pip install
"$python" -m pip install --no-deps -e .
"$python" -m pip check

if [[ "$SKIP_ASSETS" == 0 ]]; then
    info "Checking latest safe YouTube download engine (yt-dlp)"
    "$python" -m videoknow.ytdlp ensure-safe
    info "Downloading and verifying local AI assets"
    "$python" scripts/setup_assets.py
    info "Downloading and checking the Qwen3-TTS voice model"
    "$python" videoknow/tts_worker.py --install-torch
else
    # Installing the base requirements can put the CPU ONNX package back on top of GPU OCR.
    if "$python" -m pip show onnxruntime-gpu >/dev/null 2>&1; then
        "$python" scripts/setup_assets.py --skip-vlm --skip-llama --skip-stt --skip-ocr
    fi
    info "Skipping local AI assets and speech setup (--skip-assets)"
fi

info "Building local web workspace & document reader"
npm ci --prefix web --no-audit --no-fund
if [[ -f release-manifest.json && -s web/dist/index.html ]]; then
    touch web/dist/index.html
else
    npm run build --prefix web
fi

# WSL2: Create Windows Desktop shortcut pointing to wsl.exe (no UNC security warning)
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
if [[ $CLI_COUNT -eq 0 ]]; then
    echo "Note: For full document synthesis, sign in to one of: codex, claude, or agy."
    echo "      You can still run local extraction offline via --prepare-only."
fi
