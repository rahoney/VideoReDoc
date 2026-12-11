"""Send a chat answer to the user's Slack, Discord, Telegram or Notion.

Each service is reached with what the user pasted once: a webhook address, a bot token and chat id, or an
integration token and a page. They stay in a file only this user can read, and are never written to logs or
error messages. Nothing is sent unless the user presses Send for one answer and one service."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
import re
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .storage import atomic_text

TARGETS = ("slack", "discord", "telegram", "notion")
FIELDS = {
    "slack": ("webhook",),
    "discord": ("webhook",),
    "telegram": ("token", "chat_id"),
    "notion": ("token", "page"),
}
_SECRET_FIELDS = {"webhook", "token"}
_PATTERNS = {
    ("slack", "webhook"): (r"https://hooks\.slack\.com/services/[A-Za-z0-9_/-]+", "슬랙 Incoming Webhook 주소(https://hooks.slack.com/services/...)를 넣으세요"),
    ("discord", "webhook"): (r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[A-Za-z0-9_-]+", "디스코드 웹훅 주소(https://discord.com/api/webhooks/...)를 넣으세요"),
    ("telegram", "token"): (r"\d{5,}:[A-Za-z0-9_-]{30,}", "BotFather가 준 봇 토큰(숫자:문자)을 넣으세요"),
    ("telegram", "chat_id"): (r"-?\d{3,}|@[A-Za-z][A-Za-z0-9_]{4,}", "채팅 ID(숫자) 또는 공개 채널 이름(@이름)을 넣으세요"),
    ("notion", "token"): (r"(?:secret_|ntn_)[A-Za-z0-9]{20,}", "노션 통합 토큰(ntn_... 또는 secret_...)을 넣으세요"),
}
_USER_AGENT = "VideoReDoc"
# Files a webhook or bot takes: Discord 10 MB without a server boost, Telegram bots 50 MB.
_AUDIO_MAX = {"discord": 10 * 1024 * 1024, "telegram": 50 * 1024 * 1024}
# The parts each service takes in one message, kept under their limits (Slack 40,000, Discord 2,000, Telegram 4,096).
_CHUNK = {"slack": 3_500, "discord": 1_900, "telegram": 3_500}


class ShareError(RuntimeError):
    """A send that did not go through; the message is safe to show and holds no secret."""


# --- settings -----------------------------------------------------------------------------------------------------


def _page_id(value: str) -> str:
    """The 32-hex id in a Notion page link or id, as Notion's API writes it."""
    found = re.findall(r"[0-9a-fA-F]{32}|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", value)
    if not found:
        raise ValueError("노션 페이지 링크 또는 페이지 ID를 넣으세요")
    raw = found[-1].replace("-", "").lower()
    return f"{raw[:8]}-{raw[8:12]}-{raw[12:16]}-{raw[16:20]}-{raw[20:]}"


def _mask(value: str) -> str:
    return value[:12] + "…" + value[-4:] if len(value) > 20 else "…"


class ShareSettings:
    def __init__(self, path: Path):
        self.path = path

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, data: dict) -> None:
        atomic_text(self.path, json.dumps(data, ensure_ascii=False, indent=1))
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get(self, target: str) -> dict:
        found = self._read().get(target)
        return found if isinstance(found, dict) and all(found.get(f) for f in FIELDS[target]) else {}

    def summary(self) -> dict:
        """Which services are set up, with secrets masked."""
        return {
            target: {
                "ready": bool(conf),
                **{f: (_mask(conf[f]) if f in _SECRET_FIELDS else conf[f]) for f in FIELDS[target] if conf},
            }
            for target in TARGETS
            for conf in [self.get(target)]
        }

    def save(self, target: str, values: dict) -> dict:
        if target not in TARGETS:
            raise ValueError("알 수 없는 보낼 곳입니다")
        data = self._read()
        old = data.get(target) if isinstance(data.get(target), dict) else {}
        conf = {}
        for field in FIELDS[target]:
            value = str(values.get(field) or "").strip()
            if not value and old.get(field):
                value = old[field]  # left blank: keep what was saved, as the masked secret shows
            if not value:
                raise ValueError("빈 칸을 채우세요")
            if field == "page":
                value = _page_id(value)
            elif (target, field) in _PATTERNS:
                pattern, message = _PATTERNS[(target, field)]
                if not re.fullmatch(pattern, value):
                    raise ValueError(message)
            conf[field] = value
        data[target] = conf
        self._write(data)
        return self.summary()

    def remove(self, target: str) -> dict:
        data = self._read()
        if data.pop(target, None) is not None:
            self._write(data)
        return self.summary()


