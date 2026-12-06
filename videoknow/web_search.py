"""Universal server-side web search for AI Chat (zero-config + optional API keys).

Works across ALL models — including local Ollama/vLLM or custom APIs without native web tools:
1. Optional Tavily API (if `TAVILY_API_KEY` is set in `.env` or environment)
2. Optional Brave Search API (if `BRAVE_SEARCH_API_KEY` is set in `.env` or environment)
3. Default zero-config DuckDuckGo HTML search (+ Wikipedia summary fallback)
"""

from __future__ import annotations

import html
import ipaddress
import json
import os
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import Request, urlopen

from .custom_ai import load_dotenv_values

_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
_TAG_RE = re.compile(r"<[^>]+>")
_DDG_LINK_RE = re.compile(
    r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
    re.S | re.I,
)
_DDG_SNIPPET_RE = re.compile(
    r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|span)>',
    re.S | re.I,
)


def _strip_html(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _clean_ddg_url(raw_href: str) -> str:
    href = html.unescape(raw_href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        target = qs.get("uddg", [""])[0]
        if target:
            return unquote(target)
    return href


def _is_safe_public_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        infos = socket.getaddrinfo(parsed.hostname, None)
        for info in infos:
            addr = ipaddress.ip_address(info[4][0])
            if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast:
                return False
        return True
    except Exception:
        return False


def _domain(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _search_tavily(query: str, api_key: str, *, limit: int = 5, timeout: int = 12) -> list[dict]:
    req = Request(
        "https://api.tavily.com/search",
        data=json.dumps({
            "api_key": api_key,
            "query": query,
            "max_results": limit,
            "search_depth": "basic",
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": _USER_AGENT},
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    results = []
    for item in (data.get("results") or [])[:limit]:
        url = str(item.get("url") or "").strip()
        title = str(item.get("title") or "").strip()
        snippet = str(item.get("content") or "").strip()
        if url and title:
            results.append({
                "title": title[:160],
                "url": url,
                "domain": _domain(url),
                "snippet": snippet[:450],
            })
    return results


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


def _search_duckduckgo(query: str, *, limit: int = 5, timeout: int = 12) -> list[dict]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    req = Request(url, headers={"User-Agent": _USER_AGENT, "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7"})
    with urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    links = _DDG_LINK_RE.findall(body)
    snippets = _DDG_SNIPPET_RE.findall(body)
    results: list[dict] = []
    seen_urls: set[str] = set()
    for idx, (raw_href, raw_title) in enumerate(links):
        clean_url = _clean_ddg_url(raw_href)
        if not clean_url.startswith(("http://", "https://")) or clean_url in seen_urls:
            continue
        seen_urls.add(clean_url)
        title = _strip_html(raw_title)
        snippet = _strip_html(snippets[idx]) if idx < len(snippets) else ""
        if title:
            results.append({
                "title": title[:160],
                "url": clean_url,
                "domain": _domain(clean_url),
                "snippet": snippet[:450],
            })
        if len(results) >= limit:
            break
    return results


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
    """Run universal web search using optional .env API key or zero-config DuckDuckGo + Wikipedia fallback."""
    cleaned = (query or "").strip()
    if not cleaned:
        return []
    env = load_dotenv_values()
    tavily_key = (os.environ.get("TAVILY_API_KEY") or env.get("TAVILY_API_KEY") or "").strip()
    brave_key = (os.environ.get("BRAVE_SEARCH_API_KEY") or env.get("BRAVE_SEARCH_API_KEY") or "").strip()

    if tavily_key:
        try:
            res = _search_tavily(cleaned, tavily_key, limit=limit, timeout=timeout)
            if res:
                return res
        except (HTTPError, URLError, TimeoutError, ValueError, OSError):
            pass

    if brave_key:
        try:
            res = _search_brave(cleaned, brave_key, limit=limit, timeout=timeout)
            if res:
                return res
        except (HTTPError, URLError, TimeoutError, ValueError, OSError):
            pass

    try:
        res = _search_duckduckgo(cleaned, limit=limit, timeout=timeout)
        if res:
            return res
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        pass

    try:
        return _search_wikipedia(cleaned, lang=lang, limit=min(limit, 3), timeout=timeout)
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        return []
