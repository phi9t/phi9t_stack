"""Compare independent offline CLI observations with Vignette histories."""

import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from vignette.execution import verify, walk
from vignette.language import compile_entity, event

from models.automata.lineage import ThreadView
from models.automata.task import TaskAcceptance
from models.automata.worker import DispatchClaim, WorkerEstate
from tests.cohort import write_agent_profile

CLI = Path(__file__).resolve().parents[1] / "scripts" / "automata.py"


class Observations(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.runs = self.root / "runs"
        self.runs.mkdir()
        self.agents_dir = self.root / "agents"
        write_agent_profile(
            self.agents_dir,
            "fixture-worker",
            executable="fixture-worker",
            exec_args=["codex", "exec"],
            default_model="fixture-model",
        )
        self.ledger = self.runs / "ledger.jsonl"
        self.env = {
            "HOME": str(self.root),
            "PATH": str(self.root),
            "AUTOMATA_RUNS_DIR": str(self.runs),
            "AUTOMATA_AGENTS_DIR": str(self.agents_dir),
            "CODEX_THREAD_ID": "one",
            "CODEX_TOOL_CALL_ID": "first",
            "TMPDIR": str(self.root),
        }

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-B", str(CLI), *args],
            env=self.env,
            cwd=self.root,
            text=True,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def view(self):
        return self.cli("runs", "--current-thread", "--include-incomplete", "--json")[
            "runs"
        ]

    def test_lost_dispatch_reply(self):
        ir = compile_entity(DispatchClaim)
        verify(ir, termination=True)
        end = walk(
            ir,
            [
                event(DispatchClaim.claim, lose_reply=lost)
                for lost in (True, False, False)
            ],
        )["states"][-1]
        worker = self.root / "fixture-worker"
        worker.write_text(f"#!{sys.executable}\nprint('once')\n")
        worker.chmod(0o700)
        key = "dispatch-" + "d" * 32
        args = [
            "delegate",
            "--agent",
            "fixture-worker",
            "--run-id",
            key,
            "--json",
            "--",
            "read",
        ]
        self.cli(*args)
        refused = [self.cli(*args, code=2)["verdict"] for _ in range(2)]
        self.assertEqual(end["refusals"], refused.count("refused"))
        self.assertEqual(len(self.view()), end["starts"])
        self.assertEqual(self.cli("inspect", key, "--json")["run_id"], key)

    def test_task_acceptance(self):
        ir = compile_entity(TaskAcceptance)
        verify(ir, termination=True)
        worker = self.root / "fixture-worker"
        worker.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\n"
            "Path('artifacts/result.json').write_text('{}')\n"
        )
        worker.chmod(0o700)
        for hard, quality in itertools.product((False, True), repeat=2):
            with self.subTest(hard=hard, quality=quality):
                history = [
                    event(TaskAcceptance.observe, matched=True, frozen=True),
                    event(TaskAcceptance.judge, valid=True, hard=hard, quality=quality),
                ]
                expected = walk(ir, history)["states"][-1]["state"]

                def rule(name, report):
                    output = json.dumps({**report, "evidence": "fixture"})
                    return {
                        "id": name,
                        "criterion": name,
                        "argv": [sys.executable, "-c", f"print({output!r})"],
                    }

                task = {
                    "id": "test",
                    "repo": "fixture",
                    "base": "0" * 40,
                    "worker": "fixture-worker",
                    "objective": "produce a JSON object",
                    "scope": "private Estate",
                    "checks": [rule("truth", {"pass": hard})],
                    "evaluators": [
                        {**rule("quality", {"score": int(quality)}), "minimum": 1}
                    ],
                }
                plan = self.root / "plan.json"
                plan.write_text(
                    json.dumps({"schema": "automata.tasks/v1", "tasks": [task]})
                )
                db = self.root / f"{hard}-{quality}.db"
                self.cli("task", "--db", str(db), "init", str(plan))
                result = self.cli(
                    "task", "--db", str(db), "run", code=int(expected != "accepted")
                )
                self.assertEqual(result["state"], expected)

    def test_worker(self):
        ir = compile_entity(WorkerEstate)
        verify(ir, termination=True, within={"accounted": 3})
        denied = walk(ir, [event(WorkerEstate.admit, permitted=False)])["states"][-1]
        refusal = self.cli(
            "delegate", "--worker", "invalid", "--json", "--", "x", code=2
        )
        self.assertEqual(refusal["verdict"], denied["phase"])
        self.assertEqual(list(self.runs.iterdir()), [])
        worker = self.root / "fixture-worker"
        worker.write_text(
            f"#!{sys.executable}\n"
            + """
import json, os, sys, time
from pathlib import Path
root = Path.cwd()
action = sys.argv[-1]
entry = json.loads((root.parent.parent / 'ledger.jsonl').read_text().splitlines()[-1])
assert entry['event'] == 'started' and entry['run_id'] == root.parent.name
assert root == Path(os.environ['AUTOMATA_ESTATE_ROOT'])
assert root.parent.name == os.environ['AUTOMATA_RUN_ID']
assert 'CODEX_THREAD_ID' not in os.environ
(root / 'artifacts' / 'observed').write_text(entry['run_id'])
if action == 'replace':
    root.rename(root.with_name('old'))
    root.mkdir(mode=0o700)
if action == 'mode':
    (root / 'cache').chmod(0o755)
if action == 'timeout':
    time.sleep(10)
sys.exit(1 if action == 'failed' else 0)
"""
        )
        worker.chmod(0o700)
        for case in ("ok", "failed", "timeout", "verify_failed", "replace", "mode"):
            with self.subTest(case=case):
                options = ["--verify-cmd", "exit 1"] if case == "verify_failed" else []
                receipt = self.cli(
                    "delegate",
                    "--worker",
                    "fixture-worker",
                    "--timeout",
                    "1" if case == "timeout" else "8",
                    *options,
                    "--json",
                    "--",
                    case,
                    code=0 if case == "ok" else 1,
                )
                intact = case not in ("replace", "mode")
                history = [
                    event(WorkerEstate.admit, permitted=True),
                    "record_start",
                    event(
                        WorkerEstate.settle,
                        result=case if intact else "ok",
                        intact=intact,
                    ),
                    "publish",
                    "finish",
                ]
                expected = walk(ir, history)["states"][-1]
                self.assertEqual(receipt["verdict"], expected["receipt"])
                run = self.runs / receipt["run_id"]
                original = run / ("old" if case == "replace" else "estate")
                self.assertEqual(
                    (original / "artifacts/observed").read_text(), run.name
                )
                self.assertEqual(self.view()[-1]["verdict"], expected["visible"])
                self.assertEqual(
                    receipt["call_sha256"], hashlib.sha256(b"first").hexdigest()
                )
                self.assertEqual(receipt["ok"], expected["receipt"] == "ok")
                self.check_lost_finish(ir, history, run)

    def check_lost_finish(self, ir, history, run):
        complete = self.ledger.read_bytes()
        prefix, finish = complete.rstrip(b"\n").rsplit(b"\n", 1)
        interrupted = walk(ir, [*history[:-1], "interrupt"])["states"][-1]
        for tail in (b"", finish[:-1]):
            self.ledger.write_bytes(prefix + b"\n" + tail)
            view = self.cli(
                "runs", "--current-thread", "--include-incomplete", "--json"
            )
            self.assertEqual(view["runs"][-1]["verdict"], interrupted["visible"])
            self.assertEqual(
                view.get("diagnostic"), "incomplete_tail" if tail else None
            )
            self.assertEqual(
                self.cli("inspect", run.name, "--json")["verdict"],
                interrupted["receipt"],
            )
        self.ledger.write_bytes(complete)

    def test_worker_filter_projects_completion_order(self):
        history = [event(ThreadView.bind, shared=True)]
        records = []
        for action, run in (("start", "a"), ("start", "b"), ("finish", "a")):
            history.append(f"{action}_{run}")
            records.append(
                dict(
                    run_id=run,
                    worker="historical" if run == "b" else "fixture-worker",
                    event=action + "ed",
                    verdict="ok" if action == "finish" else None,
                    thread_sha256=hashlib.sha256(b"one").hexdigest(),
                )
            )
        records.append(dict(records[-1], run_id="other", thread_sha256="other"))
        self.ledger.write_text("".join(json.dumps(r) + "\n" for r in records))
        expected = walk(compile_entity(ThreadView), history)["states"][-1]
        args = ["runs", "--current-thread", "--include-incomplete", "--json"]
        rows = self.cli(*args, "--worker", "historical", "--worker", "fixture-worker")[
            "runs"
        ]
        self.assertEqual([r["run_id"] for r in rows], ["b", expected["latest"]])
        self.assertEqual(
            sum(r["verdict"] == "unknown" for r in rows), expected["outstanding"]
        )
        subset = self.cli(*args, "--worker", "historical", "--last", "1")["runs"]
        self.assertEqual(subset, rows[:1])

    def test_all_interleavings(self):
        ir = compile_entity(ThreadView)
        verify(ir, termination=True)
        for shared in (False, True):
            for order in sorted(set(itertools.permutations("aabb"))):
                history = [event(ThreadView.bind, shared=shared)]
                seen = set()
                self.ledger.write_text("")
                for run in order:
                    finish = run in seen
                    seen.add(run)
                    history.append(("finish_" if finish else "start_") + run)
                    thread = "one" if shared or run == "a" else "two"
                    record = dict(
                        run_id=run,
                        worker="fixture-worker",
                        event="finished" if finish else "started",
                        thread_sha256=hashlib.sha256(thread.encode()).hexdigest(),
                        call_sha256=hashlib.sha256(run.encode()).hexdigest(),
                    )
                    if finish:
                        record["verdict"] = "ok"
                    with self.ledger.open("a") as f:
                        print(json.dumps(record), file=f)
                    expected = walk(ir, history)["states"][-1]
                    rows = self.view()
                    self.assertEqual(
                        sum(r["verdict"] == "unknown" for r in rows),
                        expected["outstanding"],
                    )
                    self.assertEqual(
                        sum(r["verdict"] == "ok" for r in rows), expected["completed"]
                    )
                    self.assertEqual(
                        rows[-1]["run_id"] if rows else "none", expected["latest"]
                    )
