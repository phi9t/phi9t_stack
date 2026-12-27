"""Exercise the worker listing with an isolated PATH and no live workers."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts/automata.py"


class DiscoveryTests(unittest.TestCase):
    def test_installation_and_transport_have_different_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def listing(*args):
                return subprocess.check_output(
                    [sys.executable, str(CLI), "workers", *args],
                    env={"PATH": tmp, "HOME": tmp},
                    cwd=tmp,
                    text=True,
                )

            def rows():
                return {
                    parts[0]: parts[1:]
                    for parts in map(str.split, listing().splitlines()[2:])
                }

            missing = rows()
            self.assertEqual(missing["paimodex"][-1], "missing")
            self.assertEqual(missing["inkodex"][-1], "missing_pdx")
            local = root / "paimodex"
            local.write_text("#!/bin/sh\necho launched > unexpected\nexit 1\n")
            local.chmod(0o700)
            transport = root / "pdx"
            transport.write_text(
                "#!/bin/sh\n"
                'test "$*" = status || exit 1\n'
                "echo incomplete\n"
                "echo old inkodex a b idle\n"
                "echo model inkodex a b live\n"
                "echo ignored unknown a b live\n"
            )
            transport.chmod(0o700)
            found = rows()
            self.assertEqual(found["paimodex"], ["paimodex", "default", "installed"])
            self.assertEqual(found["inkodex"], ["pdx", "model", "live"])
            self.assertEqual(found["mustang"][-1], "unavailable")
            self.assertNotIn("unknown", found)
            legacy = json.loads(listing("--json"))
            self.assertEqual(legacy["schema"], "automata.workers/v1")
            self.assertEqual(legacy["workers"][0]["status"], "live")
            self.assertEqual([w["worker"] for w in legacy["workers"]], list(found))
            transport.write_text("#!/bin/sh\necho model inkodex a b live\nexit 1\n")
            self.assertEqual(rows()["inkodex"][-1], "unavailable")
            self.assertFalse((root / "unexpected").exists())
