#!/usr/bin/env bash
set -euo pipefail

# Keep the login environment without letting a logout script change the exit code.
if shopt -q login_shell; then
    exec bash "${BASH_SOURCE[0]}" "$@"
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
project=$(pwd -P)
port=${VIDEOKNOW_GUI_PORT:-8766}
url="http://localhost:$port"
export PATH="$HOME/.local/bin:$PATH"
if [[ -d "$HOME/.local/share/videoredoc-tools/node/bin" ]]; then
    export PATH="$HOME/.local/share/videoredoc-tools/node/bin:$PATH"
fi

ready() {
    local workspace
    workspace=$(curl -fsS --noproxy '*' --max-time 1 "http://127.0.0.1:$port/api/health" 2>/dev/null) || return 1
    [[ "$workspace" == "$project" ]]
}

open_browser() {
    printf 'VideoReDoc is ready at %s\n' "$url"
    if [[ ${1:-} == --no-browser || ${1:-} == --restart ]]; then
        return 0
    fi
    local windows_cmd
    if windows_cmd=$(command -v cmd.exe) && (
        cd -- "$(dirname -- "$windows_cmd")"
        "$windows_cmd" /d /c start "" "$url"
    ); then
        return 0
    fi
    printf 'Open the address above in your Windows browser.\n' >&2
    return 1
}

keep_wsl_open() {
    local powershell script encoded startup_signal launcher status attempt
    [[ -n ${WSL_DISTRO_NAME:-} ]] || return 1
    powershell=$(command -v powershell.exe) || return 1
    script=$(cat <<'EOF'
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$distro = $env:VRD_GUI_DISTRO
$serverPid = $env:VRD_GUI_PID
if ($distro -match '["\\]' -or $serverPid -notmatch '^[0-9]+$') { exit 1 }
if ($distro -match '\s') { $distro = '"' + $distro + '"' }

$info = New-Object System.Diagnostics.ProcessStartInfo
$info.FileName = Join-Path $env:SystemRoot 'System32\wsl.exe'
$info.Arguments = '--distribution ' + $distro + ' --exec /bin/sh -c "kill -0 ' + $serverPid +
    ' && command -v tail >/dev/null && echo ready && exec tail --pid=' + $serverPid + ' -f /dev/null"'
$info.UseShellExecute = $false
$info.CreateNoWindow = $true
$info.RedirectStandardInput = $true
$info.RedirectStandardOutput = $true
$info.RedirectStandardError = $true
$client = [System.Diagnostics.Process]::Start($info)
$client.StandardInput.Close()
$ready = $client.StandardOutput.ReadLineAsync()
if ($ready.Wait(5000) -and $ready.Result -eq 'ready' -and -not $client.HasExited) {
    [Console]::WriteLine('ready')
    exit 0
}
if ($ready.IsCompleted) { [Console]::Error.WriteLine('The background WSL client did not start.') }
else { [Console]::Error.WriteLine('Timed out waiting for the background WSL client.') }
if (-not $client.HasExited) {
    try { $client.Kill() } catch [System.ComponentModel.Win32Exception] {}
}
exit 1
EOF
)
    encoded=$(printf '%s' "$script" | iconv -f UTF-8 -t UTF-16LE | base64 -w0) || return 1
    startup_signal=$(mktemp) || return 1
    # WSL interop may wait for Windows descendants after PowerShell exits.
    # Read its explicit readiness signal rather than waiting for the wrapper.
    (
        cd -- "$(dirname -- "$powershell")"
        VRD_GUI_DISTRO="$WSL_DISTRO_NAME" VRD_GUI_PID="$1" \
        WSLENV="${WSLENV:+${WSLENV}:}VRD_GUI_DISTRO:VRD_GUI_PID" \
        exec "$powershell" -NoProfile -NonInteractive -EncodedCommand "$encoded"
    ) </dev/null >"$startup_signal" 9>&- &
    launcher=$!
    for ((attempt=0; attempt<20; attempt++)); do
        if IFS= read -r status <"$startup_signal" && [[ $status == ready || $status == $'ready\r' ]]; then
            rm -f -- "$startup_signal"
            return 0
        fi
        kill -0 "$launcher" 2>/dev/null || break
        sleep .5
    done
    rm -f -- "$startup_signal"
    return 1
}

show_startup_wait() {
    if (( SECONDS - last_startup_update >= 5 )); then
        printf 'Waiting for the VideoReDoc server (%d seconds elapsed).\n' "$((SECONDS - startup_started))"
        last_startup_update=$SECONDS
    fi
}

if [[ ${1:-} == --keep-alive-pid ]]; then
    [[ -n ${2:-} ]] || exit 2
    mkdir -p logs
    keep_wsl_open "$2" >>logs/gui-server.log 2>&1 || true
    exit 0
fi

