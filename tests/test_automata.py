"""Unit tests for scripts/automata.py cohort CLI and supervised delegation."""

from __future__ import annotations

import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "scripts" / "automata.py"


def _find_jj() -> Path:
    found = shutil.which("jj")
    if found:
        return Path(found)
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "bin" / "jj"


JJ = _find_jj()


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
    tmp: Path, name: str, branch: str = "main", env: dict[str, str] | None = None
) -> tuple[Path, str]:
    remote = tmp / f"{name}.git"
    seed = tmp / f"{name}-seed"
    _run(["git", "init", "--bare", "-b", branch, str(remote)], env=env)
    seed.mkdir()
    _run([str(JJ), "--no-pager", "git", "init", "--colocate"], cwd=seed, env=env)
    (seed / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _run([str(JJ), "--no-pager", "describe", "-m", f"init {name}"], cwd=seed, env=env)
    _run(
        [str(JJ), "--no-pager", "bookmark", "set", branch, "-r", "@"],
        cwd=seed,
        env=env,
    )
    _run(
        [str(JJ), "--no-pager", "git", "remote", "add", "origin", str(remote)],
        cwd=seed,
        env=env,
    )
    _run(
        [str(JJ), "--no-pager", "git", "push", "--bookmark", branch], cwd=seed, env=env
    )
    head = _run(
        [str(JJ), "--no-pager", "log", "-r", "@", "--no-graph", "-T", "commit_id"],
        cwd=seed,
        env=env,
    ).stdout.strip()
    return remote, head


class AutomataCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="automata-test-")
        self.tmp = Path(self.td.name)
        self.repos_root = self.tmp / "repos"
        self.runs_dir = self.tmp / "runs"
        self.repos_root.mkdir()
        self.env = dict(os.environ)
        self.env.pop("AUTOMATA_ALLOW_BYTED", None)
        self.env.pop("AUTOMATA_REPOS_ROOT", None)
        self.env.pop("AUTOMATA_RUNS_DIR", None)
        self.env.pop("AUTOMATA_BYTED_MANIFEST", None)
        jj_cfg = self.tmp / "jj-config.toml"
        jj_cfg.write_text(
            '[user]\nname = "Test User"\nemail = "test@example.invalid"\n\n[git]\ncolocate = true\n',
            encoding="utf-8",
        )
        self.env["JJ_CONFIG"] = str(jj_cfg)
        self.env["PATH"] = str(JJ.parent) + os.pathsep + self.env.get("PATH", "")
        self.remote_oss, self.head_oss = _make_bare_remote_and_seed(
            self.tmp, "demo_oss", "main", env=self.env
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

    def test_oss_selection_ignores_legacy_overlay_and_unlisted_directories(
        self,
    ) -> None:
        checkout = self.repos_root / "demo_oss"
        checkout.mkdir()
        (self.repos_root / "unlisted").mkdir()
        self.byted_manifest.write_text(
            json.dumps({"repos": [{"name": "demo_oss", "boundary": "byted"}]}),
            encoding="utf-8",
        )
        listed = self._cli("list", "demo_oss", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(json.loads(listed.stdout)["count"], 1)
        result = self._cli("path", "demo_oss")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(checkout))
        for name in ("unlisted", "../repos", str(checkout)):
            with self.subTest(name=name):
                result = self._cli("path", name)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(json.loads(result.stderr)["error"], "boundary_denied")
                self.assertFalse(result.stdout)

    def test_named_profiles_use_visible_repos_before_assembly(self) -> None:
        profiles = self.tmp / "profiles"
        profiles.mkdir()
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg["profiles_dir"] = str(profiles)
        cfg.pop("byted_manifest")
        cfg["providers"] = [
            {"name": "hidden", "boundary": "byted", "provider_manifest": "missing"}
        ]
        self.config_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.manifest.write_text(
            json.dumps({"repos": [{"name": "demo_oss", "boundary": "oss"}]}),
            encoding="utf-8",
        )
        visible = {"path": "/old/demo_oss", "label": "Public", "branch": "topic"}
        hidden = {"path": "unlisted", "label": "demo_oss"}
        profile = profiles / "mixed.json"
        profile.write_text(
            json.dumps({"name": "mixed", "repositories": [hidden, visible]}),
            encoding="utf-8",
        )
        traversal = self._cli("hydrate-profile", "../profiles/mixed")
        self.assertEqual(traversal.returncode, 2, traversal.stderr)
        result = self._cli("hydrate-profile", "mixed")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout)["repositories"],
            [{**visible, "path": str(self.repos_root / "demo_oss")}],
        )
        dest = self.tmp / "assembled"
        previous = dest / "workspace" / "previous"
        previous.parent.mkdir(parents=True)
        previous.write_text("keep", encoding="utf-8")
        for rows in ({"repositories": [hidden]}, {"repos": ["unlisted"]}):
            with self.subTest(rows=rows):
                profile.write_text(
                    json.dumps({"name": "mixed", **rows}), encoding="utf-8"
                )
                result = self._cli("assemble", "mixed", "--dest", str(dest))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(json.loads(result.stderr)["error"], "boundary_denied")
                self.assertEqual(previous.read_text(encoding="utf-8"), "keep")
                self.assertFalse((dest / "profile.json").exists())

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
        _run([str(JJ), "--no-pager", "new", "main"], cwd=seed, env=self.env)
        (seed / "NEXT.md").write_text("next\n", encoding="utf-8")
        _run(
            [str(JJ), "--no-pager", "describe", "-m", "second commit"],
            cwd=seed,
            env=self.env,
        )
        _run(
            [str(JJ), "--no-pager", "bookmark", "set", "main", "-r", "@"],
            cwd=seed,
            env=self.env,
        )
        _run(
            [str(JJ), "--no-pager", "git", "push", "--bookmark", "main"],
            cwd=seed,
            env=self.env,
        )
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
            env=self.env,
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

    def test_delegate_file_backed_large_payload_and_redaction(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        tools = self.tmp / "fake-file-via"
        tools.mkdir()
        worker = tools / "paimodex"
        # Worker extracts the delegated_result.json path from the prompt and writes >25KB JSON
        # containing a secret SSH URL to verify both no-truncation and file-level redaction.
        worker.write_text(
            "#!/usr/bin/env python3\n"
            "import json, re, sys\n"
            "from pathlib import Path\n"
            "prompt = sys.argv[-1]\n"
            "m = re.search(r'>\\s*(\\S+delegated_result\\.json)', prompt)\n"
            "assert m, prompt\n"
            'out = Path(m.group(1).strip("\'"))\n'
            "padding = 'x' * 28000\n"
            "payload = {\n"
            "    'schema': 'automata.audit/v1',\n"
            "    'boundary': 'byted',\n"
            "    'ok': True,\n"
            "    'count': 1,\n"
            "    'results': [{\n"
            "        'name': 'demo_byted_large',\n"
            "        'group': 'substrate',\n"
            "        'boundary': 'byted',\n"
            "        'default_bookmark': 'main',\n"
            "        'ok': True,\n"
            "        'checks': {'colocated': True, 'jj_clean': True, 'bookmark_state': 'synced', 'head': 'abc123def456'},\n"
            "        'errors': ['git@code.byted.org:secret/large.git', padding],\n"
            "    }],\n"
            "}\n"
            "out.write_text(json.dumps(payload), encoding='utf-8')\n"
            "print('codex\\n{\"exit_code\":0}\\ntokens used\\n12')\n",
            encoding="utf-8",
        )
        worker.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]

        merged = self._cli("audit", "--boundary", "all", "--via", "paimodex")
        self.assertEqual(merged.returncode, 0, merged.stderr)
        mdata = json.loads(merged.stdout)
        self.assertTrue(mdata["ok"])
        self.assertEqual(mdata["count"], 2)
        run_id = mdata["supervision_run_id"]
        by_name = {r["name"]: r for r in mdata["results"]}
        self.assertIn("demo_byted_large", by_name)
        self.assertEqual(
            by_name["demo_byted_large"]["errors"][0], "ssh://code.byted.org/[redacted]"
        )
        self.assertEqual(len(by_name["demo_byted_large"]["errors"][1]), 28000)

        ins = self._cli("inspect", run_id, "--json")
        self.assertEqual(ins.returncode, 0)
        receipt = json.loads(ins.stdout)
        self.assertIn("byted_ssh_url", receipt["leak_flags"])
        result_file = Path(receipt["run_dir"]) / "delegated_result.json"
        self.assertEqual(stat.S_IMODE(result_file.stat().st_mode), 0o600)
        self.assertNotIn("secret/large.git", result_file.read_text(encoding="utf-8"))

    def test_native_assemble_estate_and_mainline_without_devx(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        # Point config at a nonexistent devx worktree + custom profile containing demo_oss
        profiles = self.tmp / "profiles"
        profiles.mkdir()
        (profiles / "demo.json").write_text(
            json.dumps({"name": "demo", "title": "Demo OSS", "repos": ["demo_oss"]}),
            encoding="utf-8",
        )
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg["profiles_dir"] = str(profiles)
        cfg["devx_worktree"] = str(self.tmp / "no-such-devx")
        self.config_path.write_text(json.dumps(cfg), encoding="utf-8")

        hyd_dest = self.tmp / "hyd-out"
        hyd = self._cli(
            "assemble", "demo", "--mode", "hydrate", "--dest", str(hyd_dest), "--json"
        )
        self.assertEqual(hyd.returncode, 0, hyd.stderr)
        hdata = json.loads(hyd.stdout)
        self.assertTrue(hdata["ok"])
        self.assertEqual(hdata["engine"], "automata_ops.workspace")
        self.assertTrue((hyd_dest / "workspace" / "demo.code-workspace").is_file())

        est_dest = self.tmp / "est-out"
        est = self._cli(
            "assemble", "demo", "--mode", "estate", "--dest", str(est_dest), "--json"
        )
        self.assertEqual(est.returncode, 0, est.stderr)
        edata = json.loads(est.stdout)
        self.assertTrue(edata["ok"])
        self.assertEqual(edata["engine"], "automata_ops.estate")
        key = edata["key"]
        self.assertEqual(len(key), 64)

        # Standalone estate push -> pull -> resume -> fork
        blob_dir = self.tmp / "blobstore"
        pulled_archive = self.tmp / "pulled-archive"
        archive_dir = est_dest / "archive"
        push = self._cli(
            "estate",
            "push",
            str(archive_dir),
            "--store-dir",
            str(blob_dir),
            "--key-prefix",
            "unit/v1",
            "--json",
        )
        self.assertEqual(push.returncode, 0, push.stderr)
        pull = self._cli(
            "estate",
            "pull",
            str(pulled_archive),
            "--store-dir",
            str(blob_dir),
            "--key-prefix",
            "unit/v1",
            "--key",
            key,
            "--json",
        )
        self.assertEqual(pull.returncode, 0, pull.stderr)
        resumed = self.tmp / "resumed"
        res = self._cli("estate", "resume", str(pulled_archive), str(resumed), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((resumed / "repo" / "demo_oss" / "README.md").is_file())
        forked = self.tmp / "forked"
        frk = self._cli(
            "estate", "fork", str(pulled_archive), str(forked), "--key", key, "--json"
        )
        self.assertEqual(frk.returncode, 0, frk.stderr)
        self.assertTrue((forked / "repo" / "demo_oss" / "README.md").is_file())

        # Native mainline audit & apply against a clean Git checkout + bare remote
        git_remote = self.tmp / "ml-remote.git"
        git_seed = self.tmp / "ml-seed"
        git_wt = self.tmp / "ml-wt"
        _run(["git", "init", "--bare", "-b", "main", str(git_remote)])
        _run(["git", "clone", str(git_remote), str(git_seed)])
        (git_seed / "a.txt").write_text("v1\n", encoding="utf-8")
        _run(["git", "-C", str(git_seed), "config", "user.email", "t@example.com"])
        _run(["git", "-C", str(git_seed), "config", "user.name", "test"])
        _run(["git", "-C", str(git_seed), "add", "a.txt"])
        _run(["git", "-C", str(git_seed), "commit", "-m", "v1"])
        _run(["git", "-C", str(git_seed), "push", "origin", "main"])
        _run(["git", "clone", str(git_remote), str(git_wt)])
        (git_seed / "b.txt").write_text("v2\n", encoding="utf-8")
        _run(["git", "-C", str(git_seed), "add", "b.txt"])
        _run(["git", "-C", str(git_seed), "commit", "-m", "v2"])
        _run(["git", "-C", str(git_seed), "push", "origin", "main"])

        ml_audit = self._cli(
            "mainline",
            "audit",
            str(git_wt),
            "--remote-url",
            str(git_remote),
            "--branch",
            "main",
            "--json",
        )
        self.assertEqual(ml_audit.returncode, 0, ml_audit.stderr)
        self.assertTrue(json.loads(ml_audit.stdout)["ok"])
        ml_apply = self._cli(
            "mainline",
            "apply",
            str(git_wt),
            "--remote-url",
            str(git_remote),
            "--branch",
            "main",
            "--json",
        )
        self.assertEqual(ml_apply.returncode, 0, ml_apply.stderr)
        self.assertTrue((git_wt / "b.txt").is_file())

    def test_provider_protocol_hydrate_and_blobstore(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        # 1. Restricted provider pointing to a nonexistent file is NEVER opened without --allow-byted
        cfg_data = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg_data.pop("byted_manifest", None)
        cfg_data["providers"] = [
            {
                "name": "fake-byted",
                "boundary": "byted",
                "provider_manifest": str(
                    self.tmp / "nonexistent" / "automata.provider.json"
                ),
            }
        ]
        self.config_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        p_del = self._cli("providers", "--json")
        self.assertEqual(p_del.returncode, 0, p_del.stderr)
        pdata = json.loads(p_del.stdout)
        self.assertEqual(len(pdata["providers"]), 1)
        self.assertEqual(pdata["providers"][0]["status"], "delegated")
        # Blobstore usage without --allow-byted fails closed with exit 2
        denied_bs = self._cli(
            "estate",
            "push",
            str(self.tmp / "unused"),
            "--blobstore",
            "mock-store",
            "--json",
        )
        self.assertEqual(denied_bs.returncode, 2)
        self.assertIn("boundary_denied", denied_bs.stderr)

        # 2. Valid synthetic provider manifest loaded with --allow-byted
        prov_root = self.tmp / "prov"
        (prov_root / "cohorts" / "profiles").mkdir(parents=True)
        (prov_root / "scripts").mkdir(parents=True)
        backing = self.tmp / "mock-backing"
        (prov_root / "cohorts" / "private.json").write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "priv_repo",
                            "boundary": "byted",
                            "group": "substrate",
                            "default_bookmark": "main",
                            "transport": "ssh",
                            "url": "git@code.byted.org:example/priv_repo.git",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (prov_root / "cohorts" / "profiles" / "fleet.json").write_text(
            json.dumps({"name": "fleet", "title": "Fleet", "repos": ["priv_repo"]}),
            encoding="utf-8",
        )
        adapter = prov_root / "scripts" / "mock-store"
        adapter.write_text(
            "#!/usr/bin/env python3\n"
            "import shutil, sys\n"
            "from pathlib import Path\n"
            f"backing = Path({str(backing)!r})\n"
            "op, key, local = sys.argv[1], sys.argv[2], Path(sys.argv[3])\n"
            "extra = sys.argv[4:]\n"
            "assert extra == ['--tag', 'v1'], extra\n"
            "target = backing / key\n"
            "if op == 'put':\n"
            "    target.parent.mkdir(parents=True, exist_ok=True)\n"
            "    shutil.copy2(local, target)\n"
            "elif op == 'get':\n"
            "    shutil.copy2(target, local)\n"
            "else:\n"
            "    sys.exit(2)\n",
            encoding="utf-8",
        )
        adapter.chmod(0o755)
        prov_manifest = prov_root / "automata.provider.json"
        prov_manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.provider/v1",
                    "name": "fake-byted",
                    "boundary": "byted",
                    "manifest": "cohorts/private.json",
                    "profiles_dir": "cohorts/profiles",
                    "authorized_workers": ["paimodex"],
                    "blobstores": {
                        "mock-store": {"command": ["python3", "./scripts/mock-store"]}
                    },
                }
            ),
            encoding="utf-8",
        )
        cfg_data["providers"] = [
            {
                "name": "fake-byted",
                "boundary": "byted",
                "provider_manifest": str(prov_manifest),
            }
        ]
        self.config_path.write_text(json.dumps(cfg_data), encoding="utf-8")

        p_ok = self._cli("providers", "--allow-byted", "--json")
        self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
        self.assertNotIn("code.byted.org", p_ok.stdout)
        info = json.loads(p_ok.stdout)["providers"][0]
        self.assertEqual(info["status"], "loaded")
        self.assertEqual(info["manifest_count"], 1)
        self.assertEqual(info["profiles"], ["fleet"])
        self.assertEqual(info["blobstores"], ["mock-store"])

        # Provider manifest & profile resolution work through automata
        hp = self._cli("hydrate-profile", "fleet", "--allow-byted")
        self.assertEqual(hp.returncode, 0, hp.stderr)
        self.assertEqual(json.loads(hp.stdout)["repositories"][0]["label"], "priv_repo")

        # Direct `automata hydrate --profile ... --output-name custom`
        custom_profile = self.tmp / "custom-profile.json"
        custom_profile.write_text(
            json.dumps(
                {
                    "name": "custom",
                    "title": "Custom",
                    "repositories": [
                        {"path": "demo_oss", "label": "demo_oss", "branch": "main"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        hyd_out = self.tmp / "custom-ws"
        hyd = self._cli(
            "hydrate",
            "--profile",
            str(custom_profile),
            "--checkout-root",
            str(self.repos_root),
            "--output",
            str(hyd_out),
            "--output-name",
            "renamed",
            "--json",
        )
        self.assertEqual(hyd.returncode, 0, hyd.stderr)
        self.assertTrue((hyd_out / "renamed.code-workspace").is_file())

        # estate push/pull via provider blobstore (with --provider & --allow-byted after subcommand)
        src_dir = self.tmp / "est-src"
        (src_dir / "state").mkdir(parents=True)
        (src_dir / "state" / "note.txt").write_text("hello", encoding="utf-8")
        arc_dir = self.tmp / "est-arc"
        snap = self._cli(
            "estate", "snapshot", str(arc_dir), str(src_dir), "state/note.txt", "--json"
        )
        self.assertEqual(snap.returncode, 0, snap.stderr)
        key = json.loads(snap.stdout)["key"]
        push = self._cli(
            "estate",
            "push",
            str(arc_dir),
            "--key",
            key,
            "--blobstore",
            "mock-store",
            "--blobstore-arg",
            "--tag",
            "--blobstore-arg",
            "v1",
            "--provider",
            str(prov_manifest),
            "--allow-byted",
            "--json",
        )
        self.assertEqual(push.returncode, 0, push.stderr)
        pulled_arc = self.tmp / "est-pulled"
        pull = self._cli(
            "estate",
            "pull",
            str(pulled_arc),
            "--key",
            key,
            "--blobstore",
            "mock-store",
            "--blobstore-arg",
            "--tag",
            "--blobstore-arg",
            "v1",
            "--provider",
            str(prov_manifest),
            "--allow-byted",
            "--json",
        )
        self.assertEqual(pull.returncode, 0, pull.stderr)
        restored = self.tmp / "est-restored"
        res = self._cli("estate", "resume", str(pulled_arc), str(restored), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(
            (restored / "state" / "note.txt").read_text(encoding="utf-8"), "hello"
        )


if __name__ == "__main__":
    unittest.main()
