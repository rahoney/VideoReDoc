"""Unit, security, rollback, and end-to-end auto-restart tests for VideoReDoc updater."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch

from videoknow import updater, ytdlp
from videoknow.gui import server as gui_server
from videoknow.gui.jobs import Jobs

REPO_ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    origin: str | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if origin is not None:
        headers["Origin"] = origin
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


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


def _copy_runtime_tree(
    dest: Path, *, version: str, web_marker: str, extra_req: str = ""
) -> None:
    """Create a self-contained runtime tree copy suitable for bundle packing and live server tests."""
    dest.mkdir(parents=True, exist_ok=True)
    for rel in (
        "pyproject.toml",
        "requirements.txt",
        "LICENSE",
        ".env.example",
        "README.md",
        "Start VideoReDoc.cmd",
    ):
        src = REPO_ROOT / rel
        if src.is_file():
            shutil.copy2(src, dest / rel)

    pyproject = dest / "pyproject.toml"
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
    if extra_req:
        req = dest / "requirements.txt"
        req.write_text(
            req.read_text(encoding="utf-8") + f"\n{extra_req}\n", encoding="utf-8"
        )

    for tree in ("videoknow", "scripts", "config", "schemas"):
        shutil.copytree(
            REPO_ROOT / tree,
            dest / tree,
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", ".DS_Store", "docs.py"
            ),
        )
    (dest / "assets").mkdir(exist_ok=True)
    ico = REPO_ROOT / "assets/videoredoc.ico"
    if ico.is_file():
        shutil.copy2(ico, dest / "assets/videoredoc.ico")
    (dest / "web/src").mkdir(parents=True, exist_ok=True)
    (dest / "web/src/main.tsx").write_text(f"// {web_marker}\n", encoding="utf-8")
    (dest / "web/dist").mkdir(parents=True, exist_ok=True)
    (dest / "web/dist/index.html").write_text(
        f"<!doctype html><html><body>{web_marker}</body></html>\n", encoding="utf-8"
    )


class UpdaterUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_semver_parsing_and_comparison(self) -> None:
        self.assertTrue(updater.is_newer_version("1.4.3", "1.4.2"))
        self.assertTrue(updater.is_newer_version("v1.5.0", "1.4.9"))
        self.assertFalse(updater.is_newer_version("1.4.2", "1.4.2"))
        self.assertFalse(updater.is_newer_version("1.4.1", "1.4.2"))
        self.assertFalse(updater.is_newer_version("1.5.0-rc.1", "1.4.2"))
        self.assertTrue(
            updater.is_newer_version("1.5.0-rc.1", "1.4.2", allow_prerelease=True)
        )
        self.assertTrue(
            updater.is_newer_version("1.5.0", "1.5.0-rc.1", allow_prerelease=True)
        )
        with self.assertRaises(ValueError):
            updater.parse_version("not-a-version")

    def test_release_latest_404_treated_as_up_to_date(self) -> None:
        empty_dir = self.root / "empty-releases"
        empty_dir.mkdir()
        srv, base_url = _serve_directory(empty_dir)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        with patch.dict(
            os.environ,
            {"VIDEOKNOW_UPDATE_MANIFEST_URL": f"{base_url}/releases/latest"},
        ):
            result = updater.check_for_update(self.root, current_version="1.4.2")
        self.assertTrue(result["checked"])
        self.assertFalse(result["update_available"])
        self.assertEqual(result["latest_version"], "1.4.2")
        self.assertIsNone(result["error"])

    def test_runtime_git_guard_and_export_dir_exception(self) -> None:
        # 1. Non-git directory -> standalone bundle mode allowed.
        standalone = self.root / "standalone"
        standalone.mkdir()
        info = updater.inspect_runtime(standalone)
        self.assertEqual(info["install_mode"], "release_bundle")
        self.assertTrue(info["can_apply"])

        # 2. Git checkout on main.
        repo = self.root / "repo"
        repo.mkdir()
        (repo / "config").mkdir()
        (repo / "config/pipeline.toml").write_text(
            'schema_version = 1\n\n[detail]\nworkers = 3\n\n[export]\ndirectory = "@downloads"\n',
            encoding="utf-8",
        )
        (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        subprocess.run(
            ["git", "-C", str(repo), "init", "-b", "main"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "add", "."], check=True, capture_output=True
        )
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-m", "init"],
            check=True,
            env=git_env,
            capture_output=True,
        )

        clean_main = updater.inspect_runtime(repo)
        self.assertEqual(clean_main["install_mode"], "git_main")
        self.assertTrue(clean_main["can_apply"])

        # Modifying ONLY [export].directory in config/pipeline.toml stays eligible.
        (repo / "config/pipeline.toml").write_text(
            'schema_version = 1\n\n[detail]\nworkers = 3\n\n[export]\ndirectory = "/tmp/my-exports"\n',
            encoding="utf-8",
        )
        export_only = updater.inspect_runtime(repo)
        self.assertEqual(export_only["install_mode"], "git_main")
        self.assertTrue(export_only["can_apply"])

        # Modifying code blocks auto-update.
        (repo / "app.py").write_text("x = 2\n", encoding="utf-8")
        dirty = updater.inspect_runtime(repo)
        self.assertEqual(dirty["install_mode"], "blocked_dev")
        self.assertFalse(dirty["can_apply"])
        self.assertEqual(dirty["block_reason"], "dirty_worktree")

        # Clean develop branch blocks auto-update.
        subprocess.run(
            ["git", "-C", str(repo), "checkout", "--", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "switch", "-c", "develop"],
            check=True,
            capture_output=True,
        )
        dev = updater.inspect_runtime(repo)
        self.assertEqual(dev["install_mode"], "blocked_dev")
        self.assertFalse(dev["can_apply"])
        self.assertEqual(dev["block_reason"], "dev_branch")
        self.assertEqual(dev["branch"], "develop")

    def test_security_preflight_rejects_bad_host_bad_hash_and_path_traversal(
        self,
    ) -> None:
        runtime = self.root / "runtime"
        _copy_runtime_tree(runtime, version="1.4.2", web_marker="V142")

        # 1. Disallowed host rejected in prod mode.
        with self.assertRaises(ValueError):
            updater._validate_download_url(
                "https://evil.example.com/bundle.tar.gz", allow_local=False
            )
        with self.assertRaises(ValueError):
            updater._validate_download_url(
                "http://github.com/rahoney/VideoReDoc/releases/download/v1.4.3/a.tar.gz",
                allow_local=False,
            )

        # 2. Bad SHA-256 rejected and staging dir cleaned up.
        release_dir = self.root / "releases"
        v143_src = self.root / "v143"
        _copy_runtime_tree(v143_src, version="1.4.3", web_marker="V143")
        bundle, checksums = updater.build_release_bundle(
            v143_src, release_dir, version="1.4.3"
        )
        checksums.write_text("0" * 64 + f"  {bundle.name}\n", encoding="utf-8")

        srv, base_url = _serve_directory(release_dir)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        bad_release_info = {
            "current_version": "1.4.2",
            "latest_version": "1.4.3",
            "bundle_name": bundle.name,
            "bundle_url": f"{base_url}/{bundle.name}",
            "checksums_url": f"{base_url}/{checksums.name}",
            "install_mode": "release_bundle",
        }
        with (
            patch.dict(
                os.environ, {"VIDEOKNOW_UPDATE_MANIFEST_URL": f"{base_url}/latest.json"}
            ),
            self.assertRaisesRegex(ValueError, "SHA-256"),
        ):
            updater.stage_verified_bundle(runtime, bad_release_info)
        staging_runs = list((runtime / "logs/update-staging").glob("run-*"))
        self.assertEqual(staging_runs, [])

        # 3. Path traversal inside tar rejected by PEP 706 data filter.
        evil_tar = release_dir / "videoredoc-v1.4.3-bundle.tar.gz"
        with tarfile.open(evil_tar, "w:gz") as tar:
            info = tarfile.TarInfo(name="../escape.txt")
            data = b"pwned"
            info.size = len(data)
            tar.addfile(info, fileobj=updater._BytesReader(data))
        checksums.write_text(
            f"{updater._sha256_file(evil_tar)}  {evil_tar.name}\n", encoding="utf-8"
        )

        with (
            patch.dict(
                os.environ, {"VIDEOKNOW_UPDATE_MANIFEST_URL": f"{base_url}/latest.json"}
            ),
            self.assertRaises(tarfile.FilterError),
        ):
            updater.stage_verified_bundle(runtime, bad_release_info)
        self.assertFalse((runtime / "logs/update-staging/escape.txt").exists())

    def test_busy_queue_blocks_update_apply_without_stopping_server(self) -> None:
        workspace = Mock()
        workspace.audio.has_pending_audio.return_value = False
        workspace.queue.all.return_value = [{"id": "job-1", "state": "running"}]
        workspace.is_busy_for_lifecycle.return_value = True

        assets = self.root / "assets"
        assets.mkdir()
        (assets / "index.html").write_text("ok", encoding="utf-8")

        srv = gui_server.Server(("127.0.0.1", 0), workspace, assets)
        Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        origin = f"http://127.0.0.1:{srv.server_port}"
        code, payload = _http_json(
            f"{origin}/api/update/apply",
            method="POST",
            body={"target_version": "1.4.3"},
            origin=origin,
        )
        self.assertEqual(code, 409)
        self.assertEqual(payload["error"], "update_busy")
        self.assertFalse(srv.stopping)

    def test_failed_deps_update_rolls_back_and_records_failure(self) -> None:
        runtime = self.root / "runtime"
        _copy_runtime_tree(runtime, version="1.4.2", web_marker="V142_ORIGINAL")

        # Create a fake .venv whose pip always fails with exit code 75.
        fake_py = runtime / ".venv/bin/python"
        fake_py.parent.mkdir(parents=True, exist_ok=True)
        fake_py.write_text(
            '#!/bin/bash\nif [[ "$*" == *"pip install"* ]]; then exit 75; fi\nexit 1\n',
            encoding="utf-8",
        )
        fake_py.chmod(0o700)
        (runtime / ".venv/marker").write_text("venv-v142", encoding="utf-8")

        # Create a v1.4.4 payload with changed requirements.txt to force deps_changed=True.
        v144_src = self.root / "v144"
        _copy_runtime_tree(
            v144_src, version="1.4.4", web_marker="V144_BROKEN", extra_req="# bump"
        )
        staging = runtime / "logs/update-staging/run-rollback"
        runner_dir = staging / "runner"
        runner_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(
            REPO_ROOT / "scripts/apply_update.py", runner_dir / "apply_update.py"
        )
        shutil.copy2(
            REPO_ROOT / "scripts/install_guard.py", runner_dir / "install_guard.py"
        )

        proc = subprocess.run(
            [
                sys.executable,
                str(runner_dir / "apply_update.py"),
                "--root",
                str(runtime),
                "--payload",
                str(v144_src),
                "--staging",
                str(staging),
                "--server-pid",
                "0",
                "--from-version",
                "1.4.2",
                "--target-version",
                "1.4.4",
                "--install-mode",
                "release_bundle",
                "--no-restart",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn(
            'version = "1.4.2"',
            (runtime / "pyproject.toml").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "V142_ORIGINAL",
            (runtime / "web/dist/index.html").read_text(encoding="utf-8"),
        )
        self.assertEqual(
            (runtime / ".venv/marker").read_text(encoding="utf-8"), "venv-v142"
        )

        status = updater.read_last_update_status(runtime)
        self.assertIsNotNone(status)
        assert status is not None
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["from_version"], "1.4.2")
        self.assertEqual(status["target_version"], "1.4.4")
        self.assertTrue(status["error"])

    def test_e2e_live_server_startup_autocheck_update_and_restart(self) -> None:
        runtime = self.root / "live-runtime"
        _copy_runtime_tree(runtime, version="1.4.2", web_marker="LIVE_V142")

        # User state that MUST survive the update intact.
        (runtime / ".env").write_text("TEST_SECRET=keep-me\n", encoding="utf-8")
        custom_export = self.root / "my-exports"
        custom_export.mkdir()
        pipeline_toml = runtime / "config/pipeline.toml"
        pipeline_toml.write_text(
            pipeline_toml.read_text(encoding="utf-8").replace(
                'directory = "@downloads"', f'directory = "{custom_export}"'
            ),
            encoding="utf-8",
        )
        (runtime / "library/user-note.txt").parent.mkdir(parents=True, exist_ok=True)
        (runtime / "library/user-note.txt").write_text(
            "preserve-library\n", encoding="utf-8"
        )

        # Pack a real v1.4.3 bundle via build_release_bundle.
        v143_src = self.root / "v143-src"
        _copy_runtime_tree(v143_src, version="1.4.3", web_marker="LIVE_V143_UPDATED")
        release_dir = self.root / "release-host"
        bundle, checksums = updater.build_release_bundle(
            v143_src, release_dir, version="1.4.3"
        )
        srv, release_base = _serve_directory(release_dir)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        manifest = {
            "tag_name": "v1.4.3",
            "body": "- Improved update experience\n- Fast prebuilt web bundle",
            "published_at": "2026-12-18T00:00:00Z",
            "html_url": f"{release_base}/release",
            "prerelease": False,
            "assets": [
                {
                    "name": bundle.name,
                    "browser_download_url": f"{release_base}/{bundle.name}",
                },
                {
                    "name": checksums.name,
                    "browser_download_url": f"{release_base}/{checksums.name}",
                },
            ],
        }
        (release_dir / "latest.json").write_text(json.dumps(manifest), encoding="utf-8")

        gui_port = _free_port()
        state_dir = runtime / "library/gui"
        config_path = runtime / "config/pipeline.toml"
        launch_cmd = [
            sys.executable,
            "-c",
            (
                "import sys; from pathlib import Path; "
                f"sys.path.insert(0, {str(runtime)!r}); "
                "from videoknow.gui import server; "
                "server.Workspace.check_all_clis = lambda self, probe=None: {}; "
                f"server.serve({gui_port}, Path({str(state_dir)!r}), Path({str(config_path)!r}))"
            ),
        ]

        env = dict(os.environ)
        env["VIDEOKNOW_UPDATE_MANIFEST_URL"] = f"{release_base}/latest.json"
        env["VIDEOKNOW_YTDLP_RELEASE_URL"] = f"{release_base}/missing-ytdlp.json"
        env["VIDEOKNOW_UPDATE_RESTART_CMD_JSON"] = json.dumps(launch_cmd)
        env.pop("VIDEOKNOW_DISABLE_AUTO_UPDATE_CHECK", None)

        server_log = runtime / "logs/test-server.log"
        server_log.parent.mkdir(parents=True, exist_ok=True)
        log_fh = server_log.open("wb")
        self.addCleanup(log_fh.close)

        proc = subprocess.Popen(
            launch_cmd,
            cwd=str(runtime),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
        )

        def cleanup_server() -> None:
            origin = f"http://127.0.0.1:{gui_port}"
            with suppress(Exception):
                _http_json(
                    f"{origin}/api/shutdown",
                    method="POST",
                    body={},
                    origin=origin,
                    timeout=2.0,
                )
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            with suppress(Exception):
                proc.wait(timeout=3)

        self.addCleanup(cleanup_server)

        origin = f"http://127.0.0.1:{gui_port}"
        # Wait for v1.4.2 server startup + automatic background update check.
        deadline = time.monotonic() + 20.0
        status_data: dict | None = None
        while time.monotonic() < deadline:
            with suppress(OSError, urllib.error.URLError, ValueError):
                code, st = _http_json(f"{origin}/api/update/status", timeout=2.0)
                if code == 200 and st.get("checked"):
                    status_data = st
                    break
            time.sleep(0.2)

        self.assertIsNotNone(
            status_data, server_log.read_text(encoding="utf-8", errors="replace")
        )
        assert status_data is not None
        self.assertEqual(status_data["current_version"], "1.4.2")
        self.assertEqual(status_data["latest_version"], "1.4.3")
        self.assertTrue(status_data["update_available"])
        self.assertTrue(status_data["can_apply"])

        code, settings = _http_json(f"{origin}/api/settings", timeout=3.0)
        self.assertEqual(code, 200)
        self.assertEqual(settings["version"], "1.4.2")
        self.assertTrue(settings["update_available"])
        self.assertEqual(settings["latest_version"], "1.4.3")

        # Trigger one-click update!
        code, apply_resp = _http_json(
            f"{origin}/api/update/apply",
            method="POST",
            body={"target_version": "1.4.3"},
            origin=origin,
            timeout=15.0,
        )
        self.assertEqual(code, 200, apply_resp)
        self.assertTrue(apply_resp["ok"])
        self.assertTrue(apply_resp["restarting"])

        # Wait for the restarted v1.4.3 server to come up on the same port.
        deadline = time.monotonic() + 30.0
        new_status: dict | None = None
        while time.monotonic() < deadline:
            with suppress(OSError, urllib.error.URLError, ValueError):
                code, st = _http_json(f"{origin}/api/update/status", timeout=2.0)
                if code == 200 and st.get("current_version") == "1.4.3":
                    new_status = st
                    break
            time.sleep(0.3)

        update_log = (
            (runtime / "logs/gui-update.log").read_text(
                encoding="utf-8", errors="replace"
            )
            if (runtime / "logs/gui-update.log").is_file()
            else "(no gui-update.log)"
        )
        self.assertIsNotNone(new_status, update_log)
        assert new_status is not None
        self.assertEqual(new_status["current_version"], "1.4.3")
        self.assertIsNotNone(new_status["last_result"])
        self.assertEqual(new_status["last_result"]["state"], "succeeded")

        with _LOCAL_OPENER.open(f"{origin}/", timeout=3.0) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn("LIVE_V143_UPDATED", html)

        # User files and export directory preserved!
        self.assertEqual(
            (runtime / ".env").read_text(encoding="utf-8"), "TEST_SECRET=keep-me\n"
        )
        self.assertIn(str(custom_export), pipeline_toml.read_text(encoding="utf-8"))
        self.assertEqual(
            (runtime / "library/user-note.txt").read_text(encoding="utf-8"),
            "preserve-library\n",
        )

        # Verify SQLite queue lock was cleanly released after update.
        db = sqlite3.connect(state_dir / "queue.sqlite", timeout=1)
        self.addCleanup(db.close)
        db.execute("SELECT COUNT(*) FROM jobs").fetchone()

    def test_unified_update_check_and_apply_ytdlp_only_and_combined(self) -> None:
        import hashlib

        runtime = self.root / "unified-runtime"
        _copy_runtime_tree(runtime, version="1.4.2", web_marker="UNIFIED_V142")
        state_dir = runtime / "library/gui"
        config_path = runtime / "config/pipeline.toml"
        export_dir = self.root / "exports"
        export_dir.mkdir()
        config_path.write_text(
            config_path.read_text(encoding="utf-8").replace(
                'directory = "@downloads"', f'directory = "{export_dir}"'
            ),
            encoding="utf-8",
        )

        # Build a valid v1.4.3 VideoReDoc release bundle.
        v143_src = self.root / "v143-unified"
        _copy_runtime_tree(v143_src, version="1.4.3", web_marker="UNIFIED_V143")
        release_dir = self.root / "unified-releases"
        bundle, checksums = updater.build_release_bundle(
            v143_src, release_dir, version="1.4.3"
        )
        srv_rel, rel_base = _serve_directory(release_dir)
        self.addCleanup(srv_rel.shutdown)
        self.addCleanup(srv_rel.server_close)

        app_manifest = {
            "tag_name": "v1.4.3",
            "body": "Unified release notes",
            "published_at": "2026-12-18T00:00:00Z",
            "html_url": f"{rel_base}/release",
            "prerelease": False,
            "assets": [
                {
                    "name": bundle.name,
                    "browser_download_url": f"{rel_base}/{bundle.name}",
                },
                {
                    "name": checksums.name,
                    "browser_download_url": f"{rel_base}/{checksums.name}",
                },
            ],
        }
        (release_dir / "app-latest.json").write_text(
            json.dumps(app_manifest), encoding="utf-8"
        )

        def publish_ytdlp(version: str) -> None:
            script = (
                "#!/usr/bin/env python3\n"
                "import sys\n"
                f"if '--version' in sys.argv: print({version!r}); raise SystemExit(0)\n"
                "raise SystemExit(0)\n"
            )
            bin_path = release_dir / "yt-dlp"
            bin_path.write_text(script, encoding="utf-8")
            bin_path.chmod(0o755)
            digest = hashlib.sha256(bin_path.read_bytes()).hexdigest()
            (release_dir / "SHA2-256SUMS").write_text(
                f"{digest}  yt-dlp\n", encoding="utf-8"
            )
            yt_manifest = {
                "tag_name": version,
                "prerelease": False,
                "draft": False,
                "published_at": "2026-12-18T00:00:00Z",
                "html_url": f"{rel_base}/yt-release",
                "assets": [
                    {
                        "name": "yt-dlp",
                        "browser_download_url": f"{rel_base}/yt-dlp",
                    },
                    {
                        "name": "SHA2-256SUMS",
                        "browser_download_url": f"{rel_base}/SHA2-256SUMS",
                    },
                ],
            }
            (release_dir / "yt-latest.json").write_text(
                json.dumps(yt_manifest), encoding="utf-8"
            )

        publish_ytdlp("2026.12.20")

        jobs = Jobs(state_dir, config_path)
        workspace = gui_server.Workspace(jobs)
        workspace.youtube = ytdlp.YouTubeManager(jobs, runtime)
        gui_srv = gui_server.Server(("127.0.0.1", 0), workspace, runtime / "web/dist")
        Thread(target=gui_srv.serve_forever, daemon=True).start()
        self.addCleanup(gui_srv.server_close)
        self.addCleanup(gui_srv.shutdown)
        origin = f"http://127.0.0.1:{gui_srv.server_port}"

        env = {
            "VIDEOKNOW_UPDATE_MANIFEST_URL": f"{rel_base}/app-latest.json",
            "VIDEOKNOW_YTDLP_RELEASE_URL": f"{rel_base}/yt-latest.json",
        }
        venv_cmd = [str(runtime / ".venv/bin/python"), "-m", "yt_dlp"]
        with (
            patch.dict(os.environ, env),
            patch.object(gui_server, "ROOT", runtime),
            patch.object(gui_server, "__version__", "1.4.2"),
            patch.object(
                ytdlp, "_resolve_venv_ytdlp", return_value=(venv_cmd, "2026.12.12")
            ),
        ):
            # 1. Unified check returns BOTH VideoReDoc and yt-dlp safe versions.
            code, checked = _http_json(
                f"{origin}/api/update/check", method="POST", body={}, origin=origin
            )
            self.assertEqual(code, 200, checked)
            self.assertTrue(checked["update_available"])
            self.assertEqual(checked["latest_version"], "1.4.3")
            self.assertTrue(checked["ytdlp_update_available"])
            self.assertTrue(checked["any_update_available"])
            self.assertEqual(checked["ytdlp"]["current_version"], "2026.12.12")
            self.assertEqual(checked["ytdlp"]["latest_version"], "2026.12.20")

            # 2. yt-dlp-only update works even when VideoReDoc is blocked_dev (no server restart).
            with patch.object(
                updater,
                "inspect_runtime",
                return_value={
                    "install_mode": "blocked_dev",
                    "can_apply": False,
                    "block_reason": "dev_branch",
                    "branch": "develop",
                },
            ):
                code, applied_yt = _http_json(
                    f"{origin}/api/update/apply",
                    method="POST",
                    body={"update_ytdlp": True, "ytdlp_target_version": "2026.12.20"},
                    origin=origin,
                )
            self.assertEqual(code, 200, applied_yt)
            self.assertTrue(applied_yt["ok"])
            self.assertFalse(applied_yt["restarting"])
            self.assertTrue(applied_yt["ytdlp_updated"])
            self.assertEqual(applied_yt["ytdlp_version"], "2026.12.20")
            self.assertFalse(gui_srv.stopping)
            self.assertEqual(
                applied_yt["status"]["ytdlp"]["current_version"], "2026.12.20"
            )

            # 3. Combined update applies yt-dlp 2026.12.25 AND stages VideoReDoc 1.4.3.
            publish_ytdlp("2026.12.25")
            spawned: list[updater.StagedUpdate] = []

            def fake_spawn(staged: updater.StagedUpdate, **kwargs: object) -> None:
                spawned.append(staged)
                shutil.rmtree(staged.staging_dir, ignore_errors=True)

            with (
                patch.object(updater, "spawn_detached_updater", side_effect=fake_spawn),
                patch.object(gui_srv, "shutdown"),
            ):
                code, applied_both = _http_json(
                    f"{origin}/api/update/apply",
                    method="POST",
                    body={
                        "target_version": "1.4.3",
                        "update_ytdlp": True,
                        "ytdlp_target_version": "2026.12.25",
                    },
                    origin=origin,
                )
            self.assertEqual(code, 200, applied_both)
            self.assertTrue(applied_both["ok"])
            self.assertTrue(applied_both["restarting"])
            self.assertTrue(applied_both["ytdlp_updated"])
            self.assertEqual(applied_both["ytdlp_version"], "2026.12.25")
            self.assertEqual(len(spawned), 1)
            self.assertEqual(spawned[0].target_version, "1.4.3")
            _, source, ver = ytdlp.resolve_ytdlp_command(runtime)
            self.assertEqual(source, "managed")
            self.assertEqual(ver, "2026.12.25")


if __name__ == "__main__":
    unittest.main()
