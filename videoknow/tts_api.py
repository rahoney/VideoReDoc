"""A text-to-speech API the user connects for audio overviews, in place of the local voice model.

One connection at a time, kept in .env: an OpenAI-compatible speech endpoint, Gemini or ElevenLabs. The app speaks
each line of a script with the voice of its role (the same three roles as the local voices) and joins the lines
itself, so every service gets short, single-voice requests. Only the script text goes to the service.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from .custom_ai import (
    _default_env_path,
    _is_local_url,
    _mask_key,
    load_dotenv_values,
    rewrite_env_prefix,
)
from .media import executable

PREFIX = "TTS_API_"
KINDS = ("openai", "gemini", "elevenlabs")
# The voices of the local set: every format's speakers are cast from these three (see audio.FORMATS).
ROLES = ("anchor_m", "panel_m", "panel_f")
RATE = 24000  # every service's speech is turned into 16-bit mono PCM at this rate before the lines are joined

DEFAULTS: dict[str, dict] = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini-tts",
        "voices": {"anchor_m": "echo", "panel_m": "cedar", "panel_f": "sage"},
    },
    "gemini": {
        "base_url": "",
        "model": "gemini-3.8-flash-tts",
        "voices": {"anchor_m": "Charon", "panel_m": "Orus", "panel_f": "Kore"},
    },
    "elevenlabs": {
        "base_url": "",
        "model": "eleven_multilingual_v2",
        # Default voices of ElevenLabs' library: George, Brian, Sarah.
        "voices": {"anchor_m": "JBFqnCBsd6RMkjVDRZzb", "panel_m": "nPczCjzI2devNBz1zQrb", "panel_f": "EXAVITQu4vnxGl5HSIRd"},
    },
}
NAMES = {"openai": "OpenAI", "gemini": "Gemini", "elevenlabs": "ElevenLabs"}
# How each role sounds, for services that take a delivery note (OpenAI's gpt-* speech models, Gemini).
STYLES = {
    "anchor_m": "A calm, clear and authoritative news anchor: warm low voice, steady measured pace, even natural "
                "intonation with a standard accent, every sentence ending cleanly.",
    "panel_m": "A relaxed, thoughtful expert speaking conversationally: deep, calm voice, even natural intonation "
               "with a standard accent.",
    "panel_f": "A sharp, engaged panelist: bright, clear voice, brisk natural pace, even and mostly flat intonation "
               "with a standard accent, never stressing the ends of sentences.",
}
CHECK_TEXT = "안녕하세요. 음성 연결을 확인합니다."


class TtsApiError(RuntimeError):
    """A request the service refused or could not answer; the message is safe to show and holds no key."""


@dataclass(frozen=True)
class TtsApiConfig:
    kind: str
    api_key: str = ""
    model: str = ""
    base_url: str = ""
    voices: dict[str, str] = field(default_factory=dict)

    def voice(self, role: str) -> str:
        return self.voices.get(role) or DEFAULTS[self.kind]["voices"][role]

    @property
    def model_id(self) -> str:
        return self.model or DEFAULTS[self.kind]["model"]

    @property
    def url(self) -> str:
        return (self.base_url or DEFAULTS[self.kind]["base_url"]).rstrip("/")

    @property
    def label(self) -> str:
        return f"{NAMES[self.kind]} · {self.model_id}"

    def tag(self) -> str:
        """Part of each audio file's name: another service, model or voice makes another file."""
        body = json.dumps([self.kind, self.model_id, self.url, [self.voice(r) for r in ROLES]])
        return hashlib.sha256(("api:" + body).encode("utf-8")).hexdigest()[:8]

    def signature(self) -> str:
        """Changes with anything that could make a checked connection stop working, the key included."""
        body = json.dumps([self.tag(), self.api_key])
        return hashlib.sha256(body.encode("utf-8")).hexdigest()


# --- settings in .env -------------------------------------------------------------------------------------------


def _env(env_path: Path | None) -> dict[str, str]:
    values = load_dotenv_values(env_path or _default_env_path())
    values.update({k: v for k, v in os.environ.items() if k.startswith(PREFIX)})
    return values


def load_config(env_path: Path | None = None) -> TtsApiConfig | None:
    env = _env(env_path)
    kind = env.get(PREFIX + "KIND", "").strip().lower()
    if kind not in KINDS:
        return None
    voices = {role: env.get(f"{PREFIX}VOICE_{role.upper()}", "").strip() for role in ROLES}
    return TtsApiConfig(
        kind=kind,
        api_key=env.get(PREFIX + "KEY", "").strip(),
        model=env.get(PREFIX + "MODEL", "").strip(),
        base_url=env.get(PREFIX + "BASE_URL", "").strip().rstrip("/") if kind == "openai" else "",
        voices={role: name for role, name in voices.items() if name},
    )


def public_config(config: TtsApiConfig | None) -> dict | None:
    """What the settings screen shows: never the key itself."""
    if config is None:
        return None
    return {
        "kind": config.kind,
        "model": config.model,
        "base_url": config.base_url,
        "voices": {role: config.voices.get(role, "") for role in ROLES},
        "has_key": bool(config.api_key),
        "key_masked": _mask_key(config.api_key),
        "label": config.label,
    }


