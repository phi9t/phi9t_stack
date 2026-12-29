"""Tests for instance-relative config, declarative agent profiles, policy gate, and hermetic exec."""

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
            self.agents_dir / "direct-agent.json",
            {
                "worker": "direct-agent",
                "executable": "direct-cli",
                "exec_args": ["codex", "exec"],
                "transport": "direct-cli",
                "discovery": {"mode": "executable"},
                "default_model": "model-primary",
                "default_chain": ["model-primary", "model-fallback"],
                "allowed_models": ["model-primary", "model-fallback"],
                "default_effort": "medium",
                "allowed_efforts": ["low", "medium", "high", "xhigh"],
                "default_sandbox": "workspace-write",
                "allowed_sandboxes": ["read-only", "workspace-write"],
                "boundaries": ["oss", "private"],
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
            self.agents_dir / "routed-agent.json",
            {
                "worker": "routed-agent",
                "executable": "router-cli",
                "exec_args": ["exec"],
                "transport": "router-cli",
                "discovery": {"mode": "status_command", "args": ["status"]},
                "default_model": "routed-model-v1",
                "allowed_models": ["routed-model-v1"],
                "default_effort": "medium",
                "allowed_efforts": ["low", "medium", "high", "xhigh"],
                "default_sandbox": "workspace-write",
                "allowed_sandboxes": ["read-only", "workspace-write"],
                "boundaries": ["oss", "private"],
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

        worker_body = (
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "argv = sys.argv[1:]\n"
            "if argv == ['status']:\n"
            "    print('routed-model-v1 routed-agent x x live')\n"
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
        _write_executable(self.bins / "direct-cli", worker_body)
        _write_executable(self.bins / "router-cli", worker_body)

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

    def test_new_agent_profile_registers_without_modifying_cli(self) -> None:
        _write_executable(
            self.bins / "custom-cli",
            f"#!{sys.executable}\nimport sys\nprint('custom ok')\n",
        )
        _write_json(
            self.agents_dir / "custom-agent.json",
            {
                "worker": "custom-agent",
                "executable": "custom-cli",
                "exec_args": ["run"],
                "transport": "custom",
                "discovery": {"mode": "executable"},
                "default_model": "custom-m1",
                "allowed_models": ["custom-m1"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only"],
                "boundaries": ["oss"],
                "hermetic": {"ignore_user_config": True},
                "grants": {},
            },
        )
        listed = json.loads(self._cli("workers", "--json").stdout)["workers"]
        names = [row["worker"] for row in listed]
        self.assertIn("custom-agent", names)
        res = self._cli("delegate", "--worker", "custom-agent", "--json", "--", "ping")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["worker"], "custom-agent")
        self.assertEqual(receipt["model"], "custom-m1")
        self.assertEqual(receipt["sandbox"], "read-only")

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

    def test_direct_agent_hermetic_launch_pins_model_and_excludes_ungranted_env(
        self,
    ) -> None:
        task_dir = self.work / "task-a"
        task_dir.mkdir()
        res = self._cli(
            "delegate",
            "--worker",
            "direct-agent",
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
        self.assertEqual(receipt["model"], "model-primary")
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
        self.assertEqual(argv[argv.index("--model") + 1], "model-primary")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        self.assertEqual(argv[argv.index("-C") + 1], str(task_dir))
        self.assertIn(str(run_dir / "estate"), argv)
        self.assertEqual(argv[argv.index("-o") + 1], str(run_dir / "last_message.md"))
        self.assertTrue(argv[-1].startswith("Follow repository AGENTS.md strictly."))
        self.assertTrue(argv[-1].endswith("\n\ninspect"))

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
        self.assertEqual(run_meta["model"], "model-primary")
        self.assertEqual(run_meta["profile_sha256"], receipt["profile_sha256"])

    def test_routed_agent_omits_ignore_user_config_per_profile(self) -> None:
        res = self._cli(
            "delegate",
            "--worker",
            "routed-agent",
            "--scope",
            "routed-smoke",
            "--json",
            "--",
            "check",
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["model"], "routed-model-v1")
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
        self.assertEqual(argv[argv.index("--model") + 1], "routed-model-v1")
        self.assertEqual(argv[argv.index("--sandbox") + 1], "workspace-write")

    def test_refused_launches_create_zero_runs_and_exit_2(self) -> None:
        cases = [
            (["--worker", "direct-agent", "--model", "disallowed-model"], "denied"),
            (["--worker", "direct-agent", "--effort", "max"], "denied"),
            (["--worker", "direct-agent", "--grant", "ssh"], "denied"),
            (["--worker", "unconfigured-agent"], "unauthorized"),
            (
                [
                    "--worker",
                    "direct-agent",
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
            self.agents_dir / "direct-agent.json",
            {
                "worker": "direct-agent",
                "executable": "direct-cli",
                "exec_args": ["codex", "exec"],
                "default_model": "model-primary",
                "allowed_models": ["model-primary"],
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
            "direct-agent",
            "--allow-boundary",
            "private",
            "--json",
            "--",
            "hello",
        )
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["verdict"], "refused")
        self.assertIn("denies boundary", receipt["error"])
        self.assertEqual(list(self.runs.iterdir()), [])

    def _native_agent(self) -> None:
        cfg = self.instance / "automata.json"
        hidden = {
            "name": "hidden",
            "boundary": "private",
            "provider_manifest": "hidden/source.json",
            "authorized_workers": ["other"],
        }
        _write_json(cfg, dict(json.loads(cfg.read_text()), providers=[hidden]))
        _write_json(
            self.instance / "manifests" / "oss.json",
            {
                "repos": [
                    {
                        "name": "public",
                        "boundary": "oss",
                        "transport": "file",
                        "url": str(self.tmp / "public"),
                    }
                ]
            },
        )
        (self.repos / "public").mkdir()
        _write_json(
            self.agents_dir / "backends" / "native.json",
            {
                "name": "native",
                "transport": "codex-native",
                "executable": str(self.bins / "native-cli"),
                "exec_args": ["exec", "-c", 'model_provider="sample"'],
                "max_boundaries": ["oss"],
                "ignore_user_config": True,
            },
        )
        _write_json(
            self.agents_dir / "native-test" / "agent.json",
            {
                "name": "native-test",
                "focus": "Native OSS only",
                "repos": ["*"],
                "backend": "native",
                "default_model": "sample-model",
                "allowed_models": ["sample-model"],
                "default_effort": "high",
                "allowed_efforts": ["high"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only", "workspace-write"],
                "boundaries": ["oss"],
                "hermetic": {"ignore_rules": False},
            },
        )
        _write_executable(
            self.bins / "native-cli",
            f"#!{sys.executable}\n"
            "import sys,os,json\n"
            "from pathlib import Path\n"
            "argv=sys.argv[1:]\n"
            "assert not any(k in os.environ for k in ('SSH_AUTH_SOCK','KRB5CCNAME','HTTPS_PROXY','CODEX_HOME','OPENAI_API_KEY'))\n"
            "Path('artifacts/observed.json').write_text(json.dumps(argv))\n"
            "report='OpenAI Codex v1.2.3\\n--------\\nworkdir: estate\\nmodel: sample-model\\nprovider: sample\\napproval: on-request\\nsandbox: read-only\\nreasoning effort: high\\nsession id: 12345678-1234-1234-1234-123456789012\\n--------\\n'\n"
            "case=argv[-1]\n"
            "if case == 'omitted': report=''\n"
            "elif case == 'echo': report='user\\n'+report\n"
            "elif case == 'workspace': report=report.replace('read-only','workspace-write [workdir]')\n"
            "elif case != 'normal': report=report.replace(case,case+'-other')\n"
            "print(report+'user\\n'+case,file=sys.stderr)\n"
            "print('ok')\n",
        )

    def test_native_session_is_observed_not_assumed(self) -> None:
        self._native_agent()
        for case, sandbox in (
            ("normal", "read-only"),
            ("workspace", "workspace-write"),
        ):
            with self.subTest(case=case):
                run = self._cli(
                    "delegate",
                    "--agent",
                    "native-test",
                    "--sandbox",
                    sandbox,
                    "--json",
                    "--",
                    case,
                    env_extra={
                        "CODEX_HOME": str(self.tmp),
                        "OPENAI_API_KEY": "not-real",
                    },
                )
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                receipt = json.loads(run.stdout)
                native = receipt["native_session"]
                self.assertEqual(
                    native["session_id"], "12345678-1234-1234-1234-123456789012"
                )
                self.assertEqual(native["effort"], "high")
                self.assertEqual(native["provider"], "sample")
                self.assertEqual(native["sandbox"], sandbox)
                argv = json.loads(
                    (
                        Path(receipt["run_dir"]) / "estate/artifacts/observed.json"
                    ).read_text()
                )
                self.assertIn("--ignore-user-config", argv)
                self.assertIn("--strict-config", argv)
                self.assertNotIn("--ignore-rules", argv)
                self.assertIn("--ephemeral", argv)
                self.assertEqual(argv[-2:], ["--", case])
                permissions = next(
                    a for a in argv if a.startswith("permissions.automata.filesystem=")
                )
                self.assertIn(str(self.repos / "public"), permissions)
                self.assertNotIn('":root"', permissions)
                self.assertNotIn("hidden", permissions)

    def test_native_session_refuses_an_unverified_success(self) -> None:
        self._native_agent()
        for case in (
            "omitted",
            "echo",
            "sample-model",
            "provider: sample",
            "high",
            "read-only",
            "on-request",
            "session id",
        ):
            with self.subTest(case=case):
                run = self._cli(
                    "delegate", "--agent", "native-test", "--json", "--", case
                )
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                receipt = json.loads(run.stdout)
                self.assertEqual(receipt["exit_code"], 0)
                self.assertEqual(receipt["verdict"], "verify_failed")
                self.assertFalse(receipt["ok"])

    def test_native_scope_refused_before_dispatch(self) -> None:
        self._native_agent()
        for flags in (
            ("--allow-boundary", "private"),
            ("--grant", "ssh"),
            ("--grant", "kerberos"),
            ("--grant", "proxy"),
            ("--add-dir", str(self.work)),
            ("--workdir", str(self.repos / "hidden")),
            ("--workdir", str(self.work)),
            ("--model", "alternate"),
            ("--effort", "low"),
            ("--output-schema", str(self.instance / "automata.json")),
        ):
            with self.subTest(flags=flags):
                run = self._cli(
                    "delegate",
                    "--agent",
                    "native-test",
                    *flags,
                    "--json",
                    "--",
                    "normal",
                )
                self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
                self.assertEqual(json.loads(run.stdout)["verdict"], "refused")
        run = self._cli("providers", "--via", "native-test", "--json")
        self.assertEqual(run.returncode, 2, run.stdout + run.stderr)
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_native_task_denies_repository_absent_from_oss_catalog(self) -> None:
        self._native_agent()
        plan = self.tmp / "native-plan.json"
        _write_json(
            plan,
            {
                "schema": "automata.tasks/v1",
                "tasks": [
                    {
                        "id": "audit",
                        "repo": "hidden",
                        "base": "1" * 40,
                        "worker": "native-test",
                        "objective": "Review",
                        "scope": "assigned only",
                        "checks": [
                            {
                                "id": "inspect",
                                "criterion": "check",
                                "argv": [sys.executable, "-c", "pass"],
                            }
                        ],
                    }
                ],
            },
        )
        cmd = ("task", "--db", str(self.tmp / "native.db"))
        init = self._cli(*cmd, "init", str(plan))
        self.assertEqual(init.returncode, 0, init.stdout + init.stderr)
        run = self._cli(*cmd, "run")
        self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
        self.assertEqual(json.loads(run.stdout)["state"], "refused")
        self.assertIn("OSS catalog", run.stdout)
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
                        "worker": "direct-agent",
                        "model": "disallowed-model",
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

    def test_directory_agents_backends_skills_context_and_discovery(self) -> None:
        backends = self.agents_dir / "backends"
        shared_ctx = self.agents_dir / "shared" / "context"
        shared_skills = self.agents_dir / "shared" / "skills" / "shared-helper"
        local_skill = self.agents_dir / "spec-writer" / "skills" / "spec-author"
        other_skill = self.agents_dir / "spec-auditor" / "skills" / "spec-audit"
        shared_ctx.mkdir(parents=True)
        shared_skills.mkdir(parents=True)
        local_skill.mkdir(parents=True)
        other_skill.mkdir(parents=True)

        (shared_ctx / "conventions.md").write_text("Use jj only.\n", encoding="utf-8")
        (shared_skills / "SKILL.md").write_text(
            '---\nname: shared-helper\ndescription: "Shared helper skill."\n---\n\n# Shared\n',
            encoding="utf-8",
        )
        (local_skill / "SKILL.md").write_text(
            '---\nname: spec-author\ndescription: "Author specs."\n---\n\n# Author\n',
            encoding="utf-8",
        )
        (other_skill / "SKILL.md").write_text(
            '---\nname: spec-audit\ndescription: "Audit specs."\n---\n\n# Audit\n',
            encoding="utf-8",
        )

        _write_json(
            backends / "direct-b.json",
            {
                "name": "direct-b",
                "executable": "direct-cli",
                "exec_args": ["codex", "exec"],
                "discovery": {"mode": "executable"},
                "ignore_user_config": True,
                "max_boundaries": ["oss", "private"],
            },
        )
        _write_json(
            backends / "router-b.json",
            {
                "name": "router-b",
                "executable": "router-cli",
                "exec_args": ["exec"],
                "discovery": {"mode": "status_command", "args": ["status"]},
                "ignore_user_config": False,
                "max_boundaries": ["oss"],
                "codex_home_env": "ROUTER_CODEX_HOME",
            },
        )
        _write_json(
            self.agents_dir / "spec-writer" / "agent.json",
            {
                "name": "spec-writer",
                "focus": "Write formal specs and models.",
                "capabilities": ["modeling", "formal-spec"],
                "repos": ["demo-repo"],
                "backend": "direct-b",
                "default_model": "model-primary",
                "allowed_models": ["model-primary"],
                "default_effort": "medium",
                "allowed_efforts": ["low", "medium", "high"],
                "default_sandbox": "workspace-write",
                "allowed_sandboxes": ["read-only", "workspace-write"],
                "boundaries": ["oss"],
                "context": [
                    "context/spec-rules.md",
                    "shared/context/conventions.md",
                ],
                "skills": {
                    "phi9t": ["phi9t-verify"],
                    "shared": ["shared-helper"],
                    "local": True,
                },
            },
        )
        (self.agents_dir / "spec-writer" / "instructions.md").write_text(
            "You are the spec writer.\n", encoding="utf-8"
        )
        (self.agents_dir / "spec-writer" / "context").mkdir(parents=True)
        (self.agents_dir / "spec-writer" / "context" / "spec-rules.md").write_text(
            "Never weaken guards.\n", encoding="utf-8"
        )

        # Router backend emits status rows keyed by provider_worker ("routed-agent").
        _write_json(
            self.agents_dir / "spec-auditor" / "agent.json",
            {
                "name": "spec-auditor",
                "focus": "Audit formal specs read-only.",
                "capabilities": ["review"],
                "repos": ["demo-repo"],
                "backend": "router-b",
                "provider_worker": "routed-agent",
                "default_model": "routed-model-v1",
                "allowed_models": ["routed-model-v1"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only"],
                "boundaries": ["oss"],
                "skills": {"phi9t": ["phi9t-review"], "local": True},
            },
        )
        (self.agents_dir / "spec-auditor" / "instructions.md").write_text(
            "You are the spec auditor.\n", encoding="utf-8"
        )

        # Discovery & filtering.
        filtered = json.loads(
            self._cli(
                "agents",
                "--repo",
                "demo-repo",
                "--capability",
                "modeling",
                "--boundary",
                "oss",
                "--json",
            ).stdout
        )["agents"]
        self.assertEqual([a["name"] for a in filtered], ["spec-writer"])
        self.assertEqual(
            [s["name"] for s in filtered[0]["skills"]],
            ["phi9t-verify", "shared-helper", "spec-author"],
        )

        shown = json.loads(
            self._cli("agents", "show", "spec-auditor", "--json").stdout
        )["agent"]
        self.assertEqual(shown["backend"], "router-b")
        self.assertEqual(shown["provider_worker"], "routed-agent")
        self.assertEqual(shown["status"], "live")
        self.assertEqual(
            [s["name"] for s in shown["skills"]], ["phi9t-review", "spec-audit"]
        )

        # Launch spec-writer with --agent and verify bundle + developer_instructions.
        writer_res = self._cli(
            "delegate",
            "--agent",
            "spec-writer",
            "--sandbox",
            "read-only",
            "--json",
            "--",
            "model check",
        )
        self.assertEqual(
            writer_res.returncode, 0, writer_res.stdout + writer_res.stderr
        )
        writer_receipt = json.loads(writer_res.stdout)
        self.assertEqual(writer_receipt["agent"], "spec-writer")
        self.assertEqual(writer_receipt["backend"], "direct-b")
        self.assertEqual(
            writer_receipt["skills"],
            ["phi9t-verify", "shared-helper", "spec-author"],
        )
        self.assertEqual(
            writer_receipt["context_files"], ["spec-rules.md", "conventions.md"]
        )
        self.assertEqual(writer_receipt["agent_digest"], filtered[0]["agent_digest"])

        run_dir = self.runs / writer_receipt["run_id"]
        bundle = run_dir / "agent"
        self.assertEqual(stat.S_IMODE(bundle.stat().st_mode), 0o500)
        self.assertEqual(
            stat.S_IMODE((bundle / "instructions.md").stat().st_mode), 0o400
        )
        self.assertTrue((bundle / "skills" / "spec-author" / "SKILL.md").is_file())
        self.assertFalse((bundle / "skills" / "spec-audit").exists())
        self.assertTrue((bundle / "context" / "spec-rules.md").is_file())
        self.assertTrue((bundle / "context" / "conventions.md").is_file())

        observed = json.loads(
            (run_dir / "estate" / "artifacts" / "observed.json").read_text(
                encoding="utf-8"
            )
        )
        argv = observed["argv"]
        self.assertIn("skills.include_instructions=false", argv)
        self.assertIn("skills.bundled.enabled=false", argv)
        dev_arg = next(a for a in argv if a.startswith("developer_instructions="))
        dev_text = json.loads(dev_arg.split("=", 1)[1])
        self.assertIn("You are the spec writer.", dev_text)
        self.assertIn("spec-author", dev_text)
        self.assertNotIn("spec-audit", dev_text)
        self.assertIn("spec-rules.md", dev_text)
        self.assertIn("conventions.md", dev_text)

        # Launch spec-auditor and verify codex-home skills materialization + env injection.
        _write_executable(
            self.bins / "router-cli",
            f"#!{sys.executable}\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "if sys.argv[1:] == ['status']:\n"
            "    print('routed-model-v1 routed-agent x x live')\n"
            "    sys.exit(0)\n"
            "Path('artifacts/ch.json').write_text(json.dumps({'ch': os.environ.get('ROUTER_CODEX_HOME'), 'argv': sys.argv[1:]}))\n",
        )
        aud_res = self._cli(
            "delegate",
            "--agent",
            "spec-auditor",
            "--json",
            "--",
            "audit",
        )
        self.assertEqual(aud_res.returncode, 0, aud_res.stdout + aud_res.stderr)
        aud_receipt = json.loads(aud_res.stdout)
        aud_run = self.runs / aud_receipt["run_id"]
        ch_obs = json.loads((aud_run / "estate" / "artifacts" / "ch.json").read_text())
        self.assertEqual(ch_obs["ch"], str(aud_run / "codex-home"))
        self.assertTrue(
            (aud_run / "codex-home" / "skills" / "spec-audit" / "SKILL.md").is_file()
        )
        self.assertFalse((aud_run / "codex-home" / "skills" / "spec-author").exists())

    def test_directory_agent_rejects_widened_boundary_missing_skill_and_symlink(
        self,
    ) -> None:
        backends = self.agents_dir / "backends"
        _write_json(
            backends / "oss-only.json",
            {
                "name": "oss-only",
                "executable": "direct-cli",
                "exec_args": ["codex", "exec"],
                "discovery": {"mode": "executable"},
                "ignore_user_config": True,
                "max_boundaries": ["oss"],
            },
        )
        bad_dir = self.agents_dir / "bad-agent"
        _write_json(
            bad_dir / "agent.json",
            {
                "name": "bad-agent",
                "focus": "Should fail boundary check.",
                "backend": "oss-only",
                "default_model": "m1",
                "allowed_models": ["m1"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only"],
                "boundaries": ["oss", "private"],
            },
        )
        res = self._cli("delegate", "--agent", "bad-agent", "--json", "--", "ping")
        self.assertEqual(res.returncode, 2)
        self.assertEqual(json.loads(res.stdout)["verdict"], "refused")
        self.assertEqual(list(self.runs.iterdir()), [])

        _write_json(
            bad_dir / "agent.json",
            {
                "name": "bad-agent",
                "focus": "Should fail missing skill check.",
                "backend": "oss-only",
                "default_model": "m1",
                "allowed_models": ["m1"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only"],
                "boundaries": ["oss"],
                "skills": {"phi9t": ["does-not-exist"]},
            },
        )
        res2 = self._cli("delegate", "--agent", "bad-agent", "--json", "--", "ping")
        self.assertEqual(res2.returncode, 2)
        self.assertEqual(json.loads(res2.stdout)["verdict"], "refused")
        self.assertEqual(list(self.runs.iterdir()), [])

        outside = self.tmp / "secret.md"
        outside.write_text("outside", encoding="utf-8")
        (bad_dir / "context").mkdir(parents=True, exist_ok=True)
        (bad_dir / "context" / "leak.md").symlink_to(outside)
        _write_json(
            bad_dir / "agent.json",
            {
                "name": "bad-agent",
                "focus": "Should fail symlink check.",
                "backend": "oss-only",
                "default_model": "m1",
                "allowed_models": ["m1"],
                "default_sandbox": "read-only",
                "allowed_sandboxes": ["read-only"],
                "boundaries": ["oss"],
                "context": ["context/leak.md"],
            },
        )
        res3 = self._cli("delegate", "--agent", "bad-agent", "--json", "--", "ping")
        self.assertEqual(res3.returncode, 2)
        self.assertEqual(json.loads(res3.stdout)["verdict"], "refused")
        self.assertEqual(list(self.runs.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
