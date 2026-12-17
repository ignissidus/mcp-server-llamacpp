
import pytest

from web_cleaner import CleanOnlineSearch

@pytest.mark.asyncio
async def test_read_file():
    search_online = CleanOnlineSearch()
    # result = await search_online.search_web_for_agent("what time is it?")
    # print("RESULT:", result)
    # https://www.worldometers.info/time/
    res2 = await search_online.read_page("https://www.worldometers.info/time/")
    print(res2)
