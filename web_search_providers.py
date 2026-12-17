# web_search_providers.py
from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str
    engine: str = "unknown"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class SimpleTTLCache:
    """
    Very simple in-memory TTL cache.
    For production you can replace this with SQLite/Redis/file cache.
    """

    def __init__(self, ttl_seconds: int = 1800):
        self.ttl = ttl_seconds
        self._items: Dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Optional[Any]:
        item = self._items.get(key)
        if not item:
            return None

        expires_at, value = item
        if time.time() > expires_at:
            self._items.pop(key, None)
            return None

        return value

    def set(self, key: str, value: Any) -> None:
        self._items[key] = (time.time() + self.ttl, value)

    def clear(self) -> None:
        self._items.clear()


def normalize_url(url: str) -> str:
    """
    Normalize URL for deduplication.
    Removes common tracking parameters and lowercases domain.
    """
    try:
        p = urlparse(url.strip())
        if not p.scheme or not p.netloc:
            return url

        query = parse_qs(p.query, keep_blank_values=False)

        filtered_query = {
            k: v
            for k, v in query.items()
            if not k.lower().startswith(
                (
                    "utm_",
                    "fbclid",
                    "gclid",
                    "yclid",
                    "ref",
                    "refsrc",
                    "mc_cid",
                    "mc_eid",
                )
            )
        }

        clean_query = urlencode(filtered_query, doseq=True)

        netloc = p.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]

        path = p.path or "/"
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/")

        return urlunparse(
            (
                p.scheme.lower(),
                netloc,
                path,
                p.params,
                clean_query,
                "",
            )
        )
    except Exception:
        return url


def dedupe_results(results: List[SearchResult], max_per_domain: int = 2) -> List[SearchResult]:
    """
    Deduplicate by normalized URL.
    Also limit results from the same domain to improve diversity.
    """
    seen_urls = set()
    domain_count: Dict[str, int] = {}
    output: List[SearchResult] = []

    for item in results:
        if not item.url:
            continue

        normalized = normalize_url(item.url)
        if normalized in seen_urls:
            continue

        try:
            domain = urlparse(normalized).netloc.lower()
        except Exception:
            domain = normalized

        if domain_count.get(domain, 0) >= max_per_domain:
            continue

        seen_urls.add(normalized)
        domain_count[domain] = domain_count.get(domain, 0) + 1
        output.append(item)

    return output