# --- Markdown into each service's format ------------------------------------------------------------------------


_FENCE_RE = re.compile(r"^(```|~~~)")
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_RULE_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _blocks(markdown: str) -> list[tuple[str, str]]:
    """The answer cut into (kind, text) blocks: 'code' (with its fence line), 'table', 'math' or 'text'."""
    out: list[tuple[str, str]] = []
    lines = markdown.replace("\r\n", "\n").split("\n")
    i = 0
    text: list[str] = []

    def flush():
        if text:
            out.append(("text", "\n".join(text)))
            text.clear()

    while i < len(lines):
        line = lines[i]
        if _FENCE_RE.match(line.strip()):
            flush()
            fence = line.strip()[:3]
            body = [line]
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence):
                body.append(lines[i])
                i += 1
            body.append(fence)
            out.append(("code", "\n".join(body)))
            i += 1
        elif line.strip() == "$$":
            flush()
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != "$$":
                body.append(lines[i])
                i += 1
            out.append(("math", "\n".join(body)))
            i += 1
        elif _TABLE_ROW_RE.match(line) and i + 1 < len(lines) and _TABLE_RULE_RE.match(lines[i + 1]):
            flush()
            rows = [line]
            i += 2
            while i < len(lines) and _TABLE_ROW_RE.match(lines[i]):
                rows.append(lines[i])
                i += 1
            out.append(("table", "\n".join(rows)))
        else:
            text.append(line)
            i += 1
    flush()
    return out


_SHAPE_RE = re.compile(r"^[\w-]*\s*(?:\(\(|\)\)|\{\{|\(|\[|\))(.+?)(?:\)\)|\(\(|\}\}|\)|\]|\()$")


def _mindmap_list(code: str) -> str | None:
    """A Mermaid mindmap as an indented list, for services that draw no diagrams."""
    lines = [l for l in code.split("\n") if l.strip() and not l.strip().startswith(("::", "%%"))]
    if not lines or lines[0].strip() != "mindmap":
        return None
    rows = [(len(l) - len(l.lstrip()), l.strip()) for l in lines[1:]]
    if not rows:
        return None
    depths = sorted({d for d, _ in rows})
    out = []
    for depth, text in rows:
        m = _SHAPE_RE.match(text)
        out.append("  " * depths.index(depth) + "- " + (m.group(1) if m else text).strip())
    return "\n".join(out)


def _shareable(blocks: list[tuple[str, str]], *, notion: bool) -> tuple[list[tuple[str, str]], int]:
    """Blocks a service can show, and how many pictures were left out. SVG drawings and saved files only exist in
    the app; a mind map becomes a list, except in Notion, which draws Mermaid itself."""
    out, skipped = [], 0
    for kind, body in blocks:
        lang = body.split("\n", 1)[0].strip("`~ ").lower() if kind == "code" else ""
        if lang == "svg" or lang.startswith("artifact:"):
            skipped += 1
        elif lang == "mermaid" and not notion:
            listed = _mindmap_list("\n".join(body.split("\n")[1:-1]))
            out.append(("text", listed) if listed else (kind, body))
        else:
            out.append((kind, body))
    return out, skipped


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _table_text(rows: str) -> str:
    """A Markdown table as aligned plain text, for services that draw no tables."""
    table = [_cells(r) for r in rows.split("\n")]
    width = max(len(r) for r in table)
    table = [r + [""] * (width - len(r)) for r in table]
    sizes = [max(len(_plain(r[c])) for r in table) for c in range(width)]
    lines = [" | ".join(_plain(cell).ljust(sizes[c]) for c, cell in enumerate(r)).rstrip() for r in table]
    lines.insert(1, "-+-".join("-" * s for s in sizes))
    return "\n".join(lines)


