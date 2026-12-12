"""Build a small local Finder launcher without bundling model weights or secrets."""
from contextlib import suppress
from pathlib import Path
import os
import plistlib
import shutil
import subprocess
import tempfile
import tomllib

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
IDENTIFIER = "local.videoredoc.launcher"


def runtime_path():
    paths = [ROOT / ".venv/bin"]
    for program in ("ffmpeg", "ffprobe", "node", "codex", "claude", "agy", "uv"):
        found = shutil.which(program)
        if found and Path(found).is_absolute():
            paths.append(Path(found).parent)
    paths.extend([Path.home() / ".local/bin", "/opt/homebrew/bin", "/usr/local/bin",
                  "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    return os.pathsep.join(dict.fromkeys(map(str, paths)))


def publish(app, target):
    if not target.exists():
        app.rename(target)
        return
    # Keep the old bundle outside the disposable build tree until replacement succeeds.
    recovery = Path(tempfile.mkdtemp(dir=target.parent, prefix="VideoReDoc Recovery "))
    previous = recovery / "previous.app"
    try:
        target.rename(previous)
        try:
            app.rename(target)
        except BaseException:
            try:
                previous.rename(target)
            except BaseException as exc:
                raise RuntimeError(f"이전 앱을 자동 복원하지 못했습니다. 보존 위치 {previous}") from exc
            raise
        shutil.rmtree(previous, ignore_errors=True)
    finally:
        with suppress(OSError):
            recovery.rmdir()  # Only remove an empty directory.


def build_app(desktop):
    target = desktop / "VideoReDoc.app"
    if target.is_symlink():
        raise FileExistsError(target)
    if target.exists():
        with (target / "Contents/Info.plist").open("rb") as f:
            old = plistlib.load(f)
        if old.get("CFBundleIdentifier") != IDENTIFIER or old.get("VRDProject") not in (str(ROOT), os.getenv("VRD_INSTALL_SOURCE", str(ROOT))):
            raise FileExistsError(f"다른 앱을 보존합니다. 이름을 변경한 뒤 재시도하세요. {target}")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    desktop.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=desktop, prefix=".vrd-") as tmp:
        app = Path(tmp) / target.name
        contents = app / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        (contents / "Resources").mkdir()
        with Image.open(ROOT / "assets/videoredoc.ico") as icon:
            icon.convert("RGBA").save(contents / "Resources/VideoReDoc.icns")
        info = dict(CFBundleIdentifier=IDENTIFIER, CFBundleName="VideoReDoc", CFBundlePackageType="APPL",
                    CFBundleExecutable="VideoReDoc", CFBundleIconFile="VideoReDoc.icns",
                    CFBundleVersion=version, CFBundleShortVersionString=version,
                    NSHighResolutionCapable=True, VRDProject=str(ROOT), VRDPath=runtime_path())
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(["/usr/bin/swiftc", "-swift-version", "5", "-module-cache-path",
                        ROOT / "build/swift-cache", ROOT / "scripts/macos/Launcher.swift",
                        "-o", contents / "MacOS/VideoReDoc"], check=True)
        subprocess.run(["/usr/bin/codesign", "--sign", "-", "--force", app], check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", app], check=True)
        publish(app, target)
    print(f"설치 완료 · {target}")


if __name__ == "__main__":
    build_app(Path.home() / "Desktop")
