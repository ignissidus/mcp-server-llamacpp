import base64
import json
import uuid

import httpx
import requests
from mcp import ClientSession


class Subagent:
    def __init__(self, llama_cpp_api_url: str = None) -> None:
        self.llama_cpp_api_url = llama_cpp_api_url

    from typing import Dict

    async def subagent_query(
            self,
            prompt: str,
            system_prompt: str,
            temperature: float,
            tools: Dict[str, str] = None,
    ) -> str:
        """
        Send a prompt to the local Qwen model running via llama.cpp and get a response.
        Use this when you need to generate text, answer questions, or analyze data locally.
        """
        try:
            async with httpx.AsyncClient(timeout=300.0) as client:
                response = await client.post(
                    self.llama_cpp_api_url,
                    json={
                        "model": "ANY",  # llama.cpp accepts any string here
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": temperature,
                        "tools": tools,
                    },
                )
                response.raise_for_status()
                result = response.json()
                return result["choices"][0]["message"]["content"]
        except Exception as e:
            return f"Error querying llama.cpp: {str(e)}"


    def set_url_api(self, url_api: str) -> None:
        self.llama_cpp_api_url = url_api


    # async def generate_image(self, prompt: str) -> bytes:
    #     payload = {
    #         "model": "qwen-image-2.1-turbo",
    #         "prompt": prompt,
    #         "n": 1,
    #         "size": "1024x1024",  # Qwen-Image-2.1 supports up to 2048x2048
    #         "steps": 8,  # Turbo uses an 8-step schedule
    #         "cfg_scale": 1.0,  # Turbo requires CFG 1.0
    #         "response_format": "b64_json"
    #     }
    #
    #     async with httpx.AsyncClient(timeout=300.0) as client:
    #         try:
    #             response = await client.post(self.llama_cpp_api_url, json=payload)
    #             response.raise_for_status()
    #         except httpx.HTTPStatusError as e:
    #             print(f"Server rejected request ({e.response.status_code}): {e.response.text}")
    #             raise
    #
    #         data = response.json()
    #
    #         # Decode base64 image to bytes (or save to file)
    #         image_b64 = data["data"][0]["b64_json"]
    #
    #         with open(f"C:\\llama.cpp\\harness\\images\\{uuid.uuid4()}.png", "wb") as f:
    #             f.write(base64.b64decode(image_b64))
    #
    #         return base64.b64decode(image_b64)





    async def ask_with_mcp(self, user_prompt: str):
        async with ClientSession() as session:
            await session.initialize()

            # 2. Fetch tools from MCP and format for llama-server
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

            # 3. Step 1: Send prompt + MCP tools to llama-server
            r1 = requests.post(self.llama_cpp_api_url, json={
                "model": "gemma-4",
                "messages": messages,
                "tools": openai_tools,
                "parallel_tool_calls": False
            }).json()

            msg1 = r1["choices"][0]["message"]

            # 4. Step 2: Execute requested tool on MCP server
            if msg1.get("tool_calls"):
                tc = msg1["tool_calls"][0]
                tool_name = tc["function"]["name"]
                tool_args = json.loads(tc["function"]["arguments"] or "{}")

                mcp_result = await session.call_tool(tool_name, arguments=tool_args)
                result_text = "\n".join(
                    c.text for c in mcp_result.content if hasattr(c, "text")
                )

                # Clean assistant message (Gemma 4 requires content: "" string)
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

                # Tool response message
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "name": tool_name,
                    "content": result_text
                })

                # 5. Send tool result back to llama-server for final response
                r2 = requests.post(self.llama_cpp_api_url, json={
                    "model": "gemma-4",
                    "messages": messages,
                    "tools": openai_tools,
                    "parallel_tool_calls": False
                }).json()

                return r2["choices"][0]["message"]["content"]

            return msg1["content"]
