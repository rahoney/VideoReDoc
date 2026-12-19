"""Run from a checkout with python -m unittest discover -s tests -p test_installation.py."""
import fcntl
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from scripts.macos import build_app, stage
from scripts.install_guard import idle_queue
from videoknow import audio, paths, tts_worker
from videoknow.gui import server
from videoknow.gui.jobs import Jobs, installed_runtime


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.runtime = self.root / "Mac App"
        self.queue = self.runtime / "library/gui-macos"

    def test_update_rolls_back_after_build_and_holds_both_locks(self):
        stage.stage(self.runtime, copy_models=False)
        old = ("videoknow/old.py", ".venv/bin/old", ".venv/.tts-ready", "web/dist/index.html",
               "data/assets/models/test", "config/pipeline.toml", "library/example", ".env")
        for name in old:
            file = self.runtime / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("before")
        (self.runtime / "data/assets/stt").mkdir()

        def inject(target, cmd):
            self.assertEqual(target, self.runtime)
            self.assertFalse((self.runtime / old[0]).exists())
            for lock in (self.runtime / "logs/mac-launch.lock", self.queue / "worker.lock"):
                with lock.open("a") as f, self.assertRaises(BlockingIOError):
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if str(cmd[0]) == "/bin/bash":
                for name in old[1:5]:
                    (self.runtime / name).write_text("partial")
                return
            self.assertEqual(cmd[1], "scripts/macos/build_app.py")
            raise subprocess.CalledProcessError(77, cmd)

        with patch.object(stage, "run_step", side_effect=inject), self.assertRaises(subprocess.CalledProcessError):
            stage.stage(self.runtime, copy_models=True, install=True)
        for name in old:
            self.assertEqual((self.runtime / name).read_text(), "before", name)
        stage.stage(self.runtime, copy_models=False)
        self.assertFalse((self.runtime / old[0]).exists())
        self.assertEqual((self.runtime / "config/pipeline.toml").read_text(), "before")

    def test_only_current_assets_are_used_or_backed_up(self):
        old = self.root / "data/o-assets"
        current = self.root / "data/assets"
        old.mkdir(parents=True)
        (old / "do-not-touch").write_text("saved")
        self.assertEqual(paths.default_assets(self.root), current)
        with patch.object(stage, "SOURCE", self.root), patch.object(stage, "run_step") as run:
            stage.stage(self.root, copy_models=True, install=True, desktop=False)
            self.assertEqual((old / "do-not-touch").read_text(), "saved")
            old.rename(self.root / "previous")
            old.symlink_to("assets")
            for _ in range(2):
                stage.stage(self.root, copy_models=True, install=True, desktop=False)
                self.assertTrue(old.is_symlink())
                current.mkdir(exist_ok=True)
            self.assertEqual(run.call_count, 3)
            # Keep the safety check on the real install target.
            current.rmdir()
            current.symlink_to(self.root / "previous")
            with self.assertRaises(ValueError):
                stage.stage(self.root, copy_models=True, install=True, desktop=False)

    def test_worker_and_queued_jobs_prevent_replacement(self):
        stage.stage(self.runtime, copy_models=False)
        sentinel = self.runtime / "videoknow/old.py"
        sentinel.touch()
        self.queue.mkdir(parents=True)
        for lock in (self.runtime / "logs/mac-launch.lock", self.queue / "worker.lock"):
            with lock.open("a") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                with self.assertRaises(SystemExit):
                    stage.stage(self.runtime, copy_models=False)
        db = sqlite3.connect(self.queue / "queue.sqlite")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE jobs (state TEXT)")
        db.execute("INSERT INTO jobs VALUES ('queued')")
        for state in ("queued", "running", "cloud_queued", "export_queued", "cleaning"):
            db.execute("UPDATE jobs SET state=?", (state,))
            db.commit()
            with self.subTest(state=state), self.assertRaises(SystemExit):
                stage.stage(self.runtime, copy_models=False)
            self.assertTrue(sentinel.exists())
        db.execute("UPDATE jobs SET state='saved'")
        db.commit()
        stage.stage(self.runtime, copy_models=False)
        self.assertFalse(sentinel.exists())

    def test_missing_voice_instructions_and_incomplete_install(self):
        python = self.root / ".venv/bin/python"
        cache = Mock(return_value=None)
        with (patch.dict(os.environ, {}, clear=True), patch.object(sys, "platform", "linux"),
              patch.object(sys, "executable", str(python)), patch.object(audio, "find_spec", return_value=True) as find,
              patch.dict(sys.modules, {"huggingface_hub": SimpleNamespace(try_to_load_from_cache=cache)})):
            self.assertIsNone(audio.tts_python())
            with self.assertRaisesRegex(ValueError, "기본 설치") as error:
                audio.AudioMaker(self.root / "audio").request({"lines": [{"speaker": "A", "text": "안녕하세요"}]})
            self.assertNotIn("--with-audio", str(error.exception))
            cache.return_value = "cached"
            self.assertEqual(audio.tts_python(), python)
            cache.side_effect = PermissionError
            self.assertIsNone(audio.tts_python())
            self.assertTrue(audio.AudioMaker(self.root, engine=lambda: ("api", None)).available())
            cache.side_effect = None
            find.side_effect = lambda name: name != "qwen_tts"
            self.assertIsNone(audio.tts_python())

    def test_mac_voice_requires_verified_weights_in_main_environment(self):
        model = self.root / "data/assets/tts/qwen3-0.6b-mlx"
        (model / "speech_tokenizer").mkdir(parents=True)
        (model / "model.safetensors").touch()
        with (patch.dict(os.environ, {}, clear=True), patch.object(sys, "platform", "darwin"),
              patch.object(audio, "ROOT", self.root), patch.object(sys, "prefix", str(self.root)),
              patch.object(audio, "find_spec", return_value=True)):
            self.assertIsNone(audio.tts_python())
            (self.root / ".tts-ready").touch()
            self.assertIsNone(audio.tts_python())
            (model / "speech_tokenizer/model.safetensors").touch()
            self.assertEqual(audio.tts_python(), Path(sys.executable))

    def test_torch_voice_passes_a_local_snapshot_to_the_tokenizer(self):
        snapshot = Mock(return_value=str(self.root / "local model"))
        model = Mock()
        torch = SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False), float32="float32")
        with patch.dict(os.environ), patch.dict(sys.modules, {
            "torch": torch,
            "huggingface_hub": SimpleNamespace(snapshot_download=snapshot),
            "qwen_tts": SimpleNamespace(Qwen3TTSModel=model),
        }):
            tts_worker.torch_speaker({"voices": {}})
            snapshot.assert_called_once_with(tts_worker.MODEL, local_files_only=True)
            self.assertEqual(model.from_pretrained.call_args.args, (snapshot.return_value,))
            snapshot.side_effect = FileNotFoundError
            with self.assertRaisesRegex(RuntimeError, "기본 설치"):
                tts_worker.torch_speaker({"voices": {}})
            self.assertEqual(model.from_pretrained.call_count, 1)

    def test_app_publish_restores_or_keeps_a_recoverable_backup(self):
        target = self.root / "VideoReDoc.app"
        target.mkdir()
        (target / "old").touch()
        rename = Path.rename
        for double_failure in (False, True):
            with tempfile.TemporaryDirectory(dir=self.root) as folder:
                new = Path(folder) / target.name
                new.mkdir()

                def move(path, dest):
                    if dest == target and (path == new or double_failure):
                        raise OSError("rename failed")
                    return rename(path, dest)

                with patch.object(Path, "rename", move), self.assertRaises(
                        RuntimeError if double_failure else OSError) as error:
                    build_app.publish(new, target)
            if double_failure:
                backup, = self.root.glob("VideoReDoc Recovery */previous.app")
                self.assertIn(str(backup), str(error.exception))
                self.assertTrue((backup / "old").is_file())
            else:
                self.assertTrue((target / "old").is_file())
                self.assertFalse(list(self.root.glob("VideoReDoc Recovery *")))

    def linux_fixture(self):
        tools = self.root / "tools"
        scripts = self.root / "scripts"
        scripts.mkdir()
        for script in ("install.sh", "install-linux.sh", "install-deps.sh", "install_guard.py"):
            shutil.copyfile(stage.SOURCE / "scripts" / script, scripts / script)

        def shell(path, body):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
            path.chmod(0o700)

        shell(tools / "uname", "echo Linux")
        shell(tools / "uv", "exit 1")
        shell(tools / "ffmpeg", "echo libwebp libmp3lame")
        for name in ("ffprobe", "npm", "node"):
            shell(tools / name, "exit 0")
        (tools / "python3.14").symlink_to(sys.executable)
        shutil.copyfile(stage.SOURCE / "requirements.txt", self.root / "requirements.txt")
        shell(self.root / ".venv/bin/python", """if [[ "$*" == *"pip show "* ]]; then exit 1; fi
if [[ "$*" == *"pip install "* ]]; then
    touch "$HOME/main-install"
    echo "$*" >> .venv/writes
    if [[ "$*" == *" -r "* ]]; then cat "${!#}" > .venv/requirements; fi
    [[ ! -f "$HOME/pip-fail" ]] || exit 75
fi
if [[ "$*" == *"--install-torch"* ]]; then
    touch .venv/voice-checked
    test -f "$HOME/download-ok"
fi
if [[ "$*" == *"videoknow.ytdlp ensure-safe"* ]]; then
    touch .venv/ytdlp-checked
fi""")
        (self.root / ".venv/pyvenv.cfg").touch()
        env = dict(PATH=f"{tools}:/usr/bin:/bin", HOME=str(self.root))

        def install(*args):
            return subprocess.run(["/bin/bash", scripts / "install.sh", "--no-shortcut", *args],
                                  capture_output=True, text=True, env=env, timeout=15)

        return install

    def test_linux_one_interpreter_and_skip_assets(self):
        install = self.linux_fixture()
        (self.root / "download-ok").touch()
        result = install("--check")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "main-install").exists())
        env = self.root / ".venv"
        result = install("--skip-assets")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("qwen-tts", (env / "requirements").read_text())
        self.assertIn("faster-whisper", (env / "requirements").read_text())
        self.assertIn("yt-dlp[default]>=2026.12.12", (env / "requirements").read_text())
        self.assertFalse((env / "voice-checked").exists())
        self.assertFalse((env / "ytdlp-checked").exists())
        result = install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((env / "voice-checked").exists())
        self.assertTrue((env / "ytdlp-checked").exists())
        self.assertEqual((env / "requirements").read_text(), (self.root / "requirements.txt").read_text())
        self.assertEqual(list(self.root.glob(".venv*")), [env])

    def test_mac_voice_install_uses_current_interpreter(self):
        from scripts.macos import install_audio
        with (patch.object(sys, "prefix", str(self.root)), patch.object(install_audio, "WEIGHTS", {}),
              patch.object(install_audio, "snapshot_download"), patch.object(subprocess, "run") as run):
            install_audio.install()
            run.assert_called_once_with([sys.executable, "videoknow/tts_worker.py", "--check-mlx"], check=True)
            self.assertTrue((self.root / ".tts-ready").is_file())
            run.side_effect = subprocess.CalledProcessError(1, [])
            with self.assertRaises(subprocess.CalledProcessError):
                install_audio.install()
            self.assertFalse((self.root / ".tts-ready").exists())

    def test_first_gui_and_direct_server_cannot_start_during_install(self):
        queue = self.root / "library/gui"
        config = self.root / "config.toml"
        with idle_queue(queue), patch.object(server, "DEFAULT_STATE", queue), patch.object(server, "_serve") as run:
            with self.assertRaisesRegex(RuntimeError, "설치"):
                server.serve(8766, self.root / "custom", config)
            run.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, "설치"):
                Jobs(queue, config)
            self.assertFalse((queue / "queue.sqlite").exists())
        self.assertEqual(Jobs(queue, config).all(), [])
        with installed_runtime(queue), self.assertRaises(SystemExit):
            with idle_queue(queue):
                self.fail("installer entered while GUI was running")

    def test_linux_launcher_and_installer_exclude_each_other(self):
        install = self.linux_fixture()
        logs = self.root / "logs"
        logs.mkdir()
        with (logs / "gui-launch.lock").open("a") as launch:
            fcntl.flock(launch, fcntl.LOCK_EX)
            self.assertNotEqual(install("--skip-assets").returncode, 0)
            self.assertFalse((self.root / "main-install").exists())
            shutil.copyfile(stage.SOURCE / "scripts/open-gui.sh", self.root / "scripts/open-gui.sh")
            with idle_queue(self.root / "library/gui"):
                result = subprocess.run(["/bin/bash", "scripts/open-gui.sh", "--no-browser"], cwd=self.root,
                                        capture_output=True, text=True, timeout=5)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Wait for the VideoReDoc installation to finish", result.stderr)

    def test_linux_failed_update_preserves_installed_environment(self):
        install = self.linux_fixture()
        env = self.root / ".venv"
        (env / "writes").write_text("previous")
        download = self.root / "download-ok"
        failure = self.root / "pip-fail"
        failure.touch()
        self.assertEqual(install().returncode, 75)
        self.assertEqual((env / "writes").read_text(), "previous")
        failure.unlink()
        self.assertNotEqual(install().returncode, 0)
        self.assertEqual((env / "writes").read_text(), "previous")
        self.assertFalse((env / "voice-checked").exists())
        download.touch()
        result = install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((env / "voice-checked").exists())
        self.assertFalse(list(self.root.glob(".vrd-backup-*")))

    def test_linux_refuses_linked_environment(self):
        install = self.linux_fixture()
        env = self.root / ".venv"
        previous = self.root / "other"
        env.rename(previous)
        env.symlink_to(previous)
        self.assertNotEqual(install().returncode, 0)
        self.assertFalse((previous / "writes").exists())

    def test_linux_busy_queue_blocks_install_and_remains_locked_through_build(self):
        install = self.linux_fixture()
        queue = self.root / "library/gui"
        self.assertEqual(install("--check").returncode, 0)
        self.assertFalse(queue.exists())
        queue.mkdir(parents=True)
        with (queue / "worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertNotEqual(install("--skip-assets").returncode, 0)
        db = sqlite3.connect(queue / "queue.sqlite", timeout=0)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE jobs (state TEXT)")
        db.execute("INSERT INTO jobs VALUES ('running')")
        for state in ("running", "queued", "cloud_queued", "export_queued", "cleaning"):
            db.execute("UPDATE jobs SET state=?", (state,))
            db.commit()
            with self.subTest(state=state):
                self.assertNotEqual(install().returncode, 0)
        db.execute("UPDATE jobs SET state='saved'")
        self.assertNotEqual(install().returncode, 0)  # Another writer still owns SQLite.
        db.commit()
        self.assertFalse((self.root / "main-install").exists())
        (self.root / "tools/npm").write_text("""#!/bin/bash
[[ $1 == run ]] || exit 0
exec python3.14 - <<'PYTHON'
from pathlib import Path
import fcntl, sqlite3
with open('library/gui/worker.lock', 'a') as f:
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        pass
    else:
        raise AssertionError('worker unlocked')
db = sqlite3.connect('library/gui/queue.sqlite', timeout=0)
try:
    db.execute('BEGIN IMMEDIATE')
except sqlite3.OperationalError as exc:
    assert 'locked' in str(exc)
else:
    raise AssertionError('queue unlocked')
Path('locks-checked').touch()
PYTHON
""")
        result = install("--skip-assets")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.root / "locks-checked").is_file())
        db.execute("BEGIN IMMEDIATE")
        with (queue / "worker.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
