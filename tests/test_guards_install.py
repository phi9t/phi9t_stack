"""Install, re-apply and remove guard hooks in an isolated home."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts/guards.py"
GUARD = ROOT / "skills/phi9t/scripts/guard.py"
FILES = {
    "claude": ".claude/settings.json",
    "trae": ".trae/cli/hooks.json",
    "codex": ".codex/hooks.json",
}


class GuardInstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="phi9t-guards-test-")
        self.addCleanup(self.temporary.cleanup)
        self.home = Path(self.temporary.name)
        claude = self.home / FILES["claude"]
        claude.parent.mkdir(parents=True)
        self.original_claude = {
            "model": "opus",
            "note": "keeps non-ASCII text — as written",
            "hooks": {
                "SubagentStart": [
                    {"matcher": "x", "hooks": [{"type": "command", "command": "y"}]}
                ]
            },
        }
        claude.write_text(
            json.dumps(self.original_claude, indent=2, ensure_ascii=False) + "\n"
        )

    def guards(self, *args):
        return subprocess.run(
            [
                sys.executable,
                str(CLI),
                *args,
                "--home",
                str(self.home),
                "--guard",
                str(GUARD),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def pre_tool_use(self, name):
        data = json.loads((self.home / FILES[name]).read_text())
        return data.get("hooks", {}).get("PreToolUse", [])

    def test_plan_writes_nothing(self):
        before = (self.home / FILES["claude"]).read_text()
        result = self.guards("plan")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PreToolUse", result.stdout)
        self.assertEqual((self.home / FILES["claude"]).read_text(), before)
        self.assertFalse((self.home / FILES["trae"]).exists())

    def test_apply_adds_one_entry_per_harness_and_keeps_other_settings(self):
        result = self.guards("apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in FILES:
            with self.subTest(name):
                entries = self.pre_tool_use(name)
                self.assertEqual(len(entries), 1)
                command = entries[0]["hooks"][0]["command"]
                self.assertIn(str(GUARD), command)
                self.assertTrue(command.endswith(" check"))
        claude = json.loads((self.home / FILES["claude"]).read_text())
        self.assertEqual(claude["model"], "opus")
        self.assertEqual(
            claude["hooks"]["SubagentStart"],
            self.original_claude["hooks"]["SubagentStart"],
        )
        self.assertTrue(list(self.home.glob(".claude/settings.json.phi9t-guard-*.bak")))

    def test_apply_only_adds_lines(self):
        before = (self.home / FILES["claude"]).read_text().splitlines()
        self.guards("apply")
        after = (self.home / FILES["claude"]).read_text().splitlines()
        self.assertEqual([line for line in before if line not in after], [])

    def test_apply_is_idempotent(self):
        self.guards("apply")
        self.guards("apply")
        for name in FILES:
            self.assertEqual(len(self.pre_tool_use(name)), 1, name)

    def test_uninstall_removes_only_guard_entries(self):
        self.guards("apply")
        result = self.guards("uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
        claude = json.loads((self.home / FILES["claude"]).read_text())
        self.assertEqual(claude, self.original_claude)
        for name in ("trae", "codex"):
            data = json.loads((self.home / FILES[name]).read_text())
            self.assertEqual(data.get("hooks", {}), {}, name)

    def test_refuses_a_missing_guard(self):
        result = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "apply",
                "--home",
                str(self.home),
                "--guard",
                "/nonexistent/guard.py",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("guard", result.stderr)

    def test_installed_hook_blocks_through_the_real_command(self):
        self.guards("apply")
        command = self.pre_tool_use("trae")[0]["hooks"][0]["command"]
        payload = {
            "tool_name": "Bash",
            "tool_input": {"command": "git push origin main"},
        }
        result = subprocess.run(
            command,
            shell=True,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.startswith("R1:"), result.stderr)


if __name__ == "__main__":
    unittest.main()
