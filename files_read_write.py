from __future__ import annotations

import os
from pathlib import Path

class FileReadWrite:

    def __init__(self,
                 root: str = "C:\\llama.cpp\\harness",
                 max_read_chars: int = 10_000,
                 line_limit: int = 2000):
        self.root = Path(root).expanduser().resolve()
        self.max_read_chars = max_read_chars
        self.line_limit = line_limit

    def _inside_root(self, path: Path) -> bool:
        """True when *path* is ROOT itself or located somewhere below it."""
        root = os.path.normcase(str(self.root))          # case-insensitive on Windows
        try:
            return os.path.commonpath([root, os.path.normcase(str(path))]) == root
        except ValueError:                          # e.g. different drives: C:\ vs D:\
            return False

    def _resolve(self, path: str) -> Path:
        """Validate a model-supplied path and return it as a safe absolute Path."""
        raw = (path or "").strip()
        if not raw:
            raise ValueError("Path must not be empty.")
        if raw.startswith("~"):
            raw = os.path.expanduser(raw)
        candidate = Path(raw)
        if not candidate.is_absolute():
            candidate = self.root / candidate             # relative -> relative to ROOT
        candidate = candidate.resolve()              # folds away .., symlinks, etc.
        if not self._inside_root(candidate):
            raise ValueError(
                f"Access denied: '{path}' is outside the allowed folder "
                f"'{self.root}'. Only files inside it can be read or written."
            )
        return candidate

    def read_file(self, path: str, offset: int = 1) -> str:
        """Read a text file and return its content.

        Args:
            path: File to read, e.g. "notes/todo.txt" or "C:\\Users\\me\\notes\\todo.txt".
            offset: First line to return, counting from 1 (default 1).

        Returns:
            The requested lines of the file. If the output was cut off, a note
            at the end tells you which offset to use to read the rest.
        """
        target = self._resolve(path)

        if not target.exists():
            raise FileNotFoundError(f"File not found: {target}")
        if not target.is_file():
            raise IsADirectoryError(f"'{target}' is a directory, not a file.")
        if target.stat().st_size == 0:
            return "(empty file)"

        offset = max(1, offset)
        limit = max(1, self.line_limit)

        lines: list[str] = []
        chars = 0
        stopped_by = None  # "limit" | "cap"
        with target.open("r", encoding="utf-8", errors="replace") as handle:
            for lineno, line in enumerate(handle, start=1):
                if lineno < offset:
                    continue
                if len(lines) >= limit:
                    stopped_by = "limit"
                    break
                if chars + len(line) > self.max_read_chars:
                    stopped_by = "cap"
                    break
                lines.append(line)
                chars += len(line)

        if not lines:
            if stopped_by == "cap":  # the very first requested line already exceeds the cap
                raise ValueError(
                    "Read limit exceeded before a full line was read "
                    "(the file contains extremely long lines)."
                )
            return f"(no content at line {offset}: the file has fewer lines)"

        if "\x00" in lines[0]:  # null byte -> almost certainly a binary file
            raise ValueError(
                f"'{target}' looks like a binary file; only text files can be read."
            )

        body = "".join(lines)
        if stopped_by:
            if stopped_by == "limit":
                body += f"\n...[stopped at your limit of {limit} lines; "
            else:
                body += "\n...[output truncated for safety; "
            body += f"call read_file again with offset={offset + len(lines)} to continue]"
        return body

    def write_file(self, path: str, content: str) -> str:
        """Write text to a file. Parent folders are created automatically.

        The file must live inside the allowed folder (your home folder by
        default). The path may be absolute, relative to that folder, or start
        with ~.
        If the file already exists it is OVERWRITTEN with the new content.

        Args:
            path: File to write, e.g. "notes/todo.txt".
            content: The complete text to store in the file.

        Returns:
            Confirmation with the absolute path of the written file.
        """
        if not isinstance(content, str):
            raise ValueError("content must be text.")

        target = self._resolve(path)

        if target.is_dir():
            raise IsADirectoryError(f"'{target}' is a directory and cannot be overwritten.")

        existed = target.exists()
        target.parent.mkdir(parents=True, exist_ok=True)

        text = content.replace("\r\n", "\n")
        with target.open("w", encoding="utf-8", newline=os.linesep) as handle:
            handle.write(text)

        action = "overwritten" if existed else "created"
        return f"OK: {action} '{target}' ({len(text)} characters)"

    def get_root(self) -> str:
        return str(self.root)
