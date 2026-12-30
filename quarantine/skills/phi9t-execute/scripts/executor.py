"""Small, explicit Codex task controller; no agent session owns the ledger."""

import argparse
import fcntl
import json
import queue
import sqlite3
import subprocess
import threading
import time
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path


class Refusal(Exception):
    pass


class AppServer:
    def __init__(self, argv, timeout):
        self.argv = argv
        self.timeout = timeout
        self.events = queue.Queue()
        self.seq = 0
        self.completions = {}

    def __enter__(self):
        self.p = subprocess.Popen(
            self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        threading.Thread(target=self.read, daemon=True).start()
        try:
            self.rpc(
                "initialize",
                {"clientInfo": {"name": "phi9t-execute", "version": "0.1.0"}},
            )
            self.send({"method": "initialized"})
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        if self.p.stdin:
            self.p.stdin.close()
        try:
            self.p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.p.terminate()
            try:
                self.p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        if self.p.stdout:
            self.p.stdout.close()

    def read(self):
        try:
            for line in self.p.stdout:
                self.events.put(json.loads(line))
        except (OSError, ValueError) as exc:
            self.events.put(exc)
        finally:
            self.events.put(None)

    def send(self, message):
        self.p.stdin.write(json.dumps(message) + "\n")
        self.p.stdin.flush()

    def receive(self, deadline):
        try:
            msg = self.events.get(timeout=max(0, deadline - time.monotonic()))
        except queue.Empty as exc:
            raise Refusal("app-server response uncertain: timed out") from exc
        if msg is None or isinstance(msg, Exception):
            raise Refusal("app-server response uncertain: stream closed")
        if "method" in msg and "id" in msg:
            # Do not grant server-originated approvals or interactive requests.
            self.send(
                {
                    "id": msg["id"],
                    "error": {
                        "code": -32601,
                        "message": "interactive request not supported",
                    },
                }
            )
        return msg

    def rpc(self, method, params):
        self.seq += 1
        seq = self.seq
        self.send({"id": seq, "method": method, "params": params})
        deadline = time.monotonic() + self.timeout
        while True:
            msg = self.receive(deadline)
            if msg.get("method") == "turn/completed":
                completion = msg["params"]
                self.completions[(completion["threadId"], completion["turn"]["id"])] = (
                    completion["turn"]
                )
            if msg.get("id") == seq and "method" not in msg:
                if "error" in msg:
                    raise Refusal(f"{method}: {msg['error']}")
                return msg["result"]

    def wait(self, thread_id, turn_id):
        key = (thread_id, turn_id)
        if key in self.completions:
            return self.completions.pop(key)
        deadline = time.monotonic() + self.timeout
        while True:
            msg = self.receive(deadline)
            if msg.get("method") == "turn/completed":
                params = msg["params"]
                if params["threadId"] == thread_id and params["turn"]["id"] == turn_id:
                    return params["turn"]


SCHEMA = """
CREATE TABLE task (
 id TEXT PRIMARY KEY, spec TEXT NOT NULL
);
CREATE TABLE dependency (
 task TEXT REFERENCES task(id), prerequisite TEXT REFERENCES task(id),
 PRIMARY KEY(task, prerequisite)
);
CREATE TABLE attempt (
 id INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES task(id),
 state TEXT NOT NULL CHECK(state IN ('dispatching','running','completed','failed',
 'interrupted','verifying','accepted','rejected')),
 thread_id TEXT UNIQUE, turn_id TEXT, receipt TEXT
);
CREATE UNIQUE INDEX one_active ON attempt(task)
 WHERE state IN ('dispatching','running','completed','verifying','accepted');
CREATE TABLE event (
 id INTEGER PRIMARY KEY, attempt INTEGER REFERENCES attempt(id),
 kind TEXT NOT NULL, data TEXT NOT NULL
);
"""


def connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


@contextmanager
def ledger_lock(path, exclusive):
    path = path.resolve()
    lock_path = path.with_name(path.name + ".worker.lock")
    with lock_path.open("a") as lock:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refusal(
                "ledger has an active Temporal worker or manual operation"
            ) from exc
        yield


def event(db, attempt, kind, data):
    db.execute(
        "INSERT INTO event(attempt,kind,data) VALUES(?,?,?)",
        (attempt, kind, json.dumps(data)),
    )


def task_order(dependencies):
    remaining = dict(dependencies)
    order = []
    while remaining:
        roots = {task for task, prerequisites in remaining.items() if not prerequisites}
        if not roots:
            raise Refusal("cyclic task graph")
        order.extend(sorted(roots))
        remaining = {
            task: prerequisites - roots
            for task, prerequisites in remaining.items()
            if task not in roots
        }
    return order


def initialize(db, plan):
    tasks = plan["tasks"]
    ids = {t["id"] for t in tasks}
    if not tasks or len(ids) != len(tasks):
        raise Refusal("empty plan or duplicate task")
    deps = {}
    for task in tasks:
        if not isinstance(task["id"], str) or not task["id"]:
            raise Refusal("invalid task identity")
        if task["role"] not in ("planner", "executor", "worker", "scout"):
            raise Refusal("unknown role")
        if task["sandbox"] not in ("read-only", "workspace-write"):
            raise Refusal("unsupported sandbox")
        if (
            task["role"] in ("planner", "executor", "scout")
            and task["sandbox"] != "read-only"
        ):
            raise Refusal(
                "planning, decomposition and scouts are read-only in this trial"
            )
        if not Path(task["cwd"]).is_absolute() or not Path(task["cwd"]).is_dir():
            raise Refusal("task cwd must be an existing absolute directory")
        if not isinstance(task["prompt"], str) or not task["prompt"]:
            raise Refusal("missing task prompt")
        verifier = task["verify"]
        if (
            not isinstance(verifier, list)
            or not verifier
            or not all(isinstance(x, str) and x for x in verifier)
        ):
            raise Refusal("explicit verifier argv required")
        deps[task["id"]] = set(task.get("depends", []))
        if not deps[task["id"]] <= ids:
            raise Refusal("unknown dependency")
    task_order(deps)
    db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
    try:
        db.executemany(
            "INSERT INTO task VALUES (?,?)", [(t["id"], json.dumps(t)) for t in tasks]
        )
        db.executemany(
            "INSERT INTO dependency VALUES (?,?)",
            [(k, v) for k, vs in deps.items() for v in sorted(vs)],
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise


def latest(db, task):
    return db.execute(
        "SELECT * FROM attempt WHERE task=? ORDER BY id DESC LIMIT 1", (task,)
    ).fetchone()


def ready(db, task, retry=False):
    a = latest(db, task)
    if a and not (retry and a["state"] in ("failed", "interrupted", "rejected")):
        return False
    return not db.execute(
        "SELECT 1 FROM dependency d WHERE d.task=? AND NOT EXISTS "
        "(SELECT 1 FROM attempt a WHERE a.task=d.prerequisite AND a.state='accepted')",
        (task,),
    ).fetchone()


def claim(db, task, retry):
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT spec FROM task WHERE id=?", (task,)).fetchone()
        if row is None or not ready(db, task, retry):
            raise Refusal(
                "task not ready; dependencies, existing attempt, or explicit retry required"
            )
        aid = db.execute(
            "INSERT INTO attempt(task,state) VALUES(?,'dispatching')", (task,)
        ).lastrowid
        event(db, aid, "claimed", {"task": task})
        db.commit()
        return aid, json.loads(row["spec"])
    except BaseException:
        db.rollback()
        raise


def transition(db, aid, states, new, fields=None):
    fields = fields or {}
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT * FROM attempt WHERE id=?", (aid,)).fetchone()
        if row is None or row["state"] not in states:
            raise Refusal("stale or invalid attempt transition")
        # Keys come only from internal call sites.
        cols = {"state": new, **fields}
        db.execute(
            "UPDATE attempt SET " + ",".join(k + "=?" for k in cols) + " WHERE id=?",
            (*cols.values(), aid),
        )
        event(db, aid, new, cols)
        db.commit()
    except BaseException:
        db.rollback()
        raise


def terminal(db, aid, turn, allowed):
    status = turn["status"]
    mapping = {
        "completed": "completed",
        "failed": "failed",
        "interrupted": "interrupted",
    }
    if status not in mapping:
        raise Refusal(f"turn not terminal: {status}")
    transition(
        db,
        aid,
        allowed,
        mapping[status],
        {
            "turn_id": turn["id"],
            "receipt": json.dumps({"turn_status": status, "error": turn.get("error")}),
        },
    )


def dispatch(db, task, retry, server, timeout):
    aid, spec = claim(db, task, retry)
    with AppServer(server, timeout) as app:
        params = {
            "cwd": spec["cwd"],
            "approvalPolicy": "never",
            "sandbox": spec["sandbox"],
            "ephemeral": False,
        }
        if spec.get("model"):
            params["model"] = spec["model"]
        result = app.rpc("thread/start", params)
        tid = result["thread"]["id"]
        transition(db, aid, ("dispatching",), "dispatching", {"thread_id": tid})
        result = app.rpc(
            "turn/start",
            {
                "threadId": tid,
                "input": [
                    {"type": "text", "text": spec["prompt"], "text_elements": []}
                ],
            },
        )
        turn = result["turn"]
        transition(db, aid, ("dispatching",), "running", {"turn_id": turn["id"]})
        if turn["status"] != "inProgress":
            terminal(db, aid, turn, ("running",))
        else:
            terminal(db, aid, app.wait(tid, turn["id"]), ("running",))
    return aid


def reconcile(db, aid, server, timeout):
    a = db.execute("SELECT * FROM attempt WHERE id=?", (aid,)).fetchone()
    if a is None or a["state"] not in ("dispatching", "running"):
        raise Refusal("only uncertain or running attempts can be reconciled")
    if not a["thread_id"]:
        raise Refusal(
            "thread creation outcome uncertain; operator reconciliation required"
        )
    with AppServer(server, timeout) as app:
        result = app.rpc(
            "thread/read", {"threadId": a["thread_id"], "includeTurns": True}
        )
    turns = result["thread"]["turns"]
    if len(turns) != 1 or (a["turn_id"] and turns[0]["id"] != a["turn_id"]):
        raise Refusal("turn identity uncertain; no redispatch")
    terminal(db, aid, turns[0], ("dispatching", "running"))


def verify(db, aid, timeout):
    a = db.execute(
        "SELECT attempt.*,task.spec FROM attempt JOIN task ON task.id=attempt.task WHERE attempt.id=?",
        (aid,),
    ).fetchone()
    if a is None or a["state"] != "completed":
        raise Refusal("only a completed turn may enter independent verification")
    spec = json.loads(a["spec"])
    transition(db, aid, ("completed",), "verifying")
    try:
        result = subprocess.run(
            spec["verify"],
            cwd=spec["cwd"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        receipt = {
            "argv": spec["verify"],
            "cwd": spec["cwd"],
            "exit_code": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
        state = "accepted" if result.returncode == 0 else "rejected"
    except (OSError, subprocess.TimeoutExpired) as exc:
        receipt = {"argv": spec["verify"], "error": str(exc)}
        state = "rejected"
    transition(db, aid, ("verifying",), state, {"receipt": json.dumps(receipt)})
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--codex", default="codex", help="Codex executable")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init").add_argument("plan", type=Path)
    sub.add_parser("ready")
    sub.add_parser("status")
    d = sub.add_parser("dispatch")
    d.add_argument("task")
    d.add_argument("--retry", action="store_true")
    sub.add_parser("reconcile").add_argument("attempt", type=int)
    sub.add_parser("verify").add_argument("attempt", type=int)
    args = parser.parse_args()
    server = [args.codex, "app-server", "--listen", "stdio://"]
    try:
        if args.command != "init" and not args.db.is_file():
            raise Refusal("ledger does not exist")
        lock = (
            ledger_lock(args.db, exclusive=False)
            if args.command in ("dispatch", "reconcile", "verify")
            else nullcontext()
        )
        with lock, closing(connect(args.db)) as db:
            if args.command == "init":
                initialize(db, json.loads(args.plan.read_text()))
                result = {"initialized": True}
            elif args.command == "ready":
                result = [
                    r["id"]
                    for r in db.execute("SELECT id FROM task ORDER BY id")
                    if ready(db, r["id"])
                ]
            elif args.command == "status":
                result = {
                    "tasks": [
                        dict(r) for r in db.execute("SELECT * FROM task ORDER BY id")
                    ],
                    "attempts": [
                        dict(r) for r in db.execute("SELECT * FROM attempt ORDER BY id")
                    ],
                    "events": [
                        dict(r) for r in db.execute("SELECT * FROM event ORDER BY id")
                    ],
                }
            elif args.command == "dispatch":
                aid = dispatch(db, args.task, args.retry, server, args.timeout)
                result = dict(
                    db.execute("SELECT * FROM attempt WHERE id=?", (aid,)).fetchone()
                )
            elif args.command == "reconcile":
                reconcile(db, args.attempt, server, args.timeout)
                result = dict(
                    db.execute(
                        "SELECT * FROM attempt WHERE id=?", (args.attempt,)
                    ).fetchone()
                )
            else:
                result = {"state": verify(db, args.attempt, args.timeout)}
        print(json.dumps(result))
        if isinstance(result, dict) and result.get("state") in (
            "failed",
            "interrupted",
            "rejected",
        ):
            return 1
        return 0
    except (Refusal, OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"refused": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
