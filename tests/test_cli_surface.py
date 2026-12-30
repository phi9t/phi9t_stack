"""Hermetic unit tests for the simplified 6-noun Automata CLI surface."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "automata.py"

EXPECTED_NOUNS = ("repo", "agent", "run", "workflow", "estate", "check")
LEGACY_COMMANDS = (
    "list",
    "status",
    "audit",
    "sync",
    "update",
    "doctor",
    "hydrate-profile",
    "assemble",
    "hydrate",
    "providers",
    "mainline",
    "land",
    "path",
    "exec",
    "agents",
    "workers",
    "delegate",
    "task",
    "runs",
    "inspect",
    "durable",
    "enforce",
)

JJ_BIN = (
    str(Path.home() / ".local" / "bin" / "jj")
    if (Path.home() / ".local" / "bin" / "jj").is_file()
    else "jj"
)


class TestCliSurface(unittest.TestCase):
    def _make_instance(self, root: Path) -> tuple[Path, Path]:
        instance = root / "automata"
        repos = instance / "repos"
        runs = instance / "runs"
        work = instance / "work"
        cache = instance / "cache"
        agents_dir = instance / "agents"
        for d in (repos, runs, work, cache, agents_dir):
            d.mkdir(parents=True)
        os.chmod(runs, 0o700)

        demo = repos / "demo"
        demo.mkdir()
        subprocess.run(
            [JJ_BIN, "--no-pager", "git", "init", "--colocate", str(demo)],
            capture_output=True,
            text=True,
            check=True,
        )
        (demo / "README.md").write_text("demo\n", encoding="utf-8")
        for args in (
            ("describe", "-m", "base"),
            ("bookmark", "set", "main", "-r", "@"),
            ("new", "main"),
        ):
            subprocess.run(
                [JJ_BIN, "--no-pager", "-R", str(demo), *args],
                capture_output=True,
                text=True,
                check=True,
            )

        manifest = instance / "oss.json"
        manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos_root": str(repos),
                    "repos": [
                        {
                            "name": "demo",
                            "boundary": "oss",
                            "group": "spec",
                            "default_bookmark": "main",
                            "transport": "https",
                            "url": "https://example.invalid/demo.git",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        cfg = instance / "automata.json"
        cfg.write_text(
            json.dumps(
                {
                    "schema": "automata.config/v1",
                    "repos_root": "repos",
                    "runs_dir": "runs",
                    "work_dir": "work",
                    "cache_dir": "cache",
                    "agents_dir": "agents",
                    "allowed_boundaries": ["oss"],
                }
            ),
            encoding="utf-8",
        )
        return instance, cfg

    def _run(
        self,
        *args: str,
        instance: Path | None = None,
        cfg: Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, "-B", str(CLI)]
        if cfg is not None:
            cmd.extend(["--config", str(cfg)])
        if instance is not None:
            cmd.extend(["--manifest", str(instance / "oss.json")])
        cmd.extend(args)
        env = dict(os.environ)
        env.pop("AUTOMATA_AGENTS_DIR", None)
        env.pop("AUTOMATA_TEMPORAL_BIN", None)
        if instance is not None:
            env["HOME"] = str(instance)
            env["AUTOMATA_INSTANCE_ROOT"] = str(instance)
        return subprocess.run(
            cmd,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_root_help_shows_only_six_nouns_and_config(self) -> None:
        res = self._run("--help")
        self.assertEqual(res.returncode, 0, res.stderr)
        out = res.stdout
        self.assertIn("{repo,agent,run,workflow,estate,check}", out)
        self.assertIn("--config", out)
        self.assertNotIn("ByteDance", out)
        for hidden_flag in ("--allow-byted", "--manifest", "--provider-boundary"):
            self.assertNotIn(hidden_flag, out)
        for legacy in LEGACY_COMMANDS:
            self.assertNotRegex(out, rf"(?m)^\s+{legacy}\s")
        for noun in EXPECTED_NOUNS:
            self.assertRegex(out, rf"(?m)^\s+{noun}\s")

    def test_grouped_subcommand_help_surfaces(self) -> None:
        wf = self._run("workflow", "-h")
        self.assertEqual(wf.returncode, 0, wf.stderr)
        for name in ("prepare", "run", "promote", "retire", "gc", "engine"):
            self.assertIn(name, wf.stdout)
        self.assertNotIn("task", wf.stdout)
        self.assertNotRegex(wf.stdout, r"(?m)^\s+task\s")
        wf_task = self._run("workflow", "task", "--help")
        self.assertEqual(wf_task.returncode, 0, wf_task.stderr)

        est = self._run("estate", "--help")
        self.assertEqual(est.returncode, 0, est.stderr)
        for name in (
            "snapshot",
            "resume",
            "fork",
            "push",
            "pull",
            "assemble",
            "hydrate",
            "profile",
        ):
            self.assertIn(name, est.stdout)

    def test_grouped_commands_execute(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            instance, cfg = self._make_instance(Path(tmp))
            for argv, schema in (
                (("repo", "list", "--json"), "automata.list/v1"),
                (("agent", "list", "--json"), "automata.agents/v1"),
                (("agent", "--json"), "automata.agents/v1"),
                (("agent", "status", "--json"), "automata.workers/v1"),
                (("run", "list", "--json"), "automata.runs/v1"),
            ):
                res = self._run(*argv, instance=instance, cfg=cfg)
                self.assertEqual(res.returncode, 0, f"{argv}: {res.stderr}")
                self.assertEqual(json.loads(res.stdout)["schema"], schema)

            doc_res = self._run(
                "check", "--doctor", "--json", instance=instance, cfg=cfg
            )
            self.assertIn(doc_res.returncode, (0, 1), doc_res.stderr)
            self.assertEqual(json.loads(doc_res.stdout)["schema"], "automata.doctor/v1")

            path_res = self._run("repo", "path", "demo", instance=instance, cfg=cfg)
            self.assertEqual(path_res.returncode, 0, path_res.stderr)
            self.assertTrue(path_res.stdout.strip().endswith("/demo"))

            enf_res = self._run(
                "check",
                "--enforce",
                "--repo",
                "demo",
                "--json",
                instance=instance,
                cfg=cfg,
            )
            self.assertIn(enf_res.returncode, (0, 1), enf_res.stderr)
            self.assertEqual(
                json.loads(enf_res.stdout)["schema"], "automata.enforce/v1"
            )

            chk_res = self._run(
                "check", "--repo", "demo", "--json", instance=instance, cfg=cfg
            )
            self.assertIn(chk_res.returncode, (0, 1), chk_res.stderr)
            chk = json.loads(chk_res.stdout)
            self.assertEqual(chk["schema"], "automata.check/v1")
            self.assertIn("doctor", chk)
            self.assertIn("enforce", chk)

    def test_legacy_aliases_remain_functional(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            instance, cfg = self._make_instance(Path(tmp))
            for argv, schema in (
                (("list", "--json"), "automata.list/v1"),
                (("agents", "--json"), "automata.agents/v1"),
                (("workers", "--json"), "automata.workers/v1"),
                (("runs", "--json"), "automata.runs/v1"),
                (("--allow-byted", "list", "--json"), "automata.list/v1"),
            ):
                res = self._run(*argv, instance=instance, cfg=cfg)
                self.assertEqual(res.returncode, 0, f"{argv}: {res.stderr}")
                self.assertEqual(json.loads(res.stdout)["schema"], schema)

            doc_res = self._run("doctor", "--json", instance=instance, cfg=cfg)
            self.assertIn(doc_res.returncode, (0, 1), doc_res.stderr)
            self.assertEqual(json.loads(doc_res.stdout)["schema"], "automata.doctor/v1")


if __name__ == "__main__":
    unittest.main()
