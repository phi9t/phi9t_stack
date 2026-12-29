"""Synthetic file handoffs shared by the CLI and model checks."""

import json
import sys
from pathlib import Path


def write_agent_profile(
    agents_dir: Path,
    worker: str,
    *,
    executable: str | None = None,
    exec_args: list[str] | None = None,
    transport: str | None = None,
    discovery: dict | None = None,
    default_model: str = "fixture-model",
    allowed_models: list[str] | None = None,
    boundaries: list[str] | None = None,
    ignore_user_config: bool = False,
) -> Path:
    agents_dir.mkdir(parents=True, exist_ok=True)
    exe = executable or worker
    doc = {
        "worker": worker,
        "executable": exe,
        "exec_args": ["exec"] if exec_args is None else exec_args,
        "transport": transport or Path(exe).name,
        "discovery": discovery or {"mode": "executable"},
        "default_model": default_model,
        "allowed_models": allowed_models or [default_model],
        "default_sandbox": "workspace-write",
        "allowed_sandboxes": ["read-only", "workspace-write"],
        "boundaries": boundaries or ["oss", "byted", "private"],
        "hermetic": {
            "ignore_user_config": ignore_user_config,
            "strict_config": True,
            "ignore_rules": True,
            "read_memories": False,
            "subagents": False,
            "web_search": "disabled",
        },
        "grants": {
            "ssh": False,
            "kerberos": False,
            "network_proxy": False,
        },
    }
    path = agents_dir / f"{worker}.json"
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


def write_worker(worker: Path, body: str) -> None:
    worker.write_text(
        f"#!{sys.executable}\n"
        "import json, os, shlex, sys, subprocess\n"
        "from pathlib import Path\n"
        "command = sys.argv[-1].splitlines()[-1]\n"
        "assert Path.cwd() == Path(os.environ['AUTOMATA_ESTATE_ROOT'])\n"
        "args = shlex.split(command.split(' > ')[0])\n"
        "out = Path(shlex.split(command.split(' > ')[1].split(';')[0])[0])\n" + body
    )
    worker.chmod(0o700)


def audit_result(worker: str, *, ok: bool = True):
    row = {
        "name": "sample",
        "group": "group",
        "boundary": "private",
        "ok": ok,
        "checks": {
            "colocated": True,
            "jj_clean": True,
            "bookmark_state": "synced",
            "head": "abc",
        },
        "errors": [],
    }
    return {
        "schema": "automata.audit/v1",
        "worker": worker,
        "count": 1,
        "ok": ok,
        "boundary": "private",
        "results": [row],
    }
