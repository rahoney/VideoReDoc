"""Keep the GUI worker and new SQLite writes out of an installation."""
from contextlib import closing, contextmanager, ExitStack, suppress
import fcntl
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile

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
        # The first GUI can otherwise create a new DB after the existence check.
        lock_file(stack, queue / "install.lock", "GUI 서버를 종료한 뒤 다시 설치하세요.")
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


def clone(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        # APFS copy-on-write keeps large model files independent without duplicating their blocks.
        subprocess.run(["/bin/cp", "-cpR", source, dest], check=True)
    elif source.is_dir():
        shutil.copytree(source, dest, symlinks=True)
    else:
        shutil.copy2(source, dest)


@contextmanager
def rollback_on_error(target, names):
    # Venv entry points and editable installs embed absolute paths. Keep these paths stable.
    # Never snapshot or replace library/, logs/, config/ or .env.
    backup = Path(tempfile.mkdtemp(prefix=".vrd-backup-", dir=target))
    saved = backup / "saved"
    failed = backup / "failed"
    try:
        for name in names:
            current = target / name
            if current.is_symlink() or current.resolve() != current:
                raise ValueError(f"설치 대상의 심볼릭 링크를 확인하세요. {current}")
            if current.exists():
                clone(current, saved / name)
    except BaseException:
        shutil.rmtree(backup, ignore_errors=True)
        raise
    try:
        yield
    except BaseException:
        try:
            for name in names:
                current = target / name
                if current.exists() or current.is_symlink():
                    (failed / name).parent.mkdir(parents=True, exist_ok=True)
                    current.rename(failed / name)
                if (saved / name).exists():
                    (saved / name).rename(current)
        except BaseException:
            print(f"자동 복구에 실패했습니다. 백업 보존 위치 {backup}", file=sys.stderr)
            raise
        print("설치 실패로 변경 사항을 되돌렸습니다.", file=sys.stderr)
        shutil.rmtree(backup, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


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
        with ExitStack() as stack:
            root = Path.cwd()
            lock_file(stack, root / "logs/gui-launch.lock", "실행 창과 서버를 닫은 뒤 다시 설치하세요.")
            stack.enter_context(idle_queue(root / "library/gui"))
            stack.enter_context(rollback_on_error(root, (".venv", "web/dist", "web/node_modules", "videoredoc.egg-info")))
            run_step(root, ["/bin/bash", "scripts/install-linux.sh", *sys.argv[1:]])
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from None
