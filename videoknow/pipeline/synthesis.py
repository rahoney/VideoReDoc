"""Independent evidence list and draft, audited output, and safe section assembly."""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from difflib import SequenceMatcher
from pathlib import Path

from ..cancel import JobCancelled, check_cancelled, run_cancellable
from ..config import has_document_tags
from ..custom_ai import (
    CustomApiError,
    call_custom_api_text,
    custom_provider_by_backend,
    ping_custom_provider,
)
from ..document_notes import reader_notes
from ..storage import atomic_text, digest, file_hash, write_json
from ..vlm import parse_json
from .encoding import CACHE_BREAK, representation
from .render import graph_html
from .route import (
    Budget,
    InputLimit,
    Window,
    bounds_data,
    choose,
    evidence_times,
    make_prompt,
    owners,
    related_evidence,
    split,
)
from .verify import verify_document

_LOGGER = logging.getLogger(__name__)
_SCENE_RANGE = re.compile(r"(S[0-9]+)\s*[-–]\s*(S[0-9]+)")
_UNCERTAINTY_REF_RE = re.compile(
    r"(?:(?:장면|scene)\s*)?S\d{3,4}(?:\s*[~–-]\s*S?\d{3,4})*"
    r"|(?:대사|cue|C)\s*\d+(?:\s*[,·~–-]\s*\d+)*",
    re.IGNORECASE,
)
_UNCERTAINTY_NUM_RE = re.compile(r"\d+(?:\.\d+)+%?|\d+%|\b(?:19|20)\d{2}\b")
_UNCERTAINTY_TOK_RE = re.compile(r"[가-힣]{2,}|[a-z]{2,}|\d+(?:\.\d+)*%?")
_UNCERTAINTY_KO_TAIL_RE = re.compile(
    r"(?:에서|에서는|에는|에도|으로|로는|은|는|이|가|을|를|의|에|도|와|과|만|임|이다|였다|한다|된다)$"
)


def _clean_uncertainty(text):
    norm = unicodedata.normalize("NFC", text).casefold()
    norm = _UNCERTAINTY_REF_RE.sub(" ", norm)
    norm = re.sub(r"(?<=\d),(?=\d)", "", norm)
    return re.sub(r"[\s\"'“”‘’「」()\[\]:;,·~–-]+", " ", norm).strip()


def _uncertainty_stems(cleaned):
    stems = set()
    for tok in _UNCERTAINTY_TOK_RE.findall(cleaned):
        if len(tok) > 2 and re.fullmatch(r"[가-힣]+", tok):
            tok = _UNCERTAINTY_KO_TAIL_RE.sub("", tok)
        if len(tok) >= 2:
            stems.add(tok)
    return stems


def _matching_uncertainty_index(existing, candidate):
    """Return index of an equivalent or near-duplicate reader note, else None."""
    cb = _clean_uncertainty(candidate)
    if not cb:
        return None
    tb = _uncertainty_stems(cb)
    nb = set(_UNCERTAINTY_NUM_RE.findall(cb))
    for idx, prev in enumerate(existing):
        ca = _clean_uncertainty(prev)
        if ca == cb or SequenceMatcher(None, ca, cb).ratio() >= 0.85:
            return idx
        if len(nb) >= 2:
            na = set(_UNCERTAINTY_NUM_RE.findall(ca))
            if len(na & nb) >= 2:
                ta = _uncertainty_stems(ca)
                denom = max(min(len(ta), len(tb)), 1)
                if len(ta & tb) / denom >= 0.50:
                    return idx
    return None


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class UsageLimit(RuntimeError):
    pass


class SceneAccountingError(ValueError):
    pass


class IncompleteSceneCoverage(SceneAccountingError):
    pass


def codex(directory, prompt, budget, model, effort):
    return call_cli(directory, prompt, budget, model, effort, backend="codex")


def claude_message(prompt):
    """One stream-json user turn; the evidence before CACHE_BREAK is cached for an hour.

    Claude Code marks its own breakpoints with a one-hour TTL, and a one-hour
    block must not follow a five-minute one, so this block uses one hour too.
    """
    shared, _, rest = prompt.partition(CACHE_BREAK)
    content = [{"type": "text", "text": shared}]
    if rest:
        content[0]["cache_control"] = {"type": "ephemeral", "ttl": "1h"}
        content.append({"type": "text", "text": rest})
    return json.dumps(
        {"type": "user", "message": {"role": "user", "content": content}},
        ensure_ascii=False,
    ) + "\n"


_CODEX_SEED_SCOPE: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "_CODEX_SEED_SCOPE", default=None
)
_CODEX_SEED_SUFFIX = (
    '\n\n위 로컬 추출 자료를 모두 받았습니다. 도구·파일·웹·명령을 사용하지 말고 '
    '{"ready":true}만 반환하세요.'
)
_CODEX_SEED_SUFFIX_EN = (
    '\n\nYou have received all local extracted material above. Do not use tools, files, web, or commands; '
    'reply with only {"ready":true}.'
)
_INPUT_LIMIT_RE = re.compile(
    r"context_length_exceeded|exceeds? (?:the )?(?:model.s |maximum )?context window|"
    r"maximum context length|prompt is too long|input_too_large|prompt too long|"
    r"input token count.*exceeds",
    re.I,
)
_USAGE_LIMIT_RE = re.compile(
    r"usage_limit|rate_limit|usage limit|rate limit|insufficient_quota|"
    r"quota exceeded|resource_exhausted|you.ve hit your limit|\b429\b",
    re.I,
)
_AUTH_ERROR_RE = re.compile(
    r"unauthoriz|not logged in|please log in|sign in|authentication|invalid.?api.?key|\b401\b|credential",
    re.I,
)
CLI_HEALTH_PROBES: dict[str, tuple[str, str, str]] = {
    "codex": ("Codex", "gpt-6-luna", "low"),
    "agy": ("Antigravity", "gemini-helium-low", "low"),
    "claude": ("Claude", "claude-haiku-5-5", "low"),
}
_PING_PROMPT = 'Reply with only {"ok":true}. Do not use any tools or commands.'


