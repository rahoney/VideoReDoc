"""Detached, stdlib-only atomic updater for VideoReDoc.

Executed from a temporary staging directory using the base Python 3.14 interpreter
outside .venv so code, web/dist, scripts, and .venv can all be replaced or rolled back safely.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess  # nosec B404
import sys
import tempfile
import time
import tomllib
from contextlib import ExitStack, suppress
from pathlib import Path

# Load sibling install_guard.py copied alongside this runner script.
_RUNNER_DIR = Path(__file__).resolve().parent
if str(_RUNNER_DIR) not in sys.path:
    sys.path.insert(0, str(_RUNNER_DIR))

from install_guard import idle_queue, interrupt, lock_file, rollback_on_error, run_step

REPLACE_TARGETS = (
    "videoknow",
    "scripts",
    "schemas",
    "assets",
    "web/dist",
    "web/src",
    "web/scripts",
    "web/package.json",
    "web/package-lock.json",
    "web/index.html",
    "web/tsconfig.json",
    "web/vite.config.ts",
    "pyproject.toml",
    "requirements.txt",
    "README.md",
    "README.ko.md",
    "LICENSE",
    ".env.example",
    "Start VideoReDoc.cmd",
    "Install VideoReDoc.command",
)


def _log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[updater {stamp}] {message}", flush=True)


def _compute_deps_signature(root: Path) -> str:
    hasher = hashlib.sha256()
    for rel in ("requirements.txt", "scripts/install-deps.sh"):
        path = root / rel
        hasher.update(rel.encode("utf-8") + b"\0")
        if path.is_file():
            hasher.update(path.read_bytes())
        hasher.update(b"\0")
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        project = data.get("project", {})
        dep_spec = {
            "build-system": data.get("build-system", {}),
            "requires-python": project.get("requires-python", ""),
            "dependencies": project.get("dependencies", []),
            "scripts": project.get("scripts", {}),
        }
        hasher.update(json.dumps(dep_spec, sort_keys=True).encode("utf-8"))
    return hasher.hexdigest()


def _read_export_directory(config_path: Path) -> str | None:
    if not config_path.is_file():
        return None
    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        export = data.get("export", {})
        value = export.get("directory") if isinstance(export, dict) else None
        return value if isinstance(value, str) and value.strip() else None
    except OSError, tomllib.TOMLDecodeError:
        return None


def _restore_export_directory(config_path: Path, directory: str) -> None:
    if not config_path.is_file():
        return
    original = config_path.read_text(encoding="utf-8")
    export = re.search(r"(?m)^\s*\[export\][ \t]*(?:#[^\n]*)?$", original)
    if export is None:
        return
    next_table = re.search(r"(?m)^[ \t]*\[", original[export.end() :])
    end = export.end() + next_table.start() if next_table else len(original)
    section = original[export.end() : end]
    line = re.compile(
        r"""(?m)^([ \t]*directory[ \t]*=[ \t]*)(?:"(?:[^"\\\n]|\\.)*"|'[^'\n]*')([ \t]*(?:#[^\n]*)?)$"""
    )
    replacement = json.dumps(directory, ensure_ascii=False)
    new_section, count = line.subn(
        lambda m: m.group(1) + replacement + m.group(2), section
    )
    if count == 1:
        _atomic_write_text(
            config_path, original[: export.end()] + new_section + original[end:]
        )


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        tmp_path.replace(path)
    except BaseException:
        with suppress(OSError):
            tmp_path.unlink()
        raise


