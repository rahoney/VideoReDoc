"""Audio overviews: a chat's script spoken in cloned voices by a local TTS model on the GPU, saved as MP3.

A script has a format (a two-host overview, a one-voice briefing, an interview or a three-voice debate) and each
speaker letter of the format has its own voice. The voices are reference recordings shipped in voices/; the model
runs in its own Python environment (see tts_worker.py), one script at a time, and waits while videos are
processed so the two never share the graphics card.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from threading import Condition, Thread

from .media import executable

ROOT = Path(__file__).resolve().parent.parent
WORKER = Path(__file__).with_name("tts_worker.py")
VOICES_DIR = Path(__file__).with_name("voices")
MAX_LINES = 80
MAX_LINE_CHARS = 600
MAX_CHARS = 15000
# Part of every audio's key: a change of voices or model makes scripts be spoken again, not served from old files.
VOICE_SET = "qwen3-0.6b-base-clone-1"

# Who speaks in each format, by speaker letter, and with which voice.
FORMATS = {
    "overview": {"A": "panel_m", "B": "panel_f"},  # A explains, B asks
    "briefing": {"A": "anchor_m"},  # one narrator
    "interview": {"A": "panel_f", "B": "panel_m"},  # A interviews, B is the guest expert
    "debate": {"A": "anchor_m", "B": "panel_m", "C": "panel_f"},  # A moderates, B and C argue
}
DEFAULT_LANGUAGE = "Korean"  # whose voices a language without its own set borrows


def voice_set(language):
    """The reference recordings and their transcript for a language: {name: {"audio": path, "text": ...}}."""
    table = json.loads((VOICES_DIR / "voices.json").read_text(encoding="utf-8"))["languages"]
    entry = table.get(language) or table[DEFAULT_LANGUAGE]
    return {name: {"audio": str(VOICES_DIR / voice["file"]), "text": voice.get("ref_text") or entry["ref_text"]}
            for name, voice in entry["voices"].items()}


def tts_python():
    """The Python that has the TTS model's libraries, or None."""
    named = os.environ.get("VIDEOREDOC_TTS_PYTHON")
    candidates = [Path(named)] if named else []
    candidates.append(ROOT / ".venv-tts/bin/python")
    parents = Path(sys.executable).parents
    if len(parents) > 2:
        candidates.append(parents[2] / "tts/bin/python")
    for path in candidates:
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def language_of(text):
    hangul = len(re.findall(r"[가-힣]", text))
    kana = len(re.findall(r"[぀-ヿ]", text))
    han = len(re.findall(r"[一-鿿]", text))
    letters = len(re.findall(r"\w", text)) or 1
    if hangul / letters > 0.2:
        return "Korean"
    if kana / letters > 0.1:
        return "Japanese"
    if han / letters > 0.3:
        return "Chinese"
    return "Auto"


def clean_script(script):
    """The script's format, title and spoken turns, checked, with marks a voice should not read removed."""
    if not isinstance(script, dict) or not isinstance(script.get("lines"), list):
        raise ValueError("오디오 대본 형식이 올바르지 않습니다")
    kind = str(script.get("format") or "overview").strip().lower()
    if kind not in FORMATS:
        kind = "overview"
    speakers = FORMATS[kind]
    lines = []
    for line in script["lines"][:MAX_LINES]:
        if not isinstance(line, dict):
            continue
        text = str(line.get("text") or "")
        text = re.sub(r"\[(?:[WF]?\d+(?:\s*[,\-–]\s*[WF]?\d+)*)\]", "", text)  # citation marks
        text = re.sub(r"[*_`#>|]+", "", text)
        text = re.sub(r"\s+", " ", text).strip()[:MAX_LINE_CHARS]
        speaker = str(line.get("speaker", "")).strip().upper()
        if text:
            lines.append({"speaker": speaker if speaker in speakers else "A", "text": text})
    if not lines:
        raise ValueError("오디오 대본에 읽을 문장이 없습니다")
    if sum(len(line["text"]) for line in lines) > MAX_CHARS:
        raise ValueError(f"오디오 대본은 {MAX_CHARS:,}자 이내여야 합니다")
    title = re.sub(r"\s+", " ", str(script.get("title") or "")).strip()[:120]
    return {"format": kind, "title": title, "lines": lines}