def _summarize_cli_error(description: str) -> str:
    if _USAGE_LIMIT_RE.search(description):
        return "사용량 한도를 초과했습니다."
    if re.search(r"untrusted (?:workspace|director(?:y|ies)|folder)|not (?:in )?a trusted (?:workspace|directory|folder)|(?:trust this|do you trust) (?:workspace|directory|folder)", description, re.I):
        return "CLI에서 폴더 신뢰 확인이 필요합니다."
    if _AUTH_ERROR_RE.search(description):
        return "로그인이 필요합니다."
    lines = [line.strip() for line in description.splitlines() if line.strip()]
    summary = lines[-1] if lines else "CLI 응답을 확인하지 못했습니다."
    return summary[:160]


def ping_cli(backend: str, *, timeout: int = 45) -> dict:
    """Run a minimal read-only hello probe against one AI CLI or custom .env API backend."""
    if isinstance(backend, str) and backend.startswith("custom:"):
        provider = custom_provider_by_backend(backend)
        if provider is None:
            raise ValueError("설정되지 않은 커스텀 API 모델입니다")
        return ping_custom_provider(provider, timeout=min(timeout, 25))
    if backend not in CLI_HEALTH_PROBES:
        raise ValueError("지원하지 않는 AI CLI입니다")
    label, model, effort = CLI_HEALTH_PROBES[backend]
    if not shutil.which(backend):
        return {
            "backend": backend,
            "label": label,
            "model": model,
            "installed": False,
            "ok": False,
            "status": "not_installed",
            "elapsed_ms": 0,
            "error": "CLI가 설치되지 않았습니다.",
            "checked_at": time.time(),
        }
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="videoredoc-ping-") as isolated:
        answer = Path(isolated) / "ping-answer.txt"
        cmd, stdin_text = cli_command(
            backend, isolated, answer, Budget(), model, effort, _PING_PROMPT
        )
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_text,
                text=True,
                cwd=isolated,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "backend": backend,
                "label": label,
                "model": model,
                "installed": True,
                "ok": False,
                "status": "error",
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "error": "응답 시간이 초과되었습니다.",
                "checked_at": time.time(),
            }
        except OSError as exc:
            return {
                "backend": backend,
                "label": label,
                "model": model,
                "installed": False,
                "ok": False,
                "status": "error",
                "elapsed_ms": int((time.monotonic() - started) * 1000),
                "error": str(exc)[:160],
                "checked_at": time.time(),
            }
        elapsed_ms = int((time.monotonic() - started) * 1000)
        stdout_text = proc.stdout or ""
        stderr_text = proc.stderr or ""
        try:
            text, usage, errors, unexpected = cli_result(backend, stdout_text, proc.returncode)
        except (ValueError, KeyError, TypeError):
            text, usage, errors, unexpected = None, [], [], False
        if backend == "codex":
            ok = (
                proc.returncode == 0
                and not errors
                and not unexpected
                and bool(usage)
                and answer.is_file()
                and bool(answer.read_text(encoding="utf-8", errors="replace").strip())
            )
        else:
            ok = proc.returncode == 0 and text is not None and not errors and not unexpected
        if ok:
            return {
                "backend": backend,
                "label": label,
                "model": model,
                "installed": True,
                "ok": True,
                "status": "ok",
                "elapsed_ms": elapsed_ms,
                "error": None,
                "checked_at": time.time(),
            }
        detail = "\n".join(
            part
            for part in (
                json.dumps(errors, ensure_ascii=False) if errors else "",
                stderr_text,
                stdout_text if not errors and not stderr_text else "",
            )
            if part
        )
        return {
            "backend": backend,
            "label": label,
            "model": model,
            "installed": True,
            "ok": False,
            "status": "error",
            "elapsed_ms": elapsed_ms,
            "error": _summarize_cli_error(detail),
            "checked_at": time.time(),
        }


def _cleanup_codex_session(thread_id: str):
    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    sessions_dir = codex_home / "sessions"
    if not sessions_dir.is_dir():
        return
    for session_file in sessions_dir.rglob(f"*{thread_id}*.jsonl"):
        try:
            session_file.unlink()
        except OSError:
            pass


@contextmanager
def _codex_seed_scope(work: Path, *, output_language: str = "ko"):
    """Hold one shared Codex evidence thread per window so roles fork from cache."""
    scope: dict = {
        "work": work,
        "seeds": {},
        "temp_dirs": [],
        "thread_ids": [],
        "output_language": output_language,
    }
    token = _CODEX_SEED_SCOPE.set(scope)
    try:
        yield scope
    finally:
        _CODEX_SEED_SCOPE.reset(token)
        for tid in scope["thread_ids"]:
            _cleanup_codex_session(tid)
        for tmp in scope["temp_dirs"]:
            tmp.cleanup()


def _codex_thread_id(log: str) -> str | None:
    for line in log.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "thread.started" and isinstance(event.get("thread_id"), str):
            return event["thread_id"]
    return None


def _subtract_seed_usage(usage: list[dict], seed_usage: dict | None) -> dict | None:
    if not usage or not seed_usage:
        return None
    last = usage[-1]
    if not isinstance(last, dict):
        return None
    if last.get("input_tokens", 0) < seed_usage.get("input_tokens", 0):
        return None
    return {
        k: max(0, v - seed_usage.get(k, 0))
        for k, v in last.items()
        if isinstance(v, int) and isinstance(seed_usage.get(k, 0), int)
    }


