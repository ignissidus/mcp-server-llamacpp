import ast
import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from mcp import ClientSession

# mcp 1.x: streamablehttp_client (3-tuple: read, write, get_session_id)
# mcp 2.x: streamable_http_client (2-tuple: read, write)
# We support both and index the streams instead of unpacking.
try:
    from mcp.client.streamable_http import streamablehttp_client as _streamable_client
except ImportError:
    from mcp.client.streamable_http import streamable_http_client as _streamable_client

# Raw Gemma-style tool call that may remain in message.content when the
# llama-server tool parser does not convert it into tool_calls.
RAW_TOOL_CALL_RE = re.compile(
    r"<\|tool_call>\s*call:(?P<name>[\w.-]+)\s*(?P<args>\{.*?\})\s*<tool_call\|>",
    re.DOTALL,
)

# Gemma-4 delimits string argument values with <|...|> tokens:
#   call:read_file{path:<|"|>C:\some\path<|"|>}
GEMMA_STRING_RE = re.compile(
    r'([A-Za-z_][\w.\-]*)\s*:\s*(?:<\|"\|>(?P<s>.*?)<\|"\|>|(?P<b>[^,}]+))',
    re.DOTALL,
)

DEFAULT_TOOLS_MCP_URL = "http://127.0.0.1:8880/mcp"

# Safety cap so a confused small model cannot generate forever on CPU.
MAX_GENERATION_TOKENS = 2048

# Debug log (safe to leave on; wraps in try/except).
DEBUG_LOG = r"C:\llama.cpp\harness\subagent_debug.log"


def _dlog(message: str) -> None:
    try:
        stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
        with open(DEBUG_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{stamp}] {message}\n")
    except OSError:
        pass


