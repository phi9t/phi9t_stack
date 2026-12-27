"""Exercise discovery through the actual installer, independently of its manifest."""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import HANG_GUARD, tree_state

ROOT = Path(__file__).resolve().parents[1]


class FocusedTests(unittest.TestCase):
    def setUp(self):
        owned = tempfile.TemporaryDirectory()
        self.addCleanup(owned.cleanup)
        self.target = Path(owned.name) / "agent"
        self.source = ROOT
        self.skills = self.target / "skills"

    def cli(self, action, *args, ok=True):
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts/stack.py"),
                "--source",
                str(self.source),
                action,
                "--target",
                str(self.target),
                *args,
            ],
            capture_output=True,
            text=True,
            timeout=HANG_GUARD,
        )
        self.assertEqual(result.returncode, 0 if ok else 1, result.stderr)
        return json.loads(result.stdout) if ok else result.stderr

    def test_all_original_guides_reachable_and_reversible(self):
        self.cli("install")
        original = tree_state(self.skills)
        native = {p.relative_to(self.skills) for p in self.skills.glob("*/SKILL.md")}
        nested = {
            p.relative_to(self.skills) for p in self.skills.rglob("SKILL.md")
        } - native
        self.assertTrue(nested)
        backup = self.cli("install", "--profile", "focused")["backup"]
        self.cli("verify", "--profile", "focused")
        self.cli("verify", ok=False)
        self.assertEqual(self.cli("install", "--profile", "focused")["files"], 0)
        self.assertEqual(
            {p.relative_to(self.skills) for p in self.skills.rglob("SKILL.md")}, native
        )
        self.assertEqual(
            {p.relative_to(self.skills) for p in self.skills.rglob("METHOD.md")},
            {p.with_name("METHOD.md") for p in nested},
        )
        for adapter in ("phi9t-pstack", "phi9t-pocock"):
            directory = self.skills / adapter
            links = re.findall(
                r"\]\(([^)]+/METHOD\.md)\)", (directory / "SKILL.md").read_text()
            )
            self.assertEqual(
                {(directory / link).resolve() for link in links},
                {p.resolve() for p in directory.rglob("METHOD.md")},
            )
        for source in (ROOT / "skills").rglob("*"):
            if source.is_file() and "__pycache__" not in source.parts:
                name = source.relative_to(ROOT / "skills")
                dest = self.skills / (
                    name.with_name("METHOD.md") if name in nested else name
                )
                self.assertEqual(
                    dest.stat().st_mode & 0o777, source.stat().st_mode & 0o777
                )
                if source.suffix != ".md":
                    self.assertEqual(dest.read_bytes(), source.read_bytes())
        self.cli("restore", "--backup", backup)
        self.assertEqual(tree_state(self.skills), original)
        self.cli("verify")

    def test_drift_and_unmanaged_guide_survive_switches(self):
        path = self.skills / "phi9t-pstack/tdd/METHOD.md"
        path.parent.mkdir(parents=True)
        path.write_text("unmanaged")
        before = tree_state(self.skills)
        self.assertIn(
            "collision", self.cli("install", "--profile", "focused", ok=False)
        )
        self.assertEqual(tree_state(self.skills), before)
        path.unlink()
        self.cli("install", "--profile", "focused")
        path.write_text("owner changes")
        before = tree_state(self.skills)
        self.cli("install", ok=False)
        self.cli("verify", "--profile", "focused", ok=False)
        self.assertEqual(tree_state(self.skills), before)

    def test_focused_rejects_shadow_entry_before_and_after_install(self):
        shadow = self.skills / "phi9t-pstack/tdd/SKILL.md"
        shadow.parent.mkdir(parents=True)
        shadow.write_text("custom leaf")
        focused = ("--profile", "focused")
        before = tree_state(self.skills)
        self.cli("install", *focused, "--replace-modified", ok=False)
        self.assertEqual(tree_state(self.skills), before)
        shadow.unlink()
        self.cli("install", *focused)
        shadow.write_text("later addition")
        before = tree_state(self.skills)
        self.cli("verify", *focused, ok=False)
        self.cli("install", *focused, ok=False)
        self.assertEqual(tree_state(self.skills), before)

    def test_only_local_destinations_change(self):
        self.source = self.target.parent / "source"
        package = self.source / "skills/phi9t-pstack"
        (package / "leaf").mkdir(parents=True)
        entry = package / "SKILL.md"
        leaf = package / "leaf/SKILL.md"
        leaf.write_text("[return](../SKILL.md)\n")
        entry.write_text(
            '---\nname: phi9t-pstack\ndescription: "Adapter"\n---\n'
            '[open](leaf/SKILL.md#goal "title")\n[x]: <leaf/SKILL.md>\n'
            "[other](https://example.org/leaf/SKILL.md)\n"
            "```md\n[sample](leaf/SKILL.md)\n```\n"
        )
        self.cli("install", "--profile", "focused")
        actual = self.skills / package.name
        self.assertEqual(
            (actual / "SKILL.md").read_text(),
            entry.read_text().replace("leaf/SKILL.md", "leaf/METHOD.md", 2),
        )
        self.assertEqual((actual / "leaf/METHOD.md").read_bytes(), leaf.read_bytes())
        shutil.copyfile(leaf, package / "leaf/METHOD.md")
        before = tree_state(self.skills)
        self.cli("install", "--profile", "focused", ok=False)
        self.assertEqual(tree_state(self.skills), before)
