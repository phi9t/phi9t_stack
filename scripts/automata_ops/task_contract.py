"""Validate operator-owned task plans and judge the exact worker output bytes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import tempfile
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from .protocol import validate_identifier

_REPORT_LIMIT = 64 * 1024


def _unique(pairs: list[tuple[str, object]]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def unpack(data: bytes) -> dict:
    """Require a UTF-8 object, rejecting ambiguous keys and non-finite numbers."""
    if not isinstance(data, bytes):
        raise ValueError("expected JSON bytes")
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        # Also reject exponent overflow, NaN, and escaped unpaired surrogates.
        json.dumps(obj, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise ValueError("invalid or ambiguous UTF-8 JSON") from None
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj


def _fields(value: object, label: str, required: set[str], *optional: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    missing = required.difference(value)
    if missing:
        raise ValueError(f"{label} requires {', '.join(sorted(missing))}")
    if value.keys() - required - set(optional):
        raise ValueError(f"{label} has unknown fields")
    return value


def _text(value: object, label: str) -> None:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{label} must be nonempty text")


def _score(value: object, label: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not 0 <= value <= 1
    ):
        raise ValueError(f"{label} must be a number from 0 to 1")
    return float(value)


def _rules(task: dict) -> None:
    seen: set[str] = set()
    for kind in ("checks", "evaluators"):
        rules = task[kind]
        if not isinstance(rules, list) or (kind == "checks" and not rules):
            raise ValueError(
                f"expected {kind} list with at least one hard check per task"
            )
        required = {"id", "criterion", "argv"}
        if kind == "evaluators":
            required.add("minimum")
        for rule in rules:
            _fields(rule, kind, required, "files")
            files = rule.get("files", [])
            if not isinstance(files, list) or any(
                not isinstance(path, str) or "\0" in path or not os.path.isabs(path)
                for path in files
            ):
                raise ValueError("files must be a list of absolute paths")
            name = validate_identifier(rule["id"], "rule.id")
            if name in seen:
                raise ValueError("duplicate check or evaluator id")
            seen.add(name)
            _text(rule["criterion"], "criterion")
            args = rule["argv"]
            if (
                not isinstance(args, list)
                or not args
                or any(not isinstance(arg, str) or "\0" in arg for arg in args)
                or not os.path.isabs(args[0])
            ):
                raise ValueError("argv must be a string list with an absolute program")
            if kind == "evaluators":
                _score(rule["minimum"], "minimum")


def validate(plan: object, workers: set[str]) -> list[dict]:
    """Validate the entire DAG before scheduling. Keep the author's task order."""
    doc = _fields(plan, "plan", {"schema", "tasks"})
    if doc["schema"] != "automata.tasks/v1":
        raise ValueError("expected automata.tasks/v1")
    if not isinstance(doc["tasks"], list) or not doc["tasks"]:
        raise ValueError("tasks must be a nonempty list")
    tasks: list[dict] = []
    edges: dict[str, list[str]] = {}
    for raw in doc["tasks"]:
        normalized = dict(raw) if isinstance(raw, dict) else raw
        if (
            isinstance(normalized, dict)
            and "agent" in normalized
            and "worker" not in normalized
        ):
            normalized["worker"] = normalized.pop("agent")
        _fields(
            normalized,
            "task",
            {"id", "repo", "base", "worker", "objective", "scope", "checks"},
            "depends",
            "priority",
            "evaluators",
            "model",
            "effort",
            "sandbox",
            "workdir",
            "grants",
            "candidate",
        )
        task: dict = {"depends": [], "priority": 100, "evaluators": [], **normalized}
        for key in ("id", "repo", "worker"):
            validate_identifier(task[key], key)
        if task["id"] in edges:
            raise ValueError("duplicate task id")
        if task["worker"] not in workers:
            raise ValueError("unknown worker")
        if "model" in raw:
            _text(task["model"], "model")
        if "effort" in raw:
            if task["effort"] not in {"low", "medium", "high", "xhigh", "max"}:
                raise ValueError("unsupported effort")
        if "sandbox" in raw:
            if task["sandbox"] not in {"read-only", "workspace-write"}:
                raise ValueError("unsupported sandbox")
        if "workdir" in raw:
            _text(task["workdir"], "workdir")
            if not os.path.isabs(task["workdir"]):
                raise ValueError("workdir must be an absolute path")
        if "grants" in raw:
            if not isinstance(task["grants"], list) or any(
                not isinstance(g, str) or g not in {"ssh", "kerberos", "proxy"}
                for g in task["grants"]
            ):
                raise ValueError("grants must be a list of supported grant names")
        if not isinstance(task["base"], str) or not re.fullmatch(
            r"[0-9a-f]{40}(?:[0-9a-f]{24})?", task["base"]
        ):
            raise ValueError("base must be a full lowercase commit id")
        for key in ("objective", "scope"):
            _text(task[key], key)
        if "candidate" in task and (
            not isinstance(task["candidate"], str)
            or not re.fullmatch(r"[0-9a-f]{40}", task["candidate"])
        ):
            raise ValueError("candidate must be a full lowercase 40-digit commit id")
        if type(task["priority"]) is not int or task["priority"] < 0:
            raise ValueError("priority must be a nonnegative integer")
        deps = task["depends"]
        if not isinstance(deps, list):
            raise ValueError("depends must be a list")
        for dep in deps:
            validate_identifier(dep, "dependency")
        if len(set(deps)) != len(deps):
            raise ValueError("duplicate dependency")
        edges[task["id"]] = deps
        _rules(task)
        tasks.append(task)
    if any(dep not in edges for deps in edges.values() for dep in deps):
        raise ValueError("unknown task dependency")
    try:
        TopologicalSorter(edges).prepare()
    except CycleError:
        raise ValueError("cyclic task dependencies") from None
    return tasks


