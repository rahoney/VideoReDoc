#!/usr/bin/env python3
"""Build one-click Windows (.cmd) and macOS (.dmg) release installers for VideoReDoc.

Stdlib-only (Python 3.11+) so GitHub Actions macOS and Linux runners can invoke it directly.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess  # nosec B404
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS_INSTALLER_NAME = "Install-VideoReDoc-Windows.cmd"
MACOS_INSTALLER_NAME = "VideoReDoc-macOS-arm64.dmg"
MACOS_VOLNAME = "VideoReDoc Installer"

_SHA256_LINE_RE = re.compile(r"^(?P<digest>[0-9a-fA-F]{64})\s+\*?(?P<name>.+?)\s*$")
_VERSION_RE = re.compile(r"^[vV]?(?P<ver>\d+(?:\.\d+){1,3}(?:-[0-9A-Za-z.-]+)?)$")

_WINDOWS_CMD_HEADER = """@echo off
setlocal
title VideoReDoc Installer
set "VRD_SELF=%~f0"
set "PS_EXE=%SystemRoot%\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
if not exist "%PS_EXE%" set "PS_EXE=powershell.exe"
"%PS_EXE%" -NoProfile -ExecutionPolicy Bypass -Command "$lines = [System.IO.File]::ReadAllLines($env:VRD_SELF, [System.Text.Encoding]::UTF8); $s = [Array]::IndexOf($lines, '# === VRD_POWERSHELL_START ==='); $e = [Array]::IndexOf($lines, '# === VRD_WSL_BOOTSTRAP_SH ==='); if ($s -lt 0 -or $e -le $s) { throw 'Installer payload is damaged.' }; $code = ($lines[($s + 1)..($e - 1)] -join [Environment]::NewLine); Invoke-Expression $code"
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo [VideoReDoc] Installation did not finish ^(exit code %EXIT_CODE%^).
    pause
)
exit /b %EXIT_CODE%
# === VRD_POWERSHELL_START ===
"""

_WINDOWS_POWERSHELL_BODY = r"""$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  VideoReDoc One-Click Installer (Windows / WSL2)" -ForegroundColor Cyan
Write-Host "  VideoReDoc 원클릭 설치 프로그램 (Windows / WSL2)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

if (-not [Environment]::Is64BitOperatingSystem) {
    Write-Host "[Error] 64-bit Windows 10/11 is required." -ForegroundColor Red
    exit 1
}

$wslExe = Join-Path $env:SystemRoot "System32\wsl.exe"

function Get-UsableDistros {
    if (-not (Test-Path -LiteralPath $wslExe)) { return @() }
    try {
        $raw = & $wslExe -l -q 2>$null
        if ($LASTEXITCODE -ne 0) { return @() }
    } catch {
        return @()
    }
    $list = @()
    foreach ($line in @($raw)) {
        $clean = ([string]$line -replace "`0", "").Trim()
        if (-not $clean) { continue }
        if ($clean -match "^docker-desktop(-data)?$") { continue }
        $list += $clean
    }
    return $list
}

function Select-TargetDistro($distros) {
    foreach ($d in $distros) {
        if ($d -match "^Ubuntu") { return $d }
    }
    return $distros[0]
}

$distros = @(Get-UsableDistros)
if ($distros.Count -eq 0) {
    Write-Host "[안내] VideoReDoc 실행을 위해 Windows WSL2 (Ubuntu) 환경이 필요합니다." -ForegroundColor Yellow
    Write-Host "[Info] VideoReDoc requires Windows Subsystem for Linux (WSL2 + Ubuntu)." -ForegroundColor Yellow
    $answer = Read-Host "지금 WSL2 + Ubuntu를 자동으로 설치할까요? / Install WSL2 + Ubuntu now? [Y/n]"
    if ($answer -and $answer.Trim().ToLower() -notin @("y", "yes")) {
        Write-Host "설치를 취소했습니다. (Installation cancelled.)"
        exit 1
    }
    if (-not (Test-Path -LiteralPath $wslExe)) {
        Write-Host "[Error] wsl.exe를 찾을 수 없습니다. Windows 10 (2004+) 또는 Windows 11 최신 업데이트 후 다시 시도하세요." -ForegroundColor Red
        exit 1
    }
    Write-Host "==> 관리자 권한으로 WSL2 + Ubuntu 설치를 시작합니다..." -ForegroundColor Cyan
    Start-Process -FilePath $wslExe -ArgumentList "--install", "-d", "Ubuntu" -Verb RunAs -Wait
    $distros = @(Get-UsableDistros)
    if ($distros.Count -eq 0) {
        Write-Host ""
        Write-Host "[다음 단계 / Next Steps]" -ForegroundColor Green
        Write-Host "  1. Windows 재부팅 안내가 나왔다면 PC를 재시작해 주세요."
        Write-Host "  2. 재시작 후 열리는 Ubuntu 창에서 사용자 이름과 비밀번호를 1회 설정하세요."
        Write-Host "  3. 설정이 끝나면 이 파일(Install-VideoReDoc-Windows.cmd)을 다시 더블클릭하세요."
        Write-Host ""
        Read-Host "Enter 키를 누르면 닫힙니다 (Press Enter to close)"
        exit 0
    }
}