def _plain(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)


def _split(parts: list[str], limit: int) -> list[str]:
    """Join pieces into messages of at most `limit` characters, cutting a piece only when it alone is too long."""
    messages: list[str] = []
    current = ""
    for part in parts:
        while len(part) > limit:
            cut = part.rfind("\n", 0, limit)
            cut = cut if cut > limit // 2 else limit
            pieces = part[:cut], part[cut:].lstrip("\n")
            if current:
                messages.append(current)
                current = ""
            messages.append(pieces[0])
            part = pieces[1]
        if current and len(current) + len(part) + 2 > limit:
            messages.append(current)
            current = ""
        current = f"{current}\n\n{part}" if current else part
    if current.strip():
        messages.append(current)
    return messages


def _paragraphs(blocks: list[tuple[str, str]], render) -> list[str]:
    parts: list[str] = []
    for kind, body in blocks:
        if kind == "text":
            parts.extend(render(kind, p.strip("\n")) for p in re.split(r"\n\s*\n", body) if p.strip())
        else:
            parts.append(render(kind, body))
    return parts


def _code_fence(body: str, limit: int) -> list[str]:
    """A code block too long for one message, as several closed blocks."""
    lines = body.split("\n")
    head, inner = lines[0], lines[1:-1]
    out, current = [], []
    for line in inner:
        if sum(len(x) + 1 for x in current) + len(line) + len(head) + 8 > limit:
            out.append("\n".join([head, *current, "```"]))
            current = []
        current.append(line[: limit - len(head) - 8])
    out.append("\n".join([head, *current, "```"]))
    return out


def slack_messages(title: str, markdown: str) -> list[str]:
    def inline(text: str) -> str:
        text = html.escape(text, quote=False)
        text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"<\2|\1>", text)
        text = re.sub(r"(?<![*\w])\*(?!\*)([^*\n]+?)\*(?!\*)", r"_\1_", text)
        text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: "*" + (m.group(1) or m.group(2)) + "*", text)
        text = re.sub(r"^#{1,6}\s+(.+)$", r"*\1*", text, flags=re.M)
        return re.sub(r"^(\s*)[-*+]\s+", r"\1• ", text, flags=re.M)

    def render(kind: str, body: str) -> str:
        if kind == "code":
            return "```\n" + "\n".join(body.split("\n")[1:-1]) + "\n```"
        if kind in ("table", "math"):
            return "```\n" + (_table_text(body) if kind == "table" else body) + "\n```"
        return inline(body)

    return _split([f"*{html.escape(title, quote=False)}*", *_paragraphs(_shareable(_blocks(markdown), notion=False)[0], render)], _CHUNK["slack"])


def discord_messages(title: str, markdown: str) -> list[str]:
    def render(kind: str, body: str) -> str:
        if kind == "table":
            return "```\n" + _table_text(body) + "\n```"
        if kind == "math":
            return "```\n" + body + "\n```"
        if kind == "code" and len(body) > _CHUNK["discord"]:
            return "\n\n".join(_code_fence(body, _CHUNK["discord"]))
        # Discord draws # headings only up to three levels; links stay Markdown.
        return re.sub(r"^#{4,6}\s+", "### ", body, flags=re.M)

    parts = [f"## {title}", *_paragraphs(_shareable(_blocks(markdown), notion=False)[0], render)]
    return _split(parts, _CHUNK["discord"])


def telegram_messages(title: str, markdown: str) -> list[str]:
    """Telegram's HTML mode, one message per part, each with balanced tags."""
    def inline(text: str) -> str:
        text = html.escape(text, quote=False)
        text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
        text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', text)
        text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: "<b>" + (m.group(1) or m.group(2)) + "</b>", text)
        text = re.sub(r"(?<![*\w])\*(?!\*)([^*\n]+?)\*(?!\*)", r"<i>\1</i>", text)
        text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.M)
        return re.sub(r"^(\s*)[-*+]\s+", r"\1• ", text, flags=re.M)

    def render(kind: str, body: str) -> str:
        if kind == "code":
            body = "\n".join(body.split("\n")[1:-1])
        elif kind == "table":
            body = _table_text(body)
        else:
            return inline(body) if kind == "text" else "<pre>" + html.escape(body) + "</pre>"
        return "<pre>" + html.escape(body[: _CHUNK["telegram"] - 20]) + "</pre>"

    return _split([f"<b>{html.escape(title)}</b>", *_paragraphs(_shareable(_blocks(markdown), notion=False)[0], render)], _CHUNK["telegram"])


