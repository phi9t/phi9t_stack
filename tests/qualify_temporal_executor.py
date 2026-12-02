"""Opt-in crash qualification with a real loopback Temporal server."""

import fcntl
import json
import os
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/phi9t-execute/scripts"
FAKE_CODEX = """import json, os, sys
from pathlib import Path

root = Path(sys.argv[0]).parent
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    if method == "initialize":
        result = {}
    elif method == "thread/start":
        with (root / "launches").open("a") as log:
            print("thread", file=log)
        if (root / "lose-thread").exists():
            raise SystemExit(0)
        result = {"thread": {"id": str(os.getpid())}}
    elif method == "turn/start":
        task = request["params"]["input"][0]["text"]
        with (root / "launches").open("a") as log:
            print(task, file=log)
        (root / task).write_text("bad" if (root / "corrupt").exists() else task)
        result = {"turn": {"id": "turn", "status": "completed"}}
    else:
        raise RuntimeError(method)
    print(json.dumps({"id": request["id"], "result": result}), flush=True)
"""
VERIFIER = """import sys, time
from pathlib import Path

task = sys.argv[1]
if task == "a" and Path("hold-verifier").exists():
    Path("verifier-entered").touch()
    while Path("hold-verifier").exists():
        time.sleep(0.02)
assert Path(task).read_bytes() == task.encode()
"""


def wait_for(check, timeout=60):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {check.__name__}")


@contextmanager
def foreground(argv, log):
    with log.open("w") as output:
        process = subprocess.Popen(
            argv, stdout=output, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            yield process
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=10)


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return str(sock.getsockname()[1])


class Trial:
    def __init__(self, root, port_number):
        self.root = root
        root.mkdir()
        self.db = root / "mission.db"
        fake = root / "codex"
        fake.write_text("#!/usr/bin/env python3\n" + FAKE_CODEX)
        fake.chmod(0o700)
        verifier = root / "verify.py"
        verifier.write_text(VERIFIER)
        self.manual = [
            sys.executable,
            str(SCRIPTS / "executor.py"),
            "--db",
            str(self.db),
            "--codex",
            str(fake),
        ]
        self.temporal = [
            "uv",
            "run",
            "--offline",
            "--locked",
            "--script",
            str(SCRIPTS / "temporal_executor.py"),
            "--db",
            str(self.db),
            "--port",
            port_number,
            "--codex",
            str(fake),
            "--timeout",
            "3",
        ]
        plan = root / "plan.json"
        plan.write_text(
            json.dumps(
                {
                    "tasks": [
                        {
                            "id": task,
                            "role": "worker",
                            "cwd": str(root),
                            "prompt": task,
                            "sandbox": "workspace-write",
                            "verify": [sys.executable, str(verifier), task],
                            "depends": dependencies,
                        }
                        for task, dependencies in (("b", ["a"]), ("a", []))
                    ]
                }
            )
        )
        self.call(self.manual, "init", str(plan))

    def call(self, argv, *args, code=0):
        result = subprocess.run(
            [*argv, *args], text=True, capture_output=True, timeout=24
        )
        assert result.returncode == code, result
        return json.loads(result.stdout)

    @contextmanager
    def worker(self, log):
        with foreground([*self.temporal, "worker"], self.root / log):
            yield

        def stopped():
            with (self.root / "mission.db.worker.lock").open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
                return True

        wait_for(stopped, timeout=5)

    def states(self):
        return [
            (attempt["task"], attempt["state"])
            for attempt in self.call(self.manual, "status")["attempts"]
        ]

    def launches(self):
        return (self.root / "launches").read_text().splitlines()

    def blocked(self, reason):
        status = self.call(self.temporal, "progress")
        return status["task"] == "a" and status["blocked"] == reason


def history(address, run):
    result = subprocess.check_output(
        [
            *address,
            "-o",
            "json",
            "workflow",
            "show",
            "--workflow-id",
            run["workflow_id"],
            "--run-id",
            run["run_id"],
        ],
        timeout=10,
    )
    return json.loads(result)


def activity_results(record):
    return [
        event
        for event in record["events"]
        if event["eventType"] == "EVENT_TYPE_ACTIVITY_TASK_COMPLETED"
    ]