def cli_command(backend, isolated, answer, budget, model, effort, prompt, *, fork_from=None, allow_web=False):
    if backend == "codex" and fork_from:
        _, _, rest = prompt.partition(CACHE_BREAK)
        return [
            "codex", "exec", "fork", fork_from, "--ignore-user-config", "--ephemeral",
            "--skip-git-repo-check", "-m", model, "-c", 'sandbox_mode="read-only"',
            "-c", f'model_reasoning_effort="{effort}"',
            "-c", f"model_context_window={budget.context_tokens}",
            "-c", f"model_auto_compact_token_limit={budget.context_tokens - budget.output_tokens}",
            "--json", "-o", str(answer), "-",
        ], rest or prompt.replace(CACHE_BREAK, "\n\n")
    if backend != "claude":
        # Plain `codex exec --ephemeral` starts a fresh thread and random cwd, so
        # per-window cache reuse seeds once and forks independently via `fork_from`.
        prompt = prompt.replace(CACHE_BREAK, "\n\n")
    if backend == "agy":
        actions = (
            ("read_file", "write_file", "execute_url", "command", "mcp")
            if allow_web
            else ("read_file", "write_file", "read_url", "execute_url", "command", "mcp")
        )
        settings = {"permissions": {"deny": [f"{action}(*)" for action in actions]}}
        return [
            "agy", "--model", model, "--mode", "plan", "--settings", json.dumps(settings),
            "--disable-slash-commands", "--input-format", "stream-json",
            "--output-format", "stream-json",
        ], json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
    if backend == "claude":
        tool_args = (
            ["--tools", "WebSearch,WebFetch", "--allowedTools", "WebSearch,WebFetch"]
            if allow_web
            else ["--tools", ""]
        )
        return [
            "claude", "-p", "--model", model, "--effort", effort,
            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--safe-mode", *tool_args, "--strict-mcp-config", "--mcp-config",
            '{"mcpServers":{}}', "--no-session-persistence",
        ], claude_message(prompt)
    codex_prefix = ["codex", "--search", "exec"] if allow_web else ["codex", "exec"]
    return [
        *codex_prefix, "--ignore-user-config", "--ephemeral", "--skip-git-repo-check",
        "--sandbox", "read-only", "-C", isolated, "-m", model, "-c",
        f'model_reasoning_effort="{effort}"', "-c", f"model_context_window={budget.context_tokens}",
        "-c", f"model_auto_compact_token_limit={budget.context_tokens - budget.output_tokens}",
        "--json", "-o", str(answer), "-",
    ], prompt


def cli_result(backend, log, returncode):
    """Read provider envelopes while keeping their original logs on disk."""
    events = [json.loads(line) for line in log.splitlines() if line.strip()]
    if backend == "claude":
        # stream-json ends with one result event; a plain json log is that event alone.
        results = [event for event in events if event.get("type") == "result"]
        result = results[-1] if results else {}
        ok = not returncode and result.get("subtype") == "success" and not result.get("is_error")
        errors = [] if ok else [result]
        unexpected = any(
            isinstance(item, dict) and item.get("type") == "tool_use"
            for event in events
            if event.get("type") == "assistant"
            for item in event.get("message", {}).get("content", [])
        )
        return result.get("result") if ok else None, [result.get("usage", {})], errors, unexpected
    if backend == "agy":
        results = [event["result"] for event in events if event.get("event") == "result"]
        result = results[-1] if results else {}
        ok = not returncode and len(results) == 1 and result.get("status") == "SUCCESS"
        unexpected = any(
            event.get("event") == "step_update"
            and event.get("step_update", {}).get("step_type") not in
            {None, "user_input", "agent_response", "thinking", "reasoning"}
            for event in events
        )
        return result.get("response") if ok else None, [result.get("usage", {})], [] if ok else [result], unexpected
    usage = [event["usage"] for event in events
             if event.get("type") == "turn.completed" and "usage" in event]
    errors = [event for event in events if event.get("type") in {"error", "turn.failed"}]
    unexpected = any(
        event.get("item", {}).get("type") not in {None, "agent_message", "reasoning"}
        for event in events
    )
    return None, usage, errors, unexpected


def _codex_seed(scope: dict, shared: str, budget, model: str, effort: str) -> dict | None:
    """Seed one non-ephemeral Codex thread with the window's shared evidence."""
    # Must match the fork's reasoning effort; mismatched effort misses OpenAI's prompt cache.
    key = (digest(shared), model, effort, budget.context_tokens, budget.output_tokens)
    if key in scope["seeds"]:
        return scope["seeds"][key]
    work: Path = scope["work"]
    seed_dir = work / "codex-seed"
    attempt = 1
    while seed_dir.exists():
        attempt += 1
        seed_dir = work / f"codex-seed-{attempt}"
    seed_dir.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.TemporaryDirectory(prefix="videoredoc-codex-")
    scope["temp_dirs"].append(tmp)
    answer = (seed_dir / "raw-answer.txt").resolve()
    seed_suffix = (
        _CODEX_SEED_SUFFIX_EN if scope.get("output_language", "ko") != "ko" else _CODEX_SEED_SUFFIX
    )
    seed_prompt = shared + seed_suffix
    cmd = [
        "codex", "exec", "--ignore-user-config", "--skip-git-repo-check",
        "--sandbox", "read-only", "-C", tmp.name, "-m", model,
        "-c", f'model_reasoning_effort="{effort}"',
        "-c", f"model_context_window={budget.context_tokens}",
        "-c", f"model_auto_compact_token_limit={budget.context_tokens - budget.output_tokens}",
        "--json", "-o", str(answer), "-",
    ]
    try:
        with (
            (seed_dir / "events.jsonl").open("x") as stdout,
            (seed_dir / "stderr.txt").open("x") as stderr,
        ):
            proc = run_cancellable(
                cmd,
                input=seed_prompt,
                text=True,
                cwd=tmp.name,
                stdout=stdout,
                stderr=stderr,
                timeout=1800,
                runner=subprocess.run,
            )
    except JobCancelled:
        write_json(seed_dir / "receipt.json", {"status": "cancelled"})
        raise
    except (subprocess.TimeoutExpired, FileNotFoundError):
        scope["seeds"][key] = None
        return None
    log_text = (seed_dir / "events.jsonl").read_text()
    stderr_text = (seed_dir / "stderr.txt").read_text()
    thread_id = _codex_thread_id(log_text)
    if thread_id:
        scope["thread_ids"].append(thread_id)
    try:
        _, usage, errors, unexpected = cli_result("codex", log_text, proc.returncode)
    except json.JSONDecodeError:
        usage, errors, unexpected = [], [], False
    if proc.returncode or errors or not usage or unexpected or not thread_id:
        description = json.dumps(errors, ensure_ascii=False) + "\n" + stderr_text
        if _INPUT_LIMIT_RE.search(description):
            write_json(seed_dir / "receipt.json", {"status": "input_limit", "errors": errors, "usage": usage})
            raise InputLimit(f"Codex 문맥 한도 초과: {seed_dir}")
        if _USAGE_LIMIT_RE.search(description):
            write_json(seed_dir / "receipt.json", {"status": "cli_error", "errors": errors, "usage": usage})
            raise UsageLimit(f"Codex 사용량 한도: {seed_dir}")
        write_json(seed_dir / "receipt.json", {"status": "fallback", "errors": errors, "usage": usage})
        scope["seeds"][key] = None
        return None
    write_json(
        seed_dir / "receipt.json",
        {"status": "ok", "thread_id": thread_id, "usage": usage},
    )
    info = {"thread_id": thread_id, "isolated": tmp.name, "usage": usage[-1]}
    scope["seeds"][key] = info
    return info


