import asyncio
import httpx
import trafilatura
from urllib.parse import urlparse

from curl_cffi import CurlHttpVersion
from curl_cffi.requests import AsyncSession

class CleanOnlineSearch:
    def __init__(self, searxng_url: str = "http://localhost:8888/search", max_bytes: int = 750_000):
        self.searxng_url = searxng_url
        self.max_bytes = max_bytes
        self.header = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


    async def _fetch_and_clean(self, client: httpx.AsyncClient, item: dict, max_chars: int = 2500) -> str:
        url = item.get("url")
        title = item.get("title", "Без заголовка")
        snippet = item.get("content", "")

        try:
            # Скачиваем HTML с жестким таймаутом 4 секунды
            resp = await client.get(url, timeout=4.0, follow_redirects=True)
            resp.raise_for_status()

            # Извлекаем чистый текст (в отдельном потоке, чтобы не блокировать event loop)
            clean_text = await asyncio.to_thread(
                trafilatura.extract,
                resp.text,
                include_comments=False,
                include_tables=True,
                favor_precision=True  # убирает больше лишнего «шума»
            )

            # Если сайт заблокировал парсинг, берем хотя бы сниппет из SearXNG
            content = clean_text if clean_text else snippet
        except Exception:
            content = snippet

        # Обрезаем текст для экономии токенов
        content = content[:max_chars].strip()
        return f"### {title}\nURL: {url}\n{content}\n"


    async def search_web_for_agent(self, query: str, top_k: int = 3) -> str:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }

        async with httpx.AsyncClient(headers=headers, http2=True) as client:
            # 1. Запрос в SearXNG (берем только быстрые движки)
            params = {
                "q": query,
                "format": "json",
                # "engines": "google,duckduckgo,bing,brave,yandex,startpage",
                # "language": "ru-RU"
            }
            r = await client.get(self.searxng_url, params=params, timeout=5.0)
            results = r.json().get("results", [])

            # 2. Фильтруем дубликаты доменов и берем топ-K ссылок
            unique_results = []
            seen_domains = set()
            for res in results:
                domain = urlparse(res["url"]).netloc
                if domain not in seen_domains:
                    seen_domains.add(domain)
                    unique_results.append(res)
                if len(unique_results) >= top_k:
                    break

            # 3. Параллельно скачиваем и чистим все выбранные страницы
            tasks = [self._fetch_and_clean(client, item) for item in unique_results]
            pages_context = await asyncio.gather(*tasks)

        return "\n---\n".join(pages_context)

    async def read_page(self, url: str, max_chars: int = 5000) -> str:
        html_chunks = []
        downloaded_bytes = 0

        try:
            async with AsyncSession(
                    impersonate="safari",
                    verify=False,
                    # Принудительно HTTP/1.1, чтобы избежать зависаний потоков HTTP/2
                    http_version=CurlHttpVersion.V1_1
            ) as session:
                try:
                    # timeout=(3.0, 10.0): 3 сек на коннект, 10 сек на чтение
                    async with session.stream("GET", url, timeout=(3.0, 10.0), allow_redirects=True) as resp:
                        resp.raise_for_status()

                        async for chunk in resp.aiter_content():
                            html_chunks.append(chunk)
                            downloaded_bytes += len(chunk)
                            # Как только скачали N КБ — обрываем соединение, не ждем конца страницы
                            if downloaded_bytes >= self.max_bytes:
                                break
                except Exception as e:
                    print(f"Exception: {e}")
                    pass

            raw_html = b"".join(html_chunks).decode("utf-8", errors="ignore")

            clean_text = await asyncio.to_thread(
                trafilatura.extract,
                raw_html,
                include_comments=False,
                include_tables=True,
                favor_precision=True
            )

            if clean_text:
                return clean_text[:max_chars].strip()

            try:
                jina_url = f"https://jina.ai/{url}"
                resp = await session.get(jina_url, timeout=8.0)
                if resp.status_code == 200 and len(resp.text) > 200:
                    return resp.text[:max_chars].strip()
            except Exception as e:
                return f"Не удалось загрузить страницу даже через резервный канал: {e}"

        except Exception as e:
            return f"Ошибка при загрузке страницы: {e}"

        return "Страница пуста или недоступна для парсинга."

