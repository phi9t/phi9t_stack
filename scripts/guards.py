#!/usr/bin/env python3
"""Install or remove the phi9t command guard as a PreToolUse hook.

    guards.py plan|apply|uninstall [--home DIR] [--guard PATH]

Claude Code, TRAE CLI and Codex read the same hook format from different
files. `apply` adds one entry per file (idempotent) after backing the file
up; `uninstall` removes exactly those entries. Python 3.9+, stdlib only.
"""

import argparse
import difflib
import json
import os
import shlex
import sys
import tempfile
import time
from pathlib import Path

TARGETS = {
    ".claude/settings.json": "Bash",
    ".trae/cli/hooks.json": "Bash",
    ".codex/hooks.json": ".*",
}
MARKER = "/phi9t/scripts/guard.py"


def is_guard(entry: dict) -> bool:
    return any(MARKER in hook.get("command", "") for hook in entry.get("hooks", []))


def desired(data: dict, matcher: str, command: str, install: bool) -> dict:
    data = json.loads(json.dumps(data))
    hooks = data.setdefault("hooks", {})
    entries = [e for e in hooks.get("PreToolUse", []) if not is_guard(e)]
    if install:
        entries.append(
            {
                "matcher": matcher,
                "hooks": [{"type": "command", "command": command, "timeout": 10}],
            }
        )
    if entries:
        hooks["PreToolUse"] = entries
    else:
        hooks.pop("PreToolUse", None)
    return data


def render(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, staged = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    os.chmod(staged, mode)
    os.replace(staged, path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["plan", "apply", "uninstall"])
    parser.add_argument("--home", default=str(Path.home()))
    parser.add_argument(
        "--guard", default=str(Path.home() / ".agents/skills/phi9t/scripts/guard.py")
    )
    args = parser.parse_args()
    guard = Path(args.guard)
    if args.action != "uninstall" and not guard.is_file():
        print(
            f"guard not found at {guard}; install the phi9t stack first",
            file=sys.stderr,
        )
        return 2
    command = f"/usr/bin/env python3 {shlex.quote(str(guard))} check"
    stamp = time.strftime("%Y%m%dT%H%M%S")
    for relative, matcher in TARGETS.items():
        path = Path(args.home) / relative
        before = path.read_text() if path.exists() else ""
        current = json.loads(before) if before.strip() else {}
        after = render(desired(current, matcher, command, args.action != "uninstall"))
        if before.strip() and json.loads(before) == json.loads(after):
            print(f"{path}: unchanged")
            continue
        if args.action == "plan":
            sys.stdout.writelines(
                difflib.unified_diff(
                    before.splitlines(keepends=True),
                    after.splitlines(keepends=True),
                    str(path),
                    str(path),
                )
            )
            continue
        if path.exists():
            atomic_write(path.with_name(f"{path.name}.phi9t-guard-{stamp}.bak"), before)
        atomic_write(path, after)
        print(f"{path}: {'installed' if args.action == 'apply' else 'removed'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
