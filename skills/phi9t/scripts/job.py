#!/usr/bin/env python3
"""Run long work in the background with a receipt, and wait on it in one call.

    job run <id> [--deadline 30m] [--cwd DIR] [--replace] -- <argv...>
    job wait <id>... [--timeout 10m] [--tail 40]
    job status [<id>...]
    job log <id> [--since CURSOR] [--max-bytes N]
    job cancel <id> [--grace 5s]

A detached supervisor owns each job and writes <JOB_HOME>/<id>/receipt.json.
No process listing is used. POSIX, Python 3.9+, stdlib only.
"""

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

TERMINAL = {"exited", "failed", "killed", "timeout", "lost"}
JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
UNITS = {"": 1, "s": 1, "m": 60, "h": 3600}
POLL = 0.1


def home() -> Path:
    configured = os.environ.get("PHI9T_JOB_HOME")
    if configured:
        return Path(configured)
    return Path(tempfile.gettempdir()) / f"phi9t-jobs-{os.getuid()}"


def duration(text: str) -> float:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([smh]?)", text)
    if match is None:
        raise argparse.ArgumentTypeError(
            f"invalid duration {text!r}; use 90s, 5m or 2h"
        )
    return float(match.group(1)) * UNITS[match.group(2)]


def job_id(text: str) -> str:
    if not JOB_ID.match(text):
        raise argparse.ArgumentTypeError(f"invalid job id {text!r}")
    return text


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def read(directory: Path) -> Optional[dict]:
    try:
        return json.loads((directory / "receipt.json").read_text())
    except FileNotFoundError:
        return None


def write(directory: Path, receipt: dict) -> None:
    fd, staged = tempfile.mkstemp(dir=directory, prefix=".receipt-")
    with os.fdopen(fd, "w") as file:
        json.dump(receipt, file, sort_keys=True)
        file.flush()
        os.fsync(file.fileno())
    os.replace(staged, directory / "receipt.json")


def alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def signal_group(pgid: Optional[int], number: int) -> bool:
    if not pgid:
        return False
    try:
        os.killpg(pgid, number)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return True


def refresh(directory: Path) -> Optional[dict]:
    """Return the receipt, recording `lost` when its supervisor vanished."""
    receipt = read(directory)
    if (
        receipt
        and receipt["state"] not in TERMINAL
        and receipt["supervisor_pid"] is not None
        and not alive(receipt["supervisor_pid"])
    ):
        receipt = read(directory) or receipt
        if receipt["state"] not in TERMINAL:
            receipt.update(state="lost", finished_at=now())
            write(directory, receipt)
    return receipt