if ready; then
    open_browser "$@" || true
    exit 0
fi

mkdir -p logs
exec 9>logs/gui-launch.lock
if ! flock -n 9; then
    printf 'Another window is starting the VideoReDoc server.\n'
    startup_started=$SECONDS
    last_startup_update=$startup_started
    for ((attempt=0; attempt<120; attempt++)); do
        if [[ -f library/gui/install.lock ]] && ! flock -sn library/gui/install.lock true; then
            printf 'Wait for the VideoReDoc installation to finish, then try again.\n' >&2
            exit 1
        fi
        if ready; then
            open_browser "$@" || true
            exit 0
        fi
        show_startup_wait
        sleep .5
    done
    printf 'Check the other window for the server startup status.\n' >&2
    exit 1
fi
if ready; then
    open_browser "$@" || true
    exit 0
fi
printf 'Checking the VideoReDoc environment...\n'

gui_cmd=()
if [[ -x .venv/bin/python ]]; then
    gui_cmd=(.venv/bin/python -m videoknow gui --port "$port")
    venv_extra_path="$(.venv/bin/python -I -c 'import os, sys; from pathlib import Path; dirs = [Path(sys.executable).parent, Path(sys.executable).resolve().parent, Path(sys.base_prefix) / "bin"]; print(os.pathsep.join(dict.fromkeys(str(d) for d in dirs if d.is_dir())))' 2>/dev/null || true)"
    if [[ -n "$venv_extra_path" ]]; then
        export PATH="$venv_extra_path:$PATH"
    fi
elif command -v micromamba >/dev/null && micromamba run -n vd python -c "" >/dev/null 2>&1; then
    gui_cmd=(micromamba run -n vd python -m videoknow gui --port "$port")
elif command -v vrd >/dev/null; then
    gui_cmd=(vrd gui --port "$port")
elif command -v python3 >/dev/null; then
    gui_cmd=(python3 -m videoknow gui --port "$port")
else
    printf 'Could not find a Python environment (.venv or micromamba vd).\n' >&2
    exit 1
fi
if { ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; } && [[ -d "$HOME/micromamba/envs/vd/bin" ]]; then
    export PATH="$PATH:$HOME/micromamba/envs/vd/bin"
fi

# Explorer launches a non-interactive shell, which can skip the user's NVM setup.
nvm_script="${NVM_DIR:-$HOME/.nvm}/nvm.sh"
if [[ -s "$nvm_script" ]] && { ! command -v codex >/dev/null || ! command -v node >/dev/null; }; then
    set +u
    if source "$nvm_script" --no-use; then
        nvm use --silent default || true
    fi
    set -u
fi

if [[ ! -f web/dist/index.html ]] || [[ -n $(find web/src web/index.html web/package.json web/package-lock.json web/vite.config.ts web/tsconfig.json -newer web/dist/index.html -print -quit) ]]; then
    printf 'Preparing the VideoReDoc web interface...\n'
    if [[ ! -f web/node_modules/.package-lock.json || web/package-lock.json -nt web/node_modules/.package-lock.json ]]; then
        npm ci --prefix web
    fi
    npm run build --prefix web
fi

# Keep logs/gui-server.log bounded across restarts so long-term usage never bloats disk space.
if [[ -f logs/gui-server.log ]] && (( $(wc -c < logs/gui-server.log) > 1048576 )); then
    tail -n 500 logs/gui-server.log > logs/gui-server.log.tmp && mv logs/gui-server.log.tmp logs/gui-server.log
fi
printf 'Starting the VideoReDoc server and checking AI connections...\n'
startup_started=$SECONDS
last_startup_update=$startup_started
setsid "${gui_cmd[@]}" </dev/null >>logs/gui-server.log 2>&1 9>&- &
server=$!
trap 'kill -TERM -- "-$server" 2>/dev/null || true' EXIT
trap 'exit 0' INT TERM

for ((attempt=0; attempt<120; attempt++)); do
    if ready; then
        if [[ ${1:-} == --restart ]]; then
            open_browser --no-browser || true
            keep_wsl_open "$server" >>logs/gui-server.log 2>&1 || true
            trap - EXIT
            exit 0
        fi
        if open_browser "$@" && [[ ${1:-} != --no-browser ]] && keep_wsl_open "$server" >>logs/gui-server.log 2>&1; then
            # The hidden Windows client now keeps WSL alive until the server exits.
            trap - EXIT
            exit 0
        fi
        printf 'Keep this window open while the server is running. Logs are in logs/gui-server.log.\n'
        wait "$server"
        exit
    fi
    if ! kill -0 "$server" 2>/dev/null; then
        break
    fi
    show_startup_wait
    sleep .5
done
printf 'Could not start the VideoReDoc server. See %s/logs/gui-server.log.\n' "$project" >&2
tail -n 12 logs/gui-server.log >&2
exit 1