$targetDistro = Select-TargetDistro $distros
Write-Host "==> 선택된 WSL 환경 (Selected WSL distro): $targetDistro" -ForegroundColor Green

# Verify that the Ubuntu/Linux distro completed initial user setup.
$probeOut = & $wslExe -d $targetDistro -- bash -c "echo VRD_WSL_READY" 2>$null
$probeClean = (([string]($probeOut -join "`n")) -replace "`0", "").Trim()
if ($LASTEXITCODE -ne 0 -or $probeClean -ne "VRD_WSL_READY") {
    Write-Host ""
    Write-Host "[안내] '$targetDistro' 초기 사용자 설정이 아직 끝나지 않았습니다." -ForegroundColor Yellow
    Write-Host "시작 메뉴에서 '$targetDistro'를 한 번 열어 Linux 계정 생성을 마친 뒤 이 설치 파일을 다시 실행해 주세요." -ForegroundColor Yellow
    exit 1
}

$allLines = [System.IO.File]::ReadAllLines($env:VRD_SELF, [System.Text.Encoding]::UTF8)
$bootIdx = [Array]::IndexOf($allLines, "# === VRD_WSL_BOOTSTRAP_SH ===")
if ($bootIdx -lt 0) {
    Write-Host "[Error] Embedded WSL bootstrap script is missing." -ForegroundColor Red
    exit 1
}
$bashScript = ($allLines[($bootIdx + 1)..($allLines.Length - 1)] -join "`n") + "`n"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$bashBytes = $utf8NoBom.GetBytes($bashScript)

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $wslExe
$psi.Arguments = "-d `"$targetDistro`" -- bash -c `"cat > /tmp/videoredoc-bootstrap.sh && chmod 700 /tmp/videoredoc-bootstrap.sh`""
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$proc = [System.Diagnostics.Process]::Start($psi)
$proc.StandardInput.BaseStream.Write($bashBytes, 0, $bashBytes.Length)
$proc.StandardInput.Close()
$proc.WaitForExit()
if ($proc.ExitCode -ne 0) {
    Write-Host "[Error] WSL 내부로 설치 스크립트를 전달하지 못했습니다." -ForegroundColor Red
    exit $proc.ExitCode
}