def read_cli_receipt(directory, identity):
    saved = read_json(directory / "receipt.json")
    if read_json(directory / "request.json") != identity:
        raise RuntimeError(f"요청이 바뀐 호출: {directory}")
    if saved["status"] == "input_limit":
        raise InputLimit(f"모델이 문맥 한도를 보고했습니다: {directory}")
    answer = directory / "raw-answer.txt"
    if saved["status"] != "ok" or file_hash(answer) != saved["answer_sha256"]:
        raise RuntimeError(f"검증할 수 없는 기존 호출: {directory}")
    return parse_json(answer.read_text(), whole=True)


def call_cli(directory, prompt, budget, model, effort, *, backend, previous=None):
    check_cancelled()
    if isinstance(backend, str) and backend.startswith("custom:"):
        provider = custom_provider_by_backend(backend)
        if provider is None:
            raise RuntimeError(f".env에서 커스텀 API 모델({backend}) 설정을 찾을 수 없습니다")
        label = provider.name
    else:
        provider = None
        label = {"codex": "Codex", "agy": "Antigravity", "claude": "Claude"}[backend]
    budget.check(prompt)
    # Existing Codex receipts predate the provider field.
    identity = {
        "prompt": digest(prompt),
        "model": model,
        "effort": effort,
        "budget": asdict(budget),
    }
    if backend != "codex":
        identity["backend"] = backend
    base = directory
    attempt = 1
    while (directory / "request.json").exists():
        if read_json(directory / "request.json") != identity:
            raise RuntimeError(f"요청이 바뀐 호출: {directory}")
        receipt = directory / "receipt.json"
        if receipt.exists() and read_json(receipt)["status"] in {"ok", "input_limit"}:
            break
        attempt += 1
        directory = base / f"attempt-{attempt}"
    receipt = directory / "receipt.json"
    request = directory / "request.json"
    if receipt.exists():
        return read_cli_receipt(directory, identity)
    if request.exists():
        raise RuntimeError(f"완료되지 않은 기존 호출의 원본을 보존합니다: {directory}")
    if previous is not None:
        roots = previous if isinstance(previous, (list, tuple)) else [previous]
        candidates = [
            old
            for prev_root in roots
            for old in (prev_root, *sorted(prev_root.glob("attempt-*")))
        ]
        for old in candidates:
            old_request = old / "request.json"
            old_receipt = old / "receipt.json"
            if (
                old_request.is_file()
                and old_receipt.is_file()
                and read_json(old_request) == identity
                and read_json(old_receipt)["status"] in {"ok", "input_limit"}
            ):
                try:
                    result = read_cli_receipt(old, identity)
                except json.JSONDecodeError:
                    # Earlier code could stamp status=ok before JSON parsing; skip broken reuse.
                    continue
                write_json(directory / "reused.json", {"source": str(old), "request": identity})
                return result
    write_json(request, identity)
    atomic_text(directory / "prompt.txt", prompt)
    answer = (directory / "raw-answer.txt").resolve()
    if provider is not None:
        intent_chars = len(prompt)
        try:
            response_text, api_usage = call_custom_api_text(
                provider, prompt, effort=effort or None
            )
        except CustomApiError as exc:
            status = (
                "input_limit" if exc.kind == "input_limit"
                else "timeout" if exc.kind == "timeout"
                else "api_error"
            )
            write_json(
                receipt,
                {"status": status, "input_characters": intent_chars, "error": str(exc)},
            )
            if exc.kind == "input_limit":
                raise InputLimit(f"{label} 문맥 한도 초과: {directory}") from exc
            if exc.kind == "quota":
                raise UsageLimit(f"{label} 사용량 한도: {directory}") from exc
            raise RuntimeError(f"{label} API 호출 실패 ({exc}): {directory}") from exc
        if not response_text.strip():
            write_json(receipt, {"status": "no_answer", "input_characters": intent_chars})
            raise RuntimeError(f"{label} 응답이 비어 있습니다: {directory}")
        atomic_text(answer, response_text)
        answer_hash = file_hash(answer)
        try:
            parsed = parse_json(answer.read_text(encoding="utf-8"), whole=True)
        except ValueError:
            write_json(
                receipt,
                {
                    "status": "invalid_json",
                    "input_characters": intent_chars,
                    "usage": [api_usage] if api_usage else [],
                    "answer_sha256": answer_hash,
                },
            )
            raise
        write_json(
            receipt,
            {
                "status": "ok",
                "input_characters": intent_chars,
                "usage": [api_usage] if api_usage else [],
                "answer_sha256": answer_hash,
            },
        )
        return parsed
    seed = None
    if backend == "codex" and CACHE_BREAK in prompt:
        scope = _CODEX_SEED_SCOPE.get()
        if scope is not None:
            shared, _, _ = prompt.partition(CACHE_BREAK)
            seed = _codex_seed(scope, shared, budget, model, effort)
    with (
        nullcontext(seed["isolated"])
        if seed is not None
        else tempfile.TemporaryDirectory(prefix="videoredoc-")
    ) as isolated:
        cmd, stdin = cli_command(
            backend,
            isolated,
            answer,
            budget,
            model,
            effort,
            prompt,
            fork_from=seed["thread_id"] if seed is not None else None,
        )
        try:
            with (
                (directory / "events.jsonl").open("x") as stdout,
                (directory / "stderr.txt").open("x") as stderr,
            ):
                proc = run_cancellable(
                    cmd,
                    input=stdin,
                    text=True,
                    cwd=isolated,
                    stdout=stdout,
                    stderr=stderr,
                    timeout=1800,
                    runner=subprocess.run,
                )
        except JobCancelled:
            write_json(receipt, {"status": "cancelled"})
            raise
        except subprocess.TimeoutExpired as exc:
            write_json(receipt, {"status": "timeout"})
            raise RuntimeError(f"{label} 호출 시간 초과: {directory}") from exc
        except FileNotFoundError as exc:
            write_json(receipt, {"status": "missing_cli"})
            raise RuntimeError(f"실행 환경에서 {label} CLI를 찾을 수 없습니다: {directory}") from exc
    stderr_text = (directory / "stderr.txt").read_text()
    intent_chars = len(prompt)
    try:
        response, usage, errors, unexpected = cli_result(
            backend, (directory / "events.jsonl").read_text(), proc.returncode
        )
    except json.JSONDecodeError as exc:
        if not proc.returncode:
            write_json(receipt, {"status": "bad_events"})
            raise RuntimeError(f"{label} 응답 로그 형식 오류: {directory}") from exc
        response, usage, errors, unexpected = None, [], [], False
    if proc.returncode or errors or not usage:
        description = json.dumps(errors, ensure_ascii=False) + "\n" + stderr_text
        too_large = bool(_INPUT_LIMIT_RE.search(description))
        status = "input_limit" if too_large else "cli_error"
        write_json(
            receipt,
            {
                "status": status,
                "input_characters": intent_chars,
                "usage": usage,
                "errors": errors,
            },
        )
        if too_large:
            raise InputLimit(f"{label} 문맥 한도 초과: {directory}")
        if _USAGE_LIMIT_RE.search(description):
            raise UsageLimit(f"{label} 사용량 한도: {directory}")
        raise RuntimeError(f"{label} 호출 실패. CLI 로그인과 모델 사용 권한을 확인하세요: {directory}")
    if unexpected:
        write_json(
            receipt,
            {
                "status": "unexpected_tool",
                "input_characters": intent_chars,
                "usage": usage,
            },
        )
        raise RuntimeError(f"텍스트 통합 중 예기치 않은 도구 호출: {directory}")
    if isinstance(response, str) and response.strip():
        atomic_text(answer, response)
    if not answer.exists():
        write_json(
            receipt,
            {"status": "no_answer", "input_characters": intent_chars, "usage": usage},
        )
        raise RuntimeError(f"{label} 응답 파일 없음: {directory}")
    answer_hash = file_hash(answer)
    try:
        parsed = parse_json(answer.read_text(), whole=True)
    except ValueError:
        write_json(
            receipt,
            {
                "status": "invalid_json",
                "input_characters": intent_chars,
                "usage": usage,
                "answer_sha256": answer_hash,
            },
        )
        raise
    receipt_payload = {
        "status": "ok",
        "input_characters": intent_chars,
        "usage": usage,
        "answer_sha256": answer_hash,
    }
    if seed is not None:
        receipt_payload["seed_thread_id"] = seed["thread_id"]
        turn_usage = _subtract_seed_usage(usage, seed.get("usage"))
        if turn_usage is not None:
            receipt_payload["turn_usage"] = turn_usage
    write_json(receipt, receipt_payload)
    return parsed


