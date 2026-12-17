import os
from pathlib import Path

import pytest

from files_read_write import FileReadWrite

def test_read_file():
    ROOT = Path("C:\\llama.cpp\\harness").expanduser().resolve()
    print(ROOT)
    tool = FileReadWrite("C:\\llama.cpp\\harness")
    print(tool.read_file("C:\\llama.cpp\\harness\\AGENT.md"))

def test_write_file():
    ROOT = Path("C:\\llama.cpp\\harness").expanduser().resolve()
    print(ROOT)
    tool = FileReadWrite("E:\\DOWNLOAD")
    print(tool.write_file("C:\\llama.cpp\\harness\\data.txt", "SOME CONTENT"))

