import os
from pathlib import Path

import pytest

# 1. Function to test (usually imported from your module)
def add(a: int, b: int) -> int:
    return a + b


# 2. Basic test function (must start with 'test_')
def test_add_positive_numbers():
    ROOT = Path("C:\\llama.cpp\\files").expanduser().resolve()
    print(ROOT)

# 3. Optional: test multiple cases with one function
@pytest.mark.parametrize("a, b, expected", [
    (0, 0, 0),
    (-1, 1, 0),
    (10, -5, 5),
])
def test_add_various_cases(a, b, expected):
    assert add(a, b) == expected


# 4. Optional: test that an error is raised properly
def test_add_invalid_type():
    with pytest.raises(TypeError):
        add("2", 3)