def _check_json_finite(value):
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except ValueError as exc:
        raise ValueError("출력에 유한하지 않은 숫자가 포함되어 있습니다") from exc


def references(row, allowed):
    for key, item_type in (("scene_ids", str), ("cue_ids", int)):
        value = row.get(key, [])
        if (
            not isinstance(value, list)
            or any(type(item) is not item_type for item in value)
            or len(set(value)) != len(value)
            or not set(value) <= set(allowed[key])
        ):
            raise ValueError(f"출처 ID 계약 불일치: {key}")


def validate_lookups(response):
    items = response.get("lookups", [])
    if not isinstance(items, list) or len(items) > 4:
        raise ValueError("구간 밖 조회는 최대 네 건입니다")
    for x in items:
        if not isinstance(x, dict):
            raise ValueError("조회 객체가 필요합니다")
        for k, t in (("terms", str), ("scene_ids", str), ("cue_ids", int)):
            v = x.get(k, [])
            if not isinstance(v, list) or any(type(item) is not t for item in v):
                raise ValueError(f"조회 필드 형식 오류: {k}")
    return items


def ledger_result(value, allowed, *, dropped=None):
    if not isinstance(value, dict) or not isinstance(value.get("evidence"), list):
        raise ValueError("근거 목록 JSON이 필요합니다")
    _check_json_finite(value)
    seen = set()
    valid = []
    unreferenced = []
    for row in value["evidence"]:
        if not isinstance(row, dict):
            raise ValueError("근거 목록의 ID 또는 내용이 올바르지 않습니다")
        row_id = row.get("id")
        if (
            not isinstance(row_id, (str, int))
            or type(row_id) is bool
            or not row_id
            or row_id in seen
            or not isinstance(row.get("fact"), str)
            or not row["fact"].strip()
        ):
            raise ValueError("근거 목록의 ID 또는 내용이 올바르지 않습니다")
        references(row, allowed)
        seen.add(row_id)
        if not row.get("scene_ids") and not row.get("cue_ids"):
            unreferenced.append(row)
        else:
            valid.append(row)
    if unreferenced:
        # Avoid burning a full repair call (and losing valid ledger items) when
        # the model appends 1-2 general "미확인" disclaimer notes without IDs.
        total = len(value["evidence"])
        if (
            all(r.get("kind") in ("미확인", "uncertain") for r in unreferenced)
            and len(unreferenced) <= 2
            and len(valid) >= 10
            and len(unreferenced) * 20 <= total
        ):
            if dropped is not None:
                dropped.extend(unreferenced)
            value = {**value, "evidence": valid}
        else:
            raise ValueError("근거 ID가 없는 목록 항목")
    validate_lookups(value)
    return value


