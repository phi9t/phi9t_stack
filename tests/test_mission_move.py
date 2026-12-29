"""Public CLI checks for a stopped Automata instance renamed on one filesystem."""

from __future__ import annotations

import json
import shutil
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

from tests import test_verified_land as landing


class MissionMoveTests(unittest.TestCase):
    def setUp(self):
        self.case = landing.VerifiedLanding()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.h = h = self.case.h
        root = h.root / "instance"
        root.mkdir()
        self.case.repo.parent.rename(root / "repos")
        h.agents_dir.rename(root / "agents")
        manifest = json.loads((h.root / "oss.json").read_text())
        del manifest["repos_root"]
        (root / "oss.json").write_text(json.dumps(manifest))
        (root / "automata.json").write_text(
            json.dumps(
                {
                    "instance_id": "test-instance",
                    "agents_dir": "agents",
                    "runs_dir": "observations",
                    "oss_manifest": "oss.json",
                    "repos_root": "repos",
                }
            )
        )
        self.select(root)

    def select(self, root: Path):
        self.instance = root
        self.h.runs = root / "observations"
        self.db = self.case.db = self.h.runs / "missions" / "job.sqlite3"
        self.h.cmd[3] = str(root / "automata.json")
        self.h.cmd[-1] = str(self.db)
        self.case.repo = root / "repos" / "fixture"
        self.case.proof = ["--db", str(self.db), "--task", "review"]

    def move(self):
        self.select(self.instance.rename(self.h.root / "renamed"))

    def test_stopped_instance_preserves_accepted_inputs_and_receipts(self):
        h = self.h
        h.init(h.task("a"), h.task("b", {"a": {"n": 16}}))
        first = h.cli("run", "a")
        run = first["attempts"][0]["run_id"]
        self.move()
        self.assertEqual(h.cli("show", "a"), first)
        original = self.db.read_bytes()
        receipt = h.runs / run / "receipt.json"
        data = receipt.read_bytes()
        receipt.unlink()
        h.cli("run", "b", ok=False)
        receipt.write_text("{}")
        h.cli("run", "b", ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(h.launches.read_text().splitlines(), [run])
        receipt.write_bytes(data)
        result = h.cli("run", "b")
        self.assertEqual(result["mission"], first["mission"])
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(result["attempts"][0]["inputs"]["a"]["run_id"], run)
        self.assertEqual(
            h.launches.read_text().splitlines(), [run, result["attempts"][0]["run_id"]]
        )

    def test_check_error_resume_uses_the_original_snapshot_after_move(self):
        h = self.h
        h.init(h.task("a"))
        h.offline.touch()
        first = h.cli("run", "a", ok=False)
        self.assertEqual(first["state"], "check_error")
        h.offline.unlink()
        self.move()
        done = h.cli("resume", "a")
        self.assertEqual(done["state"], "accepted")
        attempt = first["attempts"][0]
        self.assertEqual(done["attempts"][0]["sha256"], attempt["sha256"])
        self.assertEqual(h.launches.read_text().splitlines(), [attempt["run_id"]])

    def test_absolute_checker_files_are_never_rewritten(self):
        h = self.h
        checker_file = self.instance / "fixture"
        checker_file.write_text("reviewed")
        task = h.task("a")
        task["checks"][0]["files"] = [str(checker_file)]
        h.init(task)
        self.move()
        result = h.cli("run", ok=False)
        self.assertEqual(result["state"], "refused")
        self.assertEqual(
            result["definition"]["checks"][0]["files"], [str(checker_file)]
        )
        self.assertEqual(h.launches.read_text(), "")

    def test_changed_runs_and_partial_moves_refuse_before_launch(self):
        h = self.h
        h.init(h.task("a"))
        source = self.instance
        original = self.db.read_bytes()
        h.env["AUTOMATA_RUNS_DIR"] = str(source / "unrelated")
        h.cli("run", ok=False)
        del h.env["AUTOMATA_RUNS_DIR"]
        copied = h.root / "copy"
        copied.mkdir()
        shutil.copy2(source / "automata.json", copied)
        shutil.copy2(source / "oss.json", copied)
        shutil.copytree(source / "agents", copied / "agents")
        (copied / "repos").mkdir()
        old_db = self.db
        self.select(copied)
        self.db.parent.mkdir(parents=True)
        shutil.copy2(old_db, self.db)
        h.cli("run", ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        self.db.unlink()
        self.db.parent.rmdir()
        h.runs.rmdir()
        (source / "observations").rename(h.runs)
        h.cli("run", ok=False)
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(h.launches.read_text(), "")

    def test_no_new_decision_for_unresolved_move(self):
        h = self.h
        worker = h.root / "fixture-worker"
        worker.write_text(worker.read_text() + "\nraise SystemExit(3)\n")
        h.init(h.task("a"), h.task("b"))
        unknown = h.cli("run", "a", ok=False)
        self.assertEqual(unknown["state"], "unknown")
        self.move()
        before = self.db.read_bytes()
        h.cli("run", "b", ok=False)
        h.cli("resume", "a", ok=False)
        self.assertEqual(h.cli("show", "a"), unknown)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(h.launches.read_text().splitlines()), 1)

    def test_missing_instance_binding_does_not_authorize_a_move(self):
        h = self.h
        h.init(h.task("a"))
        with closing(sqlite3.connect(self.db)) as db, db:
            binding = json.loads(db.execute("SELECT runs FROM mission").fetchone()[0])
            del binding["instance"]
            db.execute("UPDATE mission SET runs=?", (json.dumps(binding),))
        self.move()
        self.assertIn("original instance", h.cli("run", ok=False)["error"])
        self.assertEqual(h.launches.read_text(), "")

    def test_legacy_path_stays_literal(self):
        h = self.h
        h.init(h.task("a"), h.task("b"))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE mission SET runs=?", (str(h.runs),))
        h.cli("run", "a")
        self.move()
        self.assertIn("original supervisor", h.cli("run", "b", ok=False)["error"])
        self.assertEqual(h.cli("show", "a")["state"], "accepted")
        self.assertEqual(len(h.launches.read_text().splitlines()), 1)

    def test_landing_shares_the_binding_without_writing_the_ledger(self):
        case = self.case
        target = case.candidate(16)
        run = case.evaluate(target, accepted=True)
        self.move()
        before = self.db.read_bytes()
        receipt = self.h.runs / run / "receipt.json"
        saved = receipt.read_bytes()
        receipt.unlink()
        case.land(target, "--apply", *case.proof)
        receipt.write_bytes(saved)
        decision = case.land(target, "--apply", *case.proof, ok=True)
        self.assertEqual(decision["acceptance"]["run_id"], run)
        self.assertEqual(self.db.read_bytes(), before)