def _write_status(
    root: Path,
    *,
    state: str,
    from_version: str,
    target_version: str,
    error: str | None = None,
) -> None:
    payload = {
        "state": state,
        "from_version": from_version,
        "target_version": target_version,
        "error": error,
        "log_path": "logs/gui-update.log",
        "finished_at": int(time.time()),
        "dismissed": False,
    }
    _atomic_write_text(
        root / "logs/update-status.json",
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    )


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    proc_status = Path(f"/proc/{pid}/status")
    if proc_status.is_file():
        try:
            for line in proc_status.read_text(
                encoding="utf-8", errors="ignore"
            ).splitlines():
                if line.startswith("State:"):
                    state = line.split(":", 1)[1].strip()[:1]
                    return state not in {"Z", "X"}
        except OSError:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_for_exit(pid: int, timeout: float = 20.0) -> None:
    if pid <= 1:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.1)
    raise TimeoutError(f"Timed out waiting for process {pid} to exit")


def _keep_wsl_alive(root: Path) -> None:
    if not os.environ.get("WSL_DISTRO_NAME"):
        return
    open_gui = root / "scripts/open-gui.sh"
    if not open_gui.is_file():
        return
    with suppress(OSError, subprocess.SubprocessError):
        subprocess.run(  # nosec B603
            ["/bin/bash", str(open_gui), "--keep-alive-pid", str(os.getpid())],
            cwd=str(root),
            check=False,
            timeout=12,
        )


def _acquire_locks_with_retry(
    stack: ExitStack,
    *,
    launch_lock: Path,
    queue_dir: Path,
    timeout: float = 12.0,
) -> None:
    deadline = time.monotonic() + timeout
    while True:
        attempt_stack = ExitStack()
        try:
            lock_file(
                attempt_stack,
                launch_lock,
                "실행 창과 서버를 닫은 뒤 다시 업데이트하세요.",
            )
            attempt_stack.enter_context(idle_queue(queue_dir))
            stack.push(attempt_stack.pop_all())
            return
        except SystemExit as exc:
            attempt_stack.close()
            if time.monotonic() >= deadline:
                raise RuntimeError(str(exc)) from None
            time.sleep(0.2)
        except BaseException:
            attempt_stack.close()
            raise


