# /// script
# requires-python = ">=3.11"
# dependencies = ["temporalio==1.37.0"]
# ///
"""Run an approved Codex task graph with the local Temporal service."""

import argparse
import asyncio
import json
import math
import signal
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import executor
from temporal_mission import Mission
from temporalio import activity
from temporalio.client import Client, WorkflowExecutionStatus
from temporalio.common import WorkflowIDConflictPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import WorkflowAlreadyStartedError
from temporalio.service import RPCError
from temporalio.worker import Worker

RPC_TIMEOUT = timedelta(seconds=10)


def binding(db: sqlite3.Connection, endpoint: str, create: bool) -> sqlite3.Row:
    if create:
        db.execute(
            "CREATE TABLE IF NOT EXISTS temporal_mission ("
            "singleton INTEGER PRIMARY KEY CHECK (singleton=1), "
            "id TEXT NOT NULL, endpoint TEXT NOT NULL, run_id TEXT)"
        )
        db.execute(
            "INSERT OR IGNORE INTO temporal_mission VALUES (1, ?, ?, NULL)",
            (f"phi9t-{uuid4()}", endpoint),
        )
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='temporal_mission'"
    ).fetchone()
    row = (
        db.execute("SELECT * FROM temporal_mission WHERE singleton=1").fetchone()
        if exists
        else None
    )
    if row is None:
        raise executor.Refusal("run start first to bind the workflow run")
    if row["endpoint"] != endpoint:
        raise executor.Refusal("use the Temporal endpoint bound to this mission")
    return row


def ordered_tasks(db: sqlite3.Connection) -> list[str]:
    remaining = {row["id"]: set() for row in db.execute("SELECT id FROM task")}
    for row in db.execute("SELECT task, prerequisite FROM dependency"):
        remaining[row["task"]].add(row["prerequisite"])
    return executor.task_order(remaining)


class MissionActivity:
    def __init__(self, ledger: Path, mission: sqlite3.Row, codex: str):
        self.ledger = ledger
        self.id = mission["id"]
        self.run_id = mission["run_id"]
        self.server = [codex, "app-server", "--listen", "stdio://"]

    @activity.defn(name="phi9t-advance-v1")
    def advance(self, task: str, timeout: float) -> str:
        info = activity.info()
        if (info.workflow_id, info.workflow_run_id) != (self.id, self.run_id):
            raise executor.Refusal("activity does not belong to the bound mission run")
        with closing(executor.connect(self.ledger)) as db:
            attempt = executor.latest(db, task)
            if attempt is None:
                try:
                    executor.dispatch(db, task, False, self.server, timeout)
                except (executor.Refusal, OSError):
                    # The ledger may contain an uncertain effect. Read it before
                    # deciding whether the activity can make any further progress.
                    if executor.latest(db, task) is None:
                        raise
                attempt = executor.latest(db, task)
            if attempt["state"] == "completed":
                return executor.verify(db, attempt["id"], timeout)
            return attempt["state"]


async def serve_worker(args: argparse.Namespace, client: Client, mission: sqlite3.Row):
    bound = MissionActivity(args.db, mission, args.codex)
    with (
        executor.ledger_lock(args.db, exclusive=True),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        worker = Worker(
            client,
            task_queue=mission["id"],
            workflows=[Mission],
            activities=[bound.advance],
            activity_executor=pool,
            max_concurrent_activities=1,
        )
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, stop.set)
        async with worker:
            await stop.wait()


async def run(args: argparse.Namespace, db: sqlite3.Connection):
    tasks = ordered_tasks(db)
    endpoint = f"127.0.0.1:{args.port}"
    mission = binding(db, endpoint, create=args.command == "start")
    client = await asyncio.wait_for(
        Client.connect(endpoint), RPC_TIMEOUT.total_seconds()
    )
    identity = mission["id"]
    run_id = mission["run_id"]

    if args.command == "start" and run_id is None:
        try:
            handle = await client.start_workflow(
                Mission.run,
                args=[tasks, args.timeout],
                id=identity,
                task_queue=identity,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING,
                rpc_timeout=RPC_TIMEOUT,
            )
        except WorkflowAlreadyStartedError:
            handle = client.get_workflow_handle(identity)
        description = await handle.describe(rpc_timeout=RPC_TIMEOUT)
        run_id = description.run_id
        db.execute(
            "UPDATE temporal_mission SET run_id=? WHERE singleton=1 AND run_id IS NULL",
            (run_id,),
        )
        if binding(db, endpoint, create=False)["run_id"] != run_id:
            raise executor.Refusal("a different run is already bound to this ledger")

    if run_id is None:
        raise executor.Refusal("run start first to bind the workflow run")
    handle = client.get_workflow_handle(identity, run_id=run_id)
    description = await handle.describe(rpc_timeout=RPC_TIMEOUT)
    if args.command == "worker":
        if description.status != WorkflowExecutionStatus.RUNNING:
            raise executor.Refusal("only an open mission run can start a worker")
        await serve_worker(args, client, mission)
        return None
    if args.command == "resume":
        await handle.signal(Mission.resume, rpc_timeout=RPC_TIMEOUT)
    result = {
        "workflow_id": identity,
        "run_id": run_id,
        "status": description.status.name,
    }
    if args.command == "status":
        result["tasks"] = {
            task: attempt["state"]
            if (attempt := executor.latest(db, task))
            else "pending"
            for task in tasks
        }
    if args.command == "progress":
        result.update(await handle.query(Mission.progress, rpc_timeout=RPC_TIMEOUT))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--codex", default="codex")
    parser.add_argument(
        "--timeout",
        type=float,
        default=60,
        help="seconds per operation, recorded by start",
    )
    parser.add_argument(
        "command", choices=("start", "worker", "status", "progress", "resume")
    )
    args = parser.parse_args()
    if (
        not 0 < args.port <= 65535
        or not math.isfinite(args.timeout)
        or not 0 < args.timeout <= 3600
    ):
        parser.error("expected a TCP port and a positive timeout up to 3600 seconds")
    try:
        args.db = args.db.resolve(strict=True)
        with closing(executor.connect(args.db)) as db:
            result = asyncio.run(run(args, db))
        if result is not None:
            print(json.dumps(result))
    except (executor.Refusal, OSError, sqlite3.Error, RPCError, TimeoutError) as exc:
        print(json.dumps({"refused": str(exc) or type(exc).__name__}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
