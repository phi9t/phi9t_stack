"""Bind canonical local promotion to a trusted mission's decision."""

from __future__ import annotations

import json
import sqlite3
import stat
import subprocess
from contextlib import closing
from pathlib import Path

from . import task_contract as contract
from . import tasks


def _verify_run_receipt(runs: Path, run: str, scope: str, agent: str | None) -> dict:
    if not isinstance(run, str) or Path(run).name != run or run in {".", ".."}:
        raise ValueError("invalid run id")
    rec = contract.unpack(tasks.read_file(runs / run / "receipt.json"))
    if (
        rec.get("schema") != "automata.delegation/v1"
        or rec.get("run_id") != run
        or rec.get("scope") != scope
        or rec.get("verdict") != "ok"
        or rec.get("ok") is not True
        or rec.get("timed_out")
        or rec.get("exit_code") != 0
        or (agent is not None and rec.get("worker") != agent)
    ):
        raise ValueError("invalid supervisor receipt")
    return rec


def _temporal_json(bin_path: Path, state: Path, *args: str) -> dict:
    proc = subprocess.run(
        [str(bin_path), "--state", str(state), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise ValueError(f"durable {args[0]} failed")
    return contract.unpack(proc.stdout.encode("utf-8"))


def authorize_durable(
    state_dir: Path | None,
    mission_id: str | None,
    temporal_bin: Path | None,
    runs: Path,
    repo: str,
    base: str,
    target: str,
) -> dict:
    """Authorize canonical local promotion from an embedded Temporal mission."""
    if not state_dir or not mission_id:
        raise ValueError("durable landing requires --durable-state and --mission")
    if temporal_bin is None or not temporal_bin.is_file():
        raise ValueError("automata-temporal binary unavailable")
    if not state_dir.is_absolute() or state_dir.resolve(strict=True) != state_dir:
        raise ValueError("expected canonical durable state directory")
    runs_root = runs.resolve(strict=True)
    if not state_dir.is_relative_to(runs_root):
        raise ValueError("durable state directory must reside under runs/")
    info = state_dir.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o077:
        raise ValueError("expected private 0700 durable state directory")
    ver = _temporal_json(temporal_bin, state_dir, "verify")
    if ver.get("verified") is not True or ver.get("workflow_store") != "sqlite":
        raise ValueError("durable workflow store is not verified sqlite")
    doc = _temporal_json(temporal_bin, state_dir, "inspect", mission_id)
    if doc.get("mission_id") != mission_id or doc.get("repo") != repo:
        raise ValueError("durable mission does not bind this repository")
    if target != base and doc.get("base_commit") != base:
        raise ValueError("durable mission base_commit does not match canonical base")
    steps = doc.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("durable mission has no steps")
    run_ids, verified_steps = [], []
    for s in steps:
        if not isinstance(s, dict) or s.get("state") != "accepted":
            raise ValueError("every durable mission step must be accepted")
        rid, scope, agent = s.get("automata_run_id"), s.get("scope"), s.get("agent")
        if not isinstance(rid, str) or not isinstance(scope, str):
            raise ValueError("durable step missing run_id or scope")
        rec = _verify_run_receipt(
            runs_root, rid, scope, agent if isinstance(agent, str) else None
        )
        if (
            s.get("agent_digest")
            and rec.get("agent_digest")
            and s["agent_digest"] != rec["agent_digest"]
        ):
            raise ValueError("durable step agent_digest differs from receipt")
        run_ids.append(rid)
        if (
            s.get("verify_passed") is True
            and s.get("verified_conflicts") is False
            and s.get("verified_commit_id") == target
        ):
            verified_steps.append(str(s.get("step_id")))
    if not verified_steps:
        raise ValueError(
            "durable mission lacks accepted conflict-free step for exact candidate"
        )
    return dict(
        engine="tokeira-sqlite",
        mission=mission_id,
        mission_sha256=doc["sha256"],
        state_dir=str(state_dir),
        repo=repo,
        base=doc.get("base_commit"),
        candidate=target,
        run_ids=run_ids,
        verified_steps=verified_steps,
    )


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
        if tasks.digest(mission["plan"].encode()) != mission["digest"]:
            raise ValueError("damaged mission")
        tasks.verify_runs(db, path, runs, mission["runs"])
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