def _rich(text: str) -> list[dict]:
    """Notion rich text for one line of Markdown: bold, italic, code, links and $$math$$; each piece under 2,000.
    A single $ is money, as in the app ("$10,000을 $1,137,600으로"), not a formula."""
    out: list[dict] = []
    pattern = re.compile(r"\*\*(.+?)\*\*|__(.+?)__|`([^`]+)`|\[([^\]]+)\]\((https?://[^)\s]+)\)|\$\$([^$\n]+)\$\$|(?<![*\w])\*(?!\*)([^*\n]+?)\*(?!\*)")
    last = 0

    def add(content: str, **style) -> None:
        link = style.pop("link", None)
        for start in range(0, len(content), 1900):
            piece: dict = {"type": "text", "text": {"content": content[start:start + 1900]}}
            if link:
                piece["text"]["link"] = {"url": link}
            if style:
                piece["annotations"] = style
            out.append(piece)

    for m in pattern.finditer(text):
        if m.start() > last:
            add(text[last:m.start()])
        if m.group(1) or m.group(2):
            add(m.group(1) or m.group(2), bold=True)
        elif m.group(3):
            add(m.group(3), code=True)
        elif m.group(4):
            add(m.group(4), link=m.group(5))
        elif m.group(6):
            out.append({"type": "equation", "equation": {"expression": m.group(6)[:1000]}})
        else:
            add(m.group(7), italic=True)
        last = m.end()
    if last < len(text):
        add(text[last:])
    return out[:100] or [{"type": "text", "text": {"content": ""}}]


_NOTION_LANGUAGES = {"mermaid", "python", "javascript", "typescript", "json", "bash", "shell", "sql", "html", "css", "java", "c", "c++", "go", "rust", "yaml", "markdown"}


def notion_blocks(markdown: str) -> list[dict]:
    blocks: list[dict] = []
    for kind, body in _shareable(_blocks(markdown), notion=True)[0]:
        if kind == "code":
            lines = body.split("\n")
            lang = lines[0].strip("`~ ").lower() or "plain text"
            code = "\n".join(lines[1:-1])
            blocks.append({"type": "code", "code": {
                "language": lang if lang in _NOTION_LANGUAGES else "plain text",
                "rich_text": [{"type": "text", "text": {"content": code[i:i + 1900]}} for i in range(0, max(len(code), 1), 1900)][:100],
            }})
        elif kind == "math":
            blocks.append({"type": "equation", "equation": {"expression": body.strip()[:1000]}})
        elif kind == "table":
            rows = [_cells(r) for r in body.split("\n")]
            width = min(max(len(r) for r in rows), 100)
            blocks.append({"type": "table", "table": {
                "table_width": width, "has_column_header": True, "has_row_header": False,
                "children": [{"type": "table_row", "table_row": {"cells": [_rich(c) for c in (r + [""] * width)[:width]]}} for r in rows[:100]],
            }})
        else:
            paragraph: list[str] = []

            def flush():
                if paragraph:
                    blocks.append({"type": "paragraph", "paragraph": {"rich_text": _rich(" ".join(paragraph))}})
                    paragraph.clear()

            for line in body.split("\n"):
                stripped = line.strip()
                heading = re.match(r"(#{1,6})\s+(.*)", stripped)
                bullet = re.match(r"[-*+]\s+(.*)", stripped)
                number = re.match(r"\d+[.)]\s+(.*)", stripped)
                if not stripped:
                    flush()
                elif heading:
                    flush()
                    level = min(len(heading.group(1)), 3)
                    blocks.append({"type": f"heading_{level}", f"heading_{level}": {"rich_text": _rich(heading.group(2))}})
                elif bullet:
                    flush()
                    blocks.append({"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": _rich(bullet.group(1))}})
                elif number:
                    flush()
                    blocks.append({"type": "numbered_list_item", "numbered_list_item": {"rich_text": _rich(number.group(1))}})
                elif stripped.startswith(">"):
                    flush()
                    blocks.append({"type": "quote", "quote": {"rich_text": _rich(stripped.lstrip("> "))}})
                elif re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", stripped):
                    flush()
                    blocks.append({"type": "divider", "divider": {}})
                else:
                    paragraph.append(stripped)
            flush()
    for block in blocks:
        block["object"] = "block"
    return blocks


