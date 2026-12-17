import argparse
import fnmatch
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

try:
    from colorama import Fore, Style, init
    init(autoreset=True)
    HAS_COLOR = True
except ImportError:
    HAS_COLOR = False
    class _Fake:
        def __getattr__(self, _): return ""
    Fore = Style = _Fake()


class FileSearch:
    def __init__(self, default_max_result: int = 200, hard_max_result: int = 1000, timeout_seconds: int = 300):
        self.BLOCKED_ROOTS = [
            r"C:\Windows",
            r"C:\Program Files",
            r"C:\Program Files (x86)",
            r"C:\ProgramData",
        ]
        self.DEFAULT_EXCLUDES = {
            "$recycle.bin", "system volume information", "node_modules",
            "appdata",  # skip hidden heavy dirs unless user overrides
        }

        self.DEFAULT_MAX_RESULTS = default_max_result
        self.HARD_MAX_RESULTS = hard_max_result
        self.TIMEOUT_SECONDS = timeout_seconds

    @staticmethod
    def is_hidden_windows(path: str) -> bool:
        """Check Windows FILE_ATTRIBUTE_HIDDEN without extra deps."""
        try:
            import ctypes
            FILE_ATTRIBUTE_HIDDEN = 0x2
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            if attrs == -1:
                return False
            return bool(attrs & FILE_ATTRIBUTE_HIDDEN)
        except Exception:
            return False

    @staticmethod
    def file_contains(path: Path, needle: str, max_bytes: int = 5 * 1024 * 1024) -> bool:
        """Case-insensitive text search inside a file (binary-safe, capped)."""
        try:
            with open(path, "rb") as f:
                data = f.read(max_bytes)
            if b"\x00" in data[:1024]:  # likely binary
                return False
            return needle.lower() in data.decode("utf-8", errors="ignore").lower()
        except (OSError, PermissionError):
            return False

    @staticmethod
    def parse_size(text: str) -> int:
        """Convert '10MB' / '5k' / '1.5GB' to bytes."""
        m = re.fullmatch(r"\s*([\d.]+)\s*([kKmMgGtT]?)[bB]?\s*", text)
        if not m:
            raise argparse.ArgumentTypeError(f"Invalid size: {text}")
        value = float(m.group(1))
        unit = m.group(2).lower() or "b"
        mult = {"b": 1, "k": 1024, "m": 1024 ** 2, "g": 1024 ** 3, "t": 1024 ** 4}[unit]
        return int(value * mult)

    @staticmethod
    def parse_age(text: str) -> timedelta:
        """Convert '7d' / '12h' / '30m' / '2w' to timedelta."""
        m = re.fullmatch(r"\s*(\d+)\s*([smhdw])\s*", text.lower())
        if not m:
            raise argparse.ArgumentTypeError(f"Invalid age: {text}")
        n = int(m.group(1))
        unit = m.group(2)
        seconds = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
        return timedelta(seconds=n * seconds)

    @staticmethod
    def human_size(n: int) -> str:
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024 or unit == "TB":
                return f"{n:,.1f} {unit}" if unit != "B" else f"{n} B"
            n /= 1024.0
        return f"{n} B"

    @staticmethod
    def format_time(ts: float) -> str:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def matches_any(name: str, patterns: list[str]) -> bool:
        """Case-insensitive fnmatch against one or more patterns."""
        lname = name.lower()
        return any(fnmatch.fnmatch(lname, p.lower()) for p in patterns)


    def _is_blocked(self, path: Path) -> bool:
        resolved = str(path.resolve()).lower().rstrip("\\")
        for blocked in self.BLOCKED_ROOTS:
            if resolved == blocked.lower() or resolved.startswith(blocked.lower() + "\\"):
                return True
        return False

    def _default_search_root(self) -> Path:
        """Home directory is the safest default for agent-driven searches."""
        home_llama = Path("C:\\llama.cpp\\")
        # Prefer Documents if it exists on Windows
        return home_llama if home_llama.exists() else Path.home()

    # ---------- Search ----------
    def search_files(
            self,
            root: Path,
            patterns: list[str],
            recursive: bool = True,
            min_size: int | None = None,
            max_size: int | None = None,
            newer_than: timedelta | None = None,
            older_than: timedelta | None = None,
            content: str | None = None,
            exclude_dirs: set[str] | None = None,
            exclude_files: list[str] | None = None,
            include_hidden: bool = False,
    ):
        """Yield Path objects matching all criteria."""
        exclude_dirs = {d.lower() for d in (exclude_dirs or set())}
        exclude_files = exclude_files or []
        now = time.time()

        walker = os.walk(root, topdown=True, followlinks=False)
        for dirpath, dirnames, filenames in walker:
            # Prune excluded / hidden dirs (Windows hidden attribute via leading-dot heuristic
            # and the FILE_ATTRIBUTE_HIDDEN bit on Windows)
            pruned = []
            for d in dirnames:
                full = os.path.join(dirpath, d)
                low = d.lower()
                if low in exclude_dirs:
                    continue
                if not include_hidden:
                    if d.startswith("."):
                        continue
                    try:
                        if os.name == "nt" and self.is_hidden_windows(full):
                            continue
                    except OSError:
                        continue
                pruned.append(d)
            dirnames[:] = pruned

            for filename in filenames:
                if exclude_files and self.matches_any(filename, exclude_files):
                    continue
                if not self.matches_any(filename, patterns):
                    continue

                full_path = Path(dirpath) / filename
                try:
                    st = full_path.stat()
                except (OSError, PermissionError):
                    continue

                if min_size is not None and st.st_size < min_size:
                    continue
                if max_size is not None and st.st_size > max_size:
                    continue

                age = now - st.st_mtime
                if newer_than is not None and age > newer_than.total_seconds():
                    continue
                if older_than is not None and age < older_than.total_seconds():
                    continue

                if content is not None:
                    if not self.file_contains(full_path, content):
                        continue

                yield full_path, st

            if not recursive:
                break

    def search_files_tool(
        self,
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
    ) -> dict[str, Any]:
        """
        Search files on the local filesystem.

        Args:
            pattern: Filename wildcard(s). String or list of strings.
            path: Root directory. Defaults to ~/Documents (or ~).
            recursive: Search subdirectories.
            min_size / max_size: Size bounds like "10MB".
            newer / older: Age bounds like "7d".
            content: Substring to require inside text files.
            exclude_dirs: Directory names to skip.
            include_hidden: Include hidden files.
            sort: 'name' | 'size' | 'mtime'.

        Returns:
            {
              "ok": bool,
              "query": {...echoed params...},
              "results": [ { "path", "name", "size", "size_human", "modified" } ... ],
              "count": int,
              "total_size": int,
              "total_size_human": str,
              "truncated": bool,
              "elapsed_seconds": float,
              "error": str | null
            }
        """
        t0 = time.time()

        # ---- Normalize / validate inputs ----
        if isinstance(pattern, str):
            patterns = [pattern]
        elif isinstance(pattern, list) and pattern:
            patterns = [str(p) for p in pattern]
        else:
            return self._err("`pattern` must be a non-empty string or list of strings", t0)

        max_results = max(1, min(int(self.DEFAULT_MAX_RESULTS), self.HARD_MAX_RESULTS))

        root = Path(path).expanduser() if path else self._default_search_root()
        if not root.exists():
            return self._err(f"path does not exist: {root}", t0)
        if not root.is_dir():
            return self._err(f"path is not a directory: {root}", t0)
        if self._is_blocked(root):
            return self._err(
                f"path is blocked for safety: {root}. "
                f"Only user directories (Documents, Desktop, Downloads, home) are allowed.",
                t0,
            )

        try:
            min_b = self.parse_size(min_size) if min_size else None
            max_b = self.parse_size(max_size) if max_size else None
            newer_td = self.parse_age(newer) if newer else None
            older_td = self.parse_age(older) if older else None
        except Exception as e:
            return self._err(f"invalid size/age parameter: {e}", t0)

        excludes = set(self.DEFAULT_EXCLUDES) | {d.lower() for d in (exclude_dirs or [])}

        # ---- Run search with a hard result cap + time guard ----
        results: list[dict[str, Any]] = []
        total_size = 0
        truncated = False
        try:
            for fpath, st in self.search_files(
                root=root,
                patterns=patterns,
                recursive=recursive,
                min_size=min_b,
                max_size=max_b,
                newer_than=newer_td,
                older_than=older_td,
                content=content,
                exclude_dirs=excludes,
                include_hidden=include_hidden,
            ):
                if time.time() - t0 > self.TIMEOUT_SECONDS:
                    truncated = True
                    break
                total_size += st.st_size
                if len(results) < max_results:
                    results.append({
                        "path": str(fpath),
                        "name": fpath.name,
                        "size": st.st_size,
                        "size_human": self.human_size(st.st_size),
                        "modified": self.format_time(st.st_mtime),
                    })
                else:
                    truncated = True

        except PermissionError:
            pass
        except Exception as e:
            return self._err(f"search failed: {e}", t0)

        # ---- Sort ----
        if sort == "name":
            results.sort(key=lambda r: r["name"].lower())
        elif sort == "size":
            results.sort(key=lambda r: r["size"], reverse=True)
        elif sort == "mtime":
            results.sort(key=lambda r: r["modified"], reverse=True)

        return {
            "results": results,
            "count": len(results),
            "total_size_human": self.human_size(total_size),
            "truncated": truncated,
            "elapsed_seconds": round(time.time() - t0, 3),
        }

    @staticmethod
    def _err(msg: str, t0: float) -> dict[str, Any]:
        return {
            "ok": False,
            "results": [],
            "count": 0,
            "total_size": 0,
            "total_size_human": "0 B",
            "truncated": False,
            "elapsed_seconds": round(time.time() - t0, 3),
            "error": msg,
        }



