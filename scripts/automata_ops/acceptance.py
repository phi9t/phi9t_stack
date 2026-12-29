"""Bind canonical local promotion to a trusted mission's decision."""

from __future__ import annotations

import json
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

from . import task_contract as contract
from . import tasks


def authorize(
    path: Path | None,
    task_id: str | None,
    runs: Path,
    repo: str,
    base: str,
    target: str,
) -> dict:
    """The caller holds the landing lock and resolves the full revisions."""
    if not path or not task_id:
        raise ValueError("land --apply requires --db and --task for accepted work")
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError("expected canonical ledger path")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_nlink != 1:
        raise ValueError("expected private ledger file")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        (mission,) = db.execute("SELECT * FROM mission")
        if (
            mission["runs"] != str(runs)
            or tasks.digest(mission["plan"].encode()) != mission["digest"]
        ):
            raise ValueError("mission or runs directory mismatch")
        (definition,) = (t for t in json.loads(mission["plan"]) if t["id"] == task_id)
        if (
            definition["repo"] != repo
            or definition.get("candidate") != target
            or (target != base and definition["base"] != base)
        ):
            raise ValueError("task does not bind this repository, base and candidate")
        row = db.execute(
            "SELECT * FROM attempt WHERE task=? ORDER BY number DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        if row is None or row["state"] != "accepted" or not row["run_id"]:
            raise ValueError("latest attempt must be accepted")
        _, refs = tasks.dependencies(db, definition)
        if tasks.encode(refs) != row["inputs"]:
            raise ValueError("accepted prerequisite mismatch")
        contract.verify_checker_identity(definition)
        artifact = row["artifact"]
        if (
            not artifact
            or tasks.digest(artifact) != row["sha256"]
            or contract.unpack(artifact).get("candidate") != target
        ):
            raise ValueError("accepted snapshot lacks the exact candidate")
        report = contract.unpack(row["report"].encode())
        rules = definition["checks"] + definition["evaluators"]
        if (
            not definition["checks"]
            or report["state"] != "accepted"
            or [item["id"] for item in report["checks"]] != [r["id"] for r in rules]
            or any(item["state"] != "accepted" for item in report["checks"])
        ):
            raise ValueError("incomplete acceptance report")
        run = row["run_id"]
        if Path(run).name != run or run in {".", ".."}:
            raise ValueError("invalid run id")
        receipt = contract.unpack(tasks.read_file(runs / run / "receipt.json"))
        if (
            tasks.digest(tasks.encode(receipt).encode()) != row["receipt_sha"]
            or receipt["schema"] != "automata.delegation/v1"
            or receipt["run_id"] != run
            or receipt["scope"] != row["scope"]
            or receipt["worker"] != definition["worker"]
            or receipt["verdict"] != "ok"
            or receipt["ok"] is not True
            or receipt["timed_out"]
            or receipt["exit_code"] != 0
        ):
            raise ValueError("invalid supervisor receipt")
        return dict(
            mission=mission["id"],
            plan_sha256=mission["digest"],
            task=task_id,
            attempt=row["number"],
            run_id=run,
            receipt_sha256=row["receipt_sha"],
            artifact_sha256=row["sha256"],
            base=definition["base"],
            candidate=target,
        )
