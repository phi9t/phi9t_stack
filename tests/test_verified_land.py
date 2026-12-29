"""Regression tests through the public CLI on a disposable jj cohort."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests import test_automata_task as fixture

VERIFY = """
import json, subprocess, sys
artifact=json.load(sys.stdin)["artifact"]
jj,repo,commit=sys.argv[1:]
value=subprocess.check_output(
 [jj,"--ignore-working-copy","file","show","-r",commit,"count"],
 cwd=repo,text=True).strip()
print(json.dumps({"pass":artifact.get("candidate")==commit and value=="16",
                  "evidence":"Observed "+value}))
"""


class VerifiedLanding(unittest.TestCase):
    def setUp(self):
        h = self.h = fixture.TaskCliTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        jj = shutil.which("jj")
        if not jj:
            self.fail("jj required")
        self.binary = Path(jj).resolve()
        (h.root / "jj").symlink_to(self.binary)
        h.env["PATH"] += os.pathsep + os.defpath
        self.repo = h.root / "repos" / "fixture"
        self.repo.mkdir(parents=True)
        config = h.root / "config.json"
        manifest = h.root / "oss.json"
        manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos_root": str(self.repo.parent),
                    "repos": [
                        {
                            "name": "fixture",
                            "boundary": "oss",
                            "group": "spec",
                            "default_bookmark": "main",
                            "transport": "https",
                            "url": "https://example.invalid/fixture.git",
                        }
                    ],
                }
            )
        )
        config.write_text(
            json.dumps(
                {**json.loads(config.read_text()), "oss_manifest": str(manifest)}
            )
        )
        cfg = h.root / ".config" / "jj"
        cfg.mkdir(parents=True)
        (cfg / "config.toml").write_text(
            '[user]\nname="Fixture"\nemail="fixture@example.invalid"\n'
        )
        self.jj("git", "init", "--colocate", ".")
        (self.repo / "count").write_text("0\n")
        self.jj("commit", "-m", "base")
        self.jj("bookmark", "create", "main", "-r", "@-")
        self.base = self.rev("main")
        self.db = h.root / "tasks.sqlite3"
        self.proof = ["--db", str(self.db), "--task", "review"]

    def jj(self, *args):
        return subprocess.check_output(
            [str(self.binary), *args],
            cwd=self.repo,
            env=self.h.env,
            stderr=subprocess.PIPE,
            text=True,
            timeout=12,
        ).strip()

    def rev(self, name):
        return self.jj("log", "--no-graph", "-r", name, "-T", "commit_id")

    def candidate(self, count):
        (self.repo / "count").write_text(f"{count}\n")
        self.jj("commit", "-m", f"candidate {count}")
        commit = self.rev("@-")
        self.jj("new", self.base)
        return commit

    def evaluate(self, commit, *, accepted, bound=True):
        h = self.h
        task = h.task("review")
        task.update(repo="fixture", base=self.base, objective=f"Check {commit}")
        if bound:
            task["candidate"] = commit
        task["checks"][0].update(
            criterion="Candidate must contain 16",
            argv=[
                sys.executable,
                "-B",
                "-c",
                VERIFY,
                str(self.binary),
                str(self.repo),
                commit,
            ],
        )
        h.answer.write_text(json.dumps({"candidate": commit}))
        h.init(task)
        report = h.cli("run", "review", ok=accepted)
        self.assertEqual(report["state"], "accepted" if accepted else "rejected")
        self.assertEqual(
            report["attempts"][0]["report"]["checks"][0]["evidence"],
            "Observed 16" if accepted else "Observed 17",
        )
        return report["attempts"][0]["run_id"]

    def land(self, commit, *opts, ok=False):
        p = subprocess.run(
            [*self.h.cmd[:4], "land", "fixture", commit, *opts],
            cwd=self.repo,
            env=self.h.env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        self.assertEqual(p.returncode == 0, ok, (p.stdout, p.stderr))
        if ok:
            data = json.loads(p.stdout)
            self.assertTrue(data["landed"])
            return data
        self.assertEqual(self.rev("main"), self.base)
        self.assertEqual(self.rev("@-"), self.base)
        return p.stderr

    def test_original_rejected_task_cannot_be_landed_without_evidence(self):
        bad = self.candidate(17)
        self.evaluate(bad, accepted=False, bound=False)
        self.land(bad, "--apply")
        self.land(bad, "--apply", *self.proof)
        self.assertEqual(self.h.cli("show", "review")["state"], "rejected")

    def test_bound_rejection(self):
        bad = self.candidate(17)
        self.evaluate(bad, accepted=False)
        self.land(bad, "--apply", *self.proof)

    def test_only_accepted_exact_candidate_lands(self):
        other = self.candidate(17)
        good = self.candidate(16)
        run = self.evaluate(good, accepted=True)
        self.land(other, "--apply", *self.proof)
        self.land(good, "--apply", "--db", str(self.db), "--task", "other")
        self.land(good, "--apply")
        receipt = self.h.runs / run / "receipt.json"
        original = receipt.read_bytes()
        receipt.write_text("{}")
        self.land(good, "--apply", *self.proof)
        receipt.write_bytes(original)
        result = self.land(good, "--apply", *self.proof, ok=True)
        self.assertEqual(result["acceptance"]["run_id"], run)
        self.assertEqual(self.rev("main"), good)
        self.assertEqual(self.rev("@-"), good)
        self.land(good, ok=True)
        self.land(good, "--apply", *self.proof, ok=True)

    def test_unbound_success_is_insufficient(self):
        good = self.candidate(16)
        self.evaluate(good, accepted=True, bound=False)
        self.land(good, "--apply", *self.proof)