# --- sending ------------------------------------------------------------------------------------------------------


def _call(url: str, *, data: bytes, headers: dict, method: str = "POST", service: str, timeout: int = 30, opener=urlopen) -> dict:
    request = Request(url, data=data, method=method, headers={"User-Agent": _USER_AGENT, **headers})
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read()
    except HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read() or b"{}")
            detail = str(body.get("message") or body.get("description") or body.get("error") or "")
        except (ValueError, OSError):
            pass
        if exc.code == 429:
            raise ShareError(f"{service}: 너무 자주 보냈습니다. 잠시 뒤 다시 시도하세요") from None
        if exc.code in (401, 403, 404):
            raise ShareError(f"{service}: 연결 정보가 맞지 않거나 권한이 없습니다 ({exc.code}) {detail}".strip()) from None
        raise ShareError(f"{service}: 보내지 못했습니다 ({exc.code}) {detail}".strip()) from None
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ShareError(f"{service}: 연결하지 못했습니다 ({type(reason).__name__})") from None
    try:
        return json.loads(raw) if raw.strip() else {}
    except ValueError:
        return {}


def _multipart(fields: dict, file_field: str, file_name: str, file_bytes: bytes, file_type: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{file_name}"\r\n'
        f"Content-Type: {file_type}\r\n\r\n".encode() + file_bytes + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _json(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


def skipped_pictures(markdown: str) -> int:
    return _shareable(_blocks(markdown), notion=False)[1]


def _each(messages: list[str], post, pause: float, service: str) -> None:
    """Post the parts in order; a failure after the first says how far it got, since the rest of the answer is
    already in the channel."""
    for i, text in enumerate(messages):
        try:
            post(text)
        except ShareError as exc:
            if i:
                raise ShareError(f"{exc} — {len(messages)}개 중 {i}개를 보낸 뒤 멈췄습니다") from None
            raise
        if i + 1 < len(messages):
            time.sleep(pause)


def _audio_fits(target: str, audio: Path | None) -> tuple[Path | None, str]:
    if audio is None:
        return None, ""
    if audio.stat().st_size > _AUDIO_MAX[target]:
        return None, "too_big"
    return audio, ""


def send(target: str, conf: dict, *, title: str, markdown: str, audio: Path | None = None, opener=urlopen, pause: float = 0.4) -> dict:
    """Send one answer. Returns {"parts", "url" (Notion page), "audio": "sent" | "too_big" | "", "skipped": pictures left out}."""
    title = re.sub(r"\s+", " ", title).strip()[:120] or "VideoReDoc"
    skipped = skipped_pictures(markdown)
    json_headers = {"Content-Type": "application/json"}
    if target == "slack":
        messages = slack_messages(title, markdown)
        # A Slack webhook takes about one message a second.
        _each(messages, lambda text: _call(conf["webhook"], data=_json({"text": text, "mrkdwn": True}), headers=json_headers, service="Slack", opener=opener),
              max(pause, 1.1) if pause else 0, "Slack")
        return {"parts": len(messages), "url": "", "audio": "", "skipped": skipped}
    if target == "discord":
        messages = discord_messages(title, markdown)
        url = conf["webhook"] + "?wait=true"
        # No @everyone or @role pings from an answer's text.
        quiet = {"username": "VideoReDoc", "allowed_mentions": {"parse": []}}
        _each(messages, lambda text: _call(url, data=_json({"content": text, **quiet}), headers=json_headers, service="Discord", opener=opener), pause, "Discord")
        file, state = _audio_fits("discord", audio)
        if file:
            time.sleep(pause)
            body, kind = _multipart({"payload_json": json.dumps(quiet)}, "files[0]", file.name, file.read_bytes(), "audio/mpeg")
            _call(url, data=body, headers={"Content-Type": kind}, service="Discord", opener=opener, timeout=120)
            state = "sent"
        return {"parts": len(messages), "url": "", "audio": state, "skipped": skipped}
    if target == "telegram":
        base = f"https://api.telegram.org/bot{conf['token']}/"
        messages = telegram_messages(title, markdown)

        def post(text: str) -> None:
            payload = {"chat_id": conf["chat_id"], "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
            try:
                _call(base + "sendMessage", data=_json(payload), headers=json_headers, service="Telegram", opener=opener)
            except ShareError as exc:
                if "(400)" not in str(exc):
                    raise
                # Telegram refuses the whole part over one tag it cannot read: send that part as plain text.
                plain = html.unescape(re.sub(r"<[^>]+>", "", text))
                _call(base + "sendMessage", data=_json({"chat_id": conf["chat_id"], "text": plain}), headers=json_headers, service="Telegram", opener=opener)

        _each(messages, post, pause, "Telegram")
        file, state = _audio_fits("telegram", audio)
        if file:
            time.sleep(pause)
            body, kind = _multipart({"chat_id": conf["chat_id"], "title": title[:60]}, "audio", file.name, file.read_bytes(), "audio/mpeg")
            _call(base + "sendAudio", data=body, headers={"Content-Type": kind}, service="Telegram", opener=opener, timeout=180)
            state = "sent"
        return {"parts": len(messages), "url": "", "audio": state, "skipped": skipped}
    if target == "notion":
        headers = _notion_headers(conf)
        blocks = notion_blocks(markdown)
        page = _call("https://api.notion.com/v1/pages", data=_json({
            "parent": {"page_id": conf["page"]},
            "properties": {"title": {"title": [{"type": "text", "text": {"content": title}}]}},
            "children": blocks[:100],
        }), headers=headers, service="Notion", opener=opener)
        for start in range(100, len(blocks), 100):
            try:
                _call(f"https://api.notion.com/v1/blocks/{page.get('id', '')}/children", method="PATCH",
                      data=_json({"children": blocks[start:start + 100]}), headers=headers, service="Notion", opener=opener)
            except ShareError as exc:
                raise ShareError(f"{exc} — 페이지는 만들었지만 블록 {len(blocks)}개 중 {start}개까지만 넣었습니다") from None
        return {"parts": max(1, -(-len(blocks) // 100)), "url": str(page.get("url") or ""), "audio": "", "skipped": skipped}
    raise ValueError("알 수 없는 보낼 곳입니다")


def _notion_headers(conf: dict) -> dict:
    return {"Authorization": "Bearer " + conf["token"], "Notion-Version": "2022-06-28", "Content-Type": "application/json"}


def check(target: str, conf: dict, *, message: str, opener=urlopen) -> dict:
    """Try a connection. Chat services get one short message; Notion is only asked whether the page can be
    reached, so no test page is left behind."""
    if target == "notion":
        request = Request(f"https://api.notion.com/v1/pages/{conf['page']}", headers={"User-Agent": _USER_AGENT, **_notion_headers(conf)})
        try:
            with opener(request, timeout=20) as response:
                page = json.loads(response.read() or b"{}")
        except HTTPError as exc:
            if exc.code == 404:
                raise ShareError("Notion: 페이지를 찾을 수 없습니다. 그 페이지의 ⋯ → 연결에 통합을 추가했는지 확인하세요") from None
            if exc.code == 401:
                raise ShareError("Notion: 통합 토큰이 맞지 않습니다") from None
            raise ShareError(f"Notion: 확인하지 못했습니다 ({exc.code})") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ShareError(f"Notion: 연결하지 못했습니다 ({type(getattr(exc, 'reason', exc)).__name__})") from None
        return {"url": str(page.get("url") or "")}
    return {"url": "", **{k: v for k, v in send(target, conf, title="VideoReDoc", markdown=message, opener=opener).items() if k == "parts"}}
