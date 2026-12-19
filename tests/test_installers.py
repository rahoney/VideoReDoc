"""Tests for Phase 3 one-click Windows (.cmd), WSL bootstrap, and macOS (.dmg) installers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from scripts import build_installers
from videoknow import media, stt, updater
from videoknow.gui import server as gui_server

REPO_ROOT = Path(__file__).resolve().parents[1]


def _serve_directory(directory: Path) -> tuple[ThreadingHTTPServer, str]:
    root = directory.resolve()

    class FileHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            rel = self.path.lstrip("/").split("?", 1)[0]
            target = (root / rel).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                self.send_response(404)
                self.end_headers()
                return
            payload = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), FileHandler)
    Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"


def _build_minimal_bundle(
    work_root: Path,
    out_dir: Path,
    *,
    version: str = "1.4.2",
    mock_install_sh: str | None = None,
    mock_install_macos_sh: str | None = None,
) -> tuple[Path, Path]:
    src = work_root / "bundle-src"
    if src.exists():
        shutil.rmtree(src)
    src.mkdir(parents=True)
    for rel in ("pyproject.toml", "requirements.txt", "LICENSE", "README.md"):
        shutil.copy2(REPO_ROOT / rel, src / rel)
    pyproject = src / "pyproject.toml"
    pyproject.write_text(
        re.sub(
            r'^version = "[^"]+"',
            f'version = "{version}"',
            pyproject.read_text(encoding="utf-8"),
            count=1,
            flags=re.MULTILINE,
        ),
        encoding="utf-8",
    )
    (src / "config").mkdir()
    (src / "config/pipeline.toml").write_text(
        '[export]\ndirectory = "@downloads"\n', encoding="utf-8"
    )
    (src / "config/extra-default.toml").write_text("ok = true\n", encoding="utf-8")
    (src / "videoknow").mkdir()
    (src / "videoknow/__init__.py").write_text(
        f'__version__ = "{version}"\n', encoding="utf-8"
    )
    (src / "scripts").mkdir()
    if mock_install_sh is not None:
        p = src / "scripts/install.sh"
        p.write_text(mock_install_sh, encoding="utf-8")
        p.chmod(0o755)
    if mock_install_macos_sh is not None:
        p = src / "scripts/install-macos.sh"
        p.write_text(mock_install_macos_sh, encoding="utf-8")
        p.chmod(0o755)
    (src / "web/src").mkdir(parents=True)
    (src / "web/src/main.tsx").write_text("// sample\n", encoding="utf-8")
    (src / "web/dist").mkdir(parents=True)
    (src / "web/dist/index.html").write_text(
        "<!doctype html><html><body>PREBUILT_OK</body></html>\n", encoding="utf-8"
    )
    return updater.build_release_bundle(src, out_dir, version=version)


class InstallerPackageTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_windows_cmd_crlf_structure_and_checksums(self) -> None:
        out_dir = self.root / "dist"
        cmd_path = build_installers.build_windows_installer(out_dir)
        sums_path = build_installers.update_checksums_file(out_dir)

        raw = cmd_path.read_bytes()
        # Strict CRLF across the entire .cmd file (no bare LF bytes).
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        text = raw.decode("utf-8").replace("\r\n", "\n")
        self.assertTrue(text.startswith("@echo off\n"))
        self.assertIn("# === VRD_POWERSHELL_START ===", text)
        self.assertIn("# === VRD_WSL_BOOTSTRAP_SH ===", text)
        self.assertIn("docker-desktop", text)

        expected_bash = (
            (REPO_ROOT / "scripts/bootstrap-wsl.sh")
            .read_text(encoding="utf-8")
            .replace("\r\n", "\n")
            .strip()
        )
        embedded_bash = text.split("# === VRD_WSL_BOOTSTRAP_SH ===\n", 1)[1].strip()
        self.assertEqual(embedded_bash, expected_bash)

        expected_sha = hashlib.sha256(raw).hexdigest().lower()
        listed = build_installers.parse_checksum_for(
            sums_path.read_text(encoding="utf-8"), cmd_path.name
        )
        self.assertEqual(listed, expected_sha)

    def test_wsl_bootstrap_sha256_gate_user_file_preservation_and_install_handoff(
        self,
    ) -> None:
        release_dir = self.root / "releases"
        bundle, checksums = _build_minimal_bundle(
            self.root,
            release_dir,
            mock_install_sh=(
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'printf "%s\\n" "$*" > install-invoked.txt\n'
                "test -f release-manifest.json\n"
                "test -s web/dist/index.html\n"
            ),
        )
        srv, base_url = _serve_directory(release_dir)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        manifest = {
            "tag_name": "v1.4.2",
            "assets": [
                {
                    "name": bundle.name,
                    "browser_download_url": f"{base_url}/{bundle.name}",
                },
                {
                    "name": checksums.name,
                    "browser_download_url": f"{base_url}/{checksums.name}",
                },
            ],
        }
        (release_dir / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")

        target_dir = self.root / "VideoReDoc"
        target_dir.mkdir()
        (target_dir / ".env").write_text("KEEP_ME=1\n", encoding="utf-8")
        (target_dir / "config").mkdir()
        (target_dir / "config/pipeline.toml").write_text(
            '[export]\ndirectory = "/custom/user/dir"\n', encoding="utf-8"
        )
        (target_dir / "library").mkdir()
        (target_dir / "library/keep.txt").write_text("user-job\n", encoding="utf-8")

        env = {
            **os.environ,
            "VRD_INSTALL_DIR": str(target_dir),
            "VRD_RELEASE_API_URL": f"{base_url}/latest.json",
            "VRD_SKIP_SYSTEM_PROVISION": "1",
            "VRD_PYTHON_BIN": sys.executable,
        }

        # 1. Tampered SHA256SUMS.txt MUST abort before staging or running install.sh.
        valid_sums = checksums.read_text(encoding="utf-8")
        checksums.write_text(f"{'0' * 64}  {bundle.name}\n", encoding="utf-8")
        bad_run = subprocess.run(
            ["/bin/bash", str(REPO_ROOT / "scripts/bootstrap-wsl.sh"), "--skip-assets"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=20,
        )
        self.assertNotEqual(bad_run.returncode, 0)
        self.assertIn("SHA-256 mismatch", bad_run.stderr)
        self.assertFalse((target_dir / "install-invoked.txt").exists())

        # 2. Valid SHA256SUMS.txt verifies, preserves user files, and invokes install.sh.
        checksums.write_text(valid_sums, encoding="utf-8")
        ok_run = subprocess.run(
            ["/bin/bash", str(REPO_ROOT / "scripts/bootstrap-wsl.sh"), "--skip-assets"],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=20,
        )
        self.assertEqual(ok_run.returncode, 0, ok_run.stderr + ok_run.stdout)
        self.assertTrue((target_dir / "install-invoked.txt").is_file())
        self.assertIn(
            f"--python {sys.executable} --skip-assets",
            (target_dir / "install-invoked.txt").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            (target_dir / ".env").read_text(encoding="utf-8"), "KEEP_ME=1\n"
        )
        self.assertIn(
            "/custom/user/dir",
            (target_dir / "config/pipeline.toml").read_text(encoding="utf-8"),
        )
        self.assertTrue((target_dir / "config/extra-default.toml").is_file())
        self.assertEqual(
            (target_dir / "library/keep.txt").read_text(encoding="utf-8"), "user-job\n"
        )

    def test_macos_dmg_stage_clean_layout_and_readonly_command_execution(self) -> None:
        marker_file = self.root / "macos-ran.txt"
        release_dir = self.root / "dmg-src-bundle"
        bundle, checksums = _build_minimal_bundle(
            self.root,
            release_dir,
            mock_install_macos_sh=(
                "#!/bin/bash\n"
                "set -eu\n"
                f'printf "%s|%s\\n" "$PWD" "$*" > "{marker_file}"\n'
                "test -f release-manifest.json\n"
                "test -s web/dist/index.html\n"
            ),
        )

        dmg_root = self.root / "dmg-volume"
        build_installers.stage_macos_dmg_tree(bundle, checksums, dmg_root)

        visible = sorted(
            p.name for p in dmg_root.iterdir() if not p.name.startswith(".")
        )
        self.assertEqual(visible, ["HOW-TO-INSTALL.txt", "Install VideoReDoc.command"])
        self.assertTrue((dmg_root / ".payload" / bundle.name).is_file())
        self.assertTrue((dmg_root / ".payload/SHA256SUMS.txt").is_file())

        # Make the staged DMG volume read-only (simulating a mounted macOS /Volumes/ DMG).
        payload_dir = dmg_root / ".payload"
        payload_dir.chmod(0o555)
        dmg_root.chmod(0o555)
        self.addCleanup(payload_dir.chmod, 0o755)
        self.addCleanup(dmg_root.chmod, 0o755)

        run = subprocess.run(
            ["/bin/bash", str(dmg_root / "Install VideoReDoc.command"), "--check"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={**os.environ, "VRD_NO_AUTO_OPEN": "1"},
            check=False,
            timeout=20,
        )
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        self.assertTrue(marker_file.is_file())
        ran_info = marker_file.read_text(encoding="utf-8").strip()
        self.assertTrue(ran_info.endswith("|--check"))
        # Extracted into a temporary directory, never writing into the read-only DMG.
        self.assertNotIn(str(dmg_root), ran_info)

        # Tamper with checksums inside a writable copy and verify rejection.
        bad_dmg = self.root / "dmg-bad"
        build_installers.stage_macos_dmg_tree(bundle, checksums, bad_dmg)
        (bad_dmg / ".payload/SHA256SUMS.txt").write_text(
            f"{'f' * 64}  {bundle.name}\n", encoding="utf-8"
        )
        bad_run = subprocess.run(
            ["/bin/bash", str(bad_dmg / "Install VideoReDoc.command"), "--check"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={**os.environ, "VRD_NO_AUTO_OPEN": "1"},
            check=False,
            timeout=20,
        )
        self.assertNotEqual(bad_run.returncode, 0)
        self.assertIn("SHA-256 mismatch", bad_run.stderr)

    def test_release_bundle_skips_vite_rebuild_while_keeping_npm_ci(self) -> None:
        tools = self.root / "tools"
        scripts_dir = self.root / "scripts"
        scripts_dir.mkdir()
        for name in (
            "install.sh",
            "install-linux.sh",
            "install-deps.sh",
            "install_guard.py",
        ):
            shutil.copyfile(REPO_ROOT / "scripts" / name, scripts_dir / name)

        def write_tool(path: Path, body: str) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/bash\nset -eu\n" + body + "\n", encoding="utf-8")
            path.chmod(0o700)

        write_tool(tools / "uname", "echo Linux")
        write_tool(tools / "ffmpeg", "echo libwebp libmp3lame")
        write_tool(tools / "ffprobe", "exit 0")
        write_tool(tools / "node", "exit 0")
        npm_log = self.root / "npm-calls.log"
        write_tool(tools / "npm", f'echo "$*" >> "{npm_log}"')
        (tools / "python3.14").symlink_to(sys.executable)
        shutil.copyfile(REPO_ROOT / "requirements.txt", self.root / "requirements.txt")
        write_tool(
            self.root / ".venv/bin/python",
            'if [[ "$*" == *"pip show "* ]]; then exit 1; fi\n'
            'if [[ "$*" == *" -r "* ]]; then cat "${!#}" > /dev/null; fi\n'
            "exit 0",
        )
        (self.root / ".venv/pyvenv.cfg").touch()

        # Simulate a verified prebuilt release bundle.
        (self.root / "release-manifest.json").write_text(
            '{"version": "1.4.2"}\n', encoding="utf-8"
        )
        (self.root / "web/dist").mkdir(parents=True)
        (self.root / "web/dist/index.html").write_text(
            "<html>PREBUILT</html>\n", encoding="utf-8"
        )

        env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": str(self.root)}
        proc = subprocess.run(
            [
                "/bin/bash",
                str(scripts_dir / "install.sh"),
                "--no-shortcut",
                "--skip-assets",
            ],
            capture_output=True,
            text=True,
            env=env,
            check=False,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = npm_log.read_text(encoding="utf-8")
        self.assertIn("ci --prefix web", calls)
        self.assertNotIn("run build", calls)
        self.assertEqual(
            (self.root / "web/dist/index.html").read_text(encoding="utf-8"),
            "<html>PREBUILT</html>\n",
        )

    def test_executable_and_stt_worker_resolve_base_python_tools_outside_path(
        self,
    ) -> None:
        base_bin = self.root / "base-env/bin"
        venv_bin = self.root / "venv-link/.venv/bin"
        copy_bin = self.root / "venv-copy/.venv/bin"
        base_bin.mkdir(parents=True)
        venv_bin.mkdir(parents=True)
        copy_bin.mkdir(parents=True)

        base_py = base_bin / "python3.14"
        base_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        base_py.chmod(0o755)
        for name in ("ffmpeg", "ffprobe"):
            tool = base_bin / name
            tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            tool.chmod(0o755)

        linked_py = venv_bin / "python"
        linked_py.symlink_to(base_py)
        copied_py = copy_bin / "python"
        copied_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        copied_py.chmod(0o755)

        # 1. Symlinked .venv/bin/python resolves ffmpeg/ffprobe via target bin dir.
        with (
            patch.object(shutil, "which", return_value=None),
            patch.object(sys, "executable", str(linked_py)),
            patch.object(sys, "base_prefix", str(self.root / "other-prefix")),
        ):
            self.assertEqual(media.executable("ffmpeg"), str(base_bin / "ffmpeg"))
            self.assertEqual(media.executable("ffprobe"), str(base_bin / "ffprobe"))
            self.assertEqual(gui_server.check_subtitle_resources(), [])

        # 2. Copied .venv/bin/python resolves ffmpeg/ffprobe via sys.base_prefix/bin.
        with (
            patch.object(shutil, "which", return_value=None),
            patch.object(sys, "executable", str(copied_py)),
            patch.object(sys, "base_prefix", str(base_bin.parent)),
        ):
            self.assertEqual(media.executable("ffmpeg"), str(base_bin / "ffmpeg"))
            self.assertEqual(gui_server.check_subtitle_resources(), [])

        # 3. Non-executable file or directory named ffmpeg is ignored and raises ValueError.
        empty_bin = self.root / "empty-env/bin"
        empty_bin.mkdir(parents=True)
        empty_py = empty_bin / "python"
        empty_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        empty_py.chmod(0o755)
        non_exec = empty_bin / "ffmpeg"
        non_exec.write_text("not executable", encoding="utf-8")
        non_exec.chmod(0o644)
        (empty_bin / "ffprobe").mkdir()
        with (
            patch.object(shutil, "which", return_value=None),
            patch.object(sys, "executable", str(empty_py)),
            patch.object(sys, "base_prefix", str(empty_bin.parent)),
        ):
            with self.assertRaisesRegex(ValueError, "ffmpeg 실행 파일 필요"):
                media.executable("ffmpeg")
            with self.assertRaisesRegex(ValueError, "ffprobe 실행 파일 필요"):
                media.executable("ffprobe")

        # 4. stt.worker() prepends base/bin to env["PATH"] for child STT invocations.
        captured_env: dict[str, str] = {}

        def fake_run(
            cmd: list[str], **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            env = kwargs.get("env")
            assert isinstance(env, dict)
            captured_env.update(env)
            return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

        with (
            patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}, clear=False),
            patch.object(shutil, "which", return_value=None),
            patch.object(sys, "executable", str(linked_py)),
            patch.object(sys, "base_prefix", str(base_bin.parent)),
            patch.object(subprocess, "run", side_effect=fake_run),
        ):
            stt.worker(linked_py, "inspect", "large-v3")
        path_parts = captured_env["PATH"].split(os.pathsep)
        self.assertIn(str(venv_bin), path_parts)
        self.assertIn(str(base_bin), path_parts)


if __name__ == "__main__":
    unittest.main()