def _expand_scene_use(rows, expected):
    """Expand explicit ranges against the ordered IDs this window owns."""
    positions = {scene_id: index for index, scene_id in enumerate(expected)}
    result = []
    error = "장면 명세 누락이나 중복"
    for row in rows:
        scene_id = row.get("scene_id") if isinstance(row, dict) else None
        if not isinstance(scene_id, str):
            raise SceneAccountingError(error)
        start = positions.get(scene_id)
        if start is not None:
            stop = start
        else:
            span = _SCENE_RANGE.fullmatch(scene_id)
            if span is None:
                raise SceneAccountingError(error)
            start = positions.get(span[1], -1)
            stop = positions.get(span[2], -1)
            if stop <= start:
                raise SceneAccountingError(error)
        if start != len(result):
            raise SceneAccountingError(error)
        if start == stop:
            result.append(row)
        else:
            result.extend(dict(row, scene_id=key) for key in expected[start:stop + 1])
    if len(result) != len(expected):
        raise IncompleteSceneCoverage(f"{error} ({len(result)}/{len(expected)}장)")
    return result


def final_result(value, window, core, allowed, ledger=None):
    if not isinstance(value, dict):
        raise ValueError("문서 출력은 JSON 객체여야 합니다")
    _check_json_finite(value)
    if window.part or "blocks" in value:
        blocks = value.get("blocks")
        if not isinstance(blocks, list) or (not blocks and any(core.values())):
            raise ValueError("중심 구간 설명이 빠졌습니다")
        for block in blocks:
            if (
                not isinstance(block, dict)
                or not isinstance(block.get("text"), str)
                or not block["text"].strip()
            ):
                raise ValueError("설명 문단이 비었습니다")
            owns(block, core, allowed)
    else:
        raise ValueError("출처가 있는 설명 문단이 필요합니다")
    for name in ("tables", "graphs", "uncertainties"):
        if not isinstance(value.get(name), list):
            raise ValueError(f"출력 목록 누락: {name}")
    if not isinstance(value.get("scene_use"), list):
        raise SceneAccountingError("장면 명세 목록 누락")
    if any(not isinstance(s, str) for s in value["uncertainties"]):
        raise ValueError("유보는 읽을 수 있는 문자열이어야 합니다")
    scene_use = _expand_scene_use(value["scene_use"], core["scene_ids"])
    for t in value["tables"]:
        validate_table(t)
        owns(t, core, allowed)
    for g in value["graphs"]:
        validate_graph(g)
        owns(g, core, allowed)
    if ledger is not None:
        evidence_use = value.get("evidence_use", [])
        if (
            not isinstance(evidence_use, list)
            or any(not isinstance(r, dict) for r in evidence_use)
            or [r.get("id") for r in evidence_use] != [r["id"] for r in ledger["evidence"]]
        ):
            raise ValueError("최종 근거 목록 명세 누락이나 중복")
    if ledger is None:
        validate_lookups(value)
        # Preserve the model's compact draft when passing it to the audit prompt.
        return value
    return dict(value, scene_use=scene_use)


def owns(row, core, allowed):
    references(row, allowed)
    if not any(set(row.get(k, [])) & set(core[k]) for k in core):
        raise ValueError("겹침 자료만 근거로 새 문단, 표 또는 그래프를 작성했습니다")


def _finite_number(value):
    return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def _display_scalar(value):
    return value is None or type(value) in (str, bool) or _finite_number(value)


def validate_table(t):
    if not isinstance(t, dict) or (t.get("title") is not None and not isinstance(t["title"], str)):
        raise ValueError("표 제목은 문자열이어야 합니다")
    columns = t.get("columns")
    rows = t.get("rows")
    if (
        not isinstance(columns, list)
        or not columns
        or any(not isinstance(c, str) or not c for c in columns)
        or not isinstance(rows, list)
        or any(
            not isinstance(r, list)
            or len(r) != len(columns)
            or any(not _display_scalar(c) for c in r)
            for r in rows
        )
    ):
        raise ValueError("표의 머리글과 행이 일치해야 하며 숫자는 유한해야 합니다")


def validate_graph(g):
    if not isinstance(g, dict) or g.get("kind") not in ("bar", "line") or any(
        not isinstance(g.get(k), str) or not g[k].strip()
        for k in ("x_label", "y_label", "title")
    ):
        raise ValueError("그래프 형식과 양쪽 축 라벨이 필요합니다")
    labels = g.get("labels")
    if not isinstance(labels, list) or not labels or not all(_display_scalar(label) for label in labels):
        raise ValueError("그래프 가로값이 필요합니다")
    if (
        not isinstance(g.get("limitation"), str)
        or not isinstance(g.get("series"), list)
        or not g["series"]
    ):
        raise ValueError("계열과 재현 범위가 필요합니다")
    for series in g["series"]:
        if not isinstance(series, dict):
            raise ValueError("그래프 계열은 이름과 수치가 있는 객체여야 합니다")
        values = series.get("values")
        if (
            not isinstance(series.get("name"), str)
            or not isinstance(values, list)
            or len(values) != len(labels)
            or not all(_finite_number(v) for v in values)
        ):
            raise ValueError("그래프 계열의 수치와 가로값 개수가 다릅니다")


def scope_ids(data):
    return {
        "scene_ids": [s["scene_id"] for s in data["scenes"]],
        "cue_ids": [c["cue_id"] for c in data["cues"]],
    }


def owned_scene_times(source, window):
    return sorted({scene["time_seconds"] for scene in source["scenes"]
                   if window.start <= scene["time_seconds"] < window.stop})


