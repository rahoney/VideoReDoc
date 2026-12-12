#!/bin/bash
# Apple Silicon installer. Compatible with macOS system Bash 3.2.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
check=0
shortcut=1
assets=1
for arg in "$@"; do
    case "$arg" in
        --check) check=1 ;;
        --no-shortcut) shortcut=0 ;;
        --skip-assets) assets=0 ;;
        --with-audio) : ;;  # Compatibility with older installers
        --help|-h) echo 'bash scripts/install-macos.sh [--check] [--skip-assets] [--no-shortcut]'; exit ;;
        *) echo "지원하지 않는 옵션: $arg" >&2; exit 2 ;;
    esac
done

[[ "$(uname -sm)" == 'Darwin arm64' ]] || { echo 'Apple Silicon의 기본 터미널에서 실행하세요.'; exit 1; }
xcrun --find swiftc >/dev/null || { echo 'xcode-select --install 후 다시 실행하세요.'; exit 1; }

# Finder does not generally inherit the Node version selected in a shell.
if [[ -s "${NVM_DIR:-$HOME/.nvm}/nvm.sh" ]] && ! command -v codex >/dev/null; then
    set +u
    source "${NVM_DIR:-$HOME/.nvm}/nvm.sh" --no-use
    nvm use --silent default || true
    set -u
fi
need() {
    if command -v "$1" >/dev/null; then return; fi
    if [[ $check == 1 ]] || ! command -v brew >/dev/null; then
        echo "필요한 명령: $1. Homebrew 설치 후 brew install $2" >&2
        exit 1
    fi
    brew install "$2"
    command -v "$1" >/dev/null
}
need uv uv
need node node
need npm node
need ffmpeg ffmpeg
need ffprobe ffmpeg
node -e 'const [v,m]=process.versions.node.split(".").map(Number);process.exit((v===20&&m>=19)||(v===22&&m>=12)||v>22?0:1)' || {
    echo 'Node.js 20.19 또는 22.12 이상이 필요합니다.'; exit 1;
}
ffmpeg -version >/dev/null
ffprobe -version >/dev/null
encoders=$(ffmpeg -hide_banner -encoders)
[[ "$encoders" == *libwebp* ]] || { echo 'libwebp 인코더가 포함된 FFmpeg를 설치하세요.'; exit 1; }
[[ "$encoders" == *libmp3lame* ]] || { echo 'libmp3lame 인코더가 포함된 FFmpeg를 설치하세요.'; exit 1; }
if [[ $check == 1 ]]; then
    echo "도구 확인 완료 · $(node -v) · $(uv --version)"
    exit 0
fi

if [[ $shortcut == 1 ]]; then
    export VRD_INSTALL_SOURCE="$PWD"
    runtime="$HOME/Library/Application Support/VideoReDoc"
    uv run --no-project --managed-python --python 3.14 scripts/macos/stage.py "$runtime" "$assets"
    cd "$runtime"
fi
echo 'Python 3.14 및 VideoReDoc 설치'
if [[ ! -x .venv/bin/python ]]; then
    uv venv --python 3.14 --managed-python .venv
fi
.venv/bin/python -c 'import sys,platform; sys.exit(0 if sys.version_info[:2] == (3,14) and platform.machine()=="arm64" else "기존 .venv가 Python 3.14 arm64 환경인지 확인하세요.")'
uv pip install --python .venv/bin/python -r requirements.txt -e .
uv pip check --python .venv/bin/python
.venv/bin/python -c 'import ctranslate2 as c; print("Whisper:", "MPS" if c.get_mps_device_count() else "CPU")'
if [[ $assets == 1 ]]; then
    .venv/bin/python scripts/setup_assets.py
    .venv/bin/python -c 'from videoknow.paths import DEFAULT_ASSETS, llama_directory; import subprocess; subprocess.run([llama_directory(DEFAULT_ASSETS)/"llama-server","--list-devices"],check=True)'
    echo '로컬 음성 설치 및 Metal 확인 (Qwen3-TTS)'
    .venv/bin/python scripts/macos/install_audio.py
fi
echo '웹 화면 빌드'
npm ci --prefix web --no-audit --no-fund
npm run build --prefix web
if [[ $shortcut == 1 ]]; then
    .venv/bin/python scripts/macos/build_app.py
    echo '바탕화면의 VideoReDoc을 더블클릭하세요. 상단 VRD 메뉴에서 종료할 수 있습니다.'
fi
