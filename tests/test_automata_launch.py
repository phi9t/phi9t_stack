"""Portable managed-runtime launch entrypoint for scripts/automata.py."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.cohort import write_agent_profile

REPO_ROOT = Path(__file__).resolve().parent.parent
ENTRYPOINT = REPO_ROOT / "scripts" / "automata"
CLI = REPO_ROOT / "scripts" / "automata.py"


def _fake_uv(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o700)


VALID_UV = """#!/bin/sh
# Check the actual invocation contract, then use the fixture interpreter.
for flag in run --no-project --offline --no-python-downloads --managed-python --python '>=3.13' python -B; do
    if [ "$1" != "$flag" ]; then
        echo "unexpected uv argument: $1" >&2
        exit 96
    fi
    shift
done
exec {python} -B "$@"
"""

INVALID_UV = """#!/bin/sh
echo "fake uv: no managed python >=3.13 available" >&2
exit 3
"""


class AutomataLaunchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="automata-launch-test-")
        self.tmp = Path(self.td.name)
        manifest = self.tmp / "oss.json"
        manifest.write_text(
            json.dumps({"schema": "automata.manifest/v1", "repos": []}),
            encoding="utf-8",
        )
        self.agents_dir = self.tmp / "agents"
        write_agent_profile(
            self.agents_dir,
            "routed-a",
            executable="router-cli",
            exec_args=["exec"],
            transport="router",
            discovery={"mode": "status_command", "args": ["status"]},
            default_model="fixture",
        )
        self.config = self.tmp / "config.json"
        self.config.write_text(
            json.dumps(
                {
                    "oss_manifest": str(manifest),
                    "runs_dir": str(self.tmp / "runs"),
                    "agents_dir": str(self.agents_dir),
                }
            ),
            encoding="utf-8",
        )
        # An unrelated failing python3 outranks any real toolchain on PATH.
        self.bins = self.tmp / "bin"
        self.bins.mkdir()
        failing = self.bins / "python3"
        failing.write_text(
            "#!/bin/sh\necho 'failing system python3 was used' >&2\nexit 97\n",
            encoding="utf-8",
        )
        failing.chmod(0o700)
        self.home = self.tmp / "home"
        self.home.mkdir()

    def tearDown(self) -> None:
        self.td.cleanup()

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["PATH"] = str(self.bins) + os.pathsep + os.environ.get("PATH", "")
        env.pop("UV_OFFLINE", None)
        env.pop("AUTOMATA_REPOS_ROOT", None)
        env.pop("AUTOMATA_RUNS_DIR", None)
        return env

    def _run(self, cwd: Path):
        return subprocess.run(
            [str(ENTRYPOINT), "--config", str(self.config), "list", "--json"],
            cwd=str(cwd),
            env=self._env(),
            capture_output=True,
            text=True,
        )

    def test_launcher_is_portable_and_executable(self):
        self.assertTrue(ENTRYPOINT.is_file())
        text = ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn("scripts/automata.py", text)
        self.assertNotIn("/Users/", text)
        self.assertNotIn("/home/", text)
        self.assertNotIn("~/", text)
        self.assertEqual(text.splitlines()[0], "#!/usr/bin/env bash")
        self.assertIn("--managed-python", text)
        self.assertIn("--offline", text)
        self.assertIn("--no-python-downloads", text)
        self.assertTrue(os.access(ENTRYPOINT, os.X_OK))

    def test_base_library_entrypoint_unchanged(self):
        # The plain env-python3 path stays available for Python 3.9+.
        result = subprocess.run(
            [sys.executable, str(CLI), "--config", str(self.config), "list", "--json"],
            cwd=self.tmp,
            env={"PATH": os.environ.get("PATH", ""), "HOME": str(self.home)},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["count"], 0)

    def test_valid_launch_from_foreign_cwd_ignores_failing_python3(self):
        _fake_uv(self.bins / "uv", VALID_UV.format(python=shlex.quote(sys.executable)))
        cwd = self.tmp / "elsewhere"
        cwd.mkdir()
        result = self._run(cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("failing system python3", result.stderr)
        self.assertNotIn("unmanaged", result.stderr.lower())
        data = json.loads(result.stdout)
        self.assertEqual(data["schema"], "automata.list/v1")
        self.assertEqual(data["count"], 0)

    def test_missing_managed_runtime_refuses_before_dispatch(self):
        _fake_uv(self.bins / "uv", INVALID_UV)
        cwd = self.tmp / "elsewhere"
        cwd.mkdir()
        result = self._run(cwd)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("managed", result.stderr.lower())

    def test_real_uv_offline_managed_runtime_and_refusal(self):
        required = os.environ.get("AUTOMATA_REQUIRE_MANAGED_TEST") == "1"
        uv = shutil.which("uv")
        if not uv:
            if required:
                self.fail("portable qualification requires uv")
            self.skipTest("uv not installed")
        managed_dir = subprocess.check_output([uv, "python", "dir"], text=True).strip()
        for tool in ("bash", "env", "dirname", "uv"):
            src = shutil.which(tool)
            self.assertIsNotNone(src, tool)
            (self.bins / tool).symlink_to(src)
        router = self.bins / "router-cli"
        _fake_uv(
            router,
            "#!/usr/bin/env python3\nimport sys\n"
            "assert sys.version_info >= (3,13)\n"
            "print('fixture routed-a x x live')\n",
        )
        env = {
            "PATH": str(self.bins),
            "HOME": str(self.home),
            "UV_CACHE_DIR": str(self.tmp / "cache"),
            "UV_PYTHON_INSTALL_DIR": managed_dir,
            # Even an ambient online preference cannot trigger downloads.
            "UV_OFFLINE": "0",
        }
        command = [str(ENTRYPOINT), "--config", str(self.config), "workers", "--json"]
        empty = self.tmp / "no-runtime"
        empty.mkdir()
        refusal = subprocess.run(
            command,
            cwd=self.tmp,
            env={**env, "UV_PYTHON_INSTALL_DIR": str(empty)},
            capture_output=True,
            text=True,
            timeout=35,
        )
        self.assertNotEqual(refusal.returncode, 0)
        self.assertEqual(refusal.stdout, "")
        self.assertFalse((self.tmp / "runs").exists())
        available = subprocess.run(
            [
                uv,
                "python",
                "find",
                "--offline",
                "--no-python-downloads",
                "--managed-python",
                ">=3.13",
            ],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=35,
        )
        if available.returncode:
            if required:
                self.fail(
                    f"managed Python 3.13+ lookup failed (exit {available.returncode}): {available.stderr}"
                )
            self.skipTest("no available managed Python 3.13+ for the positive fixture")
        success = subprocess.run(
            command,
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=35,
        )
        self.assertEqual(success.returncode, 0, success.stderr)
        rows = {w["worker"]: w["status"] for w in json.loads(success.stdout)["workers"]}
        self.assertEqual(rows["routed-a"], "live")
        self.assertFalse((self.tmp / "runs").exists())

    def test_missing_uv_refuses_before_dispatch(self):
        # PATH contains only the failing python3 and minimal coreutils, no uv.
        clean = self.tmp / "cleanbin"
        clean.mkdir()
        for tool in ("bash", "env", "dirname"):
            src = shutil.which(tool)
            self.assertIsNotNone(src, tool)
            (clean / tool).symlink_to(src)
        failing = clean / "python3"
        failing.write_text("#!/bin/sh\nexit 97\n", encoding="utf-8")
        failing.chmod(0o700)
        env = dict(os.environ)
        env["HOME"] = str(self.home)
        env["PATH"] = str(clean)
        result = subprocess.run(
            [str(ENTRYPOINT), "--config", str(self.config), "list", "--json"],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("managed interpreter", result.stderr)


if __name__ == "__main__":
    unittest.main()