def produce(
    source, window, work, budget, model, effort, caller, *, tag_hint="", output_language="ko"
):
    data = bounds_data(source, window.read_start, window.stop)
    if not any(owners(data, window).values()):
        return {
            "blocks": [],
            "tables": [],
            "graphs": [],
            "uncertainties": [],
            "scene_use": [],
        }
    core = owners(data, window)
    allowed = scope_ids(data)
    rendered = representation(data, window.route, output_language=output_language)
    en = output_language != "ko"

    def invoke(role, validate, ledger=None, draft=None, related=None):
        prompt = make_prompt(
            role,
            rendered,
            window,
            core,
            ledger,
            draft,
            related,
            tag_hint=tag_hint,
            output_language=output_language,
        )
        budget.check(prompt)
        try:
            return validate(caller(work / role, prompt, budget, model, effort))
        except InputLimit:
            raise
        except (ValueError, KeyError, TypeError) as exc:
            write_json(work / role / "validation-error.json", {"error": str(exc)})
            if isinstance(exc, IncompleteSceneCoverage) and len(owned_scene_times(data, window)) > 1:
                raise
            if en:
                prompt += f"\nFix the schema validation error in the previous response and return the full JSON object. Error: {exc}"
                if isinstance(exc, json.JSONDecodeError):
                    prompt += (
                        '\nEscape double quotes (") inside JSON string values as \\" or use single quotes (\'). '
                        "Use \\n for newlines and return only one valid JSON object."
                    )
            else:
                prompt += f"\n기존 응답의 형식 검증 오류를 바로잡아 전체 JSON을 반환하세요. 오류: {exc}"
                if isinstance(exc, json.JSONDecodeError):
                    prompt += (
                        "\nJSON 문자열 값 안의 큰따옴표(\")는 반드시 \\\"로 이스케이프하거나 "
                        "작은따옴표(')를 사용하세요. 줄바꿈은 \\n으로 표기하고 유효한 JSON 객체 하나만 반환하세요."
                    )
            budget.check(prompt)
            repair = work / (role + "-repair")
            attempt = 1
            while (repair / "validation-error.json").exists():
                attempt += 1
                repair = work / f"{role}-repair-{attempt}"
            try:
                return validate(caller(repair, prompt, budget, model, effort))
            except InputLimit:
                raise
            except (ValueError, KeyError, TypeError) as second:
                write_json(repair / "validation-error.json", {"error": str(second)})
                raise

    dropped_ledger: list = []

    def validate_ledger(value):
        dropped_ledger.clear()
        return ledger_result(value, allowed, dropped=dropped_ledger)

    with _codex_seed_scope(work, output_language=output_language):
        ledger = invoke("ledger", validate_ledger)
        if dropped_ledger:
            write_json(work / "ledger" / "dropped-items.json", dropped_ledger)
        draft = invoke("draft", lambda value: final_result(value, window, core, allowed))
        queries = []
        if window.part:
            for query in validate_lookups(ledger) + validate_lookups(draft):
                if query not in queries:
                    queries.append(query)
        in_context = []
        supplied, missing = related_evidence(source, window, queries, in_context)
        for row in supplied:
            key, field = (
                ("scene_ids", "scene_id")
                if row["kind"] == "scene"
                else ("cue_ids", "cue_id")
            )
            if row["row"][field] not in allowed[key]:
                allowed[key].append(row["row"][field])
        audit = invoke(
            "audit",
            lambda value: final_result(value, window, core, allowed, ledger),
            ledger,
            draft,
            {"additional": supplied, "already_in_context": in_context}
            if supplied or in_context
            else None,
        )
    if window.part:
        write_json(
            work / "lookup-report.json",
            {
                "requested": queries,
                "considered": queries[:4],
                "supplied": supplied,
                "already_in_context": in_context,
                "unresolved": missing + queries[4:],
            },
        )
    write_json(work / "verified.json", audit)
    return audit


