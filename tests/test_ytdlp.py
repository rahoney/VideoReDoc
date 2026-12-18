"""Unit, security, safe-update/rollback, and E2E download->job tests for yt-dlp integration."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from videoknow import ytdlp
from videoknow.gui import server as gui_server
from videoknow.gui.jobs import Jobs

REPO_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    origin: str | None = None,
    timeout: float = 10.0,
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


def _write_mock_ytdlp_script(path: Path, *, version: str, broken: bool = False) -> str:
    if broken:
        body = "#!/usr/bin/env python3\nimport sys\nsys.exit(2)\n"
    else:
        body = f"""#!/usr/bin/env python3
import json, pathlib, sys
args = sys.argv[1:]
if "--version" in args:
    print({version!r})
    raise SystemExit(0)
if "--help" in args:
    print("Usage: yt-dlp [OPTIONS] URL\\n  --js-runtimes RUNTIMES")
    raise SystemExit(0)
url = args[-1]
if "--dump-single-json" in args:
    if "live_now" in url:
        print(json.dumps({{"id": "live_now", "title": "Live Stream", "is_live": True}}))
    else:
        print(json.dumps({{
            "id": "abc123XYZ",
            "title": "Sample: Lecture / Chart?",
            "duration": 185,
            "channel": "Demo Channel",
            "filesize_approx": 4096,
        }}))
    raise SystemExit(0)
if "-o" in args:
    out_tpl = args[args.index("-o") + 1]
    out_file = pathlib.Path(out_tpl.replace("%(ext)s", "mp4"))
    out_file.parent.mkdir(parents=True, exist_ok=True)
    print("vrd:1024:2048:2048", flush=True)
    print("vrd:2048:2048:2048", flush=True)
    print("[Merger] Merging formats into mp4", flush=True)
    out_file.write_bytes(b"FAKE-MP4-BYTES-" + b"x" * 2048)
    raise SystemExit(0)