def supervise(directory: Path) -> None:
    receipt = read(directory)
    assert receipt is not None
    receipt["supervisor_pid"] = os.getpid()
    write(directory, receipt)
    try:
        with open(directory / "log", "ab", buffering=0) as log:
            child = subprocess.Popen(
                receipt["argv"],
                cwd=receipt["cwd"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except OSError as error:
        receipt.update(
            state="failed", error=f"cannot start command: {error}", finished_at=now()
        )
        write(directory, receipt)
        return
    receipt.update(state="running", pid=child.pid, pgid=child.pid)
    write(directory, receipt)
    deadline = receipt["deadline_at_monotonic"]
    timed_out = False
    while child.poll() is None:
        if deadline and time.monotonic() >= deadline and not timed_out:
            timed_out = True
            signal_group(child.pid, signal.SIGTERM)
            grace_end = time.monotonic() + 5
            while child.poll() is None and time.monotonic() < grace_end:
                time.sleep(POLL)
            signal_group(child.pid, signal.SIGKILL)
        time.sleep(POLL)
    signal_group(child.pid, signal.SIGKILL)
    code = child.returncode
    cancelled = (directory / "cancel").exists()
    if timed_out:
        state = "timeout"
    elif cancelled or code < 0:
        state = "killed"
    else:
        state = "exited" if code == 0 else "failed"
    receipt.update(
        state=state,
        exit_code=code if code >= 0 else None,
        signal=-code if code < 0 else None,
        finished_at=now(),
        log_bytes=(directory / "log").stat().st_size,
    )
    write(directory, receipt)


def command_run(args) -> int:
    directory = home() / args.id
    existing = refresh(directory) if directory.exists() else None
    if existing and existing["state"] not in TERMINAL:
        print(json.dumps(existing, sort_keys=True))
        print(
            f"job {args.id}: attached to the running job; nothing started",
            file=sys.stderr,
        )
        return 0
    if directory.exists():
        if not args.replace:
            state = existing["state"] if existing else "unknown"
            print(
                f"job {args.id} already finished ({state}); pass --replace to rerun it",
                file=sys.stderr,
            )
            return 3
        shutil.rmtree(directory)
    if not args.argv:
        print("job run needs a command after --", file=sys.stderr)
        return 64
    directory.mkdir(parents=True, mode=0o700)
    receipt = {
        "id": args.id,
        "argv": args.argv,
        "cwd": str(Path(args.cwd or os.getcwd()).resolve()),
        "pid": None,
        "pgid": None,
        "supervisor_pid": None,
        "started_at": now(),
        "deadline_at": None,
        "deadline_at_monotonic": None,
        "state": "starting",
        "exit_code": None,
        "signal": None,
        "finished_at": None,
        "log": str(directory / "log"),
        "log_bytes": 0,
        "error": None,
    }
    if args.deadline:
        receipt["deadline_at"] = datetime.fromtimestamp(
            time.time() + args.deadline, timezone.utc
        ).isoformat(timespec="seconds")
        receipt["deadline_at_monotonic"] = time.monotonic() + args.deadline
    write(directory, receipt)
    supervisor = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "_supervise", str(directory)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    started = time.monotonic() + 10
    while time.monotonic() < started:
        finished = supervisor.poll() is not None
        current = read(directory)
        if current and current["state"] != "starting":
            print(json.dumps(current, sort_keys=True))
            return 0
        if finished:
            break
        time.sleep(POLL)
    print(f"job {args.id}: supervisor did not start the command", file=sys.stderr)
    return 1


def tail(path: Path, lines: int) -> str:
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return ""
    return b"\n".join(data.splitlines()[-lines:]).decode(errors="replace")


def command_wait(args) -> int:
    if args.tail < 0:
        print("--tail must be zero or more lines", file=sys.stderr)
        return 64
    directories = [home() / name for name in args.ids]
    missing = [d.name for d in directories if not d.exists()]
    if missing:
        print(f"unknown job(s): {', '.join(missing)}", file=sys.stderr)
        return 64
    end = time.monotonic() + args.timeout
    while True:
        receipts = [refresh(d) for d in directories]
        if all(r and r["state"] in TERMINAL for r in receipts):
            break
        if time.monotonic() >= end:
            for receipt in receipts:
                print(json.dumps(receipt, sort_keys=True))
            print(
                f"wait timed out after {args.timeout:g}s; the jobs keep running",
                file=sys.stderr,
            )
            return 124
        time.sleep(POLL)
    finished = [r for r in receipts if r]
    for directory, receipt in zip(directories, finished):
        print(json.dumps(receipt, sort_keys=True))
        if args.tail:
            print(tail(directory / "log", args.tail))
    return 0 if all(r["state"] == "exited" for r in finished) else 1


def command_status(args) -> int:
    root = home()
    names = (
        args.ids or sorted(p.name for p in root.iterdir())
        if root.exists()
        else args.ids
    )
    for name in names:
        receipt = refresh(root / name)
        if receipt is None:
            print(f"unknown job {name}", file=sys.stderr)
            return 64
        print(json.dumps(receipt, sort_keys=True))
    return 0


def command_log(args) -> int:
    path = home() / args.id / "log"
    if not path.exists():
        print(f"unknown job {args.id}", file=sys.stderr)
        return 64
    with open(path, "rb") as file:
        file.seek(args.since)
        data = file.read(args.max_bytes)
    sys.stdout.write(data.decode(errors="replace"))
    print(f"next cursor: {args.since + len(data)}", file=sys.stderr)
    return 0


def command_cancel(args) -> int:
    directory = home() / args.id
    receipt = refresh(directory) if directory.exists() else None
    if receipt is None:
        print(f"unknown job {args.id}", file=sys.stderr)
        return 64
    if receipt["state"] in TERMINAL:
        print(json.dumps(receipt, sort_keys=True))
        return 0
    (directory / "cancel").touch()
    pid, pgid = receipt["pid"], receipt["pgid"]
    delivered = signal_group(pgid, signal.SIGTERM)
    for number in (signal.SIGKILL, None):
        end = time.monotonic() + args.grace
        while time.monotonic() < end:
            receipt = refresh(directory)
            if receipt and receipt["state"] in TERMINAL:
                print(json.dumps(receipt, sort_keys=True))
                return 0
            time.sleep(POLL)
        if number is not None:
            delivered = signal_group(pgid, number) and delivered
    reason = "signals were denied" if not delivered else "it did not exit"
    print(
        f"job {args.id} is still running: {reason}; pid {pid} left as is",
        file=sys.stderr,
    )
    return 1


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="job", description=__doc__.splitlines()[0])
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("id", type=job_id)
    run.add_argument("--deadline", type=duration)
    run.add_argument("--cwd")
    run.add_argument("--replace", action="store_true")
    wait = commands.add_parser("wait")
    wait.add_argument("ids", nargs="+", type=job_id)
    wait.add_argument("--timeout", type=duration, default=600.0)
    wait.add_argument(
        "--tail", type=int, default=40, help="log lines per job (0 for receipts only)"
    )
    status = commands.add_parser("status")
    status.add_argument("ids", nargs="*", type=job_id)
    log = commands.add_parser("log")
    log.add_argument("id", type=job_id)
    log.add_argument("--since", type=int, default=0)
    log.add_argument("--max-bytes", type=int, default=65536)
    cancel = commands.add_parser("cancel")
    cancel.add_argument("id", type=job_id)
    cancel.add_argument("--grace", type=duration, default=5.0)
    return root


def main() -> int:
    if sys.argv[1:2] == ["_supervise"]:
        supervise(Path(sys.argv[2]))
        return 0
    argv = sys.argv[1:]
    command: list[str] = []
    if argv[:1] == ["run"] and "--" in argv:
        split = argv.index("--")
        argv, command = argv[:split], argv[split + 1 :]
    try:
        args = parser().parse_args(argv)
    except SystemExit as exit:
        return 64 if exit.code else 0
    args.argv = command
    return {
        "run": command_run,
        "wait": command_wait,
        "status": command_status,
        "log": command_log,
        "cancel": command_cancel,
    }[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
