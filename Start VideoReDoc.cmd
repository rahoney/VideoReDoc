@echo off
setlocal DisableDelayedExpansion
title VideoReDoc
set "project=%~dp0"
set "browser_option="
if /i "%~1"=="--no-browser" set "browser_option=--no-browser"

for /f "tokens=1,2,* delims=\" %%A in ("%project%") do (
    if /i "%%A"=="wsl.localhost" goto wsl_path
    if /i "%%A"=="wsl$" goto wsl_path
)

wsl.exe --cd "%project%." --exec bash -l scripts/open-gui.sh %browser_option%
goto finish

:wsl_path
for /f "tokens=1,2,* delims=\" %%A in ("%project%") do (
    set "distro=%%B"
    set "linux_dir=%%C"
)
set "linux_dir=/%linux_dir:\=/%"
wsl.exe --distribution %distro% --cd "%linux_dir%" --exec bash -l scripts/open-gui.sh %browser_option%

:finish
set "exit_code=%errorlevel%"
if not "%exit_code%"=="0" pause
exit /b %exit_code%