Write-Host "==> WSL 내부 설치를 시작합니다. (sudo 비밀번호 입력이 1회 필요할 수 있습니다.)" -ForegroundColor Cyan
& $wslExe -d $targetDistro -- bash /tmp/videoredoc-bootstrap.sh
$bootExit = $LASTEXITCODE
& $wslExe -d $targetDistro -- rm -f /tmp/videoredoc-bootstrap.sh 2>$null | Out-Null
if ($bootExit -ne 0) {
    exit $bootExit
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  VideoReDoc 설치가 완료되었습니다! (Installation complete!)" -ForegroundColor Green
Write-Host "  바탕화면에 'VideoReDoc' 아이콘이 생성되었습니다." -ForegroundColor Green
Write-Host "  지금 바로 VideoReDoc을 실행합니다..." -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
& $wslExe -d $targetDistro -- bash -lc 'cd "$HOME/VideoReDoc" && bash scripts/open-gui.sh'
Write-Host ""
Read-Host "완료되었습니다. Enter 키를 누르면 이 창이 닫힙니다 (Press Enter to close)"
exit 0
# === VRD_WSL_BOOTSTRAP_SH ===
"""

_MACOS_HOW_TO_INSTALL = """============================================================
  VideoReDoc macOS (Apple Silicon) 설치 안내 / How to Install
============================================================

[한국어]
1. 이 폴더 안의 'Install VideoReDoc.command'를 더블클릭하세요.
2. macOS에서 '확인되지 않은 개발자' 보안 경고가 뜨면:
   - 경고 창에서 [완료] 또는 [취소]를 누릅니다.
   - [시스템 설정] -> [개인정보 보호 및 보안] -> 아래쪽 'Install VideoReDoc.command' 옆의 [확인 없이 열기]를 클릭합니다.
   (설치가 끝난 뒤 바탕화면에 생기는 'VideoReDoc.app'은 이후 경고 없이 바로 실행됩니다.)
3. 위 허용 과정 없이 터미널에서 바로 설치하려면 아래 한 줄을 복사해 붙여넣으세요:

   bash "/Volumes/VideoReDoc Installer/Install VideoReDoc.command"

4. 설치가 끝나면 바탕화면의 'VideoReDoc.app'을 더블클릭해 실행합니다.
   이후 업데이트는 웹 화면 오른쪽 상단의 업데이트 버튼 한 번으로 끝납니다.

------------------------------------------------------------

[English]
1. Double-click 'Install VideoReDoc.command' in this window.
2. If macOS displays an "unidentified developer" security alert:
   - Close the alert, then open System Settings -> Privacy & Security.
   - Scroll down and click "Open Anyway" next to 'Install VideoReDoc.command'.
   (Once installed, 'VideoReDoc.app' on your Desktop opens directly without warnings.)
3. Or run this one-line Terminal command directly without Gatekeeper prompts:

   bash "/Volumes/VideoReDoc Installer/Install VideoReDoc.command"

4. After installation finishes, launch 'VideoReDoc.app' from your Desktop.
   Future updates are applied in one click from the top-right update button.
"""


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def parse_checksum_for(checksums_text: str, filename: str) -> str:
    for line in checksums_text.splitlines():
        match = _SHA256_LINE_RE.match(line.strip())
        if match and Path(match.group("name")).name == filename:
            return match.group("digest").lower()
    raise ValueError(f"Checksum file does not contain an entry for {filename}")


def normalize_version(raw: str) -> str:
    match = _VERSION_RE.fullmatch(str(raw or "").strip())
    if not match:
        raise ValueError(f"Invalid version string: {raw!r}")
    return match.group("ver")


def build_windows_installer(
    out_dir: Path,
    *,
    bootstrap_script: Path | None = None,
) -> Path:
    """Generate the self-contained CRLF Windows one-click installer (.cmd)."""
    src = (bootstrap_script or (ROOT / "scripts/bootstrap-wsl.sh")).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"WSL bootstrap script not found: {src}")
    bash_body = (
        src.read_text(encoding="utf-8")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .rstrip("\n")
        + "\n"
    )

    combined_lf = (
        _WINDOWS_CMD_HEADER.replace("\r\n", "\n")
        + _WINDOWS_POWERSHELL_BODY.replace("\r\n", "\n")
        + bash_body
    )
    crlf_bytes = combined_lf.replace("\n", "\r\n").encode("utf-8")

    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / WINDOWS_INSTALLER_NAME
    dest.write_bytes(crlf_bytes)
    return dest


def stage_macos_dmg_tree(
    bundle_path: Path,
    checksums_path: Path,
    stage_dir: Path,
    *,
    command_script: Path | None = None,
) -> Path:
    """Prepare the clean macOS DMG source folder containing launcher, guide, and verified .payload/."""
    bundle = bundle_path.resolve()
    checksums = checksums_path.resolve()
    launcher_src = (command_script or (ROOT / "Install VideoReDoc.command")).resolve()
    for required in (bundle, checksums, launcher_src):
        if not required.is_file():
            raise FileNotFoundError(f"Required DMG input missing: {required}")

    expected_sha = parse_checksum_for(
        checksums.read_text(encoding="utf-8"), bundle.name
    )
    actual_sha = sha256_file(bundle)
    if actual_sha != expected_sha:
        raise ValueError(
            f"SHA-256 mismatch for {bundle.name}: expected {expected_sha}, got {actual_sha}"
        )

    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    launcher_dest = stage_dir / "Install VideoReDoc.command"
    launcher_text = (
        launcher_src.read_text(encoding="utf-8")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    launcher_dest.write_text(launcher_text, encoding="utf-8", newline="\n")
    launcher_dest.chmod(0o755)

    guide_dest = stage_dir / "HOW-TO-INSTALL.txt"
    guide_dest.write_text(_MACOS_HOW_TO_INSTALL, encoding="utf-8", newline="\n")

    payload_dir = stage_dir / ".payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(bundle, payload_dir / bundle.name)
    (payload_dir / "SHA256SUMS.txt").write_text(
        f"{actual_sha}  {bundle.name}\n", encoding="utf-8", newline="\n"
    )
    return stage_dir


def build_macos_dmg(
    bundle_path: Path,
    checksums_path: Path,
    out_dir: Path,
    *,
    version: str,
    command_script: Path | None = None,
) -> Path:
    """Build VideoReDoc-macOS-arm64.dmg using macOS hdiutil."""
    normalize_version(version)
    hdiutil = shutil.which("hdiutil")
    if not hdiutil:
        raise RuntimeError(
            "hdiutil is required to build .dmg images (run on macOS or use --stage-only)"
        )

    out_dir.mkdir(parents=True, exist_ok=True)
    dmg_path = out_dir / MACOS_INSTALLER_NAME
    with tempfile.TemporaryDirectory(prefix="vrd-dmg-stage-") as tmp:
        stage_dir = stage_macos_dmg_tree(
            bundle_path,
            checksums_path,
            Path(tmp) / "dmg-root",
            command_script=command_script,
        )
        subprocess.run(  # nosec B603
            [
                hdiutil,
                "create",
                "-volname",
                MACOS_VOLNAME,
                "-srcfolder",
                str(stage_dir),
                "-ov",
                "-format",
                "UDZO",
                str(dmg_path),
            ],
            check=True,
        )
    return dmg_path


def update_checksums_file(out_dir: Path, checksums_path: Path | None = None) -> Path:
    """Write deterministic SHA256SUMS.txt covering every release artifact in out_dir."""
    target_dir = out_dir.resolve()
    sums_path = (checksums_path or (target_dir / "SHA256SUMS.txt")).resolve()
    entries: list[str] = []
    for item in sorted(target_dir.iterdir(), key=lambda p: p.name):
        if (
            not item.is_file()
            or item.resolve() == sums_path
            or item.name.startswith(".")
        ):
            continue
        entries.append(f"{sha256_file(item)}  {item.name}")
    sums_path.write_text(
        "\n".join(entries) + ("\n" if entries else ""), encoding="utf-8"
    )
    return sums_path


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build VideoReDoc Windows (.cmd) and macOS (.dmg) installers"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    win = sub.add_parser("windows", help="Generate Install-VideoReDoc-Windows.cmd")
    win.add_argument("--out", type=Path, required=True)
    win.add_argument("--bootstrap", type=Path, default=None)
    win.add_argument("--update-checksums", action="store_true")

    dmg = sub.add_parser("dmg", help="Stage or build VideoReDoc macOS .dmg installer")
    dmg.add_argument("--bundle", type=Path, required=True)
    dmg.add_argument("--checksums", type=Path, required=True)
    dmg.add_argument("--out", type=Path, required=True)
    dmg.add_argument("--version", type=str, required=True)
    dmg.add_argument("--stage-only", type=Path, default=None)
    dmg.add_argument("--update-checksums", action="store_true")

    sums = sub.add_parser(
        "checksums", help="Regenerate SHA256SUMS.txt for a release folder"
    )
    sums.add_argument("--dir", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "windows":
        path = build_windows_installer(args.out, bootstrap_script=args.bootstrap)
        print(f"Built {path}")
        if args.update_checksums:
            sums_file = update_checksums_file(args.out)
            print(f"Updated {sums_file}")
        return 0

    if args.command == "dmg":
        if args.stage_only is not None:
            staged = stage_macos_dmg_tree(args.bundle, args.checksums, args.stage_only)
            print(f"Staged {staged}")
            return 0
        dmg_file = build_macos_dmg(
            args.bundle, args.checksums, args.out, version=args.version
        )
        print(f"Built {dmg_file}")
        if args.update_checksums:
            sums_file = update_checksums_file(args.out)
            print(f"Updated {sums_file}")
        return 0

    if args.command == "checksums":
        sums_file = update_checksums_file(args.dir)
        print(f"Updated {sums_file}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(_cli_main())
