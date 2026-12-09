"""Server-side web search for AI Chat models without their own web tools (custom APIs, Ollama, LM Studio).

Works without any key. Services are tried in order until one returns results:
1. The user's own Tavily or Brave key, only when they chose to set one in `.env`
2. Exa, Parallel and Tavily through the keyless access each of them documents
3. Wikipedia
"""

from __future__ import annotations

import html
from http.client import HTTPException
import json
import os
import re
from typing import Callable
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

from .custom_ai import load_dotenv_values

_USER_AGENT = "python-web-search/1.0"
_SNIPPET_CHARS = 1200
_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _domain(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _result(title: object, url: object, text: object, published: str = "") -> dict | None:
    clean_url = str(url or "").strip()
    clean_title = _strip_html(str(title or ""))
    if not clean_title or not clean_url.startswith(("http://", "https://")):
        return None
    snippet = re.sub(r"\n{3,}", "\n\n", str(text or "")).strip()[:_SNIPPET_CHARS]
    return {
        "title": clean_title[:160],
        "url": clean_url,
        "domain": _domain(clean_url),
        "snippet": f"({published}) {snippet}" if published else snippet,
    }


def _search_tavily(query: str, api_key: str = "", *, limit: int = 5, timeout: int = 12) -> list[dict]:
    """Tavily search; without a key it uses the documented keyless mode (docs.tavily.com/documentation/keyless)."""
    headers = {"Content-Type": "application/json", "User-Agent": _USER_AGENT}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"
    req = Request(
        "https://api.tavily.com/search",
        data=json.dumps({"query": query, "max_results": limit, "search_depth": "basic"}).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    results = [_result(i.get("title"), i.get("url"), i.get("content")) for i in data.get("results") or []]
    return [r for r in results if r][:limit]


def _search_brave(query: str, api_key: str, *, limit: int = 5, timeout: int = 12) -> list[dict]:
    url = f"https://api.search.brave.com/res/v1/web/search?q={quote_plus(query)}&count={limit}"
    req = Request(
        url,
        headers={
            "Accept": "application/json",
            "X-Subscription-Token": api_key,
            "User-Agent": _USER_AGENT,
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    results = []
    for item in (data.get("web", {}).get("results") or [])[:limit]:
        u = str(item.get("url") or "").strip()
        title = _strip_html(str(item.get("title") or ""))
        snippet = _strip_html(str(item.get("description") or ""))
        if u and title:
            results.append({
                "title": title[:160],
                "url": u,
                "domain": _domain(u),
                "snippet": snippet[:450],
            })
    return results


def _mcp_tool_text(url: str, tool: str, arguments: dict, *, timeout: int) -> str:
    """Call one tool on a stateless MCP-over-HTTP endpoint and return its text content."""
    req = Request(
        url,
        data=json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        }).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
            "User-Agent": _USER_AGENT,
        },
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    frames = [line[5:] for line in body.splitlines() if line.startswith("data:")]
    message = json.loads(frames[-1] if frames else body)
    result = message.get("result") or {}
    if message.get("error") or result.get("isError"):
        raise ValueError("web search tool error")
    return "".join(str(part.get("text") or "") for part in result.get("content") or [] if isinstance(part, dict))


def _search_exa(query: str, *, limit: int = 5, timeout: int = 12) -> list[dict]:
    """Exa hosted MCP: search works without a key at a free rate limit (docs.exa.ai/reference/exa-mcp)."""
    text = _mcp_tool_text(
        "https://mcp.exa.ai/mcp", "web_search_exa", {"query": query, "numResults": limit}, timeout=timeout
    )
    results = []
    for block in re.split(r"(?m)^(?=Title: )", text):
        head = re.match(r"Title: (.*)\nURL: (\S+)\n(.*)", block, re.S)
        if not head:
            continue
        title, url, rest = head.groups()
        published = re.search(r"(?m)^Published: (\d{4}-\d{2}-\d{2})", rest)
        body = re.sub(r"(?m)^(?:Published|Author): .*\n?|^(?:Highlights|Text):\s*", "", rest)
        body = re.sub(r"\n-{3,}\s*$", "", body.strip())
        results.append(_result(title, url, body, published.group(1) if published else ""))
    return [r for r in results if r][:limit]


def _search_parallel(query: str, *, limit: int = 5, timeout: int = 12) -> list[dict]:
    """Parallel hosted search MCP: anonymous use is allowed (docs.parallel.ai/integrations/mcp/search-mcp)."""
    data = json.loads(_mcp_tool_text(
        "https://search.parallel.ai/mcp",
        "web_search",
        {"objective": query, "search_queries": [query]},
        timeout=timeout,
    ))
    results = [
        _result(
            item.get("title"),
            item.get("url"),
            "\n".join(str(x) for x in item.get("excerpts") or []),
            str(item.get("publish_date") or "")[:10],
        )
        for item in data.get("results") or []
        if isinstance(item, dict)
    ]
    return [r for r in results if r][:limit]


def _search_wikipedia(query: str, *, lang: str = "en", limit: int = 3, timeout: int = 10) -> list[dict]:
    wiki_lang = lang if lang in ("ko", "en", "ja", "es", "fr", "de", "pt", "id", "tr", "ar") else "en"
    url = (
        f"https://{wiki_lang}.wikipedia.org/w/api.php?action=query&list=search&format=json"
        f"&srlimit={limit}&srsearch={quote_plus(query)}"
    )
    req = Request(url, headers={"User-Agent": _USER_AGENT})
    with urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    results = []
    for item in (data.get("query", {}).get("search") or [])[:limit]:
        title = str(item.get("title") or "").strip()
        snippet = _strip_html(str(item.get("snippet") or ""))
        if title:
            page_url = f"https://{wiki_lang}.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
            results.append({
                "title": title,
                "url": page_url,
                "domain": f"{wiki_lang}.wikipedia.org",
                "snippet": snippet[:400],
            })
    return results


def search_web(query: str, *, lang: str = "en", limit: int = 5, timeout: int = 12) -> list[dict]:
    """Return results from the first service that answers; an empty list means every service failed."""
    cleaned = (query or "").strip()
    if not cleaned:
        return []
    env = load_dotenv_values()
    tavily_key = (os.environ.get("TAVILY_API_KEY") or env.get("TAVILY_API_KEY") or "").strip()
    brave_key = (os.environ.get("BRAVE_SEARCH_API_KEY") or env.get("BRAVE_SEARCH_API_KEY") or "").strip()

    services: list[Callable[[], list[dict]]] = []
    if tavily_key:
        services.append(lambda: _search_tavily(cleaned, tavily_key, limit=limit, timeout=timeout))
    if brave_key:
        services.append(lambda: _search_brave(cleaned, brave_key, limit=limit, timeout=timeout))
    services += [
        lambda: _search_exa(cleaned, limit=limit, timeout=timeout),
        lambda: _search_parallel(cleaned, limit=limit, timeout=timeout),
        lambda: _search_tavily(cleaned, limit=limit, timeout=timeout),
        lambda: _search_wikipedia(cleaned, lang=lang, limit=min(limit, 3), timeout=timeout),
    ]
    for service in services:
        try:
            results = service()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, HTTPException):
            continue
        if results:
            return results
    return []
