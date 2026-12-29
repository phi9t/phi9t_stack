"""Check the model and the supervised audit CLI against the same truth table."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from vignette.execution import verify, walk
from vignette.language import compile_entity, event

from models.automata.handoff import CohortHandoff
from tests.cohort import audit_result, write_agent_profile, write_worker

CLI = Path(__file__).resolve().parents[1] / "scripts" / "automata.py"


class HandoffObservations(unittest.TestCase):
    def test_cohort_receipts(self):
        ir = compile_entity(CohortHandoff)
        verify(ir, termination=True)
        for valid, inner, expected in (
            (True, 0, "ok"),
            (False, 0, "failed"),
            (True, 1, "failed"),
        ):
            with self.subTest(valid=valid, inner=inner):
                observation = event(
                    CohortHandoff.observe,
                    outer_ok=True,
                    inner_ok=inner == 0,
                    valid=valid,
                )
                self.assertEqual(
                    walk(ir, [observation])["states"][-1]["verdict"], expected
                )
                with tempfile.TemporaryDirectory() as tmp:
                    self.check_audit(Path(tmp).resolve(), valid, inner, expected)

    def check_audit(self, root: Path, valid: bool, inner: int, expected: str):
        worker = root / "fixture-worker"
        agents_dir = root / "agents"
        write_agent_profile(
            agents_dir,
            worker.name,
            executable=worker.name,
            exec_args=["codex", "exec"],
            default_model="fixture-model",
            boundaries=["oss", "private"],
        )
        payload = json.dumps(audit_result(worker.name, ok=inner == 0)) if valid else "{"
        write_worker(
            worker,
            f"out.write_text({payload!r})\nprint(json.dumps({{'exit_code': {inner}}}))\n",
        )
        args = [
            "audit",
            "sample",
            "--boundary",
            "private",
            "--via",
            worker.name,
            "--json",
        ]
        result = subprocess.run(
            [sys.executable, "-B", str(CLI), *args],
            cwd=root,
            env={
                **{
                    key: str(root)
                    for key in ("HOME", "PATH", "AUTOMATA_RUNS_DIR", "TMPDIR")
                },
                "AUTOMATA_AGENTS_DIR": str(agents_dir),
            },
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, int(expected == "failed"), result.stderr)
        response = json.loads(result.stdout if valid else result.stderr)
        if valid:
            self.assertEqual(response["ok"], inner == 0)
        else:
            self.assertEqual(response["error"], "delegation_failed")
        run_id = response["supervision_run_id"]
        receipt = json.loads((root / run_id / "receipt.json").read_text())
        self.assertEqual(receipt["run_id"], run_id)
        self.assertEqual(receipt["exit_code"], 0)
        self.assertEqual(receipt["inner_exit_code"], inner)
        self.assertEqual(receipt["verdict"], expected)
        self.assertEqual(receipt["ok"], expected == "ok")
