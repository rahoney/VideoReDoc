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

# A venv contains absolute paths. Install into the inactive path, never move a
# working venv, and commit the selection with a single directory entry change.
active=.venv-tts
alternate=.venv-tts-alt
if [[ -f .venv-tts-alt-active ]]; then
    active=.venv-tts-alt
    alternate=.venv-tts
fi

# An interrupted venv/ensurepip can leave an executable Python without a usable pip.
tts_venv_valid() {
    [[ -x "$1/bin/python" && -f "$1/pyvenv.cfg" ]] &&
        "$1/bin/python" -I -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix)' &&
        "$1/bin/python" -I -m pip --version >/dev/null 2>&1
}

keep_incomplete_tts() {
    if [[ -e "$1" ]]; then
        local backup
        backup=$(mktemp -d .venv-tts.incomplete.XXXXXXXX)
        mv -- "$1" "$backup/environment"
        warn "Preserved incomplete speech environment in $backup/environment"
    fi
}

if [[ "$SKIP_ASSETS" -eq 0 ]]; then
    if [[ -L "$active" || -L "$alternate" || -L .venv-tts-alt-active || -d .venv-tts-alt-active ]]; then
        fail "Refusing to modify linked speech environments. Use VIDEOREDOC_TTS_PYTHON for a custom environment."
    fi
    if [[ "$CHECK_ONLY" -eq 1 && ( -e "$active" || -f .venv-tts-alt-active ) ]] &&
        { ! tts_venv_valid "$active" || [[ -e "$active/.installing" ]]; }; then
        fail "Incomplete $active. Re-run bash scripts/install.sh with Python 3.12 venv support or uv."
    fi
    voice=$active
    if tts_venv_valid "$active"; then
        printf '  [OK] Audio:   Existing %s (%s)\n' "$active" "$("$active/bin/python" --version 2>&1)"
        if [[ ! -e "$active/.installing" ]]; then
            voice=$alternate
        fi
    elif command -v python3.12 >/dev/null 2>&1; then
        printf '  [OK] Audio:   %s (%s)\n' "$(python3.12 --version 2>&1)" "$(command -v python3.12)"
    elif command -v uv >/dev/null 2>&1; then
        printf '  [OK] Audio:   uv will provision Python 3.12 for .venv-tts (%s)\n' "$(uv --version 2>&1)"
    else
        fail "Local audio requires Python 3.12 (python3.12 on PATH) or uv to create .venv-tts."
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

# Step 4: Local TTS environment (.venv-tts) & Qwen3-TTS model for Audio Overview
if [[ "$SKIP_ASSETS" -eq 0 ]]; then
    info "Setting up local TTS environment ($voice) for Audio Overview"
    if ! tts_venv_valid "$voice"; then
        keep_incomplete_tts "$voice"
        if [[ "$voice" != "$active" ]]; then
            creator="$active/bin/python"
        else
            creator=python3.12
        fi
        if command -v "$creator" >/dev/null 2>&1 && "$creator" -m venv "$voice" && tts_venv_valid "$voice"; then
            :
        elif command -v uv >/dev/null 2>&1; then
            keep_incomplete_tts "$voice"
            uv venv --python 3.12 --seed "$voice"
        else
            fail "Could not create $voice. Install python3.12-venv or uv, then re-run the installer."
        fi
        tts_venv_valid "$voice" || fail "Python 3.12 with pip is required in $voice."
    fi
    touch "$voice/.installing"
    python="$voice/bin/python"
    "$python" -m pip install --upgrade pip
    "$python" -m pip install torch torchaudio qwen-tts soundfile
    "$python" -m pip check
    "$python" -I -c 'import torch, torchaudio, qwen_tts, soundfile'
    info "Downloading Qwen3-TTS model weights (Qwen/Qwen3-TTS-12Hz-0.6B-Base, voice cloning)"
    "$python" -I -c 'from huggingface_hub import snapshot_download; snapshot_download("Qwen/Qwen3-TTS-12Hz-0.6B-Base")'
    mv -f "$voice/.installing" "$voice/.ready"
    if [[ "$voice" == .venv-tts-alt ]]; then
        touch .venv-tts-alt-active
    elif [[ -f .venv-tts-alt-active ]]; then
        unlink .venv-tts-alt-active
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
if [[ $CLI_COUNT -eq 0 ]]; then
    echo "Note: For full document synthesis, sign in to one of: codex, claude, or agy."
    echo "      You can still run local extraction offline via --prepare-only."
fi
