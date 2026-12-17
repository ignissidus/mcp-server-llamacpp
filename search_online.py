# import json
# import logging
# import random
# import sys
# from importlib.metadata import version
# from typing import Any
#
# import requests
# import yaml
# from fastmcp import Context, FastMCP
# from fastmcp.utilities.logging import get_logger
# from pydantic import Field
# from scion_sdk.config import setting
#
# logger = get_logger("search_online")
# logger.setLevel(logging.INFO)
# INSTANCES_LIST_URL = "https://raw.githubusercontent.com/searxng/searx-instances/refs/heads/master/searxinstances/instances.yml"
#
#
# def get_random_searxng_instance() -> str:
#     logger.info("[SearXNG] Fetching list of SearXNG instances...")
#     try:
#         response = requests.get(INSTANCES_LIST_URL, timeout=10)
#         response.raise_for_status()
#         instances_data = yaml.safe_load(response.text)
#
#         standard_instances: list[str] = []
#
#         for url, data in instances_data.items():
#             instance_data = data or {}
#             comments = instance_data.get("comments", [])
#             network_type = instance_data.get("network_type")
#
#             if (
#                 not comments or ("hidden" not in comments and "onion" not in comments)
#             ) and (not network_type or network_type == "normal"):
#                 standard_instances.append(url)
#
#         logger.info(f"[SearXNG] Found {len(standard_instances)} standard instances")
#
#         if not standard_instances:
#             raise ValueError("No standard SearXNG instances found")
#
#         random_instance = random.SystemRandom().choice(standard_instances)  # noqa: S311
#         logger.info("[SearXNG] Selected a configured search instance")
#         return random_instance
#     except Exception as e:
#         logger.error("Operation failed: error_type=%s", type(e).__name__)
#         raise ValueError("Failed to fetch SearXNG instances list") from e
#
#
# def _resolve_embedded_instance() -> str:
#     """Zero-config self-contained search (CONCEPT:SR-KG.compute.embedded-instance):
#     when no ``SEARXNG_URL``/``SEARXNG_INSTANCE_URL`` is configured, prefer a
#     PRIVATE embedded SearXNG instance this server owns over the public
#     ``searx.be``/random-instance fallback below. No-op (returns ``""``)
#     unless the ``searxng-mcp[embedded]`` extra is installed AND
#     ``SEARXNG_EMBEDDED`` isn't explicitly disabled — see
#     ``searxng_mcp.embedded.embedded_enabled``. Best-effort: a startup failure
#     degrades to the existing public fallback rather than breaking search.
#     """
#     try:
#         from searxng_mcp.embedded import embedded_enabled, get_embedded_instance
#
#         if not embedded_enabled():
#             return ""
#         return get_embedded_instance().ensure_running()
#     except Exception as e:  # noqa: BLE001 - degrade to the public fallback
#         logger.warning("Operation failed: error_type=%s", type(e).__name__)
#         return ""
#
#
# def register_tools(mcp: FastMCP) -> None:
#     """Register the SearXNG tools, prompts and app tools on ``mcp`` (the Connector's verbose_register)."""
#
#     async def _perform_search(
#         query: str,
#         categories: list[str] | None,
#         engines: list[str] | None,
#         language: str,
#         pageno: int,
#     ) -> dict:
#         """Run one SearXNG query (plain helper shared by the tools); it writes nothing."""
#         instance_url = setting("SEARXNG_INSTANCE_URL", "") or setting("SEARXNG_URL", "")
#         if not instance_url:
#             instance_url = _resolve_embedded_instance()
#         if not instance_url:
#             if bool(setting("USE_RANDOM_INSTANCE", False)):
#                 try:
#                     instance_url = get_random_searxng_instance()
#                 except Exception as e:
#                     logger.error("Operation failed: error_type=%s", type(e).__name__)
#                     instance_url = "https://searx.be"
#             else:
#                 instance_url = "https://searx.be"
#
#         instance_url = instance_url.rstrip("/")
#         url = f"{instance_url}/search"
#
#         params: dict[str, Any] = {
#             "q": query,
#             "format": "json",
#             "pageno": pageno,
#             "language": language,
#         }
#         if categories:
#             params["categories"] = ",".join(categories)
#         if engines:
#             params["engines"] = ",".join(engines)
#
#         auth: tuple[str, str] | None = None
#         username = setting("SEARXNG_USERNAME", "")
#         password = setting("SEARXNG_PASSWORD", "")
#         if username and password:
#             auth = (username, password)
#
#         try:
#             response = requests.get(url, params=params, auth=auth, timeout=15)
#             response.raise_for_status()
#             data = response.json()
#         except Exception as e:
#             logger.error("Search failed: error_type=%s", type(e).__name__)
#             return {"error": "Failed to perform search"}
#
#         if isinstance(data, dict):
#             # Per-engine result counts, tallied from each result's ``engine``;
#             # ``unresponsive_engines`` passes through exactly as SearXNG sent it.
#             counts: dict[str, int] = {}
#             for item in data.get("results") or []:
#                 engine = item.get("engine") if isinstance(item, dict) else None
#                 if engine:
#                     counts[engine] = counts.get(engine, 0) + 1
#             data["engine_counts"] = counts
#             data.setdefault("unresponsive_engines", [])
#
#         # Search results are a short-lived virtual source: web_search never
#         # writes them to the graph. searxng_ingest_search is the explicit,
#         # opt-in ingest path.
#         return data
#
#     @mcp.tool(
#         name="web_search",
#         tags={"operation"},
#         annotations={"readOnlyHint": True, "idempotentHint": True},
#     )
#     async def web_search(
#         conversation_id: str | None = None,
#         query: str = Field(description="Search query to submit to SearXNG"),
#         categories: list[str] | None = Field(
#             default=None,
#             description="Optional list of categories to search in (e.g. general, news, science, files, images, videos, music, it, social_media)",
#         ),
#         engines: list[str] | None = Field(
#             default=None, description="Optional list of specific search engines to use"
#         ),
#         language: str = Field(
#             default="en-US",
#             description="Language code for search results (e.g. en-US)",
#         ),
#         pageno: int = Field(default=1, description="Page number of results to fetch"),
#         ctx: Context | None = Field(
#             default=None, description="MCP context for progress reporting"
#         ), **kwargs
#     ) -> dict:
#         """Perform a web search using a privacy-respecting SearXNG metasearch instance."""
#         if ctx:
#             await ctx.info("Performing configured SearXNG search...")
#         return await _perform_search(query, categories, engines, language, pageno)
