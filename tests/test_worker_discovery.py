"""Exercise declarative worker discovery with an isolated PATH and fixture agents."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.cohort import write_agent_profile

CLI = Path(__file__).resolve().parents[1] / "scripts/automata.py"


class DiscoveryTests(unittest.TestCase):
    def test_installation_and_transport_have_different_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            agents_dir = root / "agents"
            write_agent_profile(
                agents_dir,
                "alpha",
                executable="alpha-cli",
                exec_args=["codex", "exec"],
                transport="alpha-cli",
                discovery={"mode": "executable"},
                default_model="alpha-m1",
            )
            write_agent_profile(
                agents_dir,
                "beta",
                executable="router-cli",
                exec_args=["exec"],
                transport="router",
                discovery={"mode": "status_command", "args": ["status"]},
                default_model="model",
            )
            write_agent_profile(
                agents_dir,
                "gamma",
                executable="router-cli",
                exec_args=["exec"],
                transport="router",
                discovery={"mode": "status_command", "args": ["status"]},
                default_model="gamma-m1",
            )

            def listing(*args):
                return subprocess.check_output(
                    [sys.executable, str(CLI), "workers", *args],
                    env={
                        "PATH": tmp,
                        "HOME": tmp,
                        "AUTOMATA_AGENTS_DIR": str(agents_dir),
                    },
                    cwd=tmp,
                    text=True,
                )

            def rows():
                return {
                    parts[0]: parts[1:]
                    for parts in map(str.split, listing().splitlines()[2:])
                }

            missing = rows()
            self.assertEqual(missing["alpha"][-1], "missing")
            self.assertEqual(missing["beta"][-1], "missing_router")
            local = root / "alpha-cli"
            local.write_text("#!/bin/sh\necho launched > unexpected\nexit 1\n")
            local.chmod(0o700)
            transport = root / "router-cli"
            transport.write_text(
                "#!/bin/sh\n"
                'test "$*" = status || exit 1\n'
                "echo incomplete\n"
                "echo old beta a b idle\n"
                "echo model beta a b live\n"
                "echo ignored unknown a b live\n"
            )
            transport.chmod(0o700)
            found = rows()
            self.assertEqual(found["alpha"], ["alpha-cli", "alpha-m1", "installed"])
            self.assertEqual(found["beta"], ["router", "model", "live"])
            self.assertEqual(found["gamma"][-1], "unavailable")
            self.assertNotIn("unknown", found)
            legacy = json.loads(listing("--json"))
            self.assertEqual(legacy["schema"], "automata.workers/v1")
            self.assertEqual(legacy["workers"][0]["status"], "live")
            self.assertEqual([w["worker"] for w in legacy["workers"]], list(found))
            transport.write_text("#!/bin/sh\necho model beta a b live\nexit 1\n")
            self.assertEqual(rows()["beta"][-1], "unavailable")
            self.assertFalse((root / "unexpected").exists())
