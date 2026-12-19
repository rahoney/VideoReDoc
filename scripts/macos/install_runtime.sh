#!/bin/bash
# Run inside the locked runtime. stage.py owns rollback and launcher publication.
set -euo pipefail
assets=$1
echo 'Python 3.14 및 VideoReDoc 설치'
if [[ ! -x .venv/bin/python ]]; then
    uv venv --python 3.14 --managed-python .venv
fi
.venv/bin/python -c 'import sys,platform; sys.exit(0 if sys.version_info[:2] == (3,14) and platform.machine()=="arm64" else "기존 .venv가 Python 3.14 arm64 환경인지 확인하세요.")'
bash scripts/install-deps.sh "$assets" uv pip install --python .venv/bin/python -e .
uv pip check --python .venv/bin/python
.venv/bin/python -c 'import ctranslate2 as c; print("Whisper:", "MPS" if c.get_mps_device_count() else "CPU")'
if [[ $assets == 1 ]]; then
    .venv/bin/python -m videoknow.ytdlp ensure-safe
    .venv/bin/python scripts/setup_assets.py
    .venv/bin/python -c 'from videoknow.paths import DEFAULT_ASSETS, llama_directory; import subprocess; subprocess.run([llama_directory(DEFAULT_ASSETS)/"llama-server","--list-devices"],check=True)'
    echo '로컬 음성 설치 및 Metal 확인 (Qwen3-TTS)'
    .venv/bin/python scripts/macos/install_audio.py
fi
echo '웹 화면 빌드'
npm ci --prefix web --no-audit --no-fund
if [[ -f release-manifest.json && -s web/dist/index.html ]]; then
    touch web/dist/index.html
else
    npm run build --prefix web
fi
test -s web/dist/index.html
.venv/bin/python -c 'import videoknow.gui.server, videoknow.gui.jobs, videoknow.audio'
