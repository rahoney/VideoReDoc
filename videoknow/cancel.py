"""Cooperative per-job cancellation and isolated child-process termination."""

from __future__ import annotations

import contextvars
import os
import signal
import subprocess  # nosec B404
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import Any

_ORIG_SUBPROCESS_RUN = subprocess.run


class JobCancelled(BaseException):
    """Raised when the current background job has been cancelled by the user.

    Inherits from BaseException so generic `except Exception:` blocks inside
    pipelines do not swallow cancellation, while `with`/`finally` blocks still
    clean up locks, temp files, and subprocesses cleanly.
    """


def terminate_process_group(proc: subprocess.Popen[Any], *, grace: float = 2.0) -> None:
    """Terminate a subprocess and its process group safely without affecting sibling jobs."""
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
        if pgid == os.getpgid(0):
            proc.terminate()
        else:
            os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        with suppress(OSError):
            proc.terminate()
    deadline = time.monotonic() + max(0.0, grace)
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if proc.poll() is not None:
        return
    try:
        pgid = os.getpgid(proc.pid)
        if pgid == os.getpgid(0):
            proc.kill()
        else:
            os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        with suppress(OSError):
            proc.kill()
    with suppress(subprocess.TimeoutExpired, OSError):
        proc.wait(timeout=3.0)