raise SystemExit(1)
"""
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class YtDlpTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_youtube_url_validation_and_injection_blocks(self) -> None:
        self.assertEqual(
            ytdlp.validate_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        self.assertEqual(
            ytdlp.validate_youtube_url("http://youtu.be/abc_123#t=10"),
            "https://youtu.be/abc_123",
        )
        self.assertEqual(
            ytdlp.validate_youtube_url("https://m.youtube.com/shorts/short01"),
            "https://m.youtube.com/shorts/short01",
        )
        self.assertEqual(
            ytdlp.validate_youtube_url("https://www.youtube.com/live/live01"),
            "https://www.youtube.com/live/live01",
        )
        self.assertEqual(
            ytdlp.validate_youtube_url("youtu.be/abc_123"),
            "https://youtu.be/abc_123",
        )
        self.assertEqual(
            ytdlp.validate_youtube_url("www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        self.assertEqual(
            ytdlp.validate_youtube_url("https://www.youtube.com/watch/?v=dQw4w9WgXcQ"),
            "https://www.youtube.com/watch/?v=dQw4w9WgXcQ",
        )

        for bad in (
            "",
            "--exec=echo",
            "file:///etc/passwd",
            "http://127.0.0.1:8766/api/health",
            "https://evil.example.com/watch?v=123",
            "https://www.youtube.com/playlist?list=PL12345",
            "https://www.youtube.com/watch",
            "https://youtu.be/",
            "https://www.youtube.com/@channel",
        ):
            with self.subTest(url=bad), self.assertRaises(ValueError):
                ytdlp.validate_youtube_url(bad)

    def test_ytdlp_version_parsing_and_comparison(self) -> None:
        self.assertTrue(ytdlp.is_newer_ytdlp("2026.04.01", "2026.03.15"))
        self.assertTrue(ytdlp.is_newer_ytdlp("2026.03.15.1", "2026.03.15"))
        self.assertFalse(ytdlp.is_newer_ytdlp("2026.03.15", "2026.03.15"))
        self.assertFalse(ytdlp.is_newer_ytdlp("2026.02.28", "2026.03.15"))
        with self.assertRaises(ValueError):
            ytdlp.parse_ytdlp_version("2026.03.15-nightly")

    def test_safe_install_update_smoke_gate_and_rollback(self) -> None:
        release_dir = self.root / "releases"
        release_dir.mkdir()
        srv, base_url = _serve_directory(release_dir)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        def publish_release(
            version: str,
            *,
            prerelease: bool = False,
            broken: bool = False,
            bad_sha: bool = False,
        ) -> None:
            bin_file = release_dir / "yt-dlp"
            sha = _write_mock_ytdlp_script(bin_file, version=version, broken=broken)
            shown_sha = ("0" * 64) if bad_sha else sha
            (release_dir / "SHA2-256SUMS").write_text(
                f"{shown_sha}  yt-dlp\n", encoding="utf-8"
            )
            manifest = {
                "tag_name": version,
                "prerelease": prerelease,
                "draft": False,
                "published_at": "2026-12-18T00:00:00Z",
                "html_url": f"{base_url}/release",
                "assets": [
                    {"name": "yt-dlp", "browser_download_url": f"{base_url}/yt-dlp"},
                    {
                        "name": "SHA2-256SUMS",
                        "browser_download_url": f"{base_url}/SHA2-256SUMS",
                    },
                ],
            }
            (release_dir / "latest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

        env = {"VIDEOKNOW_YTDLP_RELEASE_URL": f"{base_url}/latest.json"}
        with patch.dict(os.environ, env):
            # 1. Prerelease rejected.
            publish_release("2026.03.01", prerelease=True)
            with self.assertRaisesRegex(ValueError, "prerelease"):
                ytdlp.install_or_update_ytdlp(self.root)

            # 2. Bad checksum rejected before install.
            publish_release("2026.03.01", bad_sha=True)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                ytdlp.install_or_update_ytdlp(self.root)
            self.assertFalse(ytdlp.managed_ytdlp_path(self.root).exists())

            # 3. Valid v2026.03.01 installs cleanly.
            publish_release("2026.03.01")
            installed = ytdlp.install_or_update_ytdlp(self.root)
            self.assertEqual(installed["version"], "2026.03.01")
            self.assertTrue(ytdlp.managed_ytdlp_path(self.root).is_file())

            # 4. Broken binary fails smoke verification and preserves v2026.03.01!
            publish_release("2026.05.01", broken=True)
            with self.assertRaisesRegex(RuntimeError, "smoke"):
                ytdlp.install_or_update_ytdlp(self.root)
            _, _, current_ver = ytdlp.resolve_ytdlp_command(self.root)
            self.assertEqual(current_ver, "2026.03.01")

            # 5. Valid v2026.04.01 updates cleanly and backs up v2026.03.01.
            publish_release("2026.04.01")
            updated = ytdlp.install_or_update_ytdlp(self.root)
            self.assertEqual(updated["version"], "2026.04.01")
            self.assertEqual(updated["previous_version"], "2026.03.01")
            self.assertTrue(ytdlp.previous_ytdlp_path(self.root).is_file())

            # 6. Rollback restores v2026.03.01 cleanly.
            restored = ytdlp.rollback_ytdlp(self.root)
            self.assertEqual(restored["version"], "2026.03.01")
            _, _, after_ver = ytdlp.resolve_ytdlp_command(self.root)
            self.assertEqual(after_ver, "2026.03.01")
            self.assertFalse(ytdlp.previous_ytdlp_path(self.root).exists())

    def test_probe_rejects_live_stream_and_parses_metadata(self) -> None:
        mock_bin = self.root / "mock_ytdlp.py"
        _write_mock_ytdlp_script(mock_bin, version="2026.04.01")
        with patch.dict(os.environ, {"VIDEOKNOW_YTDLP_BIN": str(mock_bin)}):
            info = ytdlp.probe_youtube_video(
                "https://www.youtube.com/watch?v=abc123XYZ", root=self.root
            )
            self.assertEqual(info["video_id"], "abc123XYZ")
            self.assertEqual(
                info["display_name"], "Sample_ Lecture _ Chart_ [abc123XYZ].mp4"
            )
            self.assertEqual(info["duration"], 185)
            self.assertEqual(info["estimated_size"], 4096)

            with self.assertRaisesRegex(ValueError, "실시간"):
                ytdlp.probe_youtube_video(
                    "https://www.youtube.com/watch?v=live_now", root=self.root
                )

    def test_e2e_server_youtube_probe_download_and_job_submit(self) -> None:
        mock_bin = self.root / "mock_ytdlp.py"
        _write_mock_ytdlp_script(mock_bin, version="2026.04.01")

        state = self.root / "library/gui"
        config_dir = self.root / "config"
        config_dir.mkdir(parents=True)
        config_path = config_dir / "pipeline.toml"
        export_dir = self.root / "exports"
        export_dir.mkdir()
        shutil.copy2(REPO_ROOT / "config/pipeline.toml", config_path)
        config_path.write_text(
            config_path.read_text(encoding="utf-8").replace(
                'directory = "@downloads"', f'directory = "{export_dir}"'
            ),
            encoding="utf-8",
        )
        assets = self.root / "web/dist"
        assets.mkdir(parents=True)
        (assets / "index.html").write_text("ok", encoding="utf-8")

        with patch.dict(os.environ, {"VIDEOKNOW_YTDLP_BIN": str(mock_bin)}):
            jobs = Jobs(state, config_path)
            workspace = gui_server.Workspace(jobs)
            workspace.youtube = ytdlp.YouTubeManager(jobs, self.root)
            srv = gui_server.Server(("127.0.0.1", 0), workspace, assets)
            Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)

            origin = f"http://127.0.0.1:{srv.server_port}"

            # 1. Status reflects managed mock yt-dlp.
            code, st = _http_json(f"{origin}/api/youtube/status")
            self.assertEqual(code, 200)
            self.assertTrue(st["installed"])
            self.assertEqual(st["current_version"], "2026.04.01")

            # 2. Probe URL.
            code, probed = _http_json(
                f"{origin}/api/youtube/probe",
                method="POST",
                body={"url": "https://youtu.be/abc123XYZ"},
                origin=origin,
            )
            self.assertEqual(code, 200)
            self.assertEqual(probed["video_id"], "abc123XYZ")

            # 3. Start download and poll until done.
            job_id = "0123456789abcdef0123456789abcdef"
            code, dl = _http_json(
                f"{origin}/api/youtube/download",
                method="POST",
                body={
                    "id": job_id,
                    "url": probed["canonical_url"],
                    "name": probed["display_name"],
                },
                origin=origin,
            )
            self.assertEqual(code, 200)

            deadline = time.monotonic() + 15.0
            while (
                dl["state"] in {"starting", "downloading", "merging"}
                and time.monotonic() < deadline
            ):
                time.sleep(0.1)
                code, dl = _http_json(f"{origin}/api/youtube/download/{job_id}")
                self.assertEqual(code, 200)

            self.assertEqual(dl["state"], "done", dl)
            self.assertGreater(dl["done_bytes"], 2000)

            job_dir = jobs.folder(job_id)
            self.assertTrue((job_dir / "video.mp4").is_file())
            self.assertTrue((job_dir / "video.json").is_file())

            # 4. Submit downloaded video directly into the existing Jobs pipeline!
            code, submitted = _http_json(
                f"{origin}/api/jobs",
                method="POST",
                body={
                    "id": job_id,
                    "has_srt": False,
                    "options": {
                        "output_mode": "subtitle",
                        "language": "auto",
                        "output_language": "original",
                        "ocr_language": "auto",
                        "profile": "general",
                        "audio_preset": "clean",
                        "sample_seconds": None,
                        "ko_correction": False,
                        "use_local_stt": True,
                        "prepare_only": False,
                        "document_tags": {"format": None, "topics": [], "screens": []},
                    },
                },
                origin=origin,
            )
            self.assertEqual(code, 202, submitted)
            self.assertEqual(submitted["id"], job_id)
            self.assertEqual(submitted["state"], "queued")

    def test_two_tier_venv_vs_managed_precedence_and_ensure_safe(self) -> None:
        release_dir = self.root / "releases"
        release_dir.mkdir()
        srv, base_url = _serve_directory(release_dir)
        self.addCleanup(srv.shutdown)
        self.addCleanup(srv.server_close)

        def publish_release(version: str) -> None:
            bin_file = release_dir / "yt-dlp"
            sha = _write_mock_ytdlp_script(bin_file, version=version)
            (release_dir / "SHA2-256SUMS").write_text(
                f"{sha}  yt-dlp\n", encoding="utf-8"
            )
            manifest = {
                "tag_name": version,
                "prerelease": False,
                "draft": False,
                "published_at": "2026-12-18T00:00:00Z",
                "html_url": f"{base_url}/release",
                "assets": [
                    {"name": "yt-dlp", "browser_download_url": f"{base_url}/yt-dlp"},
                    {
                        "name": "SHA2-256SUMS",
                        "browser_download_url": f"{base_url}/SHA2-256SUMS",
                    },
                ],
            }
            (release_dir / "latest.json").write_text(
                json.dumps(manifest), encoding="utf-8"
            )

        venv_cmd = [str(self.root / ".venv/bin/python"), "-m", "yt_dlp"]
        with patch.object(
            ytdlp, "_resolve_venv_ytdlp", return_value=(venv_cmd, "2026.12.12")
        ):
            # 1. Without managed binary, .venv baseline is resolved.
            cmd, source, ver = ytdlp.resolve_ytdlp_command(self.root)
            self.assertEqual(cmd, venv_cmd)
            self.assertEqual(source, "venv")
            self.assertEqual(ver, "2026.12.12")

            # 2. Hot-updating to newer managed release selects managed overlay.
            publish_release("2026.12.20")
            with patch.dict(
                os.environ, {"VIDEOKNOW_YTDLP_RELEASE_URL": f"{base_url}/latest.json"}
            ):
                self.assertEqual(ytdlp.ensure_safe_ytdlp(self.root), 0)
            cmd, source, ver = ytdlp.resolve_ytdlp_command(self.root)
            self.assertEqual(source, "managed")
            self.assertEqual(ver, "2026.12.20")

            # 3. Rollback without .prev removes managed overlay and falls back to .venv.
            restored = ytdlp.rollback_ytdlp(self.root)
            self.assertEqual(restored["version"], "2026.12.12")
            self.assertFalse(ytdlp.managed_ytdlp_path(self.root).exists())
            _, source, ver = ytdlp.resolve_ytdlp_command(self.root)
            self.assertEqual(source, "venv")
            self.assertEqual(ver, "2026.12.12")

            # 4. Re-install managed 2026.12.20, then simulate a newer .venv 2027.01.10.
            with patch.dict(
                os.environ, {"VIDEOKNOW_YTDLP_RELEASE_URL": f"{base_url}/latest.json"}
            ):
                ytdlp.install_or_update_ytdlp(self.root)

        with patch.object(
            ytdlp, "_resolve_venv_ytdlp", return_value=(venv_cmd, "2027.01.10")
        ):
            _, source, ver = ytdlp.resolve_ytdlp_command(self.root)
            self.assertEqual(source, "venv")
            self.assertEqual(ver, "2027.01.10")

            # 5. Offline ensure_safe_ytdlp exits 0 when .venv baseline exists.
            with patch.dict(
                os.environ,
                {"VIDEOKNOW_YTDLP_RELEASE_URL": f"{base_url}/missing-404.json"},
            ):
                self.assertEqual(ytdlp.ensure_safe_ytdlp(self.root), 0)


if __name__ == "__main__":
    unittest.main()