def _sync_git_tag_if_clean(root: Path, target_version: str) -> None:
    git_bin = shutil.which("git")
    if not git_bin or not (root / ".git").exists():
        return
    if os.environ.get("VIDEOKNOW_ALLOW_DEV_UPDATE") == "1":
        return
    tag = f"v{target_version}"
    fetch = subprocess.run(  # nosec B603
        [git_bin, "-C", str(root), "fetch", "--tags", "--force", "origin"],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    if fetch.returncode != 0:
        _log(
            f"git fetch skipped ({fetch.stderr.strip() or fetch.returncode}); applying verified bundle files"
        )
        return
    check_tag = subprocess.run(  # nosec B603
        [
            git_bin,
            "-C",
            str(root),
            "rev-parse",
            "--verify",
            f"refs/tags/{tag}^{{commit}}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )
    if check_tag.returncode != 0:
        _log(f"git tag {tag} not found locally; applying verified bundle files")
        return
    subprocess.run(  # nosec B603
        [git_bin, "-C", str(root), "reset", "--hard", f"refs/tags/{tag}"],
        check=True,
        timeout=15,
    )


def _replace_path(src: Path, dest: Path) -> None:
    if dest.exists() or dest.is_symlink():
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        else:
            dest.unlink()
    if src.is_dir():
        shutil.copytree(src, dest, symlinks=True)
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def _copy_missing_config(payload_config: Path, target_config: Path) -> None:
    if not payload_config.is_dir():
        return
    target_config.mkdir(parents=True, exist_ok=True)
    for src in payload_config.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(payload_config)
        dest = target_config / rel
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)


def _sync_venv_dependencies(root: Path) -> None:
    venv_python = root / ".venv/bin/python"
    if not venv_python.is_file():
        return

    speech_mod = "mlx_audio" if sys.platform == "darwin" else "qwen_tts"
    has_speech = (
        subprocess.run(  # nosec B603
            [
                str(venv_python),
                "-c",
                f"import importlib.util, sys; sys.exit(0 if importlib.util.find_spec({speech_mod!r}) else 1)",
            ],
            cwd=str(root),
            check=False,
        ).returncode
        == 0
    )
    has_gpu_ort = (
        sys.platform == "linux"
        and subprocess.run(  # nosec B603
            [str(venv_python), "-m", "pip", "show", "onnxruntime-gpu"],
            cwd=str(root),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )

    assets_flag = "1" if has_speech else "0"
    _log(f"Syncing .venv dependencies (speech={has_speech}, gpu_ort={has_gpu_ort})")
    uv_bin = shutil.which("uv")
    if sys.platform == "darwin" and uv_bin:
        run_step(
            root,
            [
                "/bin/bash",
                "scripts/install-deps.sh",
                assets_flag,
                uv_bin,
                "pip",
                "install",
                "--python",
                str(venv_python),
                "-e",
                ".",
            ],
        )
    else:
        run_step(
            root,
            [
                "/bin/bash",
                "scripts/install-deps.sh",
                assets_flag,
                str(venv_python),
                "-m",
                "pip",
                "install",
            ],
        )
        run_step(
            root, [str(venv_python), "-m", "pip", "install", "--no-deps", "-e", "."]
        )
        if has_gpu_ort and (root / "scripts/setup_assets.py").is_file():
            run_step(
                root,
                [
                    str(venv_python),
                    "scripts/setup_assets.py",
                    "--skip-vlm",
                    "--skip-llama",
                    "--skip-stt",
                    "--skip-ocr",
                ],
            )


def _smoke_check(root: Path, verify_python: Path, target_version: str) -> None:
    code = (
        "import videoknow, videoknow.gui.server, videoknow.gui.jobs, videoknow.audio; "
        f"assert videoknow.__version__ == {target_version!r}, "
        "f'version mismatch: {videoknow.__version__}'"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    proc = subprocess.run(  # nosec B603
        [str(verify_python), "-c", code],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
        raise RuntimeError(f"Post-update verification failed: {detail}")


def _restart_server(
    root: Path,
    *,
    port: int,
    restart_cmd_json: str | None,
) -> None:
    if restart_cmd_json:
        cmd = json.loads(restart_cmd_json)
        if (
            not isinstance(cmd, list)
            or not cmd
            or not all(isinstance(x, str) for x in cmd)
        ):
            raise ValueError("Invalid --restart-cmd-json value")
        log_path = root / "logs/gui-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("ab") as log_file:
            subprocess.Popen(  # nosec B603
                cmd,
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=log_file,
                start_new_session=True,
                close_fds=True,
            )
        return

    mac_app = Path.home() / "Desktop/VideoReDoc.app"
    if (
        sys.platform == "darwin"
        and (root / ".videoredoc-install").is_file()
        and mac_app.exists()
    ):
        subprocess.run(  # nosec B603
            ["/usr/bin/open", "-a", str(mac_app), "--args", "--no-browser"],
            cwd=str(root),
            check=False,
            timeout=15,
        )
        return

    open_gui = root / "scripts/open-gui.sh"
    if open_gui.is_file():
        env = dict(os.environ)
        env["VIDEOKNOW_GUI_PORT"] = str(port)
        subprocess.run(  # nosec B603
            ["/bin/bash", str(open_gui), "--restart"],
            cwd=str(root),
            env=env,
            check=False,
            timeout=90,
        )


def apply_update(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    payload = args.payload.resolve()
    staging = args.staging.resolve()
    is_mac_desktop = (root / ".videoredoc-install").is_file()
    launch_lock = root / (
        "logs/mac-launch.lock" if is_mac_desktop else "logs/gui-launch.lock"
    )
    queue_dir = (
        args.state_dir.resolve()
        if args.state_dir
        else root / ("library/gui-macos" if is_mac_desktop else "library/gui")
    )

    _log(
        f"Starting update {args.from_version} -> {args.target_version} in {root} (mode={args.install_mode})"
    )
    _keep_wsl_alive(root)

    if is_mac_desktop and args.launcher_pid and args.launcher_pid > 1:
        with suppress(OSError):
            os.kill(args.launcher_pid, signal.SIGTERM)

    _wait_for_exit(args.server_pid, timeout=20.0)
    if is_mac_desktop and args.launcher_pid and args.launcher_pid > 1:
        _wait_for_exit(args.launcher_pid, timeout=15.0)

    error_message: str | None = None
    succeeded = False

    try:
        with ExitStack() as stack:
            _acquire_locks_with_retry(
                stack, launch_lock=launch_lock, queue_dir=queue_dir
            )

            saved_export_dir = _read_export_directory(root / "config/pipeline.toml")
            deps_changed = _compute_deps_signature(root) != _compute_deps_signature(
                payload
            )
            _log(f"Locks acquired. deps_changed={deps_changed}")

            targets: list[str] = []
            if deps_changed:
                for env_name in (".venv", "videoredoc.egg-info"):
                    if (root / env_name).exists():
                        targets.append(env_name)
            for name in REPLACE_TARGETS:
                if (root / name).exists() or (payload / name).exists():
                    targets.append(name)

            with rollback_on_error(root, tuple(targets)):
                if args.install_mode == "git_main":
                    _sync_git_tag_if_clean(root, args.target_version)

                for name in REPLACE_TARGETS:
                    src = payload / name
                    if not src.exists():
                        continue
                    _replace_path(src, root / name)

                _copy_missing_config(payload / "config", root / "config")
                if saved_export_dir and saved_export_dir != "@downloads":
                    _restore_export_directory(
                        root / "config/pipeline.toml", saved_export_dir
                    )

                dist_index = root / "web/dist/index.html"
                if dist_index.is_file():
                    os.utime(dist_index, None)

                if deps_changed:
                    _sync_venv_dependencies(root)

                verify_py = (
                    args.verify_python
                    if args.verify_python is not None
                    else (
                        root / ".venv/bin/python"
                        if (root / ".venv/bin/python").is_file()
                        else Path(sys.executable)
                    )
                )
                _smoke_check(root, verify_py, args.target_version)

                if (
                    is_mac_desktop
                    and sys.platform == "darwin"
                    and (root / "scripts/macos/build_app.py").is_file()
                ):
                    venv_python = root / ".venv/bin/python"
                    if venv_python.is_file():
                        run_step(root, [str(venv_python), "scripts/macos/build_app.py"])

            succeeded = True
            _log(f"Update to v{args.target_version} succeeded.")
    except (
        OSError,
        ValueError,
        RuntimeError,
        subprocess.SubprocessError,
        SystemExit,
    ) as exc:
        error_message = str(exc) or exc.__class__.__name__
        _log(f"Update failed and rolled back: {error_message}")
    finally:
        _write_status(
            root,
            state="succeeded" if succeeded else "failed",
            from_version=args.from_version,
            target_version=args.target_version,
            error=error_message,
        )
        shutil.rmtree(staging, ignore_errors=True)

    if not args.no_restart:
        _log(f"Restarting VideoReDoc server on port {args.port}...")
        try:
            _restart_server(
                root, port=args.port, restart_cmd_json=args.restart_cmd_json
            )
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            _log(f"Server restart failed: {exc}")
            return 1

    return 0 if succeeded else 1


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply a verified VideoReDoc update bundle."
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--payload", type=Path, required=True)
    parser.add_argument("--staging", type=Path, required=True)
    parser.add_argument("--server-pid", type=int, required=True)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--from-version", type=str, required=True)
    parser.add_argument("--target-version", type=str, required=True)
    parser.add_argument("--install-mode", type=str, default="release_bundle")
    parser.add_argument("--state-dir", type=Path, default=None)
    parser.add_argument("--launcher-pid", type=int, default=0)
    parser.add_argument("--verify-python", type=Path, default=None)
    parser.add_argument("--restart-cmd-json", type=str, default=None)
    parser.add_argument("--no-restart", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    raise SystemExit(apply_update(_parse_args()))
