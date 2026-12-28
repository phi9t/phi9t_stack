"""Tests for instance-relative config, agent profiles, policy gate, and hermetic exec."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CLI = REPO_ROOT / "scripts" / "automata.py"


def _write_json(path: Path, doc: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")


def _write_executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o700)


class AgentProfileAndInstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="automata-agents-test-")
        self.tmp = Path(self.td.name).resolve()
        self.instance = self.tmp / "instance"
        self.instance.mkdir()
        self.repos = self.instance / "repos"
        self.repos.mkdir()
        self.runs = self.instance / "runs"
        self.runs.mkdir()
        self.work = self.instance / "work"
        self.work.mkdir()
        self.agents_dir = self.instance / "agents"
        (self.agents_dir / "prompts").mkdir(parents=True)
        self.bins = self.tmp / "bin"
        self.bins.mkdir()
        self.fake_home = self.tmp / "isolated-home"
        self.fake_home.mkdir()

        _write_json(
            self.instance / "manifests" / "oss.json",
            {"schema": "automata.manifest/v1", "repos": []},
        )
        _write_json(
            self.instance / "automata.json",
            {
                "instance_id": "test-instance",
                "repos_root": "repos",
                "runs_dir": "runs",
                "work_dir": "work",
                "agents_dir": "agents",
                "notes_dir": "notes",
                "oss_manifest": "manifests/oss.json",
                "profiles_dir": str(REPO_ROOT / "cohort" / "profiles"),
                "providers": [],
            },
        )
        (self.agents_dir / "prompts" / "default-worker.md").write_text(
            "Follow repository AGENTS.md strictly.\n", encoding="utf-8"
        )
        _write_json(
            self.agents_dir / "paimodex.json",
            {
                "worker": "paimodex",
                "transport": "paimodex",
                "default_model": "autogemini",
                "default_chain": [
                    "autogemini",
                    "modelhub/dpsk-v4.1-flash",
                    "agentplan/kimi-k3.1-pro",
                ],
                "allowed_models": [
                    "autogemini",
                    "modelhub/dpsk-v4.1-flash",
                    "agentplan/deepseek-v4.1-flash-1214",
                    "agentplan/kimi-k3.1-pro",
                    "agentplan/glm-5.4",
                    "agentplan/gpt-6.1-sol",
                    "agentplan/gpt-6.2-sol",
                ],
                "default_effort": "medium",
                "allowed_efforts": ["low", "medium", "high", "xhigh"],
                "default_sandbox": "workspace-write",
                "allowed_sandboxes": ["read-only", "workspace-write"],
                "boundaries": ["oss", "byted"],
                "hermetic": {
                    "ignore_user_config": True,
                    "strict_config": True,
                    "ignore_rules": True,
                    "read_memories": False,
                    "subagents": False,
                    "web_search": "disabled",
                },
                "grants": {
                    "ssh": False,
                    "kerberos": False,
                    "network_proxy": False,
                },
                "prompt_file": "prompts/default-worker.md",
            },
        )
        _write_json(
            self.agents_dir / "inkodex.json",
            {
                "worker": "inkodex",
                "transport": "pdx",
                "default_model": "inkling-2-mini",
                "allowed_models": ["inkling-2-mini"],
                "default_effort": "medium",
                "allowed_efforts": ["low", "medium", "high", "xhigh"],
                "default_sandbox": "workspace-write",
                "allowed_sandboxes": ["read-only", "workspace-write"],
                "boundaries": ["oss", "byted"],
                "hermetic": {
                    "ignore_user_config": False,
                    "strict_config": True,
                    "ignore_rules": True,
                    "read_memories": False,
                    "subagents": False,
                    "web_search": "disabled",
                },
                "grants": {
                    "ssh": False,
                    "kerberos": False,
                    "network_proxy": False,
                },
            },
        )

        # Fake paimodex & pdx binaries that record argv + env and write -o last_message.md.
        worker_body = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "argv = sys.argv[1:]\n"
            "if argv == ['status']:\n"
            "    print('inkling-2-mini inkodex x x live')\n"
            "    sys.exit(0)\n"
            "record = {\n"
            "    'argv': argv,\n"
            "    'cwd': str(Path.cwd()),\n"
            "    'env': {k: os.environ.get(k) for k in ('SSH_AUTH_SOCK', 'KRB5CCNAME', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_COLOR', 'TZ', 'LC_ALL')},\n"
            "}\n"
            "Path('artifacts/observed.json').write_text(json.dumps(record), encoding='utf-8')\n"
            "if '-o' in argv:\n"
            "    out = Path(argv[argv.index('-o') + 1])\n"
            "    out.write_text('final message from last_message.md\\n', encoding='utf-8')\n"
            "print('stdout noise')\n"
        )
        _write_executable(self.bins / "paimodex", worker_body)
        _write_executable(self.bins / "pdx", worker_body)

    def tearDown(self) -> None:
        self.td.cleanup()

    def _env(self, **extra: str) -> dict[str, str]:
        env = {
            "HOME": str(self.fake_home),
            "PATH": str(self.bins) + os.pathsep + os.environ.get("PATH", ""),
            "AUTOMATA_INSTANCE_ROOT": str(self.instance),
            "SSH_AUTH_SOCK": "/tmp/fake-ssh.sock",
            "KRB5CCNAME": "FILE:/tmp/fake-krb5",
            "HTTP_PROXY": "http://127.0.0.1:9999",
            "HTTPS_PROXY": "http://127.0.0.1:9999",
            "TMPDIR": str(self.tmp),
        }
        env.update(extra)
        return env

    def _cli(self, *args: str, env_extra: dict[str, str] | None = None):
        return subprocess.run(
            [sys.executable, "-B", str(CLI), *args],
            cwd=str(self.tmp),
            env=self._env(**(env_extra or {})),
            capture_output=True,
            text=True,
            timeout=20,
        )

    def test_instance_relative_config_works_from_isolated_home(self) -> None:
        res = self._cli("list", "--json")
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        data = json.loads(res.stdout)
        self.assertEqual(data["count"], 0)

        doc = self._cli("doctor", "--json")
        self.assertIn(doc.returncode, (0, 1), doc.stderr + doc.stdout)
        checks = {c["check"]: c for c in json.loads(doc.stdout)["checks"]}
        self.assertTrue(checks["instance_root"]["ok"])
        self.assertTrue(checks["agent_profiles"]["ok"])
        self.assertIn("2 valid", checks["agent_profiles"]["detail"])

    def test_instance_config_rejects_symlink_and_work_dir_escape(self) -> None:
        outside = self.tmp / "outside-agents"
        outside.mkdir()
        link = self.instance / "linked-agents"
        link.symlink_to(outside)
        bad_cfg = self.instance / "bad-link.json"
        _write_json(
            bad_cfg,
            {
                "repos_root": "repos",
                "runs_dir": "runs",
                "agents_dir": "linked-agents",
                "oss_manifest": "manifests/oss.json",
            },
        )
        res = self._cli("--config", str(bad_cfg), "list", "--json")
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("path_not_contained", res.stderr)

        in_work = self.instance / "bad-work.json"
        _write_json(
            in_work,
            {
                "repos_root": "repos",
                "runs_dir": "work/runs",
                "work_dir": "work",
                "oss_manifest": "manifests/oss.json",
            },
        )
        res2 = self._cli("--config", str(in_work), "list", "--json")
        self.assertNotEqual(res2.returncode, 0)
        self.assertIn("path_not_contained", res2.stderr)

    def test_paimodex_hermetic_launch_pins_autogemini_and_excludes_ungranted_env(
        self,
    ) -> None:
        task_dir = self.work / "task-a"
        task_dir.mkdir()
        res = self._cli(
            "delegate",
            "--worker",
            "paimodex",
            "--scope",
            "smoke",
            "--sandbox",
            "read-only",
            "--effort",
            "high",
            "--workdir",
            str(task_dir),
            "--json",
            "--",
            "inspect",
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["verdict"], "ok")
        self.assertEqual(receipt["model"], "autogemini")
        self.assertEqual(receipt["sandbox"], "read-only")
        self.assertEqual(receipt["effort"], "high")
        self.assertEqual(receipt["grants"], [])
        self.assertTrue(receipt["profile_sha256"])
        self.assertEqual(
            receipt["sanitized_summary"], "final message from last_message.md"
        )

        run_dir = self.runs / receipt["run_id"]
        observed = json.loads(
            (run_dir / "estate" / "artifacts" / "observed.json").read_text(
                encoding="utf-8"
            )
        )
        argv = observed["argv"]
        self.assertEqual(argv[:2], ["codex", "exec"])
        self.assertIn("--ignore-user-config", argv)
        self.assertIn("--strict-config", argv)
        self.assertIn("--ignore-rules", argv)
        self.assertIn("--no-read-memories", argv)
        self.assertIn("--no-subagents", argv)
        self.assertEqual(argv[argv.index("--web-search") + 1], "disabled")
        self.assertEqual(argv[argv.index("--model") + 1], "autogemini")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        self.assertEqual(argv[argv.index("-C") + 1], str(task_dir))
        self.assertIn(str(run_dir / "estate"), argv)
        self.assertEqual(argv[argv.index("-o") + 1], str(run_dir / "last_message.md"))
        self.assertTrue(argv[-1].startswith("Follow repository AGENTS.md strictly."))
        self.assertTrue(argv[-1].endswith("\n\ninspect"))

        # Ungranted auth & proxy vars are omitted from worker_env AND excluded in Codex tool shell.
        self.assertIsNone(observed["env"]["SSH_AUTH_SOCK"])
        self.assertIsNone(observed["env"]["KRB5CCNAME"])
        self.assertIsNone(observed["env"]["HTTP_PROXY"])
        exclude_arg = next(
            a for a in argv if a.startswith("shell_environment_policy.exclude=")
        )
        excluded = json.loads(exclude_arg.split("=", 1)[1])
        self.assertIn("SSH_AUTH_SOCK", excluded)
        self.assertIn("KRB5CCNAME", excluded)
        self.assertIn("HTTP_PROXY", excluded)

        run_meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run_meta["model"], "autogemini")
        self.assertEqual(run_meta["profile_sha256"], receipt["profile_sha256"])

    def test_pdx_hermetic_launch_omits_ignore_user_config(self) -> None:
        res = self._cli(
            "delegate",
            "--worker",
            "inkodex",
            "--scope",
            "pdx-smoke",
            "--json",
            "--",
            "check",
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["model"], "inkling-2-mini")
        self.assertEqual(receipt["sandbox"], "workspace-write")
        self.assertEqual(receipt["effort"], "medium")
        self.assertFalse(receipt["hermetic"]["ignore_user_config"])

        run_dir = self.runs / receipt["run_id"]
        observed = json.loads(
            (run_dir / "estate" / "artifacts" / "observed.json").read_text(
                encoding="utf-8"
            )
        )
        argv = observed["argv"]
        self.assertEqual(argv[0], "exec")
        self.assertNotIn("--ignore-user-config", argv)
        self.assertIn("--strict-config", argv)
        self.assertIn("--ignore-rules", argv)
        self.assertEqual(argv[argv.index("--model") + 1], "inkling-2-mini")
        self.assertEqual(argv[argv.index("--sandbox") + 1], "workspace-write")

    def test_refused_launches_create_zero_runs_and_exit_2(self) -> None:
        cases = [
            (["--worker", "paimodex", "--model", "agentplan/gpt-6.2-astra"], "denied"),
            (["--worker", "paimodex", "--model", "modelhub/gemini-4-neon"], "denied"),
            (
                ["--worker", "paimodex", "--model", "modelhub/gemini-4-neon-sg"],
                "denied",
            ),
            (["--worker", "paimodex", "--effort", "max"], "denied"),
            (["--worker", "paimodex", "--grant", "ssh"], "denied"),
            (
                [
                    "--worker",
                    "paimodex",
                    "--sandbox",
                    "workspace-write",
                    "--workdir",
                    str(self.repos),
                ],
                "canonical repos/",
            ),
        ]
        for flags, expected_msg in cases:
            with self.subTest(flags=flags):
                res = self._cli("delegate", *flags, "--json", "--", "hello")
                self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
                receipt = json.loads(res.stdout)
                self.assertEqual(receipt["verdict"], "refused")
                self.assertIn(expected_msg, receipt["error"])
                self.assertEqual(list(self.runs.iterdir()), [])

    def test_profile_boundary_intersection_narrows_and_cannot_widen(self) -> None:
        _write_json(
            self.agents_dir / "paimodex.json",
            {
                "worker": "paimodex",
                "transport": "paimodex",
                "default_model": "autogemini",
                "allowed_models": ["autogemini"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only"],
                "boundaries": ["oss"],
                "hermetic": {"ignore_user_config": True},
                "grants": {},
            },
        )
        res = self._cli(
            "delegate",
            "--worker",
            "paimodex",
            "--allow-byted",
            "--json",
            "--",
            "hello",
        )
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["verdict"], "refused")
        self.assertIn("denies boundary", receipt["error"])
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_invalid_pdx_profile_with_ignore_user_config_fails_closed(self) -> None:
        _write_json(
            self.agents_dir / "inkodex.json",
            {
                "worker": "inkodex",
                "transport": "pdx",
                "default_model": "inkling-2-mini",
                "allowed_models": ["inkling-2-mini"],
                "default_sandbox": "workspace-write",
                "allowed_sandboxes": ["workspace-write"],
                "boundaries": ["oss"],
                "hermetic": {"ignore_user_config": True},
                "grants": {},
            },
        )
        res = self._cli("delegate", "--worker", "inkodex", "--json", "--", "hello")
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertEqual(json.loads(res.stdout)["verdict"], "refused")
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_task_shares_fail_closed_model_policy(self) -> None:
        plan = self.tmp / "plan.json"
        _write_json(
            plan,
            {
                "schema": "automata.tasks/v1",
                "tasks": [
                    {
                        "id": "bad-model-task",
                        "repo": "fixture",
                        "base": "0" * 40,
                        "worker": "paimodex",
                        "model": "agentplan/gpt-6.2-astra",
                        "objective": "should refuse",
                        "scope": "private",
                        "checks": [
                            {
                                "id": "ok",
                                "criterion": "ok",
                                "argv": [
                                    sys.executable,
                                    "-c",
                                    'print(\'{"pass":true,"evidence":"ok"}\')',
                                ],
                            }
                        ],
                    }
                ],
            },
        )
        db = self.tmp / "tasks.db"
        init = self._cli("task", "--db", str(db), "init", str(plan))
        self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
        run = self._cli("task", "--db", str(db), "run")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        data = json.loads(run.stdout)
        self.assertEqual(data["state"], "refused")
        self.assertEqual(list(self.runs.iterdir()), [])
        self.assertEqual(stat.S_IMODE(db.lstat().st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
