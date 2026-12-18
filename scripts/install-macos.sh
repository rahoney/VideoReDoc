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
if ! xcrun --find swiftc >/dev/null 2>&1; then
    if [[ $check == 0 ]]; then
        xcode-select --install 2>/dev/null || true
        echo 'Xcode 명령줄 도구 설치 창이 열렸습니다. 설치 완료 후 다시 실행하세요.' >&2
    else
        echo 'xcode-select --install 후 다시 실행하세요.' >&2
    fi
    exit 1
fi

# Finder does not generally inherit the Node version selected in a shell.
if [[ -s "${NVM_DIR:-$HOME/.nvm}/nvm.sh" ]] && ! command -v codex >/dev/null; then
    set +u
    source "${NVM_DIR:-$HOME/.nvm}/nvm.sh" --no-use
    nvm use --silent default || true
    set -u
fi
need() {
    if command -v "$1" >/dev/null; then return; fi
    if [[ $check == 1 ]]; then
        echo "필요한 명령: $1. Homebrew 설치 후 brew install $2" >&2
        exit 1
    fi
    if ! command -v brew >/dev/null; then
        if [[ -t 0 ]]; then
            echo 'Homebrew가 설치되어 있지 않아 자동 설치를 시작합니다.'
            /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
            export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
        fi
        if ! command -v brew >/dev/null; then
            echo "필요한 명령: $1. Homebrew 설치 후 brew install $2" >&2
            exit 1
        fi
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

runtime="$PWD"
if [[ $shortcut == 1 ]]; then
    export VRD_INSTALL_SOURCE="$PWD"
    runtime="$HOME/Library/Application Support/VideoReDoc"
fi
uv run --no-project --managed-python --python 3.14 scripts/macos/stage.py "$runtime" "$assets" "$shortcut"
if [[ $shortcut == 1 ]]; then
    echo '바탕화면의 VideoReDoc을 더블클릭하세요. 상단 VRD 메뉴에서 종료할 수 있습니다.'
fi