class CancelToken:
    """Thread-safe cancellation handle bound to a single job execution."""

    def __init__(self, job_id: str = "", poll: Callable[[], bool] | None = None) -> None:
        self.job_id = job_id
        self._poll = poll
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._procs: set[subprocess.Popen[Any]] = set()
        self._callbacks: list[Callable[[], None]] = []

    def is_cancelled(self) -> bool:
        if self._event.is_set():
            return True
        if self._poll is not None:
            with suppress(OSError, ValueError, RuntimeError):
                if self._poll():
                    self.trigger()
                    return True
        return False

    def check(self) -> None:
        if self.is_cancelled():
            raise JobCancelled("사용자가 작업을 중단했습니다.")

    def trigger(self) -> None:
        self._event.set()
        with self._lock:
            procs = list(self._procs)
            callbacks = list(self._callbacks)
        for cb in callbacks:
            with suppress(Exception):
                cb()
        for proc in procs:
            terminate_process_group(proc, grace=0.8)

    def register_proc(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            if self._event.is_set():
                cancelled = True
            else:
                self._procs.add(proc)
                cancelled = False
        if cancelled:
            terminate_process_group(proc, grace=0.5)
            raise JobCancelled("사용자가 작업을 중단했습니다.")

    def unregister_proc(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            self._procs.discard(proc)

    def add_callback(self, callback: Callable[[], None]) -> None:
        with self._lock:
            if self._event.is_set():
                fire_now = True
            else:
                self._callbacks.append(callback)
                fire_now = False
        if fire_now:
            with suppress(Exception):
                callback()

    def remove_callback(self, callback: Callable[[], None]) -> None:
        with self._lock, suppress(ValueError):
            self._callbacks.remove(callback)


_CURRENT_TOKEN: contextvars.ContextVar[CancelToken | None] = contextvars.ContextVar(
    "_VIDEOKNOW_CANCEL_TOKEN", default=None
)


def current_cancel_token() -> CancelToken | None:
    return _CURRENT_TOKEN.get()


def check_cancelled() -> None:
    token = _CURRENT_TOKEN.get()
    if token is not None:
        token.check()


@contextmanager
def cancellation_scope(token: CancelToken | None):
    saved = _CURRENT_TOKEN.set(token)
    try:
        yield token
    finally:
        _CURRENT_TOKEN.reset(saved)


@dataclass
class CancellableResult:
    args: Sequence[str]
    returncode: int
    stdout: Any = None
    stderr: Any = None


def run_cancellable(
    cmd: Sequence[str],
    *,
    input: Any = None,
    cwd: Any = None,
    env: Any = None,
    stdout: Any = None,
    stderr: Any = None,
    capture_output: bool = False,
    text: bool = False,
    encoding: str | None = None,
    errors: str | None = None,
    timeout: float | None = None,
    check: bool = False,
    runner: Callable[..., Any] | None = None,
) -> Any:
    """Drop-in replacement for subprocess.run that terminates cleanly on CancelToken."""
    token = _CURRENT_TOKEN.get()
    if token is not None:
        token.check()

    # Preserve direct subprocess.run semantics (and unittest mocks) when outside a cancel scope
    # or when subprocess.run has been explicitly patched in tests.
    effective_runner = subprocess.run if runner is None else runner
    if token is None or effective_runner is not _ORIG_SUBPROCESS_RUN:
        kwargs: dict[str, Any] = {
            "cwd": cwd,
            "env": env,
            "timeout": timeout,
            "check": check,
        }
        if input is not None:
            kwargs["input"] = input
        if capture_output:
            kwargs["capture_output"] = True
        else:
            if stdout is not None:
                kwargs["stdout"] = stdout
            if stderr is not None:
                kwargs["stderr"] = stderr
        if text:
            kwargs["text"] = True
        if encoding is not None:
            kwargs["encoding"] = encoding
        if errors is not None:
            kwargs["errors"] = errors
        return effective_runner(list(cmd), **kwargs)

    if capture_output:
        if stdout is not None or stderr is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output.")
        stdout = subprocess.PIPE
        stderr = subprocess.PIPE

    stdin_arg = subprocess.PIPE if input is not None else subprocess.DEVNULL
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": env,
        "stdin": stdin_arg,
        "stdout": stdout,
        "stderr": stderr,
        "start_new_session": True,
    }
    if text or encoding is not None or errors is not None:
        popen_kwargs["text"] = True
        if encoding is not None:
            popen_kwargs["encoding"] = encoding
        if errors is not None:
            popen_kwargs["errors"] = errors

    proc = subprocess.Popen(list(cmd), **popen_kwargs)  # nosec B603
    if token is not None:
        token.register_proc(proc)

    started = time.monotonic()
    out_chunks: list[Any] = []
    err_chunks: list[Any] = []
    threads: list[threading.Thread] = []

    def _drain(stream: Any, bucket: list[Any]) -> None:
        try:
            with suppress(OSError, ValueError):
                bucket.append(stream.read())
        finally:
            with suppress(OSError):
                stream.close()

    def _feed_stdin(stream: Any, payload: Any) -> None:
        try:
            stream.write(payload)
            stream.flush()
        except (BrokenPipeError, OSError):
            pass
        finally:
            with suppress(OSError):
                stream.close()

    try:
        if input is not None and proc.stdin is not None:
            t_in = threading.Thread(target=_feed_stdin, args=(proc.stdin, input), daemon=True)
            t_in.start()
            threads.append(t_in)
        if stdout == subprocess.PIPE and proc.stdout is not None:
            t_out = threading.Thread(target=_drain, args=(proc.stdout, out_chunks), daemon=True)
            t_out.start()
            threads.append(t_out)
        if stderr == subprocess.PIPE and proc.stderr is not None:
            t_err = threading.Thread(target=_drain, args=(proc.stderr, err_chunks), daemon=True)
            t_err.start()
            threads.append(t_err)

        while True:
            if token is not None and token.is_cancelled():
                terminate_process_group(proc, grace=0.8)
                raise JobCancelled("사용자가 작업을 중단했습니다.")
            ret = proc.poll()
            if ret is not None:
                break
            if timeout is not None and (time.monotonic() - started) >= timeout:
                terminate_process_group(proc, grace=1.0)
                raise subprocess.TimeoutExpired(list(cmd), timeout)
            time.sleep(0.1)

        for t in threads:
            t.join(timeout=2.0)

        out_val = out_chunks[0] if out_chunks else ("" if (text and stdout == subprocess.PIPE) else (b"" if stdout == subprocess.PIPE else None))
        err_val = err_chunks[0] if err_chunks else ("" if (text and stderr == subprocess.PIPE) else (b"" if stderr == subprocess.PIPE else None))

        if token is not None and token.is_cancelled():
            raise JobCancelled("사용자가 작업을 중단했습니다.")

        if check and ret != 0:
            raise subprocess.CalledProcessError(ret, list(cmd), output=out_val, stderr=err_val)
        return CancellableResult(args=list(cmd), returncode=ret, stdout=out_val, stderr=err_val)
    finally:
        if token is not None:
            token.unregister_proc(proc)
        if proc.poll() is None:
            terminate_process_group(proc, grace=1.0)
