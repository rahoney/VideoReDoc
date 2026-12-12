"""Audio overviews: a chat's script spoken in cloned voices by a local TTS model on the GPU, saved as MP3.

A script has a format (a two-host overview, a one-voice briefing, an interview or a three-voice debate) and each
speaker letter of the format has its own voice. The voices are reference recordings shipped in voices/; the model
runs in its own Python environment (see tts_worker.py), one script at a time, and waits while videos are
processed so the two never share the graphics card.

The user may instead connect a speech API (tts_api.py) and switch to it in the chat settings. An API's MP3 is named
after the script and a tag of the API's settings; a script already spoken by any engine is played as it is.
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
import wave
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from pathlib import Path
from threading import Condition, Thread

from . import tts_api
from .media import executable
from .storage import atomic_text

ROOT = Path(__file__).resolve().parent.parent
WORKER = Path(__file__).with_name("tts_worker.py")
VOICES_DIR = Path(__file__).with_name("voices")
MAX_LINES = 80
MAX_LINE_CHARS = 600
MAX_CHARS = 15000
# Part of every audio's key: a change of voices or model makes scripts be spoken again, not served from old files.
VOICE_SET = "qwen3-0.6b-base-clone-1"
# An audio's id: the script key for the local voices, the key and a tag of the API's settings for a speech API.
AUDIO_ID_RE = re.compile(r"[0-9a-f]{20}(?:-[0-9a-f]{8})?")
API_WORKERS = 3  # lines asked of a speech API at once
API_PAUSE = 0.35  # seconds of silence between turns, as the local worker leaves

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
    if sys.platform == "darwin":
        env = ROOT / ".venv-mlx-tts"
        model = ROOT / "data/assets/tts/qwen3-0.6b-mlx"
        if (env / ".ready").is_file() and all((model / name).is_file() for name in
                                               ("model.safetensors", "speech_tokenizer/model.safetensors")):
            candidates.append(env / "bin/python")
    # Legacy and manual installs have no marker. Check the package layout without
    # importing PyTorch or starting a subprocess on each settings poll.
    env = ROOT / (".venv-tts-alt" if (ROOT / ".venv-tts-alt-active").is_file() else ".venv-tts")
    packages = env / "lib/python3.12/site-packages"
    required = ("pip/__init__.py", "torch/__init__.py", "torchaudio/__init__.py",
                "qwen_tts/__init__.py", "soundfile.py")
    if (not (env / ".installing").exists() and (env / "pyvenv.cfg").is_file()
            and all((packages / item).is_file() for item in required)):
        candidates.append(env / "bin/python")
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


Engine = tuple[str, "tts_api.TtsApiConfig | None"]


class AudioMaker:
    """Speaks scripts one after another; each audio is known by its id (script key and engine), and a finished one
    is just its file."""

    def __init__(self, folder, busy=lambda: False, engine: Callable[[], Engine] = lambda: ("local", None)):
        self.folder = Path(folder)
        self.busy = busy
        self.engine = engine
        self.jobs: dict[str, dict] = {}
        self.waiting: list[str] = []
        self._cancelled: set[str] = set()
        self._proc: subprocess.Popen | None = None
        self._proc_key: str | None = None
        self.changed = Condition()
        self.thread: Thread | None = None

    def path(self, audio_id):
        return self.folder / f"{audio_id}.mp3"

    def local_available(self):
        return tts_python() is not None

    def available(self):
        """Whether the engine now chosen can speak: a checked API always, the local model once installed."""
        return self.engine()[0] == "api" or self.local_available()

    def _labels(self) -> dict:
        try:
            value = json.loads((self.folder / "engines.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _remember(self, tag: str, label: str):
        with self.changed:
            labels = self._labels()
            if labels.get(tag) != label:
                self.folder.mkdir(parents=True, exist_ok=True)
                labels[tag] = label
                atomic_text(self.folder / "engines.json", json.dumps(labels, ensure_ascii=False))

    def status(self, audio_id):
        if not AUDIO_ID_RE.fullmatch(audio_id):
            raise FileNotFoundError("오디오를 찾을 수 없습니다")
        local = "-" not in audio_id
        about = {"key": audio_id, "engine": "local" if local else "api",
                 "label": "" if local else self._labels().get(audio_id.split("-", 1)[1], ""),
                 "local_available": self.local_available()}
        with self.changed:
            job = self.jobs.get(audio_id)
            if job and job["state"] != "done":
                return {**about, **{k: job[k] for k in ("state", "done", "total", "error", "ahead")}}
        if self.path(audio_id).is_file():
            return {**about, "state": "done", "done": 1, "total": 1, "error": "", "ahead": 0}
        return {**about, "state": "missing", "done": 0, "total": 0, "error": "", "ahead": 0}

    @staticmethod
    def _audio_id(key: str, kind: str, config) -> str:
        return f"{key}-{config.tag()}" if kind == "api" and config is not None else key

    def find(self, key: str) -> Path | None:
        """A finished MP3 of this script from any engine, the one now chosen first."""
        if not self.folder.is_dir() or not re.fullmatch(r"[0-9a-f]{20}", key):
            return None
        preferred = self.path(self._audio_id(key, *self.engine()))
        if preferred.is_file():
            return preferred
        if self.path(key).is_file():
            return self.path(key)
        return next((path for path in sorted(self.folder.glob(f"{key}-*.mp3"))
                     if AUDIO_ID_RE.fullmatch(path.stem) and path.is_file()), None)

    def request(self, script, engine: str | None = None):
        """Start speaking this script unless it is spoken or on its way; return where it stands. A script already
        spoken, or being spoken, by any engine is not made again, so switching engines never redoes old audio.
        `engine="local"` asks for the local voices even so (after an API failed)."""
        script = clean_script(script)
        key = script_key(script)
        if engine != "local":
            found = self.find(key)
            if found is not None:
                return self.status(found.stem)
            with self.changed:
                busy = next((a for a, job in self.jobs.items()
                             if a[:20] == key and job["state"] not in ("error", "done")), None)
            if busy:
                return self.status(busy)
        kind, config = ("local", None) if engine == "local" else self.engine()
        audio_id = self._audio_id(key, kind, config)
        if self.path(audio_id).is_file():
            return self.status(audio_id)
        if kind == "local" and not self.local_available():
            raise ValueError("음성 모델이 설치되지 않았습니다. 기본 설치를 다시 실행하거나 AI 대화 설정에서 음성 API를 연결하세요")
        if kind == "api" and config is not None:
            self._remember(config.tag(), config.label)
        with self.changed:
            self._cancelled.discard(audio_id)
            job = self.jobs.get(audio_id)
            if job is None or job["state"] == "error":
                self.jobs[audio_id] = {"script": script, "engine": (kind, config), "state": "queued", "done": 0, "total": 0,
                                       "error": "", "ahead": 0}
                self.waiting.append(audio_id)
                self._number_queue()
                self.changed.notify_all()
            if self.thread is None or not self.thread.is_alive():
                self.thread = Thread(target=self._run, daemon=True)
                self.thread.start()
        return self.status(audio_id)

    def prune(self, keep: Iterable[str], *, cancel: Iterable[str] = (), clean_temp: bool = False) -> int:
        """Remove MP3 files and jobs of scripts no chat refers to; cancel any queued or running job of a script listed
        in `cancel`. Both take script keys: every engine's audio of a script goes with it."""
        keep_set = set(keep)
        cancel_set = set(cancel) - keep_set
        proc_to_stop = None
        with self.changed:
            for audio_id in list(self.waiting):
                if audio_id[:20] not in cancel_set:
                    continue
                if self.waiting[0] == audio_id:
                    self._cancelled.add(audio_id)
                    if self._proc is not None and self._proc_key == audio_id:
                        proc_to_stop = self._proc
                else:
                    self.waiting.remove(audio_id)
                    self.jobs.pop(audio_id, None)
            self._number_queue()
            active = set(self.waiting)
            for audio_id in list(self.jobs):
                if audio_id[:20] not in keep_set and audio_id not in active:
                    self.jobs.pop(audio_id, None)
            self.changed.notify_all()
        if proc_to_stop is not None:
            with suppress(OSError):
                proc_to_stop.terminate()
        removed = 0
        if self.folder.is_dir():
            for entry in self.folder.iterdir():
                if entry.is_file() and entry.suffix == ".mp3":
                    key = entry.stem[:20]
                    if key not in keep_set and (entry.stem not in active or key in cancel_set):
                        entry.unlink(missing_ok=True)
                        removed += 1
                elif clean_temp and not active and entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
        return removed

    def _is_cancelled(self, audio_id: str) -> bool:
        with self.changed:
            return audio_id in self._cancelled

    def _number_queue(self):
        for place, audio_id in enumerate(self.waiting):
            if audio_id in self.jobs:
                self.jobs[audio_id]["ahead"] = place

    def _set(self, audio_id, **values):
        with self.changed:
            if audio_id in self.jobs:
                self.jobs[audio_id].update(values)

    def _finish(self, audio_id, error: Exception | None):
        with self.changed:
            cancelled = audio_id in self._cancelled
            self._cancelled.discard(audio_id)
            if self.waiting and self.waiting[0] == audio_id:
                self.waiting.pop(0)
            if cancelled:
                self.jobs.pop(audio_id, None)
            elif audio_id in self.jobs:
                if error is None:
                    self.jobs[audio_id]["state"] = "done"
                else:  # shown in the chat; asking again tries again
                    self.jobs[audio_id].update(state="error", error=str(error)[-400:] or type(error).__name__)
            self._number_queue()
        if cancelled:
            self.path(audio_id).unlink(missing_ok=True)

    def _run(self):
        while True:
            with self.changed:
                while not self.waiting:
                    self.changed.wait()
                audio_id = self.waiting[0]
                job = self.jobs[audio_id]
                script, (kind, config) = job["script"], job["engine"]
            try:
                # The local model waits for videos, which use the graphics card; a speech API does not need to.
                while kind == "local" and self.busy():
                    with self.changed:
                        if audio_id in self._cancelled:
                            break
                        if audio_id in self.jobs:
                            self.jobs[audio_id]["state"] = "waiting"
                        self.changed.wait(timeout=3)
                if not self._is_cancelled(audio_id):
                    self._set(audio_id, state="running")
                    if kind == "api" and config is not None:
                        self._speak_api(audio_id, script, config)
                    else:
                        self._speak(audio_id, script)
            except Exception as exc:
                self._finish(audio_id, exc)
            else:
                self._finish(audio_id, None)

    def _encode(self, wav: Path, work: Path, audio_id: str, title: str):
        part = work / "audio.mp3"
        subprocess.run(
            [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav),
             "-codec:a", "libmp3lame", "-q:a", "3", "-metadata", f"title={title}", str(part)],
            check=True,
            capture_output=True,
        )
        if self._is_cancelled(audio_id):
            return
        part.replace(self.path(audio_id))

    def _speak_api(self, audio_id, script, config):
        """Each line from the speech API in its role's voice, a few at a time, joined in order with pauses."""
        cast = FORMATS[script["format"]]
        lines = script["lines"]
        self._set(audio_id, done=0, total=len(lines))
        spoken: list[bytes] = [b""] * len(lines)
        pool = ThreadPoolExecutor(max_workers=API_WORKERS)
        try:
            futures = {pool.submit(tts_api.speak, config, line["text"], cast[line["speaker"]]): i for i, line in enumerate(lines)}
            for done, future in enumerate(as_completed(futures), start=1):
                if self._is_cancelled(audio_id):
                    return
                spoken[futures[future]] = future.result()
                self._set(audio_id, done=done)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        if self._is_cancelled(audio_id):
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.folder) as work:
            wav = Path(work) / "audio.wav"
            pause = b"\x00\x00" * int(tts_api.RATE * API_PAUSE)
            with wave.open(str(wav), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(tts_api.RATE)
                out.writeframes(pause.join(spoken))
            self._encode(wav, Path(work), audio_id, script["title"])

    def _speak(self, audio_id, script):
        python = tts_python()
        if python is None:
            raise ValueError("음성 모델이 설치되지 않았습니다")
        if self._is_cancelled(audio_id):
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
                    self._proc_key = audio_id
                    if audio_id in self._cancelled:
                        proc.terminate()
                try:
                    assert proc.stdin is not None and proc.stdout is not None
                    proc.stdin.write(json.dumps(job, ensure_ascii=False))
                    proc.stdin.close()
                    for row in proc.stdout:
                        found = re.match(r"progress (\d+) (\d+)", row)
                        if found:
                            self._set(audio_id, done=int(found[1]), total=int(found[2]))
                        else:
                            log.append(row.rstrip())
                            del log[:-30]
                finally:
                    with self.changed:
                        if self._proc is proc:
                            self._proc = None
                            self._proc_key = None
            if self._is_cancelled(audio_id):
                return
            if proc.returncode != 0 or not wav.is_file():
                tail = [row for row in log if row and "Warning" not in row and "warn(" not in row][-3:]
                raise RuntimeError("음성 생성 실패: " + (" / ".join(tail) or f"종료 코드 {proc.returncode}"))
            self._encode(wav, Path(work), audio_id, script["title"])
