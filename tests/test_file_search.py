import os
from pathlib import Path

import pytest

from files_search import FileSearch

def test_read_file():
    tool = FileSearch()
    print(tool.search_files_tool("skill*"))

