
import pytest
from subagent import Subagent
import asyncio

async def test_read_file():
    tool = Subagent("http://localhost:8081/v1/chat/completions")
    # print(tool.subagent_query("show time by using custom-tools_current_time", "You are a helpful AI assistant.", 0.7))
    # print(tool.ask_with_mcp("show time by using custom-tools_current_time"))

    # result = asyncio.run(tool.ask_with_mcp("What time is it?"))
    result = await tool.ask_with_mcp("What time is it?")

    print(result)