def save_config(body: dict, env_path: Path | None = None) -> TtsApiConfig:
    """A blank key keeps the saved one only for the same service and endpoint."""
    kind = str(body.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ValueError("음성 API 종류를 고르세요")
    model = str(body.get("model") or "").strip()[:120]
    base_url = str(body.get("base_url") or "").strip() if kind == "openai" else ""
    if base_url:
        address = urlsplit(base_url)
        if (address.scheme not in ("http", "https") or not address.hostname or address.port == 0
                or address.username is not None or re.search(r"[\s?#]", base_url) or len(base_url) > 300):
            raise ValueError("API 주소는 인증 정보와 쿼리가 없는 http:// 또는 https:// 주소여야 합니다")
        base_url = base_url.rstrip("/")
    raw_voices_val = body.get("voices")
    raw_voices = raw_voices_val if isinstance(raw_voices_val, dict) else {}
    voices = {role: str(raw_voices.get(role) or "").strip()[:120] for role in ROLES}
    if any(re.search(r"[\s\"'#]", name) for name in voices.values()):
        raise ValueError("목소리 이름에는 공백이나 따옴표를 넣을 수 없습니다")
    key = str(body.get("api_key") or "").strip()
    previous = load_config(env_path)
    if not key and previous is not None and previous.kind == kind and previous.url == (base_url or DEFAULTS[kind]["base_url"]):
        key = previous.api_key
    if re.search(r"\s", key):
        raise ValueError("API 키에 공백이 있습니다")
    local = kind == "openai" and bool(base_url) and _is_local_url(base_url)
    if not key and not local:
        raise ValueError("API 키를 입력하세요")
    updates = {PREFIX + "KIND": kind, PREFIX + "KEY": key, PREFIX + "MODEL": model, PREFIX + "BASE_URL": base_url}
    updates.update({f"{PREFIX}VOICE_{role.upper()}": name for role, name in voices.items()})
    rewrite_env_prefix(env_path or _default_env_path(), PREFIX, updates)
    for name in [k for k in os.environ if k.startswith(PREFIX)]:
        del os.environ[name]
    return TtsApiConfig(kind=kind, api_key=key, model=model, base_url=base_url,
                        voices={role: name for role, name in voices.items() if name})


def delete_config(env_path: Path | None = None) -> None:
    rewrite_env_prefix(env_path or _default_env_path(), PREFIX, None)
    for name in [k for k in os.environ if k.startswith(PREFIX)]:
        del os.environ[name]


# --- speaking ---------------------------------------------------------------------------------------------------


def _post(url: str, payload: dict, headers: dict, *, opener, timeout: int, service: str, secret: str = "") -> tuple[bytes, str]:
    request = Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json", "User-Agent": "VideoReDoc"}, method="POST")
    for name, value in headers.items():
        request.add_unredirected_header(name, value)
    try:
        with opener(request, timeout=timeout) as response:
            return response.read(), (response.headers.get("Content-Type") or "").lower()
    except HTTPError as exc:
        detail = ""
        try:
            raw = exc.read().decode("utf-8", "replace")
            data = json.loads(raw) if raw.strip().startswith("{") else {}
            err = data.get("error") if isinstance(data.get("error"), dict) else data.get("detail") if isinstance(data.get("detail"), dict) else {}
            detail = str(err.get("message") or data.get("message") or "") if isinstance(err, dict) else ""
        except (OSError, ValueError):
            pass
        finally:
            exc.close()
        if secret:  # some services quote the key they refused
            detail = detail.replace(secret, "***")
        detail = re.sub(r"\b(sk|sk_|xi|AIza)[-_A-Za-z0-9]{12,}", "***", detail)[:200]
        if exc.code in (401, 403):
            raise TtsApiError(f"{service}: API 키가 맞지 않거나 권한이 없습니다 ({exc.code}) {detail}".strip()) from None
        if exc.code == 404:
            raise TtsApiError(f"{service}: 모델이나 목소리를 찾을 수 없습니다 (404) {detail}".strip()) from None
        if exc.code == 429:
            raise TtsApiError(f"{service}: 사용량 한도에 걸렸습니다. 잠시 뒤 다시 시도하세요 (429) {detail}".strip()) from None
        raise _BadRequest(f"{service}: 요청을 처리하지 못했습니다 ({exc.code}) {detail}".strip(), exc.code) from None
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise TtsApiError(f"{service}: 연결하지 못했습니다 ({type(reason).__name__})") from None


class _BadRequest(TtsApiError):
    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def _openai(config: TtsApiConfig, text: str, role: str, *, opener, timeout: int) -> tuple[bytes, str]:
    payload = {"model": config.model_id, "input": text, "voice": config.voice(role), "response_format": "wav"}
    # Only OpenAI's gpt-* speech models take a delivery note; tts-1 and other servers may refuse the field.
    if config.model_id.startswith("gpt-") and (urlsplit(config.url).hostname or "").endswith("openai.com"):
        payload["instructions"] = STYLES[role]
    headers = {"Authorization": f"Bearer {config.api_key}"} if config.api_key else {}
    data, kind = _post(config.url + "/audio/speech", payload, headers, opener=opener, timeout=timeout, service="OpenAI", secret=config.api_key)
    return data, "pcm" if "pcm" in kind else "file"


# Request shapes Gemini's speech models have taken; the first one a model accepts is kept for it.
_GEMINI_SHAPES: dict[str, int] = {}


def _gemini_payload(text: str, voice: str, role: str, shape: int) -> dict:
    part: dict = {"text": text}
    if shape in (0, 2):
        part["speech_metadata"] = {"style": STYLES[role]}
    voice_config = {"prebuiltVoiceConfig": {"voiceName": voice}} if shape < 2 else {"voice": voice}
    return {
        "contents": [{"role": "user", "parts": [part]}],
        "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {"voiceConfig": voice_config}},
    }


def _gemini(config: TtsApiConfig, text: str, role: str, *, opener, timeout: int) -> tuple[bytes, str]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{quote(config.model_id, safe='-._')}:generateContent"
    headers = {"x-goog-api-key": config.api_key}
    first = _GEMINI_SHAPES.get(config.model_id, 0)
    error: TtsApiError | None = None
    for shape in [first, *[s for s in range(4) if s != first]]:
        try:
            raw, _ = _post(url, _gemini_payload(text, config.voice(role), role, shape), headers,
                           opener=opener, timeout=timeout, service="Gemini", secret=config.api_key)
        except _BadRequest as exc:
            if exc.code != 400:
                raise
            error = exc  # a field this model does not know: try the next shape
            continue
        _GEMINI_SHAPES[config.model_id] = shape
        try:
            parts = json.loads(raw)["candidates"][0]["content"]["parts"]
            audio = next(p.get("inlineData") or p.get("inline_data") for p in parts if p.get("inlineData") or p.get("inline_data"))
            data = base64.b64decode(audio["data"])
        except (ValueError, KeyError, IndexError, TypeError, StopIteration):
            raise TtsApiError("Gemini: 응답에 음성이 없습니다. 음성 생성(TTS) 모델인지 확인하세요") from None
        mime = str(audio.get("mimeType") or audio.get("mime_type") or "").lower()
        is_container = data[:4] in (b"RIFF", b"OggS", b"fLaC") or data[:3] == b"ID3" or any(k in mime for k in ("wav", "mpeg", "mp3", "ogg"))
        return data, "file" if is_container else "pcm"
    raise error or TtsApiError("Gemini: 요청을 처리하지 못했습니다")


def _elevenlabs(config: TtsApiConfig, text: str, role: str, *, opener, timeout: int) -> tuple[bytes, str]:
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{quote(config.voice(role), safe='')}?output_format=pcm_24000"
    data, _ = _post(url, {"text": text, "model_id": config.model_id}, {"xi-api-key": config.api_key},
                    opener=opener, timeout=timeout, service="ElevenLabs", secret=config.api_key)
    return data, "pcm"


_SPEAKERS = {"openai": _openai, "gemini": _gemini, "elevenlabs": _elevenlabs}


def to_pcm(data: bytes, form: str) -> bytes:
    """Speech as 16-bit mono PCM at RATE: raw PCM as it is, any audio file through FFmpeg."""
    if form == "pcm":
        return data[: len(data) // 2 * 2]
    result = subprocess.run(
        [executable("ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", "pipe:0",
         "-f", "s16le", "-acodec", "pcm_s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"],
        input=data, capture_output=True, check=False,
    )
    if result.returncode != 0 or not result.stdout:
        raise TtsApiError("받은 음성을 읽지 못했습니다: " + result.stderr.decode("utf-8", "replace").strip()[-200:])
    return result.stdout


def speak(config: TtsApiConfig, text: str, role: str, *, opener=urlopen, timeout: int = 120) -> bytes:
    """One line in the role's voice, as 16-bit mono PCM at RATE."""
    data, form = _SPEAKERS[config.kind](config, text, role, opener=opener, timeout=timeout)
    pcm = to_pcm(data, form)
    if len(pcm) < RATE // 10:  # under 0.05 s: nothing was spoken
        raise TtsApiError(f"{NAMES[config.kind]}: 빈 음성을 받았습니다")
    return pcm


def check(config: TtsApiConfig, *, opener=urlopen) -> dict:
    """Speak a short sentence in each role's voice, so a wrong key, model or voice shows now, not mid-script."""
    started = time.monotonic()
    try:
        for role in ROLES:
            speak(config, CHECK_TEXT, role, opener=opener, timeout=60)
    except TtsApiError as exc:
        return {"ok": False, "error": str(exc), "elapsed_ms": int((time.monotonic() - started) * 1000)}
    return {"ok": True, "error": "", "elapsed_ms": int((time.monotonic() - started) * 1000)}
