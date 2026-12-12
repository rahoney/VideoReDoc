"""Run from a checkout with python -m unittest discover -s tests -p test_installation.py."""
import fcntl
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.macos import build_app, stage
from videoknow import audio


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.runtime = self.root / "Mac App"
        self.queue = self.runtime / "library/gui-macos"

    def test_update_rolls_back_after_build_and_holds_both_locks(self):
        stage.stage(self.runtime, copy_models=False)
        old = ("videoknow/old.py", ".venv/bin/old", ".venv-mlx-tts/.ready", "web/dist/index.html",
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
        env = self.root / ".venv-tts"
        (env / "bin").mkdir(parents=True)
        python = env / "bin/python"
        python.symlink_to(sys.executable)
        (env / "pyvenv.cfg").touch()
        with (patch.object(audio, "ROOT", self.root), patch.dict(os.environ, {}, clear=True),
              patch.object(sys, "executable", "/usr/bin/python3")):
            self.assertIsNone(audio.tts_python())
            with self.assertRaisesRegex(ValueError, "기본 설치") as error:
                audio.AudioMaker(self.root / "audio").request({"lines": [{"speaker": "A", "text": "안녕하세요"}]})
            self.assertNotIn("--with-audio", str(error.exception))
            for name in ("pip", "torch", "torchaudio", "qwen_tts", "soundfile"):
                module = env / "lib/python3.12/site-packages" / name
                module.mkdir(parents=True)
                (module.with_suffix(".py") if name == "soundfile" else module / "__init__.py").touch()
            self.assertEqual(audio.tts_python(), python)
            (env / ".installing").touch()
            self.assertIsNone(audio.tts_python())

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
        for script in ("install.sh", "install-linux.sh", "install_guard.py"):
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
        shell(self.root / ".venv/bin/python", 'touch "$HOME/main-install"')
        shell(tools / "python3.12", """if [[ $1 == --version ]]; then echo 3.12; exit; fi
mkdir -p "$3/bin"
touch "$3/pyvenv.cfg"
cp "$HOME/interpreter" "$3/bin/python"
[[ -e "$HOME/repaired" ]] || exit 1
touch "$3/pip" """)
        shell(self.root / "interpreter", """root=$(dirname "$(dirname "$0")")
if [[ "$*" == '-m venv '* ]]; then exec python3.12 "$@"; fi
if [[ "$*" == *'pip --version'* ]]; then test -f "$root/pip"; fi
if [[ "$*" == *'pip install'* ]]; then
    echo called >> "$root/writes"
    [[ ! -f "$HOME/pip-fail" ]] || exit 75
    lib="$root/lib/python3.12/site-packages"
    for name in pip torch torchaudio qwen_tts; do
        mkdir -p "$lib/$name"
        touch "$lib/$name/__init__.py"
    done
    touch "$lib/soundfile.py"
fi
if [[ "$*" == *snapshot_download* ]]; then test -f "$HOME/download-ok"; fi""")
        env = dict(PATH=f"{tools}:/usr/bin:/bin", HOME=str(self.root))

        def install(*args):
            return subprocess.run(["/bin/bash", scripts / "install.sh", "--no-shortcut", *args],
                                  capture_output=True, text=True, env=env, timeout=15)

        return install

    def test_linux_retry_after_partial_venv(self):
        install = self.linux_fixture()
        voice = self.root / ".venv-tts"
        self.assertNotEqual(install().returncode, 0)
        self.assertTrue(list(self.root.glob(".venv-tts.incomplete.*/environment/bin/python")))
        shutil.copytree(next(self.root.glob(".venv-tts.incomplete.*/environment")), voice)
        (self.root / "repaired").touch()
        self.assertNotEqual(install("--check").returncode, 0)
        self.assertNotEqual(install().returncode, 0)
        self.assertTrue((voice / ".installing").exists())
        self.assertTrue(list(self.root.glob(".venv-tts.incomplete.*/environment/bin/python")))
        (self.root / "download-ok").touch()
        result = install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((voice / ".ready").exists())
        self.assertFalse((voice / ".installing").exists())
        self.assertEqual(install("--check").returncode, 0)

    def test_linux_update_does_not_write_to_active_voice_until_success(self):
        install = self.linux_fixture()
        (self.root / "repaired").touch()
        download = self.root / "download-ok"
        download.touch()
        result = install()
        self.assertEqual(result.returncode, 0, result.stderr)
        active = self.root / ".venv-tts"
        other = self.root / ".venv-tts-alt"
        (active / ".ready").unlink()  # A working legacy install without a marker.
        with patch.object(audio, "ROOT", self.root), patch.dict(os.environ, {}, clear=True):
            for _ in range(2):
                self.assertEqual(audio.tts_python(), active / "bin/python")
                writes = (active / "writes").read_text()
                failure = self.root / "pip-fail"
                failure.touch()
                self.assertEqual(install().returncode, 75)
                failure.unlink()
                self.assertEqual(audio.tts_python(), active / "bin/python")
                download.unlink()
                self.assertNotEqual(install().returncode, 0)
                self.assertEqual(install("--check").returncode, 0)
                self.assertEqual(audio.tts_python(), active / "bin/python")
                self.assertFalse((active / ".installing").exists())
                self.assertTrue((other / ".installing").exists())
                download.touch()
                result = install()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((active / "writes").read_text(), writes)
                self.assertEqual(audio.tts_python(), other / "bin/python")
                active, other = other, active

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
