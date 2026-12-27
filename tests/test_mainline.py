from __future__ import annotations

import fcntl
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.automata_ops import mainline


def git(repo, *args):
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], text=True, stderr=subprocess.DEVNULL
    ).strip()


class MainlineTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.remote = root / "remote.git"
        self.authority = root / "authority"
        self.replica = root / "replica"
        subprocess.run(
            ["git", "init", "--bare", str(self.remote)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            ["git", "clone", str(self.remote), str(self.authority)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.configure(self.authority)
        git(self.authority, "checkout", "-b", "trunk")
        self.base = self.commit(self.authority, "base")
        git(self.authority, "push", "origin", "trunk")
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/trunk")
        subprocess.run(
            ["git", "clone", str(self.remote), str(self.replica)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.configure(self.replica)
        self.tip = self.commit(self.authority, "second")
        git(self.authority, "push", "origin", "trunk")

    def configure(self, repo):
        git(repo, "config", "user.email", "test@example.invalid")
        git(repo, "config", "user.name", "Mainline test")

    def commit(self, repo, value):
        (repo / "source.txt").write_text(value)
        git(repo, "add", "source.txt")
        git(repo, "commit", "-m", value)
        return git(repo, "rev-parse", "HEAD")

    def test_live_audit_and_fast_forward(self):
        observation = mainline.reconcile(self.replica, str(self.remote), branch="trunk")
        self.assertEqual(observation["mainline"], "trunk")
        self.assertEqual(observation["head"], self.base)
        self.assertEqual(observation["tip"], self.tip)
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.base)
        self.assertEqual(git(self.replica, "rev-parse", "origin/trunk"), self.base)
        result = mainline.reconcile(
            self.replica, str(self.remote), branch="trunk", apply=True
        )
        self.assertEqual(result["state"], "current")
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.tip)
        self.assertEqual((self.replica / "source.txt").read_text(), "second")

    def test_dirty_and_diverged_are_preserved(self):
        untracked = self.replica / "scratch"
        untracked.write_text("keep")
        self.assertEqual(
            mainline.reconcile(
                self.replica, str(self.remote), branch="trunk", apply=True
            )["state"],
            "dirty",
        )
        self.assertEqual(untracked.read_text(), "keep")
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.base)
        untracked.unlink()
        local = self.commit(self.replica, "local")
        self.assertEqual(
            mainline.reconcile(
                self.replica, str(self.remote), branch="trunk", apply=True
            )["state"],
            "diverged",
        )
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), local)

    def test_detached_and_wrong_remote_are_refused(self):
        git(self.replica, "checkout", "--detach", self.base)
        self.assertEqual(
            mainline.reconcile(
                self.replica, str(self.remote), branch="trunk", apply=True
            )["state"],
            "non-mainline",
        )
        with self.assertRaises(ValueError):
            mainline.reconcile(self.replica, "other.git", branch="trunk", apply=True)

    def test_bundle_requires_exact_revision(self):
        bundle = Path(self.temp.name) / "update.bundle"
        git(
            self.authority,
            "bundle",
            "create",
            str(bundle),
            "refs/heads/trunk",
            "^" + self.base,
        )
        with self.assertRaises(ValueError):
            mainline.reconcile(
                self.replica,
                branch="trunk",
                bundle=bundle,
                revision=self.base,
                apply=True,
            )
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.base)
        audit = mainline.reconcile(
            self.replica, branch="trunk", bundle=bundle, revision=self.tip
        )
        self.assertEqual(audit["tip"], self.tip)
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.base)
        self.assertFalse((self.replica / ".git/FETCH_HEAD").exists())
        result = mainline.reconcile(
            self.replica, branch="trunk", bundle=bundle, revision=self.tip, apply=True
        )
        self.assertEqual(result["state"], "current")
        self.assertEqual(result["authority"], "provided-revision")
        self.assertEqual(git(self.replica, "rev-parse", "origin/trunk"), self.base)

    def test_ignored_file_collision_is_not_overwritten(self):
        (self.replica / ".git/info/exclude").write_text("new-file\n")
        ignored = self.replica / "new-file"
        ignored.write_text("preserve")
        (self.authority / "new-file").write_text("published")
        git(self.authority, "add", "new-file")
        git(self.authority, "commit", "-m", "new tracked file")
        git(self.authority, "push", "origin", "trunk")
        with self.assertRaises(ValueError):
            mainline.reconcile(
                self.replica, str(self.remote), branch="trunk", apply=True
            )
        self.assertEqual(ignored.read_text(), "preserve")
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.base)

    def test_lock_contention_does_not_change_refs(self):
        lock_file = self.replica / ".git/phi9t-land.lock"
        with lock_file.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            audit = mainline.reconcile(self.replica, str(self.remote), branch="trunk")
            self.assertEqual(audit["head"], self.base)
            with self.assertRaisesRegex(ValueError, "lock is held"):
                mainline.reconcile(
                    self.replica, str(self.remote), branch="trunk", apply=True
                )
        self.assertEqual(git(self.replica, "rev-parse", "origin/trunk"), self.base)

    def test_rejects_rewritten_origin_and_sanitizes_transport_failure(self):
        url = "file:///unavailable/sensitive-location"
        git(self.replica, "config", "remote.origin.url", url)
        with self.assertRaises(ValueError) as raised:
            mainline.reconcile(self.replica, url, branch="trunk")
        self.assertNotIn(url, str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)
        git(self.replica, "config", "url.file:///other.insteadOf", url)
        with self.assertRaisesRegex(ValueError, "Origin does not match"):
            mainline.reconcile(self.replica, url, branch="trunk", apply=True)

    def test_refuses_in_progress_merge_even_with_clean_files(self):
        (self.replica / ".git/MERGE_HEAD").write_text(self.base + "\n")
        result = mainline.reconcile(
            self.replica, str(self.remote), branch="trunk", apply=True
        )
        self.assertEqual(result["state"], "operation-in-progress")
        self.assertEqual(git(self.replica, "rev-parse", "HEAD"), self.base)

    def test_colocated_jj_detached_head_fast_forwards_via_jj(self):
        jj_exe = shutil.which("jj")
        if not jj_exe:
            self.skipTest("jj not installed")
        jj_replica = Path(self.temp.name) / "jj-replica"
        remote_url = str(self.remote.resolve())
        subprocess.run(
            [
                jj_exe,
                "--no-pager",
                "git",
                "clone",
                "--colocate",
                remote_url,
                str(jj_replica),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        subprocess.run(
            [
                jj_exe,
                "--no-pager",
                "-R",
                str(jj_replica),
                "bookmark",
                "track",
                "trunk@origin",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Advance origin once more so jj_replica is behind while HEAD is detached
        next_tip = self.commit(self.authority, "third")
        git(self.authority, "push", "origin", "trunk")
        audit = mainline.reconcile(jj_replica, remote_url, branch="trunk")
        self.assertEqual(audit["state"], "unknown-ancestry")
        self.assertEqual(audit["branch"], "trunk")
        self.assertEqual(audit["head"], self.tip)
        self.assertEqual(audit["tip"], next_tip)
        updated = mainline.reconcile(jj_replica, remote_url, branch="trunk", apply=True)
        self.assertEqual(updated["state"], "current")
        self.assertEqual(updated["head"], next_tip)
        self.assertEqual((jj_replica / "source.txt").read_text(), "third")
