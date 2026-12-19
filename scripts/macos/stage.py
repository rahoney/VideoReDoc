"""Install with the launcher and queue locked, preserving the last working runtime."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.install_guard import clone, idle_queue, interrupt, lock_file, rollback_on_error, run_step

SOURCE = Path(__file__).resolve().parents[2]
FILES = ("pyproject.toml", "requirements.txt", "README.md", "LICENSE", "assets/videoredoc.ico",
         "scripts/apply_update.py", "scripts/install_guard.py",
         "scripts/install-deps.sh", "scripts/setup_assets.py", "scripts/macos/build_app.py", "scripts/macos/install_audio.py",
         "scripts/macos/Launcher.swift", "web/package.json", "web/package-lock.json", "web/index.html",
         "web/tsconfig.json", "web/vite.config.ts")
TREES = ("videoknow", "schemas", "web/scripts", "web/src")


@contextmanager
def exclusive(target, *, installing):
    with ExitStack() as stack:
        lock_file(stack, target / "logs/mac-launch.lock", "앱 또는 설치가 실행 중입니다. VRD에서 종료 후 다시 시도하세요.")
        queue = target / "library/gui-macos"
        if installing or queue.exists():
            stack.enter_context(idle_queue(queue))
        yield


def copy_sources(target, copy_models):
    for name in FILES:
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SOURCE / name, dest)
    if not (target / "config").exists():
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            initial = Path(tmp) / "config"
            shutil.copytree(SOURCE / "config", initial)
            initial.rename(target / "config")
    for name in TREES:
        dest = target / name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(SOURCE / name, dest, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
    if (SOURCE / "release-manifest.json").is_file() and (SOURCE / "web/dist/index.html").is_file():
        shutil.copyfile(SOURCE / "release-manifest.json", target / "release-manifest.json")
        dist_dest = target / "web/dist"
        if dist_dest.exists():
            shutil.rmtree(dist_dest)
        shutil.copytree(SOURCE / "web/dist", dist_dest, ignore=shutil.ignore_patterns(".DS_Store"))
    if copy_models:
        for name in ("models", "stt"):
            source = SOURCE / "data/assets" / name
            dest = target / "data/assets" / name
            if source.is_dir() and not dest.exists():
                clone(source, dest)


def stage(target, *, copy_models, install=False, desktop=True):
    marker = target / ".videoredoc-install"
    if desktop:
        if target.is_symlink() or (target.exists() and not marker.is_file()):
            raise FileExistsError(f"기존 폴더를 보존합니다. 설치 위치를 확인하세요. {target}")
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif target.resolve() != SOURCE:
        raise ValueError(target)
    target = target.resolve()
    with exclusive(target, installing=install):
        if desktop:
            marker.touch()
        paths = []
        if desktop:
            paths.extend(sorted({Path(name).parts[0] for name in FILES + TREES}))
        elif install:
            paths.extend(("web/node_modules", "web/dist"))
        if install:
            paths.extend((".venv", "videoredoc.egg-info"))
        if copy_models:
            paths.append("data/assets")
        with rollback_on_error(target, paths):
            if desktop:
                copy_sources(target, copy_models)
            if install:
                run_step(target, ["/bin/bash", SOURCE / "scripts/macos/install_runtime.sh", str(int(copy_models))])
                if desktop:
                    # Build, sign and verify before the last step replaces the desktop app.
                    run_step(target, [target / ".venv/bin/python", "scripts/macos/build_app.py"])


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        stage(Path(sys.argv[1]), copy_models=sys.argv[2] == "1", install=len(sys.argv) > 3, desktop=len(sys.argv) == 3 or sys.argv[3] == "1")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from None
