#!/usr/bin/env python3
"""Typed filesystem and search queries where expected absence is data.

    probe exists <path>...
    probe search <pattern> [<path>...] [--glob G] [--fixed] [--max N]
    probe read <path> [--lines A:B] [--max-bytes N]

Prints JSON Lines. Absent paths and empty searches exit 0; only an error
exits 2. Uses ripgrep when present. POSIX, Python 3.9+, stdlib only.
"""

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import Optional, TextIO

TEXT_LIMIT = 200
SKIP_DIRS = {".git", "node_modules", "target", ".venv", "__pycache__"}


def emit(row: dict) -> None:
    print(json.dumps(row, sort_keys=True))


def command_exists(args) -> int:
    failed = False
    for name in args.paths:
        try:
            info = os.stat(name)
        except (FileNotFoundError, NotADirectoryError):
            emit({"path": name, "state": "absent"})
            continue
        except OSError as error:
            failed = True
            emit(
                {"path": name, "state": "error", "error": error.strerror or str(error)}
            )
            continue
        state = "dir" if Path(name).is_dir() else "file"
        emit(
            {
                "path": name,
                "state": state,
                "size": info.st_size,
                "mtime": int(info.st_mtime),
            }
        )
    return 2 if failed else 0


def is_binary(path: Path) -> bool:
    with open(path, "rb") as file:
        return b"\0" in file.read(8192)


def walk(root: str, glob: Optional[str]):
    if os.path.isfile(root):
        yield root
        return
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if glob is None or fnmatch.fnmatch(name, glob):
                yield os.path.normpath(os.path.join(directory, name))


def search_python(pattern: str, roots: list[str], args):
    regex = re.compile(re.escape(pattern) if args.fixed else pattern)
    for root in roots:
        for name in walk(root, args.glob):
            path = Path(name)
            try:
                if is_binary(path):
                    continue
                lines = path.read_text(errors="replace").splitlines()
            except OSError:
                continue
            for number, line in enumerate(lines, start=1):
                if regex.search(line):
                    yield name, number, line


def search_rg(rg: str, pattern: str, roots: list[str], args):
    argv = [rg, "--json", "--line-number", "--no-messages"]
    if args.fixed:
        argv.append("--fixed-strings")
    if args.glob:
        argv += ["--glob", args.glob]
    argv += ["--regexp", pattern, "--", *roots]
    process = subprocess.run(argv, capture_output=True, text=True)
    if process.returncode == 2 and not process.stdout:
        raise ValueError(process.stderr.strip() or "ripgrep failed")
    for line in process.stdout.splitlines():
        event = json.loads(line)
        if event["type"] != "match":
            continue
        data = event["data"]
        text = data["lines"].get("text", "")
        yield (
            os.path.normpath(data["path"]["text"]),
            data["line_number"],
            text.rstrip("\n"),
        )


def command_search(args) -> int:
    roots = []
    for root in args.paths or ["."]:
        if os.path.exists(root):
            roots.append(root)
        else:
            emit({"path": root, "state": "absent"})
    count = 0
    truncated = False
    if roots:
        rg = shutil.which("rg")
        try:
            matches = (
                search_rg(rg, args.pattern, roots, args)
                if rg
                else search_python(args.pattern, roots, args)
            )
            for path, line, text in matches:
                if count == args.max:
                    truncated = True
                    break
                count += 1
                emit(
                    {
                        "path": path,
                        "line": line,
                        "state": "match",
                        "text": text[:TEXT_LIMIT],
                    }
                )
        except (re.error, ValueError) as error:
            emit({"state": "error", "error": str(error)})
            return 2
    emit(
        {
            "state": "found" if count else "none",
            "matches": count,
            "truncated": truncated,
        }
    )
    return 0


def line_window(value: str) -> tuple[int, Optional[int]]:
    start, _, end = value.partition(":")
    try:
        first = max(1, int(start or 1))
        last = int(end) if end else None
    except ValueError:
        raise ValueError("--lines expects A:B with integer line numbers") from None
    if last is not None and last < first:
        raise ValueError("--lines ends before its starting line")
    return first, last


def line_fragments(stream: TextIO) -> Iterator[tuple[int, str]]:
    """Keep splitlines semantics while reading even a single long line in chunks."""
    number = 1
    for block in iter(lambda: stream.read(8192), ""):
        for part in block.splitlines(keepends=True):
            yield number, part
            if part[-1] in "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029":
                number += 1


def read_page(stream: TextIO, first: int, last: Optional[int], limit: int) -> dict:
    page: list[str] = []
    remaining = limit
    next_line = None
    for number, fragments in groupby(line_fragments(stream), key=itemgetter(0)):
        if number < first:
            continue
        if last is not None and number > last:
            next_line = number
            break
        parts = []
        size = 0
        for _, part in fragments:
            size += len(part.encode())
            if size <= remaining:
                parts.append(part)
            elif page:
                break
        if size > remaining:
            if not page:
                return {
                    "state": "error",
                    "line": number,
                    "required_bytes": size,
                    "error": f"Line {number} needs {size} bytes. Retry with --max-bytes {size}.",
                }
            next_line = number
            break
        page.append("".join(parts))
        remaining -= size
    return {
        "state": "file",
        "start": first,
        "end": first + len(page) - 1,
        "text": "".join(page),
        "next_line": next_line,
    }


def command_read(args) -> int:
    path = Path(args.path)
    try:
        first, last = line_window(args.lines or "1:")
        if args.max_bytes < 1:
            raise ValueError("--max-bytes must be positive")
        if is_binary(path):
            emit({"path": args.path, "state": "binary", "size": path.stat().st_size})
            return 0
        with path.open(errors="replace") as stream:
            result = read_page(stream, first, last, args.max_bytes)
    except (FileNotFoundError, NotADirectoryError):
        result = {"state": "absent"}
    except (OSError, ValueError) as error:
        result = {"state": "error", "error": str(error)}
    emit({"path": args.path, **result})
    return 2 if result["state"] == "error" else 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="probe", description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)
    exists = commands.add_parser("exists")
    exists.add_argument("paths", nargs="+")
    search = commands.add_parser("search")
    search.add_argument("pattern")
    search.add_argument("paths", nargs="*")
    search.add_argument("--glob")
    search.add_argument("--fixed", action="store_true")
    search.add_argument("--max", type=int, default=100)
    read = commands.add_parser("read")
    read.add_argument("path")
    read.add_argument(
        "--lines", help="inclusive A:B, A: or :B (line numbers start at 1)"
    )
    read.add_argument(
        "--max-bytes",
        type=int,
        default=65536,
        help="UTF-8 byte budget for whole lines (default: 65536). An oversized first line reports required_bytes.",
    )
    return root


def main() -> int:
    args = parser().parse_args()
    return {"exists": command_exists, "search": command_search, "read": command_read}[
        args.command
    ](args)


if __name__ == "__main__":
    sys.exit(main())
