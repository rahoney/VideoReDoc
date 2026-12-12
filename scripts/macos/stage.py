"""Stage only runtime sources, never the checkout's secrets, queues or user library."""
from pathlib import Path
import fcntl
import shutil
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parents[2]


def stage(target, *, copy_models):
    marker = target / ".videoredoc-install"
    if target.is_symlink() or (target.exists() and not marker.is_file()):
        raise FileExistsError(f"기존 폴더를 보존합니다. 설치 위치를 확인하세요. {target}")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker.touch()
    (target / "logs").mkdir(exist_ok=True)
    with (target / "logs/mac-launch.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("VRD 메뉴에서 VideoReDoc을 종료한 뒤 설치하세요.") from None
        for name in ("pyproject.toml", "requirements.txt", "README.md", "LICENSE",
                     "assets/videoredoc.ico", "scripts/setup_assets.py", "scripts/macos/build_app.py",
                     "scripts/macos/install_audio.py", "scripts/macos/Launcher.swift", "web/package.json", "web/package-lock.json",
                     "web/index.html", "web/tsconfig.json", "web/vite.config.ts"):
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SOURCE / name, dest)
        if not (target / "config").exists():
            shutil.copytree(SOURCE / "config", target / "config")
        # Replace complete source trees so renamed Python modules do not linger.
        for name in ("videoknow", "schemas", "web/scripts", "web/src"):
            dest = target / name
            with tempfile.TemporaryDirectory(dir=target) as temp:
                fresh = Path(temp) / "new"
                old = Path(temp) / "old"
                shutil.copytree(SOURCE / name, fresh, ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
                if dest.exists():
                    dest.rename(old)
                try:
                    fresh.rename(dest)
                except BaseException:
                    if old.exists():
                        old.rename(dest)
                    raise
        if copy_models:
            # APFS clones share disk blocks, but the runtime remains independent of the checkout.
            for name in ("models", "stt"):
                source = SOURCE / "data/assets" / name
                dest = target / "data/assets" / name
                if source.is_dir() and not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    subprocess.run(["/bin/cp", "-cR", source, dest], check=True)


if __name__ == "__main__":
    stage(Path(sys.argv[1]), copy_models=sys.argv[2] == "1")