def shorter(
    source,
    window,
    overlap,
    budget,
    *,
    tag_hint="",
    scene_accounting=False,
    output_language="ko",
):
    if scene_accounting:
        times = owned_scene_times(source, window)
        if len(times) < 2:
            raise SceneAccountingError(f"최소 장면 구간에서도 장면 명세가 올바르지 않습니다: {window.start:g}초")
        cut = times[len(times) // 2]
        lookback = overlap
    else:
        times = [t for t in evidence_times(source) if window.start <= t < window.stop]
        if len(times) < 2:
            raise InputLimit(f"최소 중심 구간도 실제 요청 한도를 넘습니다: {window.start:g}초")
        middle = (window.start + window.stop) / 2
        cut = min(times[1:], key=lambda t: abs(t - middle))
        lookback = 0 if window.part else overlap
    return split(
        source, window.start, cut, lookback, budget, tag_hint=tag_hint, output_language=output_language
    ) + split(
        source, cut, window.stop, lookback, budget, tag_hint=tag_hint, output_language=output_language
    )


def execute(
    source,
    windows,
    out,
    overlap,
    budget,
    model,
    effort,
    caller=codex,
    *,
    progress=None,
    tag_hint="",
    output_language="ko",
):
    final = []
    pending = list(windows)
    transitions = []
    while pending:
        if progress:
            progress(len(final), len(final) + len(pending))
        window = pending.pop(0)
        label = digest(asdict(window))[:20]
        work = out / "work" / label
        try:
            result = produce(
                source,
                window,
                work,
                budget,
                model,
                effort,
                caller,
                tag_hint=tag_hint,
                output_language=output_language,
            )
        except (InputLimit, SceneAccountingError) as error:
            if isinstance(error, SceneAccountingError):
                replacements = shorter(
                    source,
                    window,
                    overlap,
                    budget,
                    tag_hint=tag_hint,
                    scene_accounting=True,
                    output_language=output_language,
                )
            elif window.route == "g2":
                replacements = [
                    Window(
                        window.start, window.stop, window.read_start, "k", window.part
                    )
                ]
            elif window.read_start < window.start:
                lean = choose(
                    source,
                    window.start,
                    window.stop,
                    0,
                    budget,
                    window.part,
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
                replacements = [
                    lean or Window(window.start, window.stop, window.start, window.route, window.part)
                ]
            else:
                replacements = shorter(
                    source,
                    window,
                    overlap,
                    budget,
                    tag_hint=tag_hint,
                    output_language=output_language,
                )
            transitions.append(
                {
                    "window": asdict(window),
                    "reason": str(error),
                    "replacement": [asdict(w) for w in replacements],
                }
            )
            write_json(out / "routing-events.json", transitions)
            pending = replacements + pending
        else:
            final.append((window, result))
    if progress:
        progress(len(final), len(final))
    return final


def label_time(t):
    h, m = divmod(int(t), 3600)
    m, s = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def write_bundle(
    out,
    sections,
    source=None,
    speech=None,
    *,
    document_tags=None,
    stage=None,
    output_language="ko",
):
    """Publish the reading order, structured content and directly addressable evidence."""
    en = output_language != "ko"
    main = ["# Video Knowledge Document" if en else "# 영상 지식 문서"]
    contents = []
    structured = {"tables": [], "graphs": [], "uncertainties": [], "sections": []}
    if output_language != "ko":
        structured["output_language"] = output_language
    if has_document_tags(document_tags):
        structured["document_tags"] = document_tags
    for index, (window, result) in enumerate(sections, 1):
        _check_json_finite(result)
        section_id = f"part-{index}"
        name = f"{index}. {label_time(window.start)}–{label_time(window.stop)}"
        contents.append(f"- [{name}](#{section_id})")
        main.extend([f'<a id="{section_id}"></a>', f"## {name}"])
        blocks = result.get("blocks")
        if blocks is None:
            # Historical, whole-video outputs have section-level attribution only.
            blocks = [{"text": result["document_markdown"]}]
        indexed = []
        for number, block in enumerate(blocks, 1):
            if not isinstance(block, dict) or not isinstance(block.get("text"), str):
                raise ValueError("설명 문단은 문자열 text가 있는 객체여야 합니다")
            block_id = f"{section_id}-b{number}"
            indexed.append(dict(block, id=block_id))
            main.extend([f'<a id="{block_id}"></a>', block["text"]])
        section = {
            "id": section_id,
            "start": window.start,
            "stop": window.stop,
            "route": window.route,
            "blocks": indexed,
            "scene_use": result["scene_use"],
        }
        default_table_title = "Table" if en else "표"
        for key in ("tables", "graphs"):
            first = len(structured[key])
            items = result[key]
            if key == "tables":
                for table in items:
                    validate_table(table)
                items = [dict(table, title=table.get("title") or default_table_title) for table in items]
            else:
                for graph in items:
                    validate_graph(graph)
            structured[key].extend(items)
            section[key] = list(range(first, len(structured[key])))
        note_indices = []
        for note in reader_notes(result["uncertainties"]):
            matched = _matching_uncertainty_index(structured["uncertainties"], note)
            if matched is None:
                matched = len(structured["uncertainties"])
                structured["uncertainties"].append(note)
            elif len(note) > len(structured["uncertainties"][matched]):
                structured["uncertainties"][matched] = note
            if matched not in note_indices:
                note_indices.append(matched)
        section["uncertainties"] = note_indices
        structured["sections"].append(section)
    if len(contents) > 1 or sections[0][0].part:
        main[1:1] = ["## Contents" if en else "## 목차", "\n".join(contents)]
    links = [
        "[Section Sources, Tables & Caveats](data.json)"
        if en
        else "[문단 출처·표·미확인 사항](data.json)"
    ]
    if source is not None:
        rows = [
            dict(row, kind=kind)
            for kind, key in (("cue", "cues"), ("scene", "scenes"))
            for row in source[key]
        ]
        if speech:
            structured["speech"] = speech["metadata"]
            raw_file = speech.get("first_pass")
            if raw_file:
                cues = source["cues"]
                first = 0
                for i, segment in enumerate(read_json(raw_file)["segments"], 1):
                    while first < len(cues) and cues[first]["end"] <= segment["start"]:
                        first += 1
                    matching = []
                    pos = first
                    while pos < len(cues) and cues[pos]["t"] < segment["end"]:
                        if cues[pos]["end"] > segment["start"]:
                            matching.append(cues[pos]["cue_id"])
                        pos += 1
                    rows.append(
                        dict(
                            segment,
                            kind="asr_first_pass",
                            segment_id=i,
                            cue_ids=matching,
                        )
                    )
        atomic_text(
            out / "evidence.jsonl",
            "".join(
                json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                for row in rows
            ),
        )
        links.append(
            "[Timestamped Speech & Visual Observations](evidence.jsonl)"
            if en
            else "[시각별 발화·화면 관측](evidence.jsonl)"
        )
        with (stage("근거 확인", "verify") if stage else nullcontext()):
            try:
                structured["evidence_checks"] = verify_document(
                    structured, source, output_language=output_language
                )
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError):
                _LOGGER.exception("문서의 근거 검증을 완료하지 못했습니다")
                structured["evidence_checks"] = []
                note = (
                    "Automated evidence verification could not be completed. Please review the linked sources directly."
                    if en
                    else "자동 근거 검증을 완료하지 못했습니다. 연결된 근거를 직접 확인하세요."
                )
                note_index = len(structured["uncertainties"])
                structured["uncertainties"].append(note)
                for section in structured["sections"]:
                    section["evidence_checks"] = []
                    section["uncertainties"].append(note_index)
    if structured["graphs"]:
        links.append(
            "[Graphs, Axes & Legends](graphs.html)"
            if en
            else "[그래프와 축·범례](graphs.html)"
        )
        atomic_text(out / "graphs.html", graph_html(structured, output_language=output_language))
    write_json(out / "data.json", structured)
    main.insert(1, " · ".join(links))
    atomic_text(out / "knowledge.md", "\n\n".join(main) + "\n")