class CheckerIdentityError(ValueError):
    """An operator must restore the reviewed checker before proceeding."""


def _script(argv: list[str]) -> str | None:
    """Locate ordinary script invocations without treating data operands as files."""
    program = Path(argv[0]).resolve(strict=True).name
    python = re.fullmatch(r"(?:python|pypy)[0-9.]*[td]?", program)
    shell = program in {"sh", "bash", "dash", "zsh", "ksh"}
    if not python and not shell and program not in {"node", "ruby", "perl"}:
        return None
    args = iter(argv[1:])
    for arg in args:
        if arg == "--":
            return next(args, None)
        if arg == "-" or arg in {"-e", "--eval"} and not shell:
            return None
        if python and arg in {"-W", "-X", "--check-hash-based-pycs"}:
            next(args, None)
        elif not arg.startswith("-"):
            return arg
        elif (python and re.match(r"^-[bBdEhiIOPqRsSuvVx]*[cm]", arg)) or (
            shell and re.fullmatch("-[a-zA-Z]*[cs][a-zA-Z]*", arg)
        ):
            # Inline commands live in the plan. Declare any indirect inputs.
            return None
    return None


def _file_identity(path: str) -> dict[str, str]:
    resolved = Path(path).resolve(strict=True)
    fd = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("expected regular checker file")
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        after = os.fstat(fd)
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("checker changed while reading")
    return {"resolved": str(resolved), "sha256": digest.hexdigest()}


def _identity(rule: dict) -> dict[str, dict[str, str]]:
    argv = rule["argv"]
    try:
        if not os.access(argv[0], os.X_OK):
            raise ValueError("checker must be executable")
        paths = [argv[0], *rule.get("files", [])]
        script = _script(argv)
        if script is not None:
            if not os.path.isabs(script):
                raise ValueError("checker script must be absolute")
            paths.append(script)
        return {path: _file_identity(path) for path in dict.fromkeys(paths)}
    except (OSError, RuntimeError, ValueError):
        raise CheckerIdentityError("checker identity unavailable or invalid") from None


def pin_checkers(task: dict) -> None:
    """Freeze reviewed files once, before creating a mission."""
    for rule in task["checks"] + task["evaluators"]:
        rule["identity"] = _identity(rule)


def require_pinned(task: dict) -> None:
    if not task["checks"] or any(
        not rule.get("identity") for rule in task["checks"] + task["evaluators"]
    ):
        raise CheckerIdentityError(
            "unpinned legacy task, initialize a reviewed plan in a new ledger"
        )


def _verify_rule(rule: dict) -> None:
    if rule["identity"] != _identity(rule):
        raise CheckerIdentityError("checker identity changed")


def verify_checker_identity(task: dict) -> None:
    """Check the stored rule identities of a digest-verified mission task."""
    require_pinned(task)
    for rule in task["checks"] + task["evaluators"]:
        _verify_rule(rule)


def _invoke(argv: list[str], request: bytes, timeout: int) -> dict:
    with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryFile() as output:
        with subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=subprocess.DEVNULL,
            env={"HOME": cwd, "TMPDIR": cwd, "PATH": os.defpath},
            start_new_session=True,
        ) as process:
            try:
                process.communicate(request, timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                raise
            if process.returncode:
                raise ValueError("checker failed")
        output.seek(0)
        data = output.read(_REPORT_LIMIT + 1)
        if len(data) > _REPORT_LIMIT:
            raise ValueError("oversized report")
        return unpack(data)


def _judge(rule: dict, request: bytes, timeout: int) -> dict:
    row = {"id": rule["id"], "state": "check_error"}
    try:
        if "identity" in rule:
            _verify_rule(rule)
        report = _invoke(rule["argv"], request, timeout)
        if "identity" in rule:
            _verify_rule(rule)
        metric = "score" if "minimum" in rule else "pass"
        _fields(report, "report", {metric, "evidence"})
        _text(report["evidence"], "evidence")
        if metric == "score":
            score = _score(report["score"], "score")
            row.update(score=score, minimum=rule["minimum"])
            passed = score >= rule["minimum"]
        else:
            passed = report["pass"]
            if not isinstance(passed, bool):
                raise ValueError("expected boolean pass")
    except subprocess.TimeoutExpired:
        return {**row, "evidence": "checker timed out"}
    except CheckerIdentityError as exc:
        return {**row, "evidence": str(exc)}
    except (ValueError, OSError, OverflowError):
        return {**row, "evidence": "checker failed or produced an invalid report"}
    return {
        **row,
        "state": "accepted" if passed else "rejected",
        "evidence": report["evidence"],
    }


def assess(task: dict, artifact: bytes, inputs: dict[str, bytes], timeout: int) -> dict:
    """Judge a validated task. Every rule must pass. Errors take precedence."""
    try:
        result = unpack(artifact)
    except ValueError:
        return {"state": "rejected", "checks": []}
    if timeout <= 0 or not task["checks"] or inputs.keys() != set(task["depends"]):
        return {"state": "check_error", "checks": []}
    try:
        deps = {name: unpack(data) for name, data in inputs.items()}
        request = json.dumps(
            {"task": task["id"], "artifact": result, "inputs": deps}, allow_nan=False
        ).encode()
    except (ValueError, RecursionError):
        return {"state": "check_error", "checks": []}
    rows = [
        _judge(rule, request, timeout) for rule in task["checks"] + task["evaluators"]
    ]
    outcomes = {row["state"] for row in rows}
    if "check_error" in outcomes:
        state = "check_error"
    elif "rejected" in outcomes:
        state = "rejected"
    else:
        state = "accepted"
    return {"state": state, "checks": rows}
