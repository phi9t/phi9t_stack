from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.automata_ops import workspace

JJ = shutil.which("jj") or str(Path.home() / ".local" / "bin" / "jj")


def run(repo: Path, *args: str) -> str:
    proc = subprocess.run(args, cwd=repo, text=True, capture_output=True, check=True)
    return proc.stdout.strip()


class WorkspaceHydrationTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.base = self.root / "checkouts"
        self.repo = self.base / "app"
        self.repo.mkdir(parents=True)
        run(self.repo, "git", "init", "-q", "-b", "trunk")
        self.out = self.root / "output"
        self.profile = {
            "name": "sample",
            "title": "Project shelf",
            "repositories": [
                {"path": "app", "label": "Application", "branch": "trunk"}
            ],
        }

    def test_explicit_dict_profile_and_filename(self):
        path = workspace.hydrate(
            self.base,
            self.out,
            profile=self.profile,
            output_name="custom.code-workspace",
        )
        self.assertEqual(path, self.out / "custom.code-workspace")
        doc = json.loads(path.read_text())
        self.assertEqual(
            doc["folders"], [{"name": "Application", "path": str(self.repo.resolve())}]
        )
        self.assertTrue(doc["settings"]["window.title"].startswith("Project shelf"))
        path.write_text("user edits")
        with self.assertRaises(FileExistsError):
            workspace.hydrate(self.base, self.out, profile=self.profile)
        self.assertEqual(path.read_text(), "user edits")

    def test_json_profile_accepts_absolute_checkout_within_root(self):
        self.profile["repositories"][0]["path"] = str(self.repo)
        profile = self.root / "profile.json"
        profile.write_text(json.dumps(self.profile))
        path = workspace.hydrate(self.base, self.out, profile=profile)
        self.assertEqual(path, self.out / "sample.code-workspace")
        self.assertFalse((self.out / "examples").exists())

    def test_refuses_unrequested_git_branch(self):
        run(self.repo, "git", "symbolic-ref", "HEAD", "refs/heads/other")
        with self.assertRaisesRegex(ValueError, "must already be on branch"):
            workspace.hydrate(self.base, self.out, profile=self.profile)
        self.assertEqual(
            run(self.repo, "git", "symbolic-ref", "--short", "HEAD"), "other"
        )
        self.assertFalse(self.out.exists())

    def test_refuses_outside_roots_duplicate_aliases_and_bad_output_name(self):
        outside = self.root / "outside"
        outside.mkdir()
        run(outside, "git", "init", "-q")
        (self.base / "escape").symlink_to(outside)
        (self.base / "alias").symlink_to(self.repo)
        for paths in (["escape"], [str(outside)], ["../outside"], ["app", "alias"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                workspace.hydrate(
                    self.base,
                    self.out,
                    profile={
                        "name": "sample",
                        "repositories": [{"path": path} for path in paths],
                    },
                )
        with self.assertRaises(ValueError):
            workspace.hydrate(
                self.base, self.out, profile=self.profile, output_name="../output"
            )
        self.assertFalse(self.out.exists())

    def test_requires_nonempty_valid_profile(self):
        for profile in (
            {},
            {"name": "sample", "repositories": []},
            {"name": 17, "repositories": [{}]},
        ):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                workspace.hydrate(self.base, self.out, profile=profile)
        self.assertFalse(self.out.exists())

    def test_dangling_output_symlink_is_preserved(self):
        self.out.symlink_to(self.root / "missing")
        with self.assertRaises(FileExistsError):
            workspace.hydrate(self.base, self.out, profile=self.profile)
        self.assertTrue(self.out.is_symlink())
        self.assertFalse(self.out.exists())

    def test_publish_race_preserves_even_empty_directory(self):
        publish = workspace._publish_directory

        def race(stage, output):
            self.assertFalse(output.exists())
            self.assertTrue((stage / "sample.code-workspace").is_file())
            output.mkdir()
            self.inode = output.stat().st_ino
            publish(stage, output)

        with (
            patch.object(workspace, "_publish_directory", side_effect=race),
            self.assertRaises(FileExistsError),
        ):
            workspace.hydrate(self.base, self.out, profile=self.profile)
        self.assertEqual(self.out.stat().st_ino, self.inode)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(list(self.root.glob(".workspace-hydrate-*")), [])

    def test_examples_are_verified_and_publish_with_workspace(self):
        examples = self.root / "examples"
        task = examples / "demo/task.yaml"
        task.parent.mkdir(parents=True)
        catalog = examples / "catalog.json"
        content = b"task: sample\n"
        sha = hashlib.sha256(content).hexdigest()
        task.write_bytes(b"corrupt")
        for identifier in (
            "demo",
            "",
            "../../elsewhere",
            str(task.parent),
            "demo//child",
            "a\\b",
        ):
            catalog.write_text(
                json.dumps({"examples": [{"id": identifier, "task_sha256": sha}]})
            )
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                workspace.hydrate(
                    self.base, self.out, profile=self.profile, example_source=examples
                )
            self.assertFalse(self.out.exists())
        catalog.write_text(
            json.dumps({"examples": [{"id": "demo", "task_sha256": sha}]})
        )
        task.write_bytes(content)
        alias = examples / "alias"
        alias.symlink_to(self.root)
        with self.assertRaises(ValueError):
            workspace.hydrate(
                self.base, self.out, profile=self.profile, example_source=examples
            )
        alias.unlink()
        path = workspace.hydrate(
            self.base, self.out, profile=self.profile, example_source=examples
        )
        self.assertTrue(path.is_file())
        self.assertEqual((self.out / "examples/demo/task.yaml").read_bytes(), content)
        self.assertEqual(list(self.root.glob(".workspace-hydrate-*")), [])

    @unittest.skipUnless(Path(JJ).is_file(), "requires jj")
    def test_colocated_bookmark_must_be_at_working_commit_or_parent(self):
        run(self.repo, JJ, "git", "init", "--colocate")
        (self.repo / "file").write_text("data")
        run(self.repo, JJ, "bookmark", "create", "demo/trunk", "-r", "@")
        run(self.repo, JJ, "new")
        run(self.repo, JJ, "bookmark", "create", "elsewhere", "-r", "root()")
        before = run(
            self.repo,
            JJ,
            "--ignore-working-copy",
            "log",
            "-r",
            "@",
            "--no-graph",
            "-T",
            "commit_id",
        )
        self.profile["repositories"][0]["branch"] = "demo/trunk"
        self.assertTrue(
            workspace.hydrate(self.base, self.out, profile=self.profile).is_file()
        )
        for branch in ("elsewhere", "missing"):
            self.profile["repositories"][0]["branch"] = branch
            rejected = self.root / branch
            with self.assertRaisesRegex(ValueError, "local bookmark"):
                workspace.hydrate(self.base, rejected, profile=self.profile)
            self.assertFalse(rejected.exists())
        self.assertEqual(
            run(
                self.repo,
                JJ,
                "--ignore-working-copy",
                "log",
                "-r",
                "@",
                "--no-graph",
                "-T",
                "commit_id",
            ),
            before,
        )
