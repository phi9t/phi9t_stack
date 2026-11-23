#!/usr/bin/env python3
"""Decide whether an agent may run a shell command. Never runs it.

Reads {"tool", "command", "cwd"} or a Claude Code, TRAE CLI or Codex
PreToolUse hook payload as JSON on stdin. Exit 0 allows; exit 2
denies with "<rule>: <reason>" on stderr. POSIX, Python 3.9+, stdlib only.
"""

import ipaddress
import json
import re
import shlex
import sys
from collections.abc import Iterator
from typing import NamedTuple, Optional

OPERATORS = {";", "&&", "||", "|", "&", "(", ")", ";;", "|&"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
WRAPPERS = {"command", "exec", "nohup", "time", "builtin"}
KEYWORDS = {"do", "then", "else", "elif", "if", "!", "{", "}", "done", "fi"}
LOOPS = {"while", "until"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
# Substitutions run even inside double quotes, which shlex keeps as one word.
SUBSTITUTION = re.compile(r"\$\(((?:[^()]|\([^()]*\))*)\)|`([^`]*)`")
HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
FULL_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
DEFAULT_BRANCHES = {"main", "master", "refs/heads/main", "refs/heads/master"}
GIT_OPTIONS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}
PUSH_OPTIONS_WITH_VALUE = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
SSH_VALUE_OPTIONS = {
    "ssh": set("BbcDEeFIiJLlmOoPpQRSWw"),
    "scp": set("cDFiJloPSX"),
    "sftp": set("BbcDFiJloPRSsX"),
}
MANAGED_SSH = "use `armada ssh <alias>` or a managed alias from `armada list`"
JOB_WAIT = "start the work with `job run <id> -- <cmd>` and block on `job wait <id>`"
SLEEP_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
REVIEWED_PUSH = (
    "git push <remote> <sha>:refs/heads/main, naming the full reviewed commit"
)


class Deny(NamedTuple):
    rule: str
    reason: str


def split_heredocs(script: str) -> tuple[str, list[str]]:
    """Separate heredoc bodies from the command text.

    Bodies are data, never commands. Only unquoted bodies expand `$(...)` and
    backticks, so those are returned for substitution scanning.
    """
    code: list[str] = []
    expanded: list[str] = []
    pending: list[tuple[str, bool, bool]] = []
    body: list[str] = []
    for line in script.split("\n"):
        if pending:
            delimiter, dash, quoted = pending[0]
            if (line.lstrip("\t") if dash else line) == delimiter:
                if not quoted:
                    expanded.append("\n".join(body))
                pending.pop(0)
                body = []
            else:
                body.append(line)
            continue
        code.append(line)
        for match in HEREDOC.finditer(line):
            pending.append(
                (match.group(3), match.group(1) == "-", bool(match.group(2)))
            )
    if pending and not pending[0][2]:
        expanded.append("\n".join(body))
    return "\n".join(code), expanded


def simple_commands(script: str) -> Iterator[list[str]]:
    """Yield every simple command, recursing into `sh -c` style scripts."""
    script, bodies = split_heredocs(script)
    for text in (script, *bodies):
        for match in SUBSTITUTION.finditer(text):
            yield from simple_commands(match.group(1) or match.group(2) or "")
    lexer = shlex.shlex(script.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    argv: list[str] = []
    for token in lexer:
        if token in OPERATORS:
            yield from expand(argv)
            argv = []
        else:
            argv.append(token)
    yield from expand(argv)


def expand(argv: list[str]) -> Iterator[list[str]]:
    while argv and (
        ASSIGNMENT.match(argv[0]) or argv[0] in WRAPPERS or argv[0] in KEYWORDS
    ):
        argv = argv[1:]
    if argv and argv[0].rsplit("/", 1)[-1] == "env":
        argv = argv[1:]
        while argv and (ASSIGNMENT.match(argv[0]) or argv[0].startswith("-")):
            argv = argv[1:]
    if not argv:
        return
    if argv[0].rsplit("/", 1)[-1] in SHELLS:
        for index, arg in enumerate(argv[1:-1], start=1):
            if arg.startswith("-") and "c" in arg[1:]:
                yield from simple_commands(argv[index + 1])
                return
    yield argv


def git_subcommand(argv: list[str]) -> Optional[list[str]]:
    if argv[0].rsplit("/", 1)[-1] != "git":
        return None
    rest = argv[1:]
    while rest and rest[0].startswith("-"):
        rest = rest[2:] if rest[0] in GIT_OPTIONS_WITH_VALUE else rest[1:]
    return rest


def check_push(args: list[str]) -> Optional[Deny]:
    """R1: the default branch moves only to a named, reviewed commit."""
    lease = False
    positional: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in ("-f", "--force") or (
            arg.startswith("-") and not arg.startswith("--") and "f" in arg
        ):
            return Deny("R1", f"force pushes are refused; use {REVIEWED_PUSH}")
        elif arg in ("--mirror", "--all", "--delete", "-d"):
            return Deny(
                "R1",
                f"{arg} can rewrite or delete the default branch; use {REVIEWED_PUSH}",
            )
        elif arg.startswith("--force-with-lease"):
            lease = True
        elif arg in PUSH_OPTIONS_WITH_VALUE:
            skip = True
        elif not arg.startswith("-"):
            positional.append(arg)
    refspecs = positional[1:]
    if not refspecs:
        return Deny("R1", f"name the refspec explicitly; use {REVIEWED_PUSH}")
    for refspec in refspecs:
        if refspec.startswith("+"):
            return Deny("R1", f"'+' force refspecs are refused; use {REVIEWED_PUSH}")
        source, _, destination = refspec.partition(":")
        if (destination or source) not in DEFAULT_BRANCHES:
            continue
        if lease:
            return Deny(
                "R1",
                f"force pushes to the default branch are refused; use {REVIEWED_PUSH}",
            )
        if not FULL_SHA.match(source):
            return Deny(
                "R1",
                f"'{refspec}' pushes whatever the ref holds now; use {REVIEWED_PUSH}",
            )
    return None


def is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def remote_host(target: str) -> str:
    """The host in `[user@]host[:port|:path]`, `ssh://...` or `[v6]:path`."""
    target = re.sub(r"^(?:ssh|sftp|rsync)://", "", target)
    target = target.rpartition("@")[2]
    if target.startswith("["):
        return target[1 : target.find("]")]
    if is_ip(target):
        return target
    return target.partition(":")[0].partition("/")[0]


def check_ssh(argv: list[str]) -> Optional[Deny]:
    """R2: remote shells go through managed routes, never raw addresses or hops."""
    program = argv[0].rsplit("/", 1)[-1]
    value_options = SSH_VALUE_OPTIONS[program]
    positional: list[str] = []
    args = iter(argv[1:])
    for arg in args:
        if not arg.startswith("-") or arg == "-":
            positional.append(arg)
            continue
        for index, letter in enumerate(arg[1:], start=1):
            if letter not in value_options:
                continue
            value = arg[index + 1 :] or next(args, "")
            if letter == "J":
                return Deny("R2", f"jump hops bypass the managed route; {MANAGED_SSH}")
            if letter == "o" and re.match(r"(?i)proxy(jump|command)\b", value):
                return Deny(
                    "R2",
                    f"{value.split()[0]} bypasses the managed route; {MANAGED_SSH}",
                )
            break
    targets = positional[:1] if program == "ssh" else positional
    for target in targets:
        if (program == "ssh" or ":" in target or program == "sftp") and is_ip(
            remote_host(target)
        ):
            return Deny("R2", f"'{target}' is a raw address; {MANAGED_SSH}")
    return None


def check_rsync(argv: list[str]) -> Optional[Deny]:
    args = iter(argv[1:])
    for arg in args:
        if arg in ("-e", "--rsh") or arg.startswith("--rsh="):
            shell = arg.partition("=")[2] or next(args, "")
            verdict = check_ssh(["ssh", *shlex.split(shell)[1:], "managed-placeholder"])
            if verdict:
                return verdict
        elif not arg.startswith("-") and ":" in arg and not arg.startswith(("/", ".")):
            if is_ip(remote_host(arg)):
                return Deny("R2", f"'{arg}' is a raw address; {MANAGED_SSH}")
    return None


def sleep_seconds(args: list[str]) -> float:
    total = 0.0
    for arg in args:
        match = re.fullmatch(r"(\d+(?:\.\d*)?|\.\d+)([smhd]?)", arg)
        if match is None:
            return float("inf")
        total += float(match.group(1)) * SLEEP_UNITS[match.group(2)]
    return total


def evaluate(command: str) -> Optional[Deny]:
    try:
        commands = list(simple_commands(command))
    except ValueError as error:
        return Deny(
            "G0", f"the command cannot be parsed ({error}); simplify its quoting"
        )
    looping = False
    sleeps = False
    for argv in commands:
        if argv[0] in LOOPS:
            looping = True
            argv = [arg for arg in argv[1:] if arg not in KEYWORDS] or ["true"]
        program = argv[0].rsplit("/", 1)[-1]
        verdict = None
        sub = git_subcommand(argv)
        if sub and sub[0] == "push":
            verdict = check_push(sub[1:])
        elif program in SSH_VALUE_OPTIONS:
            verdict = check_ssh(argv)
        elif program == "rsync":
            verdict = check_rsync(argv)
        elif program == "sleep":
            sleeps = True
            if sleep_seconds(argv[1:]) >= 5:
                verdict = Deny(
                    "R3", f"sleeping to wait for work wastes turns; {JOB_WAIT}"
                )
        if verdict:
            return verdict
    if looping and sleeps:
        return Deny("R3", f"sleep-polling loops never report completion; {JOB_WAIT}")
    return None


def main() -> int:
    if sys.argv[1:] != ["check"]:
        print("usage: guard.py check < {tool, command, cwd} JSON", file=sys.stderr)
        return 64
    try:
        payload = json.load(sys.stdin)
        if "tool_input" in payload:
            # Claude Code, TRAE CLI and Codex hooks: other tools carry no command.
            command = payload["tool_input"].get("command")
            if command is None:
                return 0
        else:
            command = payload["command"]
        if isinstance(command, list) and all(isinstance(a, str) for a in command):
            command = shlex.join(command)
        if not isinstance(command, str):
            raise TypeError("command must be a string or argv list")
    except (ValueError, KeyError, TypeError) as error:
        print(f"G0: malformed guard input ({error})", file=sys.stderr)
        return 2
    verdict = evaluate(command)
    if verdict:
        print(f"{verdict.rule}: {verdict.reason}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
