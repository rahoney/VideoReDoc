#!/bin/bash
set -eu
cd -- "$(dirname -- "$0")"
if ! /bin/bash scripts/install-macos.sh "$@"; then
    echo "설치 실패 · 위 메시지를 확인한 후 다시 실행해 주세요."
    if [[ -t 0 ]]; then read -r -p "Enter 키로 닫기" || true; fi
    exit 1
fi
