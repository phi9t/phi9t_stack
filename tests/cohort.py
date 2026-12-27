"""Synthetic file handoffs shared by the CLI and model checks."""

import sys
from pathlib import Path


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
