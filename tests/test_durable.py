"""Tests for `automata durable` CLI routing and fail-closed containment."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "automata.py"


def _write_stub_temporal(path: Path) -> None:
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "print(json.dumps({\n"
        "  'argv': sys.argv[1:],\n"
        "  'instance_root': os.environ.get('AUTOMATA_INSTANCE_ROOT'),\n"
        "  'agents_dir': os.environ.get('AUTOMATA_AGENTS_DIR'),\n"
        "}))\n",
        encoding="utf-8",
    )
    path.chmod(stat.S_IRWXU)


class DurableCliTests(unittest.TestCase):
    def _make_instance(self, root: Path) -> tuple[Path, Path]:
        instance = root / "automata"
        (instance / "repos").mkdir(parents=True)
        (instance / "runs").mkdir(parents=True)
        (instance / "work").mkdir(parents=True)
        (instance / "cache").mkdir(parents=True)
        (instance / "agents").mkdir(parents=True)
        (instance / "tools" / "bin").mkdir(parents=True)
        cfg_path = instance / "automata.json"
        cfg_path.write_text(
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
        return instance, cfg_path

    def _run(
        self, cfg_path: Path, args: list[str], extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "HOME": str(cfg_path.parent)}
        env.pop("AUTOMATA_TEMPORAL_BIN", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(CLI), "--config", str(cfg_path), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_missing_binary_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            instance, cfg = self._make_instance(Path(raw).resolve())
            state = instance / "runs" / "durable" / "m1"
            res = self._run(
                cfg,
                ["durable", "verify", "--state", str(state)],
                extra_env={"PATH": "/usr/bin:/bin"},
            )
            self.assertEqual(res.returncode, 2)
            err = json.loads(res.stderr)
            self.assertEqual(err["error"], "durable_engine_unavailable")

            doc = self._run(
                cfg, ["doctor", "--json"], extra_env={"PATH": "/usr/bin:/bin"}
            )
            payload = json.loads(doc.stdout)
            self.assertFalse(payload["durable_engine"]["available"])
            self.assertEqual(payload["durable_engine"]["engine"], "tokeira-sqlite")

    def test_routes_run_replay_and_reports_doctor(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            instance, cfg = self._make_instance(Path(raw).resolve())
            stub = instance / "tools" / "bin" / "automata-temporal"
            _write_stub_temporal(stub)
            state = instance / "runs" / "durable" / "m1"
            res = self._run(
                cfg,
                ["durable", "run", "--state", str(state), "/tmp/mission.json"],
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            out = json.loads(res.stdout)
            self.assertEqual(
                out["argv"], ["--state", str(state), "run", "/tmp/mission.json"]
            )
            self.assertEqual(out["instance_root"], str(instance))
            self.assertEqual(out["agents_dir"], str(instance / "agents"))

            rep = self._run(cfg, ["durable", "replay", "/tmp/history.json"])
            self.assertEqual(rep.returncode, 0, rep.stderr)
            self.assertEqual(
                json.loads(rep.stdout)["argv"], ["replay", "/tmp/history.json"]
            )

            doc = self._run(cfg, ["doctor", "--json"])
            payload = json.loads(doc.stdout)
            self.assertTrue(payload["durable_engine"]["available"])
            self.assertEqual(payload["durable_engine"]["binary"], str(stub))

    def test_uses_configured_instance_runs_directory(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            instance, cfg = self._make_instance(Path(raw).resolve())
            data = json.loads(cfg.read_text())
            data["runs_dir"] = "execution-records"
            cfg.write_text(json.dumps(data), encoding="utf-8")
            runs = instance / "execution-records"
            runs.mkdir()
            stub = instance / "tools" / "bin" / "automata-temporal"
            _write_stub_temporal(stub)
            state = runs / "durable" / "m1"
            valid = self._run(cfg, ["durable", "verify", "--state", str(state)])
            self.assertEqual(valid.returncode, 0, valid.stderr)
            self.assertEqual(
                json.loads(valid.stdout)["argv"], ["--state", str(state), "verify"]
            )
            wrong = instance / "runs" / "durable" / "m1"
            invalid = self._run(cfg, ["durable", "verify", "--state", str(wrong)])
            self.assertNotEqual(invalid.returncode, 0)
            self.assertEqual(json.loads(invalid.stderr)["error"], "path_not_contained")

    def test_rejects_state_outside_runs_or_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg = self._make_instance(base)
            stub = instance / "tools" / "bin" / "automata-temporal"
            _write_stub_temporal(stub)

            outside = base / "outside"
            res = self._run(cfg, ["durable", "verify", "--state", str(outside)])
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual(json.loads(res.stderr)["error"], "path_not_contained")

            link = instance / "runs" / "link-state"
            target = base / "real"
            target.mkdir()
            link.symlink_to(target)
            res2 = self._run(cfg, ["durable", "verify", "--state", str(link)])
            self.assertNotEqual(res2.returncode, 0)
            self.assertEqual(json.loads(res2.stderr)["error"], "path_not_contained")


if __name__ == "__main__":
    unittest.main()
