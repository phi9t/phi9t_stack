"""Exercise the receipt boundary and schedule through isolated public CLI processes."""

import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import test_automata_task as fixture  # noqa: E402


class Qualify(unittest.TestCase):
    def setUp(self):
        self.cli = fixture.TaskCliTests()
        self.cli.setUp()
        self.addCleanup(self.cli.doCleanups)

    def test_receipt(self):
        h = self.cli
        h.init(h.task("a"))
        interrupt = """
import os,sys
sys.path.insert(0,sys.argv.pop(1))
import automata
original=automata._append_ledger
def append(path,event):
    if event["event"]=="finished":
        os._exit(95)
    original(path,event)
automata._append_ledger=append
sys.exit(automata.main())
"""
        process = subprocess.run(
            [
                sys.executable,
                "-c",
                interrupt,
                str(fixture.CLI.parent),
                *h.cmd[2:],
                "run",
            ],
            env=h.env,
            cwd=h.root,
            timeout=15,
        )
        self.assertEqual(process.returncode, 95)
        (run_id,) = h.show("a", "running")
        receipt = h.runs / run_id / "receipt.json"
        original = receipt.read_bytes()
        (h.runs / run_id / "estate/artifacts/result.json").write_text('{"n":17}')
        for patch in (
            {"run_id": "different"},
            {"scope": "different"},
            {"worker": "other"},
            {"verdict": "timeout"},
            {"finished_at": "later"},
        ):
            receipt.write_text(json.dumps({**json.loads(original), **patch}))
            h.cli("resume", "a", ok=False)
            h.show("a", "unknown")
            h.cli("retry", "a", "--reason", "reviewed", ok=False)
        receipt.unlink()
        h.cli("resume", "a", ok=False)
        h.show("a", "unknown")
        receipt.write_bytes(original)
        h.cli("resume", "a")
        h.show("a", "accepted")
        self.assertEqual(h.launches.read_text().splitlines(), [run_id])

    def test_six_contenders(self):
        h = self.cli
        h.init(h.task("a"))

        def run(_):
            return subprocess.run(
                [*h.cmd, "run"], env=h.env, cwd=h.root, capture_output=True, timeout=30
            )

        with ThreadPoolExecutor(6) as pool:
            responses = list(pool.map(run, range(6)))
        self.assertEqual(sorted(r.returncode for r in responses), [0, 2, 2, 2, 2, 2])
        self.assertEqual(h.launches.read_text().splitlines(), h.show("a", "accepted"))
        self.assertEqual(len(h.launches.read_text().splitlines()), 1)

    def test_invalid_estate(self):
        h = self.cli
        worker = h.root / "paimodex"
        worker.write_text(worker.read_text() + "\nPath('cache').chmod(0o755)\n")
        h.init(h.task("a"))
        h.cli("run", ok=False)
        (run_id,) = h.show("a", "unknown")
        self.assertEqual(
            json.loads((h.runs / run_id / "receipt.json").read_text())["verdict"],
            "estate_invalid",
        )
        h.cli("retry", "a", "--reason", "try again", ok=False)
        self.assertEqual(h.launches.read_text().splitlines(), [run_id])

    def test_missing_worker(self):
        h = self.cli
        worker = h.root / "paimodex"
        h.init(h.task("a"))
        worker.rename(h.root / "unavailable")
        h.cli("run", ok=False)
        h.show("a", "refused")
        self.assertEqual(h.launches.read_text(), "")
        (h.root / "unavailable").rename(worker)
        h.cli("retry", "a", "--reason", "restored")
        h.show("a", "accepted")
        self.assertEqual(len(h.launches.read_text().splitlines()), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
