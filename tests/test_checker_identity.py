"""Exercise checker pinning across fresh CLI processes and through the landing API."""

from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from contextlib import closing

from scripts.automata_ops import task_contract as contract
from scripts.automata_ops import tasks
from tests import test_automata_task as fixture


class CheckerPinTests(unittest.TestCase):
    def setUp(self):
        self.h = fixture.TaskCliTests()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.script = self.h.root / "check.py"
        self.script.write_text(fixture.CHECK)
        self.task = self.h.task("a")
        self.rule = self.task["checks"][0]
        self.rule["argv"][1:3] = ["-I", str(self.script)]

    def test_same_path_checker_replacement_cannot_approve_resume(self):
        h = self.h
        h.init(self.task, h.task("b", {"a": {"n": 16}}))
        h.offline.touch()
        h.cli("run", "a", ok=False)
        (original,) = h.show("a", "check_error")
        h.offline.unlink()
        marker = h.root / "ran-replacement"
        self.script.write_text(
            f"open({str(marker)!r},'w').close()\n"
            'print(\'{"pass":true,"evidence":"unreviewed"}\')\n'
        )
        result = h.cli("resume", "a", ok=False)
        self.assertEqual(result["state"], "check_error")
        self.assertIn(
            "checker identity", result["attempts"][0]["report"]["checks"][0]["evidence"]
        )
        self.assertFalse(marker.exists())
        self.assertEqual(h.cli("board")["ready"], [])
        # Restore the reviewed bytes, with a different mtime and mutable runtime flag.
        self.script.write_text(fixture.CHECK)
        h.cli("resume", "a")
        self.assertEqual(h.show("a", "accepted"), [original])
        self.assertEqual(h.launches.read_text().splitlines(), [original])
        self.assertEqual(h.cli("board")["ready"], ["b"])

    def test_evaluator_script_and_declared_fixture_both_pinned(self):
        h = self.h
        expected = h.root / "answers.json"
        expected.write_text("1")
        script = h.root / "rate"
        code = (
            "from pathlib import Path\nimport json,sys\n"
            "print(json.dumps(dict(score=float(Path(sys.argv[1]).read_text()), evidence='quality')))"
        )
        script.write_text(code)
        evaluator = fixture.evaluator(1)
        evaluator.update(
            argv=[sys.executable, str(script), str(expected)], files=[str(expected)]
        )
        self.task["evaluators"] = [evaluator]
        h.init(self.task)
        h.offline.touch()
        h.cli("run", ok=False)
        h.offline.unlink()
        for path in (script, expected):
            before = path.read_bytes()
            path.write_bytes(before + b"\n")
            self.assertEqual(h.cli("resume", "a", ok=False)["state"], "check_error")
            path.write_bytes(before)
        self.assertEqual(h.cli("resume", "a")["state"], "accepted")
        self.assertEqual(len(h.launches.read_text().splitlines()), 1)

    def test_executable_drift_refuses_dispatch_and_stale_landing(self):
        h = self.h
        checker = h.root / "checker"
        checker.write_text(f"#!{sys.executable}\n" + fixture.CHECK)
        checker.chmod(0o700)
        self.rule["argv"][:3] = [str(checker)]
        h.init(self.task)
        original = checker.read_bytes()
        checker.write_bytes(original + b"\n")
        h.cli("run", ok=False)
        self.assertEqual(h.launches.read_text(), "")
        checker.write_bytes(original)
        h.cli("retry", "a", "--reason", "restored")
        definition = h.cli("show", "a")["definition"]
        contract.verify_checker_identity(definition)
        checker.unlink()
        with self.assertRaisesRegex(ValueError, "checker identity"):
            contract.verify_checker_identity(definition)
        self.assertEqual(
            h.show("a", "accepted"), [None, *h.launches.read_text().splitlines()]
        )

    def test_changed_during_execution_is_never_accepted(self):
        self.script.write_text(
            "from pathlib import Path\nPath(__file__).write_text('changed')\n"
            + fixture.CHECK
        )
        self.h.init(self.task)
        result = self.h.cli("run", ok=False)
        self.assertEqual(result["state"], "check_error")
        self.assertEqual(self.script.read_text(), "changed")
        self.assertIn(
            "checker identity", result["attempts"][0]["report"]["checks"][0]["evidence"]
        )

    def test_legacy_ledger_remains_readable_but_unpinned_rules_never_run(self):
        h = self.h
        h.init(self.task)
        h.offline.touch()
        h.cli("run", ok=False)
        path = h.root / "tasks.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            plan = json.loads(db.execute("SELECT plan FROM mission").fetchone()[0])
            del plan[0]["checks"][0]["identity"]
            raw = tasks.encode(plan)
            db.execute(
                "UPDATE mission SET plan=?, digest=?", (raw, tasks.digest(raw.encode()))
            )
        before = path.read_bytes()
        h.offline.unlink()
        self.assertIn("unpinned", h.cli("resume", "a", ok=False)["error"])
        self.assertEqual(h.cli("board")["ready"], [])
        self.assertEqual(
            h.show("a", "check_error"), h.launches.read_text().splitlines()
        )
        self.assertEqual(before, path.read_bytes())
        with self.assertRaisesRegex(ValueError, "unpinned"):
            contract.verify_checker_identity(plan[0])

    def test_private_pins_and_public_candidate(self):
        self.rule["files"] = [str(self.h.answer)]
        self.task["candidate"] = "b" * 40
        self.h.init(self.task)
        task = self.h.cli("show", "a")["definition"]
        prompt = tasks.prompt(task, self.h.root)
        self.assertIn(self.task["candidate"], prompt)
        self.assertNotIn(str(self.h.answer), prompt)
        self.assertNotIn(str(self.script), prompt)
        self.assertNotIn("sha256", prompt)
        self.assertEqual(len(task["checks"][0]["identity"]), 3)

    def test_invalid_declarations_fail_before_ledger_creation(self):
        h = self.h
        for files in (
            "file",
            ["relative"],
            [str(h.root / "missing")],
            [str(h.root)],
            [False],
        ):
            with self.subTest(files=files):
                self.rule["files"] = files
                h.init(self.task, ok=False)
        del self.rule["files"]
        for candidate in ("a", "A" * 40, "a" * 64, 0):
            h.init(dict(self.task, candidate=candidate), ok=False)
        self.rule["identity"] = []
        h.init(self.task, ok=False)
        self.assertFalse((h.root / "tasks.sqlite3").exists())