class Subagent:
    """
    Delegation client for the small subagent models on :8081 / :8082.

    The subagent llama-servers inject tool schemas from mcp_config.json
    (llama-tools :8880) on their side, so the model may emit tool calls
    even though this client sends no `tools` field. subagent_query()
    therefore runs a tool-call loop:

      1. POST chat/completions
      2. If the message has tool_calls (parsed) OR a raw <|tool_call> string,
         execute each call against llama-tools :8880 via an MCP ClientSession
      3. Append assistant + tool-result messages and repeat (max_tool_rounds)
      4. Return the final text content
    """

    def __init__(
        self,
        llama_cpp_api_url: Optional[str] = None,
        tools_mcp_url: str = DEFAULT_TOOLS_MCP_URL,
        max_tool_rounds: int = 5,
    ) -> None:
        self.llama_cpp_api_url = llama_cpp_api_url
        self.tools_mcp_url = tools_mcp_url
        self.max_tool_rounds = max_tool_rounds

    def set_url_api(self, url_api: str) -> None:
        self.llama_cpp_api_url = url_api

    def set_tools_mcp_url(self, url: str) -> None:
        self.tools_mcp_url = url

    # ------------------------------------------------------------------ #

    async def _post(self, client: httpx.AsyncClient, messages: List[Dict[str, Any]], temperature: float) -> Dict[str, Any]:
        response = await client.post(
            self.llama_cpp_api_url,
            json={
                "model": "ANY",  # llama.cpp accepts any string here
                "messages": messages,
                "temperature": temperature,
                "max_tokens": MAX_GENERATION_TOKENS,
                "stream": False,
            },
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]

    # --- argument parsing ------------------------------------------------

    @staticmethod
    def _coerce(value: str) -> Any:
        low = value.strip().lower()
        if low == "true":
            return True
        if low == "false":
            return False
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            pass
        return value

    @classmethod
    def _safe_args(cls, raw: Optional[str]) -> Dict[str, Any]:
        """
        Parse tool-call arguments tolerantly. Small models emit pseudo-JSON:
          {"path": "x"}                     strict JSON
          {'path': 'x'}                     python-style quotes
          {path: "x"} / {path: x}           unquoted keys/values
          {path:<|"|>x<|"|>}                Gemma-4 <|...|> string markers
        """
        raw = (raw or "").strip()
        if not raw or raw == "{}":
            return {}

        # 1. Strict JSON
        try:
            value = json.loads(raw)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            pass

        # 2. Python literals (single quotes, tuples...)
        try:
            value = ast.literal_eval(raw)
            if isinstance(value, dict):
                return value
        except (ValueError, SyntaxError):
            pass

        # 3. Gemma-4 style: string values wrapped in <|...|> markers.
        if "<|" in raw:
            out: Dict[str, Any] = {}
            for match in GEMMA_STRING_RE.finditer(raw):
                key = match.group(1)
                if match.group("s") is not None:
                    out[key] = match.group("s")
                else:
                    out[key] = cls._coerce((match.group("b") or "").strip())
            if out:
                return out

        # 4. Quote unquoted keys, then retry JSON
        fixed = re.sub(r'([{\[,]\s*)([A-Za-z_][\w.\-]*)\s*:', r'\1"\2":', raw)
        try:
            value = json.loads(fixed)
            if isinstance(value, dict):
                return value
        except json.JSONDecodeError:
            pass

        # 5. Last resort: scan plain key: value pairs
        out = {}
        pattern = re.compile(
            r'([A-Za-z_][\w.\-]*)\s*:\s*'
            r"(?:\"([^\"]*)\"|'([^']*)'|([^,}\"]+))"
        )
        for match in pattern.finditer(raw):
            key = match.group(1)
            value = match.group(2)
            if value is None:
                value = match.group(3)
            if value is None:
                value = (match.group(4) or "").strip()
            out[key] = cls._coerce(value)
        return out

    # --- tool-call extraction ---------------------------------------------

    @staticmethod
    def _extract_calls(msg: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any], Optional[str]]]:
        """
        Return a list of (tool_name, args, tool_call_id).
        tool_call_id is None when the call was found in raw content text.
        """
        calls: List[Tuple[str, Dict[str, Any], Optional[str]]] = []

        if msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                fn = tc.get("function", {}) or {}
                args = Subagent._safe_args(fn.get("arguments"))
                calls.append((fn.get("name", ""), args, tc.get("id")))
            return calls

        content = msg.get("content") or ""
        for match in RAW_TOOL_CALL_RE.finditer(content):
            calls.append((match.group("name"), Subagent._safe_args(match.group("args")), None))
        return calls

    async def _execute(self, session: ClientSession, tool_names: set, name: str, args: Dict[str, Any]) -> str:
        if name not in tool_names:
            available = ", ".join(sorted(tool_names))
            return (
                f"[tool error] '{name}' is not available to this client. "
                f"Available tools: {available}. Use one of those instead."
            )
        try:
            result = await session.call_tool(name, arguments=args)
            text = "\n".join(c.text for c in result.content if hasattr(c, "text"))
            return text or "(empty result)"
        except Exception as e:
            return f"[tool error] {name}: {e}"

    # ------------------------------------------------------------------ #

    async def subagent_query(
        self,
        prompt: str,
        system_prompt: str,
        temperature: float = 0.7,
        max_rounds: Optional[int] = None,
    ) -> str:
        """
        Send a prompt to the subagent model and get its final text answer,
        executing any tool calls the model makes along the way.
        """
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
        rounds = max_rounds or self.max_tool_rounds

        _dlog(f"=== query start: {prompt[:120]!r}")
        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                async with _streamable_client(self.tools_mcp_url) as streams:
                    # Index instead of unpack: mcp 1.x yields 3 items, 2.x yields 2.
                    read, write = streams[0], streams[1]
                    async with ClientSession(read, write) as session:
                        return await self._run_loop(client, session, messages, temperature, rounds)
        except Exception as e:
            error = self._flatten_error(e)
            _dlog(f"=== query error: {error}")
            return f"Error querying llama.cpp: {error}"

    async def _run_loop(self, client: httpx.AsyncClient, session: ClientSession, messages: List[Dict[str, Any]], temperature: float, rounds: int) -> str:
        await session.initialize()
        tool_names = {t.name for t in (await session.list_tools()).tools}

        final_content = ""
        for round_no in range(1, rounds + 1):
            t0 = time.perf_counter()
            msg = await self._post(client, messages, temperature)
            gen_seconds = round(time.perf_counter() - t0, 1)
            final_content = msg.get("content") or ""
            calls = self._extract_calls(msg)

            _dlog(
                f"round {round_no} ({gen_seconds}s gen): "
                f"content={final_content[:200]!r} tool_calls={len(msg.get('tool_calls') or [])} "
                f"extracted={[(n, a) for n, a, _ in calls]}"
            )

            if not calls:
                return final_content.strip()

            # Assistant message (keep tool_calls when server parsed them)
            assistant_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": msg.get("content") or "",
            }
            if msg.get("tool_calls"):
                assistant_msg["tool_calls"] = msg["tool_calls"]
            messages.append(assistant_msg)

            for name, args, tc_id in calls:
                result = await self._execute(session, tool_names, name, args)
                _dlog(f"  tool {name}({args}) -> {result[:150]!r}")
                if tc_id:
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc_id,
                        "name": name,
                        "content": result,
                    })
                else:
                    # Raw-token call without an id: feed result back
                    # as a user message so the chat template stays valid.
                    messages.append({
                        "role": "user",
                        "content": f"[tool result for {name}]\n{result}",
                    })

        # Round limit reached: ask once more for a text answer.
        _dlog("round limit reached, final ask")
        msg = await self._post(client, messages, temperature)
        return (msg.get("content") or final_content).strip()

    @staticmethod
    def _flatten_error(exc: BaseException) -> str:
        """Unwrap anyio/ExceptionGroup errors so the real cause is visible."""
        parts: List[str] = []

        def walk(e: BaseException) -> None:
            sub = getattr(e, "exceptions", None)
            if sub:
                for s in sub:
                    walk(s)
            else:
                parts.append(f"{type(e).__name__}: {e}")

        walk(exc)
        return " | ".join(dict.fromkeys(parts)) or str(exc)

    # ------------------------------------------------------------------ #
    # Legacy helper (single-round, kept for reference; subagent_query
    # now covers this case with a full loop).

    async def ask_with_mcp(self, user_prompt: str):
        async with ClientSession() as session:
            await session.initialize()

            mcp_tools = await session.list_tools()
            openai_tools = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description or "",
                        "parameters": tool.inputSchema
                    }
                }
                for tool in mcp_tools.tools
            ]

            messages = [{"role": "user", "content": user_prompt}]

            r1 = httpx.post(self.llama_cpp_api_url, json={
                "model": "ANY",
                "messages": messages,
                "tools": openai_tools,
                "parallel_tool_calls": False
            }, timeout=300.0).json()

            msg1 = r1["choices"][0]["message"]

            if msg1.get("tool_calls"):
                tc = msg1["tool_calls"][0]
                tool_name = tc["function"]["name"]
                tool_args = json.loads(tc["function"]["arguments"] or "{}")

                mcp_result = await session.call_tool(tool_name, arguments=tool_args)
                result_text = "\n".join(
                    c.text for c in mcp_result.content if hasattr(c, "text")
                )

                messages.append({
                    "role": "assistant",
                    "content": msg1.get("content") or "",
                    "tool_calls": [{
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tool_name,
                            "arguments": tc["function"]["arguments"]
                        }
                    }]
                })

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "name": tool_name,
                    "content": result_text
                })

                r2 = httpx.post(self.llama_cpp_api_url, json={
                    "model": "ANY",
                    "messages": messages,
                    "tools": openai_tools,
                    "parallel_tool_calls": False
                }, timeout=300.0).json()

                return r2["choices"][0]["message"]["content"]

            return msg1["content"]