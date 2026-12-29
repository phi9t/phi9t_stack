"""An absent caller or duplicate submission must not duplicate the worker."""

from __future__ import annotations

import concurrent.futures
import json
import subprocess
import unittest

from tests import test_automata_task as fixture


class Dispatch(unittest.TestCase):
    def test_concurrent_claim_and_lost_reply(self):
        h = fixture.TaskCliTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        key = "dispatch-" + "e" * 32

        def invoke(*args):
            p = subprocess.run(
                [*h.cmd[:4], *args],
                cwd=h.root,
                env=h.env,
                text=True,
                capture_output=True,
                timeout=25,
            )
            return p.returncode, json.loads(p.stdout)

        def submit(identity):
            return invoke(
                "delegate",
                "--agent",
                "fixture-worker",
                "--run-id",
                identity,
                "--json",
                "--",
                "work",
            )

        for invalid in ["..", "ledger.jsonl", "dispatch-x", "dispatch-" + "E" * 32]:
            self.assertEqual(submit(invalid)[0], 2)
        self.assertFalse(h.launches.read_text())
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(submit, [key] * 3))
        self.assertEqual(sorted(status for status, _ in replies), [0, 2, 2])
        self.assertEqual({reply["run_id"] for _, reply in replies}, {key})
        # Discard the successful response and reconcile using just the caller's key.
        code, receipt = invoke("inspect", key, "--json")
        self.assertEqual((code, receipt["run_id"], receipt["verdict"]), (0, key, "ok"))
        self.assertEqual(submit(key)[0], 2)
        self.assertEqual(h.launches.read_text().splitlines(), [key])
        ledger = [
            json.loads(line)
            for line in (h.runs / "ledger.jsonl").read_text().splitlines()
        ]
        self.assertEqual([event["event"] for event in ledger], ["started", "finished"])
