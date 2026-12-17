import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    try:
        from requests.exceptions import RequestsDependencyWarning

        warnings.filterwarnings("ignore", category=RequestsDependencyWarning)
    except ImportError:
        pass

# General urllib3/chardet mismatch warnings
warnings.filterwarnings("ignore", message=".*urllib3.*or chardet.*")
warnings.filterwarnings("ignore", message=".*urllib3.*or charset_normalizer.*")

import logging
import sys
from typing import Any, Dict
from scion_sdk.connector import build_server
from fastmcp import FastMCP
from files_read_write import FileReadWrite

from files_search import FileSearch
from memory_mcp_server import register_memory_store
from subagent import Subagent
from web_cleaner import CleanOnlineSearch

from datetime import UTC, datetime

files_tool = FileReadWrite()
files_search = FileSearch()
subagent = Subagent()
web_cleaner = CleanOnlineSearch()

def register_tools(mcp: FastMCP) -> None:

    @mcp.tool(
        name="current_time",
        tags={"operation"},
        annotations={"readOnlyHint": True, "idempotentHint": True},
    )
    async def get_current_time(conversation_id: str | None = None) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    @mcp.tool(
        name="read_file",
        tags={"operation"},
        annotations={"readOnlyHint": True, "idempotentHint": True},
    )
    async def read_file(path: str, conversation_id: str | None = None) -> str:
        try:
            return files_tool.read_file(path)
        except Exception as e:
            return f"[read_file error] {e}"


    @mcp.tool(
        name="write_file",
        tags={"operation"},
    )
    async def write_file(path: str, content: str, conversation_id: str | None = None) -> str:
        try:
            return files_tool.write_file(path, content)
        except Exception as e:
            return f"[write_file error] {e}"

# ================================================

    @mcp.tool(
        name="fast_web_search",
        tags={"operation"},
        annotations={"readOnlyHint": True, "idempotentHint": True},
    )
    async def fast_search_web(query: str, top_k: int = 3, conversation_id: str | None = None) -> str:
        return await web_cleaner.search_web_for_agent(query, top_k)

    @mcp.tool(
        name="read_web_page",
        tags={"operation"},
        annotations={"readOnlyHint": True, "idempotentHint": True},
    )
    async def read_web_page(url: str, max_chars: int = 5000, conversation_id: str | None = None) -> str:
        return await web_cleaner.read_page(url, max_chars)

#================================================

    @mcp.tool(
        name="subagent_text_one",
        tags={"operation"},
    )
    async def subagent_text_one(prompt: str, system_prompt: str = "You are a helpful AI assistant.", temperature: int = 0.7, conversation_id: str | None = None) -> str:
        subagent.set_url_api("http://localhost:8081/v1/chat/completions")
        return await subagent.subagent_query(prompt, system_prompt, temperature)

    @mcp.tool(
        name="subagent_text_two",
        tags={"operation"},
    )
    async def subagent_text_two(prompt: str, system_prompt: str = "You are a helpful AI assistant.", temperature: int = 0.7, conversation_id: str | None = None) -> str:
        subagent.set_url_api("http://localhost:8082/v1/chat/completions")
        return await subagent.subagent_query(prompt, system_prompt, temperature)

# ================================================

    @mcp.tool(
        name="precision_search_file",
        tags={"operation"},
        annotations={"readOnlyHint": True, "idempotentHint": True},
    )
    async def precision_search_file(
        pattern: list[str] | str,
        path: str | None = None,
        recursive: bool = True,
        min_size: str | None = None,
        max_size: str | None = None,
        newer: str | None = None,
        older: str | None = None,
        content: str | None = None,
        exclude_dirs: list[str] | None = None,
        include_hidden: bool = False,
        sort: str | None = None,
        conversation_id: str | None = None) -> Dict[str, Any]:
        return files_search.search_files_tool(pattern, path, recursive,
                                          min_size, max_size, newer,
                                          older, content, exclude_dirs, include_hidden, sort)

def get_mcp_instance() -> tuple[Any, Any, Any, list[str]]:
    args, mcp = build_server("llama_connector")
    return mcp, args, [], []

def mcp_server() -> None:
    mcp, args, middlewares, registered_tags = get_mcp_instance()
    register_tools(mcp)
    register_memory_store(mcp)
    print(f"MCP", file=sys.stderr)
    print("\nStarting MCP Server", file=sys.stderr)
    print(f"  Transport: {args.transport.upper()}", file=sys.stderr)
    print(f"  Auth: {args.auth_type}", file=sys.stderr)
    print(f"  Dynamic Tags Loaded: {len(set(registered_tags))}", file=sys.stderr)
    print(f"[files-mcp] allowed folder: {files_tool.get_root()}", file=sys.stderr, flush=True)
    mcp.run(transport="streamable-http", host="127.0.0.1", port=8880)

if __name__ == "__main__":
    mcp_server()
