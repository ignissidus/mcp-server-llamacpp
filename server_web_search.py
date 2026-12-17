# web_cleaner.py
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional, Union

import httpx
import trafilatura
from curl_cffi import CurlHttpVersion
from curl_cffi.requests import AsyncSession

from web_search_providers import (
    SearchProviders,
    SearchResult,
    SimpleTTLCache,
    normalize_url,
    USER_AGENT,
)


class CleanOnlineSearch:
    def __init__(
        self,
        searxng_url: str = "http://localhost:8888/search",
        max_bytes: int = 750_000,
    ):
        self.searxng_url = searxng_url
        self.max_bytes = max_bytes

        self.header = {
            "User-Agent": USER_AGENT,
        }

        self.searcher = SearchProviders(searxng_url=searxng_url)

        try:
            page_cache_ttl = int(os.getenv("PAGE_CACHE_TTL", "3600"))
        except Exception:
            page_cache_ttl = 3600

        self.page_cache = SimpleTTLCache(page_cache_ttl)

    async def search_links(
        self,
        query: str,
        top_k: int = 5,
        provider: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Return only search links with title/url/snippet.
        This is useful when you want the agent to choose which page to read.
        """
        results = await self.searcher.search_links(
            query=query,
            top_k=top_k,
            provider=provider,
        )

        return [item.to_dict() for item in results]

    async def search_web_for_agent(
        self,
        query: str,
        top_k: int = 3,
        fetch_pages: bool = True,
        max_chars: int = 2500,
        provider: Optional[str] = None,
    ) -> str:
        """
        Search and optionally fetch/clean top pages.

        If fetch_pages=False, returns only titles/URLs/snippets.
        This is often better for token efficiency.
        """
        results = await self.searcher.search_links(
            query=query,
            top_k=top_k,
            provider=provider,
        )

        if not results:
            errors = getattr(self.searcher, "last_errors", [])
            if errors:
                return "No search results.\nProvider errors:\n" + "\n".join(errors)
            return "No search results."

        if not fetch_pages:
            output = []
            for item in results:
                output.append(
                    f"### {item.title}\n"
                    f"URL: {item.url}\n"
                    f"Engine: {item.engine}\n"
                    f"{item.snippet}\n"
                )
            return "\n---\n".join(output)

        async with httpx.AsyncClient(
            headers=self.header,
            timeout=8.0,
            follow_redirects=True,
            http2=False,
        ) as client:
            tasks = [
                self._fetch_and_clean(client, item, max_chars=max_chars)
                for item in results
            ]

            try:
                pages_context = await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=25.0,
                )
            except asyncio.TimeoutError:
                return "Search page fetching timed out."

        cleaned_pages: List[str] = []

        for page in pages_context:
            if isinstance(page, Exception):
                continue
            if isinstance(page, str) and page.strip():
                cleaned_pages.append(page)

        if not cleaned_pages:
            return "Search returned links, but page extraction failed."

        return "\n---\n".join(cleaned_pages)

    async def _fetch_and_clean(
        self,
        client: httpx.AsyncClient,
        item: Union[SearchResult, Dict[str, Any]],
        max_chars: int = 2500,
    ) -> str:
        if isinstance(item, dict):
            url = item.get("url", "")
            title = item.get("title", "No title")
            snippet = item.get("snippet", "")
            engine = item.get("engine", "")
        else:
            url = item.url
            title = item.title or "No title"
            snippet = item.snippet or ""
            engine = item.engine

        if not url:
            return ""

        cache_key = f"page:{normalize_url(url)}:{max_chars}"
        cached = self.page_cache.get(cache_key)
        if cached:
            return cached

        clean_text = ""

        # First attempt: fast httpx fetch + trafilatura.
        try:
            resp = await client.get(url, timeout=5.0, follow_redirects=True)
            resp.raise_for_status()

            clean_text = await asyncio.to_thread(
                trafilatura.extract,
                resp.text,
                include_comments=False,
                include_tables=True,
                include_links=False,
                include_images=False,
                favor_precision=True,
            )

            # If precision mode extracted too little, try more permissive mode.
            if not clean_text or len(clean_text.strip()) < 150:
                clean_text = await asyncio.to_thread(
                    trafilatura.extract,
                    resp.text,
                    include_comments=False,
                    include_tables=True,
                    include_links=False,
                    include_images=False,
                    favor_precision=False,
                )

        except Exception:
            clean_text = ""

        # Second attempt: curl_cffi fallback through your existing read_page.
        if not clean_text or len(clean_text.strip()) < 120:
            try:
                fallback_text = await self.read_page(url, max_chars=max_chars)

                if fallback_text and not fallback_text.startswith(
                    (
                        "Ошибка",
                        "Не удалось",
                        "Страница пуста",
                    )
                ):
                    clean_text = fallback_text
            except Exception:
                pass

        # Last fallback: use search snippet.
        if not clean_text or len(clean_text.strip()) < 80:
            clean_text = snippet

        content = (clean_text or "")[:max_chars].strip()

        rendered = (
            f"### {title}\n"
            f"URL: {url}\n"
            f"Engine: {engine}\n"
            f"{content}\n"
        )

        self.page_cache.set(cache_key, rendered)
        return rendered

    async def read_page(self, url: str, max_chars: int = 5000) -> str:
        """
        Read one page using curl_cffi fallback and Jina Reader fallback.
        """
        html_chunks: List[bytes] = []
        downloaded_bytes = 0

        try:
            async with AsyncSession(
                impersonate="safari",
                verify=False,
                http_version=CurlHttpVersion.V1_1,
            ) as session:
                try:
                    async with session.stream(
                        "GET",
                        url,
                        timeout=(3.0, 10.0),
                        allow_redirects=True,
                    ) as resp:
                        resp.raise_for_status()

                        async for chunk in resp.aiter_content():
                            html_chunks.append(chunk)
                            downloaded_bytes += len(chunk)

                            if downloaded_bytes >= self.max_bytes:
                                break

                except Exception:
                    pass

            raw_html = b"".join(html_chunks).decode("utf-8", errors="ignore")

            clean_text = await asyncio.to_thread(
                trafilatura.extract,
                raw_html,
                include_comments=False,
                include_tables=True,
                include_links=False,
                include_images=False,
                favor_precision=True,
            )

            if not clean_text or len(clean_text.strip()) < 150:
                clean_text = await asyncio.to_thread(
                    trafilatura.extract,
                    raw_html,
                    include_comments=False,
                    include_tables=True,
                    include_links=False,
                    include_images=False,
                    favor_precision=False,
                )

            if clean_text:
                return clean_text[:max_chars].strip()

            # Jina Reader fallback.
            # Correct format is usually https://r.jina.ai/{full_url}
            try:
                jina_url = f"https://r.jina.ai/{url}"
                resp = await session.get(jina_url, timeout=8.0)

                if resp.status_code == 200 and len(resp.text) > 200:
                    return resp.text[:max_chars].strip()

            except Exception as e:
                return f"Не удалось загрузить страницу даже через резервный канал: {e}"

        except Exception as e:
            return f"Ошибка при загрузке страницы: {e}"

        return "Страница пуста или недоступна для парсинга."