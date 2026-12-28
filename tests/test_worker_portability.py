from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import automata


class WorkerPortabilityTests(unittest.TestCase):
    def test_python_shim_uses_automata_runtime_for_discovery_and_execution(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            old = path / "python3"
            old.write_text("#!/bin/sh\nexit 97\n")
            old.chmod(0o700)
            pdx = path / "pdx"
            pdx.write_text(
                "#!/usr/bin/env python3\n"
                "import json,sys\n"
                f"assert sys.version_info[:3] == {sys.version_info[:3]!r}\n"
                "if sys.argv[1:] == ['status']:\n"
                " print('inkling-2-mini inkodex x x live')\n"
                "else: print(json.dumps(sys.argv[1:]))\n"
            )
            pdx.chmod(0o700)
            with patch.dict(
                os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
            ):
                rows = {r["worker"]: r for r in automata._discover_workers()}
                self.assertEqual(rows["inkodex"]["status"], "live")
                command, model, error = automata._build_worker_cmd("inkodex", "fixture")
                self.assertIsNone(error)
                self.assertEqual(model, "inkling-2-mini")
                self.assertEqual(command[:2], [sys.executable, str(pdx)])
                actual = json.loads(subprocess.check_output(command, text=True))
                self.assertEqual(
                    actual[actual.index("--sandbox") + 1], "workspace-write"
                )
                self.assertFalse(any("dangerously-bypass" in arg for arg in actual))

    def test_native_shim_and_paimodex_keep_sandbox(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            for name in ("pdx", "paimodex"):
                file = path / name
                file.write_text("#!/bin/sh\nprintf 'model qwendo x x live\\n'\n")
                file.chmod(0o700)
            with patch.dict(
                os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
            ):
                for worker, exe in [("qwendo", "pdx"), ("paimodex", "paimodex")]:
                    command, _, error = automata._build_worker_cmd(worker, "fixture")
                    self.assertIsNone(error)
                    self.assertEqual(command[0], str(path / exe))
                    self.assertEqual(
                        command[command.index("--sandbox") + 1], "workspace-write"
                    )
                    self.assertFalse(
                        any("dangerously-bypass" in arg for arg in command)
                    )

    def test_timeout_does_not_report_worker_as_live(self):
        with patch(
            "automata.shutil.which",
            side_effect=lambda x: "/pdx" if x == "pdx" else None,
        ):
            with patch(
                "automata.subprocess.run",
                side_effect=subprocess.TimeoutExpired(["pdx"], 20),
            ):
                rows = {r["worker"]: r for r in automata._discover_workers()}
                self.assertEqual(rows["inkodex"]["status"], "unavailable")

    def test_invalid_status_bytes_do_not_report_worker_as_live(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            pdx = path / "pdx"
            pdx.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "sys.stdout.buffer.write(b'model inkodex x x live\\n\\xff')\n"
            )
            pdx.chmod(0o700)
            pmx = path / "paimodex"
            pmx.write_text("#!/bin/sh\nexit 0\n")
            pmx.chmod(0o700)
            with patch.dict(
                os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
            ):
                rows = {r["worker"]: r for r in automata._discover_workers()}
                self.assertEqual(rows["inkodex"]["status"], "unavailable")
                self.assertEqual(rows["paimodex"]["path"], str(pmx))

    def test_unsupported_python_env_shims_refuse_instead_of_silent_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            for header in (
                "#!/usr/bin/env python",
                "#!/usr/bin/env python3.12",
                "#!/usr/bin/env python3 -E",
                "#!/usr/bin/env -S python3 -E",
            ):
                with self.subTest(header=header):
                    for name in ("pdx", "paimodex"):
                        executable = path / name
                        executable.write_text(
                            header + "\nraise AssertionError('not launched')\n"
                        )
                        executable.chmod(0o700)
                    with patch.dict(
                        os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
                    ):
                        rows = {r["worker"]: r for r in automata._discover_workers()}
                        self.assertEqual(
                            rows["inkodex"]["status"], "unsupported_launcher"
                        )
                        for worker in ("inkodex", "paimodex"):
                            command, _, error = automata._build_worker_cmd(
                                worker, "fixture"
                            )
                            self.assertIsNone(command)
                            self.assertIn("unsupported Python worker launcher", error)
