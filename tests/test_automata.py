"""Unit tests for scripts/automata.py cohort CLI and supervised delegation."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "scripts" / "automata.py"
JJ = Path.home() / ".local" / "bin" / "jj"


def _run(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
    )


def _make_bare_remote_and_seed(
    tmp: Path, name: str, branch: str = "main"
) -> tuple[Path, str]:
    remote = tmp / f"{name}.git"
    seed = tmp / f"{name}-seed"
    _run(["git", "init", "--bare", "-b", branch, str(remote)])
    seed.mkdir()
    _run([str(JJ), "--no-pager", "git", "init", "--colocate"], cwd=seed)
    (seed / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _run([str(JJ), "--no-pager", "describe", "-m", f"init {name}"], cwd=seed)
    _run([str(JJ), "--no-pager", "bookmark", "set", branch, "-r", "@"], cwd=seed)
    _run(
        [str(JJ), "--no-pager", "git", "remote", "add", "origin", str(remote)], cwd=seed
    )
    _run([str(JJ), "--no-pager", "git", "push", "--bookmark", branch], cwd=seed)
    head = _run(
        [str(JJ), "--no-pager", "log", "-r", "@", "--no-graph", "-T", "commit_id"],
        cwd=seed,
    ).stdout.strip()
    return remote, head


class AutomataCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="automata-test-")
        self.tmp = Path(self.td.name)
        self.repos_root = self.tmp / "repos"
        self.runs_dir = self.tmp / "runs"
        self.repos_root.mkdir()
        self.remote_oss, self.head_oss = _make_bare_remote_and_seed(
            self.tmp, "demo_oss", "main"
        )
        self.manifest = self.tmp / "oss.json"
        self.byted_manifest = self.tmp / "byted.json"
        self.config_path = self.tmp / "config.json"
        self.manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos_root": str(self.repos_root),
                    "byted_manifest": str(self.byted_manifest),
                    "repos": [
                        {
                            "name": "demo_oss",
                            "boundary": "oss",
                            "group": "spec",
                            "default_bookmark": "main",
                            "transport": "file",
                            "url": str(self.remote_oss),
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.byted_manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "demo_byted",
                            "boundary": "byted",
                            "group": "substrate",
                            "default_bookmark": "main",
                            "transport": "ssh",
                            "url": "https://code.byted.org/example/demo_byted.git",
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.config_path.write_text(
            json.dumps(
                {
                    "repos_root": str(self.repos_root),
                    "runs_dir": str(self.runs_dir),
                    "oss_manifest": str(self.manifest),
                    "profiles_dir": str(REPO_ROOT / "cohort" / "profiles"),
                    "byted_manifest": str(self.byted_manifest),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.env = dict(os.environ)
        self.env.pop("AUTOMATA_ALLOW_BYTED", None)
        self.env.pop("AUTOMATA_REPOS_ROOT", None)
        self.env.pop("AUTOMATA_RUNS_DIR", None)
        self.env.pop("AUTOMATA_BYTED_MANIFEST", None)

    def tearDown(self) -> None:
        self.td.cleanup()

    def _cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return _run(
            [sys.executable, str(CLI), "--config", str(self.config_path), *args],
            env=self.env,
        )

    def test_boundary_guard_denies_byted_and_all(self) -> None:
        for cmd in (
            ("audit", "--boundary", "byted"),
            ("status", "--boundary", "all"),
            ("sync", "--boundary", "byted"),
            ("list", "demo_byted"),
            ("path", "demo_byted"),
        ):
            r = self._cli(*cmd)
            self.assertEqual(
                r.returncode,
                2,
                f"expected exit 2 for {cmd}, got {r.returncode}: {r.stderr}",
            )
            self.assertIn("boundary_denied", r.stderr)

    def test_byted_rejects_https_url(self) -> None:
        r = self._cli("sync", "--boundary", "byted", "--allow-byted", "--json")
        self.assertEqual(r.returncode, 1)
        data = json.loads(r.stdout)
        self.assertFalse(data["ok"])
        self.assertIn("must use ssh", data["results"][0]["error"])

    def test_sync_audit_status_update_exec_and_dirty_skip(self) -> None:
        s = self._cli("sync", "--boundary", "oss", "--json")
        self.assertEqual(s.returncode, 0, s.stdout + s.stderr)
        sdata = json.loads(s.stdout)
        self.assertTrue(sdata["ok"])
        self.assertEqual(sdata["results"][0]["action"], "cloned")

        a = self._cli("audit", "--boundary", "oss", "--json")
        self.assertEqual(a.returncode, 0, a.stdout)
        adata = json.loads(a.stdout)
        self.assertTrue(adata["ok"])
        chk = adata["results"][0]["checks"]
        self.assertTrue(chk["colocated"])
        self.assertTrue(chk["jj_clean"])
        self.assertTrue(chk["bookmark_tracked"])
        self.assertEqual(chk["bookmark_state"], "synced")

        seed = self.tmp / "demo_oss-seed"
        _run([str(JJ), "--no-pager", "new", "main"], cwd=seed)
        (seed / "NEXT.md").write_text("next\n", encoding="utf-8")
        _run([str(JJ), "--no-pager", "describe", "-m", "second commit"], cwd=seed)
        _run([str(JJ), "--no-pager", "bookmark", "set", "main", "-r", "@"], cwd=seed)
        _run([str(JJ), "--no-pager", "git", "push", "--bookmark", "main"], cwd=seed)
        new_head = _run(
            [
                str(JJ),
                "--no-pager",
                "log",
                "-r",
                "main",
                "--no-graph",
                "-T",
                "commit_id",
            ],
            cwd=seed,
        ).stdout.strip()

        u = self._cli("update", "--boundary", "oss", "--json")
        self.assertEqual(u.returncode, 0, u.stdout + u.stderr)
        udata = json.loads(u.stdout)
        self.assertEqual(udata["results"][0]["action"], "updated")
        self.assertEqual(udata["results"][0]["head"], new_head[:12])

        p = self._cli("path", "demo_oss")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(Path(p.stdout.strip()), self.repos_root / "demo_oss")
        ex = self._cli("exec", "--group", "spec", "--", "cat", "NEXT.md")
        self.assertEqual(ex.returncode, 0, ex.stderr)
        self.assertIn("next", ex.stdout)
        ls = self._cli("list", "--json")
        self.assertEqual(ls.returncode, 0)
        self.assertEqual(json.loads(ls.stdout)["count"], 1)

        (self.repos_root / "demo_oss" / "DIRTY.txt").write_text(
            "dirty\n", encoding="utf-8"
        )
        sd = self._cli("sync", "--boundary", "oss", "--json")
        self.assertEqual(sd.returncode, 1)
        self.assertEqual(json.loads(sd.stdout)["results"][0]["action"], "skipped_dirty")
        ad = self._cli("audit", "--boundary", "oss", "--json")
        self.assertEqual(ad.returncode, 1)
        self.assertFalse(json.loads(ad.stdout)["results"][0]["checks"]["jj_clean"])

    def test_linked_git_worktree_rejected_by_audit(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        repo_dir = self.repos_root / "demo_oss"
        wt_dir = self.tmp / "linked-wt"
        r = _run(
            [
                "git",
                "-C",
                str(repo_dir),
                "worktree",
                "add",
                "--detach",
                str(wt_dir),
                "HEAD",
            ]
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        ad = self._cli("audit", "--boundary", "oss", "--json")
        self.assertEqual(ad.returncode, 1)
        errs = json.loads(ad.stdout)["results"][0]["errors"]
        self.assertTrue(any("linked git worktree" in e for e in errs), errs)

    def test_hydrate_profile_respects_boundary(self) -> None:
        hp = _run(
            [sys.executable, str(CLI), "hydrate-profile", "all"],
            env=self.env,
        )
        self.assertEqual(hp.returncode, 0, hp.stderr)
        data = json.loads(hp.stdout)
        names = [r["label"] for r in data["repositories"]]
        self.assertEqual(len(names), 21)
        self.assertIn("vignette", names)
        self.assertNotIn("ciel", names)
        self.assertNotIn("devx", names)

    def test_doctor_oss_reports_github_auth_result(self) -> None:
        tools = self.tmp / "tools"
        tools.mkdir()
        gh = tools / "gh"
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]
        for gh_rc in (0, 1):
            with self.subTest(gh_rc=gh_rc):
                gh.write_text(f"#!/bin/sh\nexit {gh_rc}\n", encoding="utf-8")
                gh.chmod(0o700)
                d = self._cli("doctor", "--boundary", "oss", "--json")
                data = json.loads(d.stdout)
                checks = {check["check"]: check["ok"] for check in data["checks"]}
                self.assertEqual(checks["gh_auth"], gh_rc == 0)
                self.assertNotIn("kerberos_tgt", checks)
                self.assertEqual(data["ok"], all(checks.values()))
                self.assertEqual(d.returncode, 0 if data["ok"] else 1)

    def test_delegate_allowlist_redaction_ledger_and_inspect(self) -> None:
        # Unauthorized worker is refused
        bad = self._cli("delegate", "--worker", "rogue", "--", "echo hi")
        self.assertEqual(bad.returncode, 2)

        # Fake authorized worker prints a leaked URL + email + token
        tools = self.tmp / "fake-workers"
        tools.mkdir()
        fake = tools / "paimodex"
        fake.write_text(
            "#!/bin/sh\n"
            "printf 'codex\\n"
            "repo=git@code.byted.org:secret/repo.git user=alice@bytedance.com "
            "tok=ghp_123456789012345678901234\\n"
            "tokens used\\n10\\n'\n",
            encoding="utf-8",
        )
        fake.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]

        res = self._cli(
            "delegate",
            "--worker",
            "paimodex",
            "--scope",
            "unit-redaction",
            "--verify-cmd",
            "true",
            "--json",
            "--",
            "probe",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["verdict"], "ok")
        self.assertEqual(receipt["verify_exit"], 0)
        self.assertIn("byted_ssh_url", receipt["leak_flags"])
        self.assertIn("corp_email", receipt["leak_flags"])
        self.assertIn("github_token", receipt["leak_flags"])
        self.assertNotIn("secret/repo.git", receipt["sanitized_summary"])
        self.assertNotIn("alice@bytedance.com", receipt["sanitized_summary"])
        self.assertNotIn("ghp_123456789012345678901234", receipt["sanitized_summary"])

        # Raw logs are 0600
        raw_out = Path(receipt["run_dir"]) / "raw.out"
        self.assertEqual(stat.S_IMODE(raw_out.stat().st_mode), 0o600)

        # runs & inspect expose the recorded receipt
        runs = self._cli("runs", "--json")
        self.assertEqual(runs.returncode, 0)
        run_list = json.loads(runs.stdout)["runs"]
        self.assertEqual(len(run_list), 1)
        self.assertEqual(run_list[0]["run_id"], receipt["run_id"])
        ins = self._cli("inspect", receipt["run_id"], "--json")
        self.assertEqual(ins.returncode, 0)
        self.assertEqual(json.loads(ins.stdout)["scope"], "unit-redaction")

    def test_delegate_timeout_and_merged_via_audit(self) -> None:
        tools = self.tmp / "fake-via"
        tools.mkdir()
        slow = tools / "paimodex"
        slow.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
        slow.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]
        tout = self._cli(
            "delegate",
            "--worker",
            "paimodex",
            "--timeout",
            "1",
            "--json",
            "--",
            "sleep",
        )
        self.assertEqual(tout.returncode, 1)
        self.assertEqual(json.loads(tout.stdout)["verdict"], "timeout")

        # Sync demo_oss, then run `audit --boundary all --via paimodex`
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        fake_byted_payload = json.dumps(
            {
                "schema": "automata.audit/v1",
                "boundary": "byted",
                "ok": True,
                "count": 1,
                "results": [
                    {
                        "name": "demo_byted",
                        "group": "substrate",
                        "boundary": "byted",
                        "default_bookmark": "main",
                        "ok": True,
                        "checks": {
                            "colocated": True,
                            "jj_clean": True,
                            "bookmark_state": "synced",
                            "head": "abc123def456",
                        },
                        "errors": [],
                    }
                ],
            }
        )
        slow.write_text(
            "#!/bin/sh\ncat <<'EOF'\ncodex\n"
            + fake_byted_payload
            + "\ntokens used\n42\nEOF\n",
            encoding="utf-8",
        )
        slow.chmod(0o700)
        merged = self._cli("audit", "--boundary", "all", "--via", "paimodex")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        mdata = json.loads(merged.stdout)
        self.assertTrue(mdata["ok"])
        self.assertEqual(mdata["count"], 2)
        self.assertEqual(mdata["delegated_via"], "paimodex")
        self.assertTrue(mdata["supervision_run_id"])
        self.assertEqual(
            sorted(r["name"] for r in mdata["results"]),
            ["demo_byted", "demo_oss"],
        )


if __name__ == "__main__":
    unittest.main()