def script_key(script):
    body = json.dumps([VOICE_SET, script["format"], script["lines"]], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:20]


_PODCAST_BLOCK_RE = re.compile(r"```podcast[^\n]*\n([\s\S]*?)```")


def podcast_keys_in_text(text: str) -> set[str]:
    """Keys of every valid ```podcast block in a chat message."""
    if not text or "```podcast" not in text:
        return set()
    keys: set[str] = set()
    for match in _PODCAST_BLOCK_RE.finditer(text):
        raw = match.group(1).strip()
        candidates = [raw]
        start, end = raw.find("{"), raw.rfind("}")
        if 0 <= start < end:
            candidates.append(raw[start : end + 1])
        for candidate in candidates:
            try:
                value = json.loads(candidate)
                keys.add(script_key(clean_script(value)))
                break
            except (ValueError, TypeError):
                continue
    return keys


class AudioMaker:
    """Speaks scripts one after another; each is known by its key, and a finished one is just its file."""

    def __init__(self, folder, busy=lambda: False):
        self.folder = Path(folder)
        self.busy = busy
        self.jobs: dict[str, dict] = {}
        self.waiting: list[str] = []
        self._cancelled: set[str] = set()
        self._proc: subprocess.Popen | None = None
        self._proc_key: str | None = None
        self.changed = Condition()
        self.thread = None

    def path(self, key):
        return self.folder / f"{key}.mp3"

    def available(self):
        return tts_python() is not None

    def status(self, key):
        if not re.fullmatch(r"[0-9a-f]{20}", key):
            raise FileNotFoundError("오디오를 찾을 수 없습니다")
        with self.changed:
            job = self.jobs.get(key)
            if job and job["state"] != "done":
                return {"key": key, **{k: job[k] for k in ("state", "done", "total", "error", "ahead")}}
        if self.path(key).is_file():
            return {"key": key, "state": "done", "done": 1, "total": 1, "error": "", "ahead": 0}
        return {"key": key, "state": "missing", "done": 0, "total": 0, "error": "", "ahead": 0}

    def request(self, script):
        """Start speaking this script unless it is spoken or on its way; return where it stands."""
        script = clean_script(script)
        key = script_key(script)
        if self.path(key).is_file():
            return self.status(key)
        if not self.available():
            raise ValueError("음성 모델이 설치되지 않았습니다. scripts/install.sh --with-audio로 설치하세요")
        with self.changed:
            self._cancelled.discard(key)
            job = self.jobs.get(key)
            if job is None or job["state"] == "error":
                self.jobs[key] = {"script": script, "state": "queued", "done": 0, "total": 0, "error": "", "ahead": 0}
                self.waiting.append(key)
                self._number_queue()
                self.changed.notify_all()
            if self.thread is None or not self.thread.is_alive():
                self.thread = Thread(target=self._run, daemon=True)
                self.thread.start()
        return self.status(key)

    def prune(self, keep: Iterable[str], *, cancel: Iterable[str] = (), clean_temp: bool = False) -> int:
        """Remove unreferenced MP3 files and jobs; cancel any queued or running job listed in `cancel`."""
        keep_set = set(keep)
        cancel_set = set(cancel) - keep_set
        proc_to_stop = None
        with self.changed:
            for key in cancel_set:
                if self.waiting and self.waiting[0] == key:
                    self._cancelled.add(key)
                    if self._proc is not None and self._proc_key == key:
                        proc_to_stop = self._proc
                elif key in self.waiting:
                    self.waiting.remove(key)
                    self.jobs.pop(key, None)
            self._number_queue()
            active = set(self.waiting)
            for key in list(self.jobs):
                if key not in keep_set and key not in active:
                    self.jobs.pop(key, None)
            self.changed.notify_all()
        if proc_to_stop is not None:
            with suppress(OSError):
                proc_to_stop.terminate()
        removed = 0
        if self.folder.is_dir():
            for entry in self.folder.iterdir():
                if entry.is_file() and entry.suffix == ".mp3":
                    key = entry.stem
                    if key not in keep_set and (key not in active or key in cancel_set):
                        entry.unlink(missing_ok=True)
                        removed += 1
                elif clean_temp and not active and entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
        return removed

    def _is_cancelled(self, key: str) -> bool:
        with self.changed:
            return key in self._cancelled

    def _number_queue(self):
        for place, key in enumerate(self.waiting):
            if key in self.jobs:
                self.jobs[key]["ahead"] = place

    def _set(self, key, **values):
        with self.changed:
            if key in self.jobs:
                self.jobs[key].update(values)

    def _run(self):
        while True:
            with self.changed:
                while not self.waiting:
                    self.changed.wait()
                key = self.waiting[0]
                script = self.jobs[key]["script"]
            try:
                while self.busy():  # videos use the graphics card: wait for them
                    with self.changed:
                        if key in self._cancelled:
                            break
                        if key in self.jobs:
                            self.jobs[key]["state"] = "waiting"
                        self.changed.wait(timeout=3)
                if not self._is_cancelled(key):
                    self._set(key, state="running")
                    self._speak(key, script)
            except Exception as exc:  # shown in the chat; asking again tries again
                with self.changed:
                    cancelled = key in self._cancelled
                    self._cancelled.discard(key)
                    if self.waiting and self.waiting[0] == key:
                        self.waiting.pop(0)
                    if cancelled:
                        self.jobs.pop(key, None)
                    elif key in self.jobs:
                        self.jobs[key].update(state="error", error=str(exc)[-400:] or type(exc).__name__)
                    self._number_queue()
                if cancelled:
                    self.path(key).unlink(missing_ok=True)
            else:
                with self.changed:
                    cancelled = key in self._cancelled
                    self._cancelled.discard(key)
                    if self.waiting and self.waiting[0] == key:
                        self.waiting.pop(0)
                    if cancelled:
                        self.jobs.pop(key, None)
                    elif key in self.jobs:
                        self.jobs[key]["state"] = "done"
                    self._number_queue()
                if cancelled:
                    self.path(key).unlink(missing_ok=True)

    def _speak(self, key, script):
        python = tts_python()
        if python is None:
            raise ValueError("음성 모델이 설치되지 않았습니다")
        if self._is_cancelled(key):
            return
        language = language_of(" ".join(line["text"] for line in script["lines"]))
        cast = FORMATS[script["format"]]
        voices = voice_set(language)
        self.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.folder) as work:
            wav = Path(work) / "audio.wav"
            job = {
                "out": str(wav),
                "language": language,
                "voices": {name: voices[name] for name in sorted(set(cast.values()))},
                "lines": [{"voice": cast[line["speaker"]], "text": line["text"]} for line in script["lines"]],
            }
            log = []
            with subprocess.Popen(
                [str(python), str(WORKER)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "TOKENIZERS_PARALLELISM": "false"},
            ) as proc:
                with self.changed:
                    self._proc = proc
                    self._proc_key = key
                    if key in self._cancelled:
                        proc.terminate()
                try:
                    assert proc.stdin is not None and proc.stdout is not None
                    proc.stdin.write(json.dumps(job, ensure_ascii=False))
                    proc.stdin.close()
                    for row in proc.stdout:
                        found = re.match(r"progress (\d+) (\d+)", row)
                        if found:
                            self._set(key, done=int(found[1]), total=int(found[2]))
                        else:
                            log.append(row.rstrip())
                            del log[:-30]
                finally:
                    with self.changed:
                        if self._proc is proc:
                            self._proc = None
                            self._proc_key = None
            if self._is_cancelled(key):
                return
            if proc.returncode != 0 or not wav.is_file():
                tail = [row for row in log if row and "Warning" not in row and "warn(" not in row][-3:]
                raise RuntimeError("음성 생성 실패: " + (" / ".join(tail) or f"종료 코드 {proc.returncode}"))
            part = Path(work) / "audio.mp3"
            subprocess.run(
                [
                    executable("ffmpeg"),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-y",
                    "-i",
                    str(wav),
                    "-codec:a",
                    "libmp3lame",
                    "-q:a",
                    "3",
                    "-metadata",
                    f"title={script['title']}",
                    str(part),
                ],
                check=True,
                capture_output=True,
            )
            if self._is_cancelled(key):
                return
            part.replace(self.path(key))