class SearchProviders:
    """
    Search provider abstraction.

    Supported providers:
    - searxng
    - brave
    - google_cse
    - duckduckgo

    Provider priority in auto mode:
    1. brave if BRAVE_API_KEY exists
    2. google_cse if GOOGLE_API_KEY and GOOGLE_CSE_ID exist
    3. searxng if SEARXNG_URL exists
    4. duckduckgo fallback if duckduckgo-search package is installed
    """

    def __init__(
        self,
        searxng_url: Optional[str] = None,
        brave_api_key: Optional[str] = None,
        google_api_key: Optional[str] = None,
        google_cse_id: Optional[str] = None,
        default_provider: Optional[str] = None,
        cache_ttl: Optional[int] = None,
    ):
        self.searxng_url = (
            searxng_url
            or os.getenv("SEARXNG_URL", "http://localhost:8888/search")
        ).strip()

        self.brave_api_key = (
            brave_api_key
            or os.getenv("BRAVE_API_KEY", "")
        ).strip()

        self.google_api_key = (
            google_api_key
            or os.getenv("GOOGLE_API_KEY", "")
        ).strip()

        self.google_cse_id = (
            google_cse_id
            or os.getenv("GOOGLE_CSE_ID", "")
        ).strip()

        self.default_provider = (
            default_provider
            or os.getenv("SEARCH_PROVIDER", "auto")
        ).strip().lower()

        try:
            ttl = int(cache_ttl or os.getenv("SEARCH_CACHE_TTL", "1800"))
        except Exception:
            ttl = 1800

        self.cache = SimpleTTLCache(ttl)
        self.last_errors: List[str] = []

    def _provider_order(self, provider: str) -> List[str]:
        provider = (provider or self.default_provider or "auto").lower()

        if provider != "auto":
            return [provider]

        order: List[str] = []

        # Official APIs first because they are usually more stable.
        if self.brave_api_key:
            order.append("brave")

        if self.google_api_key and self.google_cse_id:
            order.append("google_cse")

        # SearXNG is good, but public engines can block it sometimes.
        if self.searxng_url:
            order.append("searxng")

        # Optional unstable fallback.
        order.append("duckduckgo")

        return order

    async def search_links(
        self,
        query: str,
        top_k: int = 5,
        provider: Optional[str] = None,
    ) -> List[SearchResult]:
        query = query.strip()
        if not query:
            return []

        provider_name = (provider or self.default_provider or "auto").lower()
        cache_key = f"{provider_name}:{query}:{top_k}"

        cached = self.cache.get(cache_key)
        if cached:
            return cached[:top_k]

        fetch_k = max(1, min(20, top_k * 2))
        self.last_errors = []

        async with httpx.AsyncClient(
            headers={"User-Agent": USER_AGENT},
            timeout=8.0,
            follow_redirects=True,
            http2=False,
        ) as client:
            for name in self._provider_order(provider_name):
                try:
                    if name == "searxng":
                        raw = await self._search_searxng(client, query, fetch_k)
                    elif name == "brave":
                        raw = await self._search_brave(client, query, fetch_k)
                    elif name == "google_cse":
                        raw = await self._search_google_cse(client, query, fetch_k)
                    elif name == "duckduckgo":
                        raw = await self._search_duckduckgo_lib(query, fetch_k)
                    else:
                        continue

                    results = dedupe_results(raw, max_per_domain=2)

                    if results:
                        self.cache.set(cache_key, results)
                        return results[:top_k]

                except Exception as e:
                    self.last_errors.append(f"{name}: {e}")

        return []

    async def _search_searxng(
        self,
        client: httpx.AsyncClient,
        query: str,
        max_results: int,
    ) -> List[SearchResult]:
        if not self.searxng_url:
            return []

        params: Dict[str, Any] = {
            "q": query,
            "format": "json",
        }

        # Optional env-based SearXNG tuning.
        engines = os.getenv("SEARXNG_ENGINES", "").strip()
        if engines:
            params["engines"] = engines

        language = os.getenv("SEARXNG_LANGUAGE", "").strip()
        if language:
            params["language"] = language

        r = await client.get(self.searxng_url, params=params, timeout=6.0)
        r.raise_for_status()

        data = r.json()
        output: List[SearchResult] = []

        for item in data.get("results", [])[:max_results]:
            url = item.get("url")
            if not url:
                continue

            output.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=url,
                    snippet=item.get("content", ""),
                    engine=item.get("engine") or "searxng",
                )
            )

        return output

    async def _search_brave(
        self,
        client: httpx.AsyncClient,
        query: str,
        max_results: int,
    ) -> List[SearchResult]:
        if not self.brave_api_key:
            return []

        url = "https://api.search.brave.com/res/v1/web/search"

        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "X-Subscription-Token": self.brave_api_key,
        }

        params = {
            "q": query,
            "count": min(max_results, 20),
            "safesearch": "off",
        }

        r = await client.get(url, headers=headers, params=params, timeout=8.0)
        r.raise_for_status()

        data = r.json()
        output: List[SearchResult] = []

        web_results = data.get("web", {}).get("results", [])
        for item in web_results[:max_results]:
            url = item.get("url") or item.get("uri")
            if not url:
                continue

            output.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=url,
                    snippet=item.get("description", ""),
                    engine="brave",
                )
            )

        return output

    async def _search_google_cse(
        self,
        client: httpx.AsyncClient,
        query: str,
        max_results: int,
    ) -> List[SearchResult]:
        if not self.google_api_key or not self.google_cse_id:
            return []

        url = "https://www.googleapis.com/customsearch/v1"

        params = {
            "key": self.google_api_key,
            "cx": self.google_cse_id,
            "q": query,
            "num": min(max_results, 10),
        }

        r = await client.get(url, params=params, timeout=8.0)
        r.raise_for_status()

        data = r.json()
        output: List[SearchResult] = []

        for item in data.get("items", [])[:max_results]:
            url = item.get("link")
            if not url:
                continue

            output.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=url,
                    snippet=item.get("snippet", ""),
                    engine="google_cse",
                )
            )

        return output

    async def _search_duckduckgo_lib(
        self,
        query: str,
        max_results: int,
    ) -> List[SearchResult]:
        """
        Optional fallback using the unofficial duckduckgo-search package.

        Install with:
            pip install duckduckgo-search
        """
        try:
            from duckduckgo_search import DDGS
        except ImportError:
            return []

        def _run() -> List[Dict[str, Any]]:
            try:
                with DDGS() as ddgs:
                    return list(ddgs.text(query, max_results=max_results))
            except Exception:
                return []

        raw = await asyncio.to_thread(_run)
        output: List[SearchResult] = []

        for item in raw:
            url = item.get("href") or item.get("url")
            if not url:
                continue

            output.append(
                SearchResult(
                    title=item.get("title", ""),
                    url=url,
                    snippet=item.get("body", ""),
                    engine="duckduckgo",
                )
            )

        return output