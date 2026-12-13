#!/bin/bash
# Both pip and uv accept requirements on stdin. Keep a single version list.
set -euo pipefail
assets=$1
shift
if [[ "$assets" == 1 ]]; then
    "$@" -r requirements.txt
else
    sed '/^# \[speech\]$/,$d' requirements.txt | "$@" -r /dev/stdin
fi
