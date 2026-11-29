"""Exercise the real controller CLI using an offline app-server fixture."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "skills/phi9t-execute/scripts/executor.py"


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = self.root / "mission.db"
        self.fake = self.root / "codex"
        self.fake.write_text(
            "#!/usr/bin/env python3\n"
            "import json,sys,os,pathlib\n"
            "def out(x): print(json.dumps(x),flush=True)\n"
            "for line in sys.stdin:\n"
            " m=json.loads(line); method=m['method']; i=m.get('id'); p=m.get('params',{})\n"
            " if i is None: continue\n"
            " if method=='initialize': r={}\n"
            " elif method=='thread/start': r={'thread':{'id':str(os.getpid())}}\n"
            " elif method=='turn/start':\n"
            "  pathlib.Path(os.environ['FIXTURE_DIR'], 'output.txt').write_text(os.environ.get('FIXTURE_OUTPUT', '16'))\n"
            "  t={'id':'turn','status':os.environ.get('FAKE_STATUS','completed'),'error':None}; r={'turn':t}\n"
            "  if os.environ.get('EARLY_COMPLETION'):\n"
            "   out({'method':'turn/completed','params':{'threadId':p['threadId'],'turn':{'id':'turn','status':'completed'}}})\n"
            " elif method=='thread/read': r={'thread':{'turns':[{'id':'turn','status':'completed'}]}}\n"
            " else: raise RuntimeError(method)\n"
            " out({'id':i,'result':r})\n"
        )
        self.fake.chmod(0o700)
        self.plan = self.root / "plan.json"

    def cli(self, *args, **env):
        return subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--db",
                str(self.db),
                "--codex",
                str(self.fake),
                "--timeout",
                "2",
                *args,
            ],
            env={**os.environ, "FIXTURE_DIR": str(self.root), **env},
            text=True,
            capture_output=True,
            timeout=15,
        )

    def setup_plan(self, good=True, cyclic=False):
        self.plan.write_text(
            json.dumps(
                {
                    "tasks": [
                        {
                            "id": "a",
                            "role": "worker",
                            "cwd": str(self.root),
                            "sandbox": "workspace-write",
                            "prompt": "produce fixture",
                            "verify": [
                                sys.executable,
                                "-c",
                                "from pathlib import Path; assert Path('output.txt').read_text() == '16'"
                                if good
                                else "from pathlib import Path; assert Path('output.txt').read_text() == '17'",
                            ],
                            "depends": ["b"] if cyclic else [],
                        },
                        {
                            "id": "b",
                            "role": "scout",
                            "cwd": str(self.root),
                            "sandbox": "read-only",
                            "prompt": "check fixture",
                            "verify": [sys.executable, "-c", "raise SystemExit(0)"],
                            "depends": ["a"],
                        },
                    ]
                }
            )
        )
        return self.cli("init", str(self.plan))

    def test_dependency_and_acceptance(self):
        self.assertEqual(self.setup_plan().returncode, 0)
        self.assertEqual(json.loads(self.cli("ready").stdout), ["a"])
        self.assertEqual(self.cli("dispatch", "b").returncode, 2)
        a = json.loads(self.cli("dispatch", "a").stdout)
        self.assertEqual(a["state"], "completed")
        self.assertEqual(json.loads(self.cli("ready").stdout), [])
        self.assertEqual(self.cli("dispatch", "a").returncode, 2)
        self.assertEqual(self.cli("verify", str(a["id"])).returncode, 0)
        self.assertEqual(json.loads(self.cli("ready").stdout), ["b"])
        self.assertEqual(self.cli("dispatch", "a", "--retry").returncode, 2)
        status = json.loads(self.cli("status").stdout)
        self.assertEqual(status["attempts"][0]["state"], "accepted")
        self.assertGreaterEqual(len(status["events"]), 5)

    def test_negative_verifier_and_explicit_retry(self):
        self.assertEqual(self.setup_plan().returncode, 0)
        a = json.loads(self.cli("dispatch", "a", FIXTURE_OUTPUT="corrupted").stdout)
        self.assertEqual(self.cli("verify", str(a["id"])).returncode, 1)
        self.assertEqual(json.loads(self.cli("ready").stdout), [])
        self.assertEqual(self.cli("dispatch", "a").returncode, 2)
        self.assertEqual(self.cli("dispatch", "a", "--retry").returncode, 0)

    def test_failed_turn_cannot_verify(self):
        self.assertEqual(self.setup_plan().returncode, 0)
        run = self.cli("dispatch", "a", FAKE_STATUS="failed")
        self.assertEqual(run.returncode, 1)
        a = json.loads(run.stdout)
        self.assertEqual(a["state"], "failed")
        self.assertEqual(self.cli("verify", str(a["id"])).returncode, 2)
        self.assertEqual(self.cli("dispatch", "a", "--retry").returncode, 0)

    def test_cycle_refuses(self):
        self.assertEqual(self.setup_plan(cyclic=True).returncode, 2)

    def test_reconcile_after_lost_turn_completion(self):
        self.assertEqual(self.setup_plan().returncode, 0)
        self.assertEqual(
            self.cli("dispatch", "a", FAKE_STATUS="inProgress").returncode, 2
        )
        a = json.loads(self.cli("status").stdout)["attempts"][0]
        self.assertEqual(a["state"], "running")
        self.assertEqual(self.cli("dispatch", "a", "--retry").returncode, 2)
        self.assertEqual(self.cli("reconcile", str(a["id"])).returncode, 0)
        self.assertEqual(self.cli("verify", str(a["id"])).returncode, 0)

    def test_completion_before_start_reply(self):
        self.assertEqual(self.setup_plan().returncode, 0)
        run = self.cli("dispatch", "a", FAKE_STATUS="inProgress", EARLY_COMPLETION="1")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(json.loads(run.stdout)["state"], "completed")
