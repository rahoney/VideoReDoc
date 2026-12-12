#!/usr/bin/env bash
set -euo pipefail

# Create or remove a Windows Desktop shortcut (VideoReDoc.lnk) under WSL2.
# Points directly to C:\Windows\System32\wsl.exe so Windows shows no UNC security warning.
# Usage:
#   ./scripts/create-shortcut.sh           # Create/update Desktop\VideoReDoc.lnk
#   ./scripts/create-shortcut.sh --remove  # Remove shortcut and cached local icon

ACTION="create"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --remove)
            ACTION="remove"
            shift
            ;;
        -h|--help)
            sed -n '4,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Unknown option: $1 (use --help for usage)" >&2
            exit 2
            ;;
    esac
done

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
PROJECT="$(pwd -P)"

POWERSHELL_BIN="$(command -v powershell.exe || true)"
WSLPATH_BIN="$(command -v wslpath || true)"
if [[ -z "$POWERSHELL_BIN" || -z "$WSLPATH_BIN" ]]; then
    printf 'WSL/Windows environment not detected; skipping Windows Desktop shortcut.\n'
    exit 0
fi

ICON_SRC=""
if [[ -f "$PROJECT/assets/videoredoc.ico" ]]; then
    ICON_SRC="$("$WSLPATH_BIN" -w "$PROJECT/assets/videoredoc.ico")"
fi

PS_SCRIPT="$(cat <<'EOF'
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "VideoReDoc.lnk"
$iconDir = Join-Path $env:LOCALAPPDATA "VideoReDoc"
$iconDst = Join-Path $iconDir "videoredoc.ico"

if ($env:VRD_ACTION -eq "remove") {
    if (Test-Path -LiteralPath $lnkPath) { Remove-Item -LiteralPath $lnkPath -Force }
    if (Test-Path -LiteralPath $iconDst) { Remove-Item -LiteralPath $iconDst -Force }
    if ((Test-Path -LiteralPath $iconDir) -and -not (Get-ChildItem -LiteralPath $iconDir -Force)) {
        Remove-Item -LiteralPath $iconDir -Force
    }
    Write-Output "Removed: $lnkPath"
    exit 0
}

$iconLocation = ""
if ($env:VRD_ICON_SRC -and (Test-Path -LiteralPath $env:VRD_ICON_SRC)) {
    New-Item -ItemType Directory -Path $iconDir -Force | Out-Null
    Copy-Item -LiteralPath $env:VRD_ICON_SRC -Destination $iconDst -Force
    $iconLocation = "$iconDst,0"
}

$wslExe = Join-Path $env:SystemRoot "System32\wsl.exe"
$argParts = @()
if ($env:VRD_DISTRO) {
    $argParts += "--distribution"
    $argParts += $env:VRD_DISTRO
}
$argParts += "--cd"
$argParts += ('"' + $env:VRD_PROJECT.Replace('"', '\"') + '"')
$argParts += "--exec"
$argParts += "bash"
$argParts += "-l"
$argParts += "scripts/open-gui.sh"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnkPath)
$shortcut.TargetPath = $wslExe
$shortcut.Arguments = ($argParts -join " ")
$shortcut.WorkingDirectory = $env:USERPROFILE
$shortcut.Description = "VideoReDoc - Local Video Knowledge Workspace"
$shortcut.WindowStyle = 1
if ($iconLocation) {
    $shortcut.IconLocation = $iconLocation
}
$shortcut.Save()
Write-Output "Created: $lnkPath"
EOF
)"

PS_ENCODED="$(printf '%s' "$PS_SCRIPT" | iconv -f UTF-8 -t UTF-16LE | base64 -w0)"

(
    cd -- "$(dirname -- "$POWERSHELL_BIN")"
    VRD_ACTION="$ACTION" \
    VRD_DISTRO="${WSL_DISTRO_NAME:-}" \
    VRD_PROJECT="$PROJECT" \
    VRD_ICON_SRC="$ICON_SRC" \
    WSLENV="${WSLENV:+${WSLENV}:}VRD_ACTION:VRD_DISTRO:VRD_PROJECT:VRD_ICON_SRC" \
    "$POWERSHELL_BIN" -NoProfile -NonInteractive -InputFormat None -OutputFormat Text -ExecutionPolicy Bypass -EncodedCommand "$PS_ENCODED" </dev/null
)
