"""User-configured .env custom AI API providers (up to 3 slots).

Supports OpenAI-compatible endpoints (DeepSeek, Qwen, Zhipu GLM, Kimi, Mistral,
Upstage Solar, OpenRouter, Groq, Ollama, vLLM, OpenAI), plus native Anthropic
and Gemini REST formats.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from threading import Lock
import time
from typing import Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .storage import atomic_text

_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$")
_MAX_CUSTOM_SLOTS = 3
_VALID_FORMATS = frozenset({"openai", "anthropic", "gemini"})
_VALID_EFFORTS = frozenset({"low", "medium", "high"})
_USAGE_LIMIT_RE = re.compile(
    r"usage_limit|rate_limit|rate limit|insufficient_quota|quota exceeded|resource_exhausted|\b429\b",
    re.I,
)
_INPUT_LIMIT_RE = re.compile(
    r"context_length_exceeded|maximum context length|prompt is too long|input_too_large|context window",
    re.I,
)
_TOOL_ERROR_RE = re.compile(r"\btools?\b|tool_choice|function.call|jinja", re.I)
_REASONING_ERROR_RE = re.compile(r"reasoning_effort|reasoning|thinking|unsupported.*effort|unknown.*effort", re.I)
_EMBED_MODEL_RE = re.compile(
    r"(?:^|[-_/:])(embed|embedding|bge|e5|minilm|nomic-embed|mxbai-embed|arctic-embed|rerank)(?:[-_/:.]|$)",
    re.I,
)
_LOCAL_SERVERS: tuple[tuple[str, str, str], ...] = (
    ("ollama", "Local (Ollama)", "http://127.0.0.1:11434/v1"),
    ("lmstudio", "Local (LM Studio)", "http://127.0.0.1:1234/v1"),
)
_LOCAL_SERVERS_BY_KIND = {kind: (label, base_url) for kind, label, base_url in _LOCAL_SERVERS}
_CAP_LOCK = Lock()
_REJECTED_FEATURES: dict[tuple[str, str], set[str]] = {}
_OLLAMA_CAPS: dict[tuple[str, str], dict[str, bool]] = {}
_LOCAL_MODELS_CACHE: tuple[float, dict] | None = None
_LOCAL_MODELS_TTL = 30.0


class CustomApiError(RuntimeError):
    def __init__(self, message: str, *, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class CustomProvider:
    slot: int
    name: str
    base_url: str
    api_key: str
    model: str
    api_format: str = "openai"
    effort: str = ""

    @property
    def profile_id(self) -> str:
        return f"custom-{self.slot}"

    @property
    def backend(self) -> str:
        return f"custom:{self.slot}"


def _default_env_path() -> Path:
    return Path(__file__).resolve().parents[1] / ".env"


def load_dotenv_values(env_path: Path | None = None) -> dict[str, str]:
    """Read key=value pairs from .env without mutating os.environ."""
    path = env_path or _default_env_path()
    values: dict[str, str] = {}
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = _ENV_LINE_RE.match(line)
            if not match:
                continue
            key, val = match.group(1), match.group(2).strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            values[key] = val
    for key, val in os.environ.items():
        if key.startswith("CUSTOM_AI_"):
            values[key] = val
    return values


def custom_providers(env_path: Path | None = None) -> dict[str, CustomProvider]:
    """Return active custom API providers keyed by profile_id ('custom-1'..'custom-3')."""
    env = load_dotenv_values(env_path)
    result: dict[str, CustomProvider] = {}
    for slot in range(1, _MAX_CUSTOM_SLOTS + 1):
        prefix = f"CUSTOM_AI_{slot}_"
        base_url = env.get(prefix + "BASE_URL", "").strip().rstrip("/")
        model = env.get(prefix + "MODEL", "").strip()
        if not base_url or not model:
            continue
        name = env.get(prefix + "NAME", "").strip() or model
        api_key = env.get(prefix + "API_KEY", "").strip()
        api_format = env.get(prefix + "FORMAT", "openai").strip().lower() or "openai"
        if api_format not in _VALID_FORMATS:
            api_format = "openai"
        effort = env.get(prefix + "EFFORT", "").strip().lower()
        if effort not in _VALID_EFFORTS:
            effort = ""
        provider = CustomProvider(
            slot=slot,
            name=name,
            base_url=base_url,
            api_key=api_key,
            model=model,
            api_format=api_format,
            effort=effort,
        )
        result[provider.profile_id] = provider
    return result


def custom_provider_by_backend(backend: str, env_path: Path | None = None) -> CustomProvider | None:
    if not isinstance(backend, str) or not backend.startswith("custom:"):
        return None
    slot = backend.split(":", 1)[1]
    return custom_providers(env_path).get(f"custom-{slot}")


def local_provider_by_profile(profile: str) -> CustomProvider | None:
    """Resolve an auto-discovered local profile id ('local:ollama:<model>' or 'local:lmstudio:<model>')."""
    if not isinstance(profile, str) or not profile.startswith("local:"):
        return None
    parts = profile.split(":", 2)
    if len(parts) != 3:
        return None
    _, kind, model = parts
    info = _LOCAL_SERVERS_BY_KIND.get(kind)
    clean_model = model.strip()
    if info is None or not clean_model or len(clean_model) > 160:
        return None
    _, base_url = info
    return CustomProvider(
        slot=0,
        name=clean_model,
        base_url=base_url,
        api_key="",
        model=clean_model,
        api_format="openai",
        effort="",
    )


def _fetch_openai_model_ids(base_url: str, *, timeout: float = 1.2) -> tuple[list[str], str | None]:
    url = base_url.rstrip("/") + "/models"
    if urlsplit(url).scheme not in ("http", "https"):
        return [], "invalid scheme"
    req = Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme validated above
            raw = resp.read().decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        return [], str(getattr(exc, "reason", exc))[:120]
    try:
        data = json.loads(raw)
    except ValueError:
        return [], "invalid JSON"
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], None
    ids: list[str] = []
    for item in items:
        mid = str(item.get("id") or "").strip() if isinstance(item, dict) else ""
        if mid and not _EMBED_MODEL_RE.search(mid):
            ids.append(mid)
    return list(dict.fromkeys(ids)), None


def discover_local_models(*, force: bool = False, timeout: float = 1.2) -> dict:
    """Scan local Ollama and LM Studio endpoints for chat-capable models (cached)."""
    global _LOCAL_MODELS_CACHE
    now = time.monotonic()
    with _CAP_LOCK:
        if not force and _LOCAL_MODELS_CACHE is not None and now - _LOCAL_MODELS_CACHE[0] < _LOCAL_MODELS_TTL:
            return _LOCAL_MODELS_CACHE[1]

    models: list[dict] = []
    sources: dict[str, dict] = {}
    for kind, provider_label, base_url in _LOCAL_SERVERS:
        ids, err = _fetch_openai_model_ids(base_url, timeout=timeout)
        sources[kind] = {"ok": err is None, "count": len(ids), "error": err}
        for mid in ids:
            pid = f"local:{kind}:{mid}"
            models.append(
                {
                    "id": pid,
                    "label": mid,
                    "provider_label": provider_label,
                    "backend": pid,
                    "base_url": base_url,
                    "model": mid,
                    "available": True,
                }
            )
    result = {"models": models, "sources": sources}
    with _CAP_LOCK:
        _LOCAL_MODELS_CACHE = (time.monotonic(), result)
    return result


def _ollama_capabilities(base_url: str, model: str, *, timeout: float = 1.5) -> dict[str, bool] | None:
    if ":11434" not in base_url:
        return None
    key = (base_url, model)
    with _CAP_LOCK:
        cached = _OLLAMA_CAPS.get(key)
    if cached is not None:
        return cached
    api_root = base_url.rstrip("/")
    if api_root.endswith("/v1"):
        api_root = api_root[:-3]
    show_url = api_root + "/api/show"
    if urlsplit(show_url).scheme not in ("http", "https"):
        return None
    req = Request(
        show_url,
        data=json.dumps({"model": model}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:  # nosec B310 - scheme validated above
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return None
    found = data.get("capabilities") if isinstance(data, dict) else None
    if not isinstance(found, list):
        return None
    caps = {
        "tools": "tools" in found,
        "reasoning": "thinking" in found,
    }
    with _CAP_LOCK:
        _OLLAMA_CAPS[key] = caps
    return caps


def reject_provider_feature(base_url: str, model: str, feature: str) -> None:
    with _CAP_LOCK:
        _REJECTED_FEATURES.setdefault((base_url, model), set()).add(feature)


def provider_supports_feature(provider: CustomProvider, feature: str) -> bool:
    key = (provider.base_url, provider.model)
    with _CAP_LOCK:
        if feature in _REJECTED_FEATURES.get(key, ()):
            return False
    caps = _ollama_capabilities(provider.base_url, provider.model)
    if caps is not None and feature in caps:
        return caps[feature]
    return True


_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal"})


def _is_local_url(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOCAL_HOSTS


def _mask_key(key: str) -> str:
    val = key.strip()
    if not val:
        return ""
    if len(val) >= 8:
        return f"{val[:3]}••••{val[-4:]}"
    if len(val) >= 4:
        return f"••••{val[-2:]}"
    return "••••"


def _quote_env_value(val: str) -> str:
    cleaned = val.replace("\r", " ").replace("\n", " ").strip()
    if not cleaned:
        return ""
    if any(ch in cleaned for ch in (" ", "#", '"', "'", "\t")):
        escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return cleaned


def list_custom_provider_configs(env_path: Path | None = None) -> list[dict]:
    """Return UI-safe metadata for configured custom API slots (never exposes raw API keys)."""
    items: list[dict] = []
    for prov in custom_providers(env_path).values():
        items.append(
            {
                "slot": prov.slot,
                "profile_id": prov.profile_id,
                "backend": prov.backend,
                "name": prov.name,
                "base_url": prov.base_url,
                "model": prov.model,
                "api_format": prov.api_format,
                "effort": prov.effort,
                "is_local": _is_local_url(prov.base_url) and not prov.api_key,
                "has_api_key": bool(prov.api_key),
                "api_key_masked": _mask_key(prov.api_key),
            }
        )
    return items


_ENV_WRITE_LOCK = Lock()


def rewrite_env_prefix(env_path: Path, prefix: str, updates: dict[str, str] | None) -> None:
    """Replace every .env line whose key starts with `prefix` by `updates` (none: just remove them), keeping the rest."""
    # The GUI handles chat model and speech settings on separate threads.
    with _ENV_WRITE_LOCK:
        try:
            existing_lines = env_path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            existing_lines = []
        atomic_text(env_path, _updated_env(existing_lines, prefix, updates))


def _updated_env(existing_lines: list[str], prefix: str, updates: dict[str, str] | None) -> str:
    kept: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        m = _ENV_LINE_RE.match(stripped) if stripped and not stripped.startswith("#") else None
        if m and m.group(1).startswith(prefix):
            continue
        kept.append(line)

    # Trim trailing blank lines cleanly before appending updated slot block
    while kept and not kept[-1].strip():
        kept.pop()

    if updates:
        if kept:
            kept.append("")
        for key, val in updates.items():
            if val != "":
                kept.append(f"{key}={_quote_env_value(val)}")

    return "\n".join(kept) + ("\n" if kept else "")


def save_custom_provider(
    slot: int,
    *,
    name: str,
    base_url: str,
    model: str,
    api_key: str = "",
    api_format: str = "openai",
    effort: str = "",
    is_local: bool = False,
    keep_existing_key: bool = False,
    env_path: Path | None = None,
) -> CustomProvider:
    """Create or update a custom API / local LLM slot in .env (slots 1..3)."""
    if not isinstance(slot, int) or slot < 1 or slot > _MAX_CUSTOM_SLOTS:
        raise ValueError(f"슬롯 번호는 1~{_MAX_CUSTOM_SLOTS} 사이여야 합니다.")
    clean_url = base_url.strip().rstrip("/")
    clean_model = model.strip()
    clean_name = name.strip() or clean_model
    clean_format = api_format.strip().lower() or "openai"
    clean_effort = effort.strip().lower()
    if not clean_url or not re.match(r"^https?://", clean_url, re.I):
        raise ValueError("API 주소(Base URL)는 http:// 또는 https://로 시작해야 합니다.")
    if not clean_model:
        raise ValueError("모델 ID를 입력하세요.")
    if clean_format not in _VALID_FORMATS:
        clean_format = "openai"
    if clean_effort not in _VALID_EFFORTS:
        clean_effort = ""

    path = env_path or _default_env_path()
    prefix = f"CUSTOM_AI_{slot}_"
    if is_local:
        final_key = ""
    elif keep_existing_key and not api_key.strip():
        prev = custom_providers(path).get(f"custom-{slot}")
        final_key = prev.api_key if prev else ""
    else:
        final_key = api_key.strip()

    updates = {
        prefix + "NAME": clean_name,
        prefix + "BASE_URL": clean_url,
        prefix + "MODEL": clean_model,
        prefix + "FORMAT": clean_format,
    }
    if final_key:
        updates[prefix + "API_KEY"] = final_key
    if clean_effort:
        updates[prefix + "EFFORT"] = clean_effort

    rewrite_env_prefix(path, prefix, updates)
    # Keep os.environ synchronized if user had previously exported CUSTOM_AI_{slot}_*
    for suffix in ("NAME", "BASE_URL", "API_KEY", "MODEL", "FORMAT", "EFFORT"):
        env_key = prefix + suffix
        if env_key in os.environ:
            if env_key in updates:
                os.environ[env_key] = updates[env_key]
            else:
                del os.environ[env_key]

    return CustomProvider(
        slot=slot,
        name=clean_name,
        base_url=clean_url,
        api_key=final_key,
        model=clean_model,
        api_format=clean_format,
        effort=clean_effort,
    )


def delete_custom_provider(slot: int, env_path: Path | None = None) -> None:
    """Remove a custom API slot from .env while preserving all other variables."""
    if not isinstance(slot, int) or slot < 1 or slot > _MAX_CUSTOM_SLOTS:
        raise ValueError(f"슬롯 번호는 1~{_MAX_CUSTOM_SLOTS} 사이여야 합니다.")
    path = env_path or _default_env_path()
    prefix = f"CUSTOM_AI_{slot}_"
    rewrite_env_prefix(path, prefix, None)
    for suffix in ("NAME", "BASE_URL", "API_KEY", "MODEL", "FORMAT", "EFFORT"):
        os.environ.pop(prefix + suffix, None)


def _build_request(
    provider: CustomProvider,
    messages: list[dict],
    *,
    system: str = "",
    effort: str | None = None,
    stream: bool = False,
    max_tokens: int | None = None,
    tools: list[dict] | None = None,
) -> Request:
    eff = effort if effort in _VALID_EFFORTS else (provider.effort or "")
    if provider.api_format == "anthropic":
        url = provider.base_url
        if not url.endswith("/messages"):
            url = url + ("/messages" if url.endswith("/v1") else "/v1/messages")
        payload: dict = {
            "model": provider.model,
            "max_tokens": max_tokens or 8192,
            "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
        }
        if system:
            # Enable Anthropic ephemeral prompt caching on the static system prefix
            payload["system"] = [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ]
        if stream:
            payload["stream"] = True
        headers = {
            "Content-Type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if provider.api_key:
            headers["x-api-key"] = provider.api_key
        return Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")

    if provider.api_format == "gemini":
        action = "streamGenerateContent" if stream else "generateContent"
        base = provider.base_url
        if "/models/" in base:
            url = base
        else:
            url = f"{base}/models/{provider.model}:{action}"
        params: dict[str, str] = {}
        if stream:
            params["alt"] = "sse"
        if provider.api_key:
            params["key"] = provider.api_key
        if params:
            url = f"{url}?{urlencode(params)}"
        contents = []
        for m in messages:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
        payload = {"contents": contents}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        headers = {"Content-Type": "application/json"}
        return Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")

    # Default: OpenAI-compatible /chat/completions
    url = provider.base_url
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    oa_messages = []
    if system:
        oa_messages.append({"role": "system", "content": system})
    for m in messages:
        oa_messages.append({"role": m["role"], "content": m["content"]})
    payload = {
        "model": provider.model,
        "messages": oa_messages,
    }
    if stream:
        payload["stream"] = True
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if eff:
        payload["reasoning_effort"] = eff
    if tools:
        payload["tools"] = tools
    headers = {"Content-Type": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    return Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")


def _extract_error(status: int, body: str) -> CustomApiError:
    if status in (401, 403):
        return CustomApiError("API 키 인증에 실패했습니다.", kind="auth")
    if status == 429 or _USAGE_LIMIT_RE.search(body):
        return CustomApiError("사용량 한도를 초과했습니다.", kind="quota")
    if _INPUT_LIMIT_RE.search(body):
        return CustomApiError("입력 문맥 한도를 초과했습니다.", kind="input_limit")
    detail = body.strip().splitlines()[-1] if body.strip() else f"HTTP {status}"
    return CustomApiError(f"API 오류 ({status}): {detail[:160]}", kind="error")


def _extract_response_text(api_format: str, data: dict) -> tuple[str, dict]:
    raw_usage = data.get("usage")
    usage: dict = raw_usage if isinstance(raw_usage, dict) else {}
    if api_format == "anthropic":
        blocks = data.get("content") or []
        text = "".join(
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        )
        return text, usage
    if api_format == "gemini":
        cands = data.get("candidates") or []
        parts = cands[0].get("content", {}).get("parts", []) if cands else []
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
        raw_meta = data.get("usageMetadata")
        return text, (raw_meta if isinstance(raw_meta, dict) else usage)
    choices = data.get("choices") or []
    msg = choices[0].get("message", {}) if choices else {}
    content = msg.get("content", "")
    if isinstance(content, list):
        text = "".join(
            str(p.get("text", ""))
            for p in content
            if isinstance(p, dict) and p.get("type") in (None, "text")
        )
    else:
        text = str(content or "")
    return text, usage


def call_custom_api_text(
    provider: CustomProvider,
    prompt: str,
    *,
    system: str = "",
    effort: str | None = None,
    timeout: int = 300,
    max_tokens: int | None = None,
) -> tuple[str, dict]:
    """Perform one synchronous text completion request against a custom API provider."""
    req = _build_request(
        provider,
        [{"role": "user", "content": prompt}],
        system=system,
        effort=effort,
        stream=False,
        max_tokens=max_tokens,
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        # Retry once without reasoning_effort if provider rejects unknown parameter on 400
        if exc.code == 400 and effort and provider.api_format == "openai" and "reasoning_effort" in body:
            req_retry = _build_request(
                provider,
                [{"role": "user", "content": prompt}],
                system=system,
                effort=None,
                stream=False,
                max_tokens=max_tokens,
            )
            try:
                with urlopen(req_retry, timeout=timeout) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
            except HTTPError as exc2:
                body2 = exc2.read().decode("utf-8", errors="replace") if exc2.fp else ""
                raise _extract_error(exc2.code, body2) from exc2
            except URLError as exc2:
                raise CustomApiError(f"API 연결 실패: {exc2.reason}", kind="error") from exc2
        else:
            raise _extract_error(exc.code, body) from exc
    except TimeoutError as exc:
        raise CustomApiError("응답 시간이 초과되었습니다.", kind="timeout") from exc
    except URLError as exc:
        raise CustomApiError(f"API 연결 실패: {exc.reason}", kind="error") from exc

    data = json.loads(raw)
    text, usage = _extract_response_text(provider.api_format, data)
    return text, usage


def _open_stream(
    provider: CustomProvider,
    messages: list[dict],
    *,
    system: str,
    effort: str | None,
    tools: list[dict] | None,
    timeout: int,
):
    if effort and provider.api_format == "openai" and not provider_supports_feature(provider, "reasoning"):
        effort = None
    while True:
        req = _build_request(provider, messages, system=system, effort=effort, stream=True, tools=tools)
        try:
            return urlopen(req, timeout=timeout)
        except HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            # Retry once without reasoning_effort if the provider rejects the parameter.
            if exc.code in (400, 422) and effort and provider.api_format == "openai" and _REASONING_ERROR_RE.search(body):
                reject_provider_feature(provider.base_url, provider.model, "reasoning")
                effort = None
                continue
            error = _extract_error(exc.code, body)
            if tools and error.kind == "error" and (exc.code in (400, 404, 422) or _TOOL_ERROR_RE.search(body)):
                reject_provider_feature(provider.base_url, provider.model, "tools")
                error.kind = "tools"
            raise error from exc
        except TimeoutError as exc:
            raise CustomApiError("응답 시간이 초과되었습니다.", kind="timeout") from exc
        except URLError as exc:
            raise CustomApiError(f"API 연결 실패: {exc.reason}", kind="error") from exc


class _ThinkTagSplitter:
    """Separate a leading <think>…</think> block, which many local models write into the answer text."""

    def __init__(self) -> None:
        self._buffer = ""
        self._state = "start"

    def feed(self, text: str) -> tuple[str, str]:
        """Return (reasoning, answer) text that is now certain."""
        if self._state == "answer":
            return "", text
        self._buffer += text
        if self._state == "start":
            head = self._buffer.lstrip()
            if head.startswith("<think>"):
                self._state, self._buffer = "think", head[len("<think>"):]
            elif "<think>".startswith(head):
                return "", ""
            else:
                self._state, answer, self._buffer = "answer", self._buffer, ""
                return "", answer
        thought, closed, answer = self._buffer.partition("</think>")
        if closed:
            self._state, self._buffer = "answer", ""
            return thought, answer.lstrip()
        keep = len("</think>") - 1
        self._buffer = thought[-keep:]
        return thought[:-keep], ""

    def flush(self) -> str:
        return self._buffer if self._state == "start" else ""


def stream_custom_api_text(
    provider: CustomProvider,
    messages: list[dict],
    *,
    system: str = "",
    effort: str | None = None,
    timeout: int = 300,
    tools: list[dict] | None = None,
    events: bool = False,
) -> Iterator[str | dict]:
    """Stream answer text as strings.

    With ``events`` it also yields ``{"type": "reasoning", "chars": n}`` while the model thinks and a final
    ``{"type": "tool_calls", "calls": [{"name": ..., "arguments": "<json>"}]}``. A provider that refuses
    ``tools`` raises CustomApiError with kind "tools". Tools are for OpenAI-compatible providers only.
    """
    resp = _open_stream(provider, messages, system=system, effort=effort, tools=tools, timeout=timeout)
    splitter = _ThinkTagSplitter()
    calls: dict[int, dict] = {}
    truncated = False
    with resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                event = json.loads(payload)
            except json.JSONDecodeError:
                continue
            thought = answer = ""
            if provider.api_format == "anthropic":
                if event.get("type") == "content_block_delta":
                    delta = event.get("delta") or {}
                    thought, answer = str(delta.get("thinking") or ""), str(delta.get("text") or "")
                elif event.get("type") == "message_delta":
                    stop_reason = (event.get("delta") or {}).get("stop_reason")
                    if stop_reason == "max_tokens":
                        truncated = True
            elif provider.api_format == "gemini":
                cands = event.get("candidates") or []
                if cands and str(cands[0].get("finishReason") or "") == "MAX_TOKENS":
                    truncated = True
                for part in (cands[0].get("content", {}).get("parts", []) if cands else []):
                    if isinstance(part, dict) and part.get("text"):
                        if part.get("thought"):
                            thought += str(part["text"])
                        else:
                            answer += str(part["text"])
            else:
                if event.get("error"):
                    raise _extract_error(200, json.dumps(event["error"], ensure_ascii=False))
                choices = event.get("choices") or []
                if choices and str(choices[0].get("finish_reason") or "") in ("length", "max_tokens"):
                    truncated = True
                delta = (choices[0].get("delta") or {}) if choices else {}
                thought = str(delta.get("reasoning_content") or delta.get("reasoning") or "")
                inline_thought, answer = splitter.feed(str(delta.get("content") or ""))
                thought += inline_thought
                for part in delta.get("tool_calls") or []:
                    # Some servers send whole calls without an index; a new id then starts a new call.
                    index = part.get("index")
                    if index is None:
                        index = len(calls) if part.get("id") or not calls else len(calls) - 1
                    call = calls.setdefault(index, {"name": "", "arguments": ""})
                    function = part.get("function") or {}
                    arguments = function.get("arguments") or ""
                    if not isinstance(arguments, str):
                        arguments = json.dumps(arguments, ensure_ascii=False)
                    call["name"] += function.get("name") or ""
                    call["arguments"] += arguments
            if thought and events:
                yield {"type": "reasoning", "chars": len(thought)}
            if answer:
                yield answer
    rest = splitter.flush()
    if rest:
        yield rest
    if events and calls:
        yield {"type": "tool_calls", "calls": list(calls.values())}
    elif events and truncated:
        yield {"type": "truncated", "reason": "length"}


def ping_custom_provider(provider: CustomProvider, *, timeout: int = 25) -> dict:
    """Run a fast hello check against a custom .env API provider."""
    started = time.monotonic()
    try:
        text, _ = call_custom_api_text(
            provider,
            'Reply with only {"ok":true}.',
            effort="low" if provider.effort else None,
            timeout=timeout,
            max_tokens=256,
        )
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if text.strip():
            return {
                "backend": provider.backend,
                "label": provider.name,
                "model": provider.model,
                "installed": True,
                "ok": True,
                "status": "ok",
                "elapsed_ms": elapsed_ms,
                "error": None,
                "checked_at": time.time(),
            }
        err = "빈 응답을 반환했습니다."
    except CustomApiError as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        err = str(exc)
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        err = str(exc)[:160]
    return {
        "backend": provider.backend,
        "label": provider.name,
        "model": provider.model,
        "installed": True,
        "ok": False,
        "status": "error",
        "elapsed_ms": elapsed_ms,
        "error": err,
        "checked_at": time.time(),
    }