def check(root):
    port_number = port()
    address = ["temporal", "--address", f"127.0.0.1:{port_number}"]
    serve = [
        "temporal",
        "--disable-config-env",
        "--disable-config-file",
        "server",
        "start-dev",
        "--ip",
        "127.0.0.1",
        "--port",
        port_number,
        "--headless",
        "--db-filename",
        str(root / "temporal.sqlite"),
        "--sqlite-pragma",
        "journal_mode=WAL",
        "--sqlite-pragma",
        "synchronous=FULL",
    ]

    def healthy():
        return (
            subprocess.run(
                [*address, "--command-timeout", "2s", "operator", "cluster", "health"],
                capture_output=True,
                timeout=6,
            ).returncode
            == 0
        )

    trial = Trial(root / "recovery", port_number)
    gate = trial.root / "hold-verifier"
    gate.touch()
    with ExitStack() as stack:
        server = stack.enter_context(foreground(serve, root / "server-first.log"))
        wait_for(healthy)
        run = trial.call(trial.temporal, "start")
        stack.enter_context(trial.worker("worker-first.log"))
        wait_for(lambda: (trial.root / "verifier-entered").exists())
        assert trial.states() == [("a", "verifying")]
        duplicate = trial.call(trial.temporal, "worker", code=2)
        assert "active Temporal worker" in duplicate["refused"]
        refused = trial.call(trial.manual, "reconcile", "1", code=2)
        assert "active Temporal worker" in refused["refused"]
        os.kill(server.pid, signal.SIGSTOP)
        wait_for(
            lambda: (
                "T"
                in subprocess.check_output(
                    ["ps", "-o", "state=", "-p", str(server.pid)], text=True
                )
            ),
            timeout=2,
        )
        gate.unlink()
        wait_for(lambda: trial.states() == [("a", "accepted")])
        assert trial.launches() == ["thread", "a"]
    with foreground(serve, root / "server-second.log"):
        wait_for(healthy)
        resumed = trial.call(trial.temporal, "start")
        assert resumed["run_id"] == run["run_id"]
        assert activity_results(history(address, run)) == []
        with trial.worker("worker-second.log"):
            wait_for(
                lambda: trial.call(trial.temporal, "status")["status"] == "COMPLETED"
            )
            assert trial.states() == [("a", "accepted"), ("b", "accepted")]
            assert trial.launches() == ["thread", "a", "thread", "b"]
        record = history(address, run)
        assert len(activity_results(record)) == 2
        attempts = [
            event["activityTaskStartedEventAttributes"]["attempt"]
            for event in record["events"]
            if event["eventType"] == "EVENT_TYPE_ACTIVITY_TASK_STARTED"
        ]
        assert attempts == [2, 1]
        (root / "history.json").write_text(json.dumps(record, indent=2))
        print(
            "PASS crash after acceptance before reply, same workflow run, two launches"
        )

        for marker, reason, expected in (
            ("lose-thread", "dispatching", ["thread"]),
            ("corrupt", "rejected", ["thread", "a"]),
        ):
            trial = Trial(root / marker, port_number)
            (trial.root / marker).touch()
            blocked_run = trial.call(trial.temporal, "start")
            with trial.worker("worker.log"):
                wait_for(lambda: trial.blocked(reason))
                trial.call(trial.temporal, "resume")
                wait_for(
                    lambda: len(activity_results(history(address, blocked_run))) == 2
                )
                wait_for(lambda: trial.blocked(reason))
                assert trial.launches() == expected
                assert trial.states() == [("a", reason)]
                assert trial.call(trial.manual, "ready") == []
            if marker == "lose-thread":
                trial.call(trial.manual, "reconcile", "1", code=2)
                trial.call(trial.manual, "dispatch", "a", "--retry", code=2)
            else:
                (trial.root / marker).unlink()
                trial.call(trial.manual, "dispatch", "a", "--retry")
                with trial.worker("worker-retry.log"):
                    trial.call(trial.temporal, "resume")
                    wait_for(
                        lambda: (
                            trial.call(trial.temporal, "status")["status"]
                            == "COMPLETED"
                        )
                    )
                    assert trial.states() == [
                        ("a", "rejected"),
                        ("a", "accepted"),
                        ("b", "accepted"),
                    ]
            print(f"PASS {marker}, resume did not relaunch, dependent held")

    fresh = [
        str(root / "empty.sqlite") if arg == str(root / "temporal.sqlite") else arg
        for arg in serve
    ]
    with foreground(fresh, root / "server-fresh.log"):
        wait_for(healthy)
        trial.call(trial.temporal, "start", code=2)
    print("PASS a bound run refuses to start against an empty Temporal store")


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve()
    target.mkdir(mode=0o700)
    check(target)
