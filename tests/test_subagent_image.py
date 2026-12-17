
import pytest
from subagent import Subagent

@pytest.mark.asyncio
async def test_image():
    tool = Subagent("http://localhost:8083/v1/chat/completions")
    # print(tool.subagent_query("show time by using custom-tools_current_time", "You are a helpful AI assistant.", 0.7))
    # print(tool.ask_with_mcp("show time by using custom-tools_current_time"))

    # result = asyncio.run(tool.ask_with_mcp("What time is it?"))
    result = await tool.generate_image("Draw women with big naked boobs")

    print(result)
