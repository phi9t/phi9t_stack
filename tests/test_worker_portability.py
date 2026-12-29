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
from automata_ops import agents


def _profile(
    worker: str,
    *,
    executable: str,
    exec_args: tuple[str, ...],
    mode: str,
    model: str = "fixture-model",
) -> agents.AgentProfile:
    return agents.AgentProfile(
        worker=worker,
        executable=executable,
        exec_args=exec_args,
        transport=executable,
        discovery=agents.DiscoveryPolicy(
            mode=mode, args=("status",) if mode == "status_command" else ()
        ),
        default_model=model,
        allowed_models=(model,),
        default_chain=(),
        default_effort=None,
        allowed_efforts=(),
        default_sandbox="workspace-write",
        allowed_sandboxes=("read-only", "workspace-write"),
        boundaries=frozenset({"oss"}),
        hermetic=agents.HermeticPolicy(ignore_user_config=(mode == "executable")),
        grants=agents.GrantPolicy(),
        prompt_file=None,
        prompt_text=None,
        profile_sha256="0" * 64,
    )


class WorkerPortabilityTests(unittest.TestCase):
    def test_python_shim_uses_automata_runtime_for_discovery_and_execution(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            old = path / "python3"
            old.write_text("#!/bin/sh\nexit 97\n")
            old.chmod(0o700)
            router = path / "router-cli"
            router.write_text(
                "#!/usr/bin/env python3\n"
                "import json,sys\n"
                f"assert sys.version_info[:3] == {sys.version_info[:3]!r}\n"
                "if sys.argv[1:] == ['status']:\n"
                " print('routed-model routed-a x x live')\n"
                "else: print(json.dumps(sys.argv[1:]))\n"
            )
            router.chmod(0o700)
            prof = _profile(
                "routed-a",
                executable="router-cli",
                exec_args=("exec",),
                mode="status_command",
                model="routed-model",
            )
            with patch.dict(
                os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
            ):
                rows = {
                    r["worker"]: r
                    for r in automata._discover_workers({"routed-a": prof})
                }
                self.assertEqual(rows["routed-a"]["status"], "live")
                command, model, error = automata._build_worker_cmd(prof, "fixture")
                self.assertIsNone(error)
                self.assertEqual(model, "routed-model")
                self.assertEqual(command[:2], [sys.executable, str(router)])
                actual = json.loads(subprocess.check_output(command, text=True))
                self.assertEqual(
                    actual[actual.index("--sandbox") + 1], "workspace-write"
                )
                self.assertFalse(any("dangerously-bypass" in arg for arg in actual))

    def test_native_shim_and_direct_agent_keep_sandbox(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            for name in ("router-cli", "direct-cli"):
                file = path / name
                file.write_text("#!/bin/sh\nprintf 'model routed-b x x live\\n'\n")
                file.chmod(0o700)
            profiles = [
                (
                    _profile(
                        "routed-b",
                        executable="router-cli",
                        exec_args=("exec",),
                        mode="status_command",
                        model="model",
                    ),
                    "router-cli",
                ),
                (
                    _profile(
                        "direct-a",
                        executable="direct-cli",
                        exec_args=("codex", "exec"),
                        mode="executable",
                        model="model",
                    ),
                    "direct-cli",
                ),
            ]
            with patch.dict(
                os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
            ):
                for prof, exe in profiles:
                    command, _, error = automata._build_worker_cmd(prof, "fixture")
                    self.assertIsNone(error)
                    self.assertEqual(command[0], str(path / exe))
                    self.assertEqual(
                        command[command.index("--sandbox") + 1], "workspace-write"
                    )
                    self.assertFalse(
                        any("dangerously-bypass" in arg for arg in command)
                    )

    def test_timeout_does_not_report_worker_as_live(self):
        prof = _profile(
            "routed-a",
            executable="router-cli",
            exec_args=("exec",),
            mode="status_command",
        )
        with patch(
            "automata.shutil.which",
            side_effect=lambda x: "/router-cli" if x == "router-cli" else None,
        ):
            with patch(
                "automata.subprocess.run",
                side_effect=subprocess.TimeoutExpired(["router-cli"], 20),
            ):
                rows = {
                    r["worker"]: r
                    for r in automata._discover_workers({"routed-a": prof})
                }
                self.assertEqual(rows["routed-a"]["status"], "unavailable")

    def test_invalid_status_bytes_do_not_report_worker_as_live(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            router = path / "router-cli"
            router.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "sys.stdout.buffer.write(b'model routed-a x x live\\n\\xff')\n"
            )
            router.chmod(0o700)
            direct = path / "direct-cli"
            direct.write_text("#!/bin/sh\nexit 0\n")
            direct.chmod(0o700)
            profiles = {
                "routed-a": _profile(
                    "routed-a",
                    executable="router-cli",
                    exec_args=("exec",),
                    mode="status_command",
                    model="model",
                ),
                "direct-a": _profile(
                    "direct-a",
                    executable="direct-cli",
                    exec_args=("codex", "exec"),
                    mode="executable",
                    model="model",
                ),
            }
            with patch.dict(
                os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
            ):
                rows = {r["worker"]: r for r in automata._discover_workers(profiles)}
                self.assertEqual(rows["routed-a"]["status"], "unavailable")
                self.assertEqual(rows["direct-a"]["path"], str(direct))

    def test_unsupported_python_env_shims_refuse_instead_of_silent_fallback(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            profiles = {
                "routed-a": _profile(
                    "routed-a",
                    executable="router-cli",
                    exec_args=("exec",),
                    mode="status_command",
                    model="model",
                ),
                "direct-a": _profile(
                    "direct-a",
                    executable="direct-cli",
                    exec_args=("codex", "exec"),
                    mode="executable",
                    model="model",
                ),
            }
            for header in (
                "#!/usr/bin/env python",
                "#!/usr/bin/env python3.12",
                "#!/usr/bin/env python3 -E",
                "#!/usr/bin/env -S python3 -E",
            ):
                with self.subTest(header=header):
                    for name in ("router-cli", "direct-cli"):
                        executable = path / name
                        executable.write_text(
                            header + "\nraise AssertionError('not launched')\n"
                        )
                        executable.chmod(0o700)
                    with patch.dict(
                        os.environ, {"PATH": root + os.pathsep + os.environ["PATH"]}
                    ):
                        rows = {
                            r["worker"]: r for r in automata._discover_workers(profiles)
                        }
                        self.assertEqual(
                            rows["routed-a"]["status"], "unsupported_launcher"
                        )
                        self.assertEqual(
                            rows["direct-a"]["status"], "unsupported_launcher"
                        )
                        for prof in profiles.values():
                            command, _, error = automata._build_worker_cmd(
                                prof, "fixture"
                            )
                            self.assertIsNone(command)
                            self.assertIn("unsupported Python worker launcher", error)
