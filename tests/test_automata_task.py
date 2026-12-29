"""Exercise durable task decisions across fresh CLI processes and synthetic Estates."""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from scripts.automata_ops import tasks as ledger
from tests.cohort import write_agent_profile

CLI = Path(__file__).resolve().parents[1] / "scripts" / "automata.py"

WORKER = """
import json, os, time
from pathlib import Path

fixture = Path(__file__).parent
assert Path.cwd() == Path(os.environ["AUTOMATA_ESTATE_ROOT"])
with (fixture / "launches").open("a") as log:
    print(os.environ["AUTOMATA_RUN_ID"], file=log)
inputs = Path("artifacts/inputs.json")
upstream = json.loads(inputs.read_text()) if inputs.exists() else {}
result = {"received": upstream} if upstream else json.loads((fixture / "answer").read_text())
Path("artifacts/result.json").write_text(json.dumps(result))
for _ in range(500):
    if not (fixture / "hold").exists():
        break
    time.sleep(0.02)
"""

CHECK = """
import json, sys
from pathlib import Path

expected, inputs, task, offline = sys.argv[1:]
actual = json.load(sys.stdin)
if not Path(offline).exists():
    ok = (actual["artifact"] == json.loads(expected)
          and actual["inputs"] == json.loads(inputs) and actual["task"] == task)
    print(json.dumps({"pass": ok, "evidence": "compared result and prerequisites"}))
"""


def evaluator(score: float) -> dict:
    output = json.dumps({"score": score, "evidence": "fixture rating"})
    return {
        "id": "quality",
        "criterion": "Require a rating of at least 0.8",
        "minimum": 0.8,
        "argv": [sys.executable, "-c", f"print({output!r})"],
    }


class TaskCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="automata-task-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = {
            "HOME": str(self.root),
            "PATH": str(self.root),
            "TMPDIR": str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.runs = self.root / "runs"
        self.agents_dir = self.root / "agents"
        write_agent_profile(
            self.agents_dir,
            "fixture-worker",
            executable="fixture-worker",
            exec_args=["codex", "exec"],
            default_model="fixture-model",
        )
        config = self.root / "config.json"
        config.write_text(
            json.dumps(
                {
                    "runs_dir": str(self.runs),
                    "repos_root": str(self.root / "repos"),
                    "agents_dir": str(self.agents_dir),
                }
            )
        )
        self.cmd = [
            sys.executable,
            str(CLI),
            "--config",
            str(config),
            "task",
            "--db",
            str(self.root / "tasks.sqlite3"),
        ]
        worker = self.root / "fixture-worker"
        worker.write_text(f"#!{sys.executable}\n{WORKER}")
        worker.chmod(0o700)
        self.answer = self.root / "answer"
        self.answer.write_text('{"n": 16}')
        self.offline = self.root / "offline"
        self.launches = self.root / "launches"
        self.launches.touch()

    def task(
        self, name: str, inputs: dict | None = None, *, priority=1, empty=False
    ) -> dict:
        expected = {"received": inputs} if inputs else ({} if empty else {"n": 16})
        return {
            "id": name,
            "repo": "phi9t_stack",
            "base": "a" * 40,
            "worker": "fixture-worker",
            "objective": "Copy prerequisites or produce the fixture value",
            "scope": "Only write the result in this Estate",
            "priority": priority,
            "depends": list(inputs or {}),
            "checks": [
                {
                    "id": "exact",
                    "criterion": "Match the exact expected value and accepted inputs",
                    "argv": [
                        sys.executable,
                        "-c",
                        CHECK,
                        json.dumps(expected),
                        json.dumps(inputs or {}),
                        name,
                        str(self.offline),
                    ],
                }
            ],
        }

    def cli(self, *args: str, ok=True) -> dict:
        result = subprocess.run(
            [*self.cmd, *args],
            env=self.env,
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(
            result.returncode == 0, ok, (args, result.stdout, result.stderr)
        )
        return json.loads(result.stdout)

    def init(self, *tasks: dict, ok=True):
        plan = self.root / "plan.json"
        plan.write_text(json.dumps({"schema": "automata.tasks/v1", "tasks": tasks}))
        self.cli("init", str(plan), ok=ok)

    def show(self, name: str, state: str) -> list[str]:
        task = self.cli("show", name)
        self.assertEqual((task["id"], task["state"]), (name, state), task)
        return [attempt["run_id"] for attempt in task["attempts"]]

    def test_schedule_freezes_accepted_inputs_across_restart(self):
        self.init(
            self.task("other", priority=5),
            self.task("consumer", {"producer": {"n": 16}}, priority=0),
            self.task("producer"),
        )
        board = self.cli("board")
        self.assertEqual(board["ready"], ["producer", "other"])
        self.assertIn(
            ("consumer", "blocked"), [(t["id"], t["state"]) for t in board["tasks"]]
        )
        self.cli("run", "consumer", ok=False)
        self.assertEqual(self.launches.read_text(), "")
        self.cli("run")
        (producer,) = self.show("producer", "accepted")
        (self.runs / producer / "estate/artifacts/result.json").write_text('{"n": 17}')
        self.assertEqual(self.cli("board")["ready"], ["consumer", "other"])
        self.cli("run")
        (consumer,) = self.show("consumer", "accepted")
        self.assertNotEqual(producer, consumer)
        self.assertEqual(self.launches.read_text().splitlines(), [producer, consumer])
        result = self.runs / consumer / "estate/artifacts/result.json"
        self.assertEqual(
            json.loads(result.read_text()), {"received": {"producer": {"n": 16}}}
        )

    def test_empty_object_is_a_real_dependency(self):
        self.init(self.task("a", empty=True), self.task("b", {"a": {}}))
        self.answer.write_text("{}")
        self.cli("run")
        self.cli("run")
        self.show("b", "accepted")

    def test_no_checks_cannot_enter_queue(self):
        self.init(dict(self.task("a"), checks=[], evaluators=[evaluator(1)]), ok=False)
        self.assertEqual(self.launches.read_text(), "")

    def test_perfect_score_cannot_override_failure_and_retry_is_explicit(self):
        self.init(
            dict(self.task("a"), evaluators=[evaluator(1)]),
            self.task("b", {"a": {"n": 16}}),
        )
        self.answer.write_text('{"n": 17}')
        self.cli("run", ok=False)
        (first,) = self.show("a", "rejected")
        self.assertEqual(self.cli("board")["ready"], [])
        self.cli("run", "a", ok=False)
        self.answer.write_text('{"n": 16}')
        self.cli("retry", "a", "--reason", "Corrected the fixture")
        attempts = self.show("a", "accepted")
        self.assertEqual(attempts[0], first)
        self.assertEqual(len(attempts), 2)
        self.assertNotEqual(attempts[0], attempts[1])
        self.assertEqual(self.launches.read_text().splitlines(), attempts)
        self.assertEqual(self.cli("board")["ready"], ["b"])

    def test_below_threshold_rejects_even_with_passing_checks(self):
        self.init(dict(self.task("a"), evaluators=[evaluator(0.79)]))
        self.cli("run", ok=False)
        self.show("a", "rejected")

    def test_empty_verifier_output_can_be_rechecked_without_relaunch(self):
        self.init(self.task("a"))
        self.offline.touch()
        self.cli("run", ok=False)
        (run_id,) = self.show("a", "check_error")
        (self.runs / run_id / "estate/artifacts/result.json").write_text('{"n": 17}')
        self.offline.unlink()
        self.cli("resume", "a")
        self.assertEqual(self.show("a", "accepted"), [run_id])
        rounds = [
            e["report"]["state"] for e in self.cli("show", "a")["events"] if e["report"]
        ]
        self.assertEqual(rounds, ["check_error", "accepted"])
        self.assertEqual(self.launches.read_text().splitlines(), [run_id])

    def test_lost_supervisor_after_result_does_not_replay_worker(self):
        self.init(self.task("a"))
        hold = self.root / "hold"
        hold.touch()
        with subprocess.Popen([*self.cmd, "run"], env=self.env, cwd=self.root) as proc:
            try:
                deadline = time.monotonic() + 5
                while not list(self.runs.glob("*/estate/artifacts/result.json")):
                    self.assertIsNone(proc.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                (run_id,) = self.show("a", "running")
            finally:
                proc.kill()
                proc.wait()
                hold.unlink()
        self.cli("resume", "a", ok=False)
        self.assertEqual(self.show("a", "unknown"), [run_id])
        self.cli("run", "a", ok=False)
        self.cli("retry", "a", "--reason", "Supervisor was lost", ok=False)
        self.assertEqual(self.show("a", "unknown"), [run_id])
        self.assertEqual(self.launches.read_text().splitlines(), [run_id])

    def test_live_owner_excludes_recovery_and_competing_dispatch(self):
        self.init(self.task("a"), self.task("b"))
        hold = self.root / "hold"
        hold.touch()
        with subprocess.Popen(
            [*self.cmd, "run"], env=self.env, cwd=self.root, stdout=subprocess.PIPE
        ) as first:
            try:
                deadline = time.monotonic() + 8
                while not self.launches.read_text():
                    self.assertIsNone(first.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
                self.cli("run", "a", ok=False)
                self.cli("resume", "a", ok=False)
                self.assertEqual(self.cli("board")["ready"], ["b"])
                self.assertEqual(len(self.launches.read_text().splitlines()), 1)
            finally:
                hold.unlink()
            out, _ = first.communicate(timeout=10)
            self.assertEqual(json.loads(out)["state"], "accepted")

    def test_wrong_run_cannot_retire_and_replay_requires_review(self):
        worker = self.root / "fixture-worker"
        worker.write_text(worker.read_text() + "\nraise SystemExit(3)\n")
        self.init(self.task("a"))
        self.cli("run", ok=False)
        (original,) = self.show("a", "unknown")
        self.cli("retire", "a", "--run-id", "wrong", "--reason", "reviewed", ok=False)
        self.cli("retry", "a", "--reason", "relaunch", ok=False)
        self.cli(
            "retire", "a", "--run-id", original, "--reason", "stopped without effects"
        )
        self.assertEqual(self.cli("board")["ready"], [])
        worker.write_text(f"#!{sys.executable}\n{WORKER}")
        self.cli("retry", "a", "--reason", "worker corrected")
        result = self.cli("show", "a")
        self.assertEqual(
            [a["state"] for a in result["attempts"]], ["retired", "accepted"]
        )
        self.assertEqual(
            [a["run_id"] for a in result["attempts"]],
            self.launches.read_text().splitlines(),
        )

    def test_missing_and_redirected_results_are_rejected(self):
        worker = self.root / "fixture-worker"
        self.init(self.task("a"))
        worker.write_text(f"#!{sys.executable}\n")
        self.cli("run", ok=False)
        self.show("a", "rejected")
        worker.write_text(
            f"#!{sys.executable}\nfrom pathlib import Path\nPath('artifacts/result.json').symlink_to({str(self.answer)!r})\n"
        )
        self.cli("retry", "a", "--reason", "recheck with redirect", ok=False)
        self.show("a", "rejected")

    def test_ledger_is_exclusive_and_pin_survives_plan_changes(self):
        self.init(self.task("a"))
        self.init(self.task("b"), ok=False)
        self.assertEqual(self.cli("board")["ready"], ["a"])
        self.assertEqual((self.root / "tasks.sqlite3").stat().st_mode & 0o777, 0o600)
        self.cli("run")
        self.show("a", "accepted")

    def test_interrupted_checker_recovers_same_snapshot(self):
        hold = self.root / "hold-check"
        hold.touch()
        task = self.task("a")
        task["checks"][0]["argv"][2] = (
            "import time,os\nfor _ in range(500):\n"
            f"    if not os.path.exists({str(hold)!r}): break\n"
            "    time.sleep(0.02)\n" + CHECK
        )
        self.init(task)
        with subprocess.Popen([*self.cmd, "run"], env=self.env, cwd=self.root) as proc:
            try:
                deadline = time.monotonic() + 10
                while True:
                    view = self.cli("show", "a")
                    if view["state"] == "verifying":
                        break
                    self.assertIsNone(proc.poll())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
            finally:
                proc.kill()
                proc.wait()
                hold.unlink()
        original = view["attempts"][0]
        run_id = original["run_id"]
        (self.runs / run_id / "estate/artifacts/result.json").write_text('{"n": 17}')
        result = self.cli("resume", "a")
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(result["attempts"][0]["sha256"], original["sha256"])
        self.assertEqual(self.launches.read_text().splitlines(), [run_id])

    def test_indexed_and_legacy_ledgers_keep_board_and_history(self):
        self.init(
            self.task("a"),
            self.task("b"),
            self.task("c", {"a": {"n": 16}, "b": {"n": 16}}, priority=0),
            self.task("d", {"c": {}}, priority=0),
        )
        self.answer.write_text('{"n": 17}')
        self.cli("run", "a", ok=False)
        self.answer.write_text('{"n": 16}')
        self.cli("run", "b")
        self.cli("retry", "a", "--reason", "restored fixture")
        board = self.cli("board")
        a, b, c, d = (self.cli("show", key) for key in "abcd")
        self.assertEqual(board["ready"], ["c"])
        latest = a["attempts"][-1]
        summary = next(row for row in board["tasks"] if row["id"] == "a")
        for field in ("number", "state", "run_id", "sha256"):
            self.assertEqual(summary[field], latest[field])
        self.assertEqual(
            [(row["id"], row["state"], row["waiting_on"]) for row in board["tasks"]],
            [
                ("c", "ready", []),
                ("d", "blocked", ["c"]),
                ("a", "accepted", []),
                ("b", "accepted", []),
            ],
        )
        self.assertEqual((c["state"], d["state"]), ("ready", "blocked"))
        self.assertEqual([row["number"] for row in a["attempts"]], [1, 2])
        for attempt in a["attempts"]:
            self.assertEqual(attempt["inputs"], {})
            events = [e for e in a["events"] if e["number"] == attempt["number"]]
            self.assertEqual(
                [e["state"] for e in events],
                ["preparing", "running", "running", "verifying", attempt["state"]],
            )
            self.assertEqual(events[-1]["report"], attempt["report"])
        seq = [event["seq"] for event in a["events"]]
        self.assertEqual(seq, sorted(set(seq)))
        self.assertLess(seq[4], b["events"][0]["seq"])
        self.assertLess(b["events"][-1]["seq"], seq[5])
        db_path = self.root / "tasks.sqlite3"
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                if legacy:
                    with closing(sqlite3.connect(db_path)) as db:
                        db.execute("DROP INDEX event_task")
                original = db_path.read_bytes()
                with closing(
                    sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)
                ) as db:
                    db.row_factory = sqlite3.Row
                    definitions = {
                        view["id"]: view["definition"] for view in (a, b, c, d)
                    }
                    self.assertEqual(
                        ledger.board(db, definitions),
                        {key: board[key] for key in ("tasks", "ready")},
                    )
                    for view in (a, b, c, d):
                        self.assertEqual(
                            ledger.show(db, view["definition"]),
                            {
                                key: value
                                for key, value in view.items()
                                if key not in {"mission", "plan_sha256"}
                            },
                        )
                self.assertEqual(db_path.read_bytes(), original)
        # Claiming and recording history on a legacy ledger is not a migration either.
        result = self.cli("run", "c")
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(set(result["attempts"][0]["inputs"]), {"a", "b"})
        with closing(sqlite3.connect(db_path)) as db:
            self.assertEqual(db.execute("PRAGMA index_list(event)").fetchall(), [])

    def test_show_and_explicit_claim_do_not_scan_unrelated_history(self):
        self.init(self.task("a"), self.task("b", {"a": {"n": 16}}), self.task("other"))
        self.cli("run", "a")
        db_path = self.root / "tasks.sqlite3"
        with closing(sqlite3.connect(db_path)) as db:
            db.row_factory = sqlite3.Row
            definitions = {
                task["id"]: task
                for task in json.loads(
                    db.execute("SELECT plan FROM mission").fetchone()[0]
                )
            }
            first = ledger.show(db, definitions["b"])
            self.assertEqual(first["state"], "ready")
            with db:
                db.executemany(
                    "INSERT INTO attempt(task,number,state) VALUES ('other',?,'rejected')",
                    ((number,) for number in range(1, 5001)),
                )
                db.execute(
                    "INSERT INTO event(task,number,state) SELECT task,number,state "
                    "FROM attempt WHERE task='other'"
                )
            # Count SQLite work rather than time. The budget allows indexed lookups,
            # writes and reporting but not traversal of thousands of unrelated rows.
            steps = []

            def budget():
                steps.append(1)
                return len(steps) > 10

            db.set_progress_handler(budget, 100)
            self.assertEqual(ledger.show(db, definitions["b"]), first)
            db.set_progress_handler(None, 0)
            db.execute("DROP INDEX event_task")
            db.execute("DELETE FROM event WHERE task='other'")
            db.commit()
            steps.clear()
            db.set_progress_handler(budget, 100)
            args = argparse.Namespace(db=db_path, action="run", id="b", check_timeout=1)
            result = ledger.execute(
                db,
                args,
                definitions,
                self.runs,
                lambda attempt: {"verdict": "refused", "error": "fixture refusal"},
            )
            self.assertEqual(result["state"], "refused")
            self.assertEqual(
                [e["state"] for e in result["events"]], ["preparing", "refused"]
            )

    def test_changed_claim_never_launches_or_leaves_an_event(self):
        self.init(self.task("a"))
        path = self.root / "tasks.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TEMP TRIGGER substitute AFTER INSERT ON attempt
                BEGIN
                    UPDATE attempt SET inputs='{"changed":true}'
                    WHERE task=NEW.task AND number=NEW.number;
                END;
            """)
            args = argparse.Namespace(db=path, action="run", id=None)
            with self.assertRaisesRegex(ValueError, "changed prerequisite identity"):
                ledger.execute(
                    db,
                    args,
                    {"a": self.task("a")},
                    self.runs,
                    lambda attempt: self.fail("launched changed claim"),
                )
            self.assertIsNone(db.execute("SELECT 1 FROM attempt").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM event").fetchone())

    def test_nested_read_does_not_roll_back_callers_transaction(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("BEGIN")
            with self.assertRaisesRegex(sqlite3.OperationalError, "transaction"):
                ledger.show(db, self.task("a"))
            self.assertTrue(db.in_transaction)
