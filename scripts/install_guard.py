"""Keep the GUI worker and new SQLite writes out of an installation."""
from contextlib import closing, contextmanager, ExitStack, suppress
import fcntl
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys

BUSY = "영상 처리·저장 대기 작업을 완료하고 서버를 종료한 뒤 다시 설치하세요."


def lock_file(stack, path, message):
    path.parent.mkdir(parents=True, exist_ok=True)
    file = stack.enter_context(path.open("a"))
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit(message) from None


@contextmanager
def idle_queue(queue):
    with ExitStack() as stack:
        lock_file(stack, queue / "worker.lock", BUSY)
        db_path = queue / "queue.sqlite"
        if db_path.exists():
            # A supervisor survives launcher exit. Also prevent a new submission after the check.
            try:
                db = stack.enter_context(closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True, timeout=0)))
                db.execute("BEGIN IMMEDIATE")
                pending = db.execute("""SELECT 1 FROM jobs WHERE state IN
                    ('running','queued','cloud_queued','export_queued','cleaning') LIMIT 1""").fetchone()
            except sqlite3.Error as exc:
                raise SystemExit(f"작업 대기열을 확인할 수 없어 설치를 중단합니다. {exc}") from exc
            if pending:
                raise SystemExit(BUSY)
        yield


def run_step(target, cmd):
    # Stop the whole build (including npm/uv children) before restoring their files.
    with subprocess.Popen(cmd, cwd=target, start_new_session=True) as proc:
        try:
            status = proc.wait()
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            raise
        if status:
            raise subprocess.CalledProcessError(status, cmd)


def interrupt(signum, frame):
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        with idle_queue(Path.cwd() / "library/gui"):
            run_step(Path.cwd(), ["/bin/bash", "scripts/install-linux.sh", *sys.argv[1:]])
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from None
