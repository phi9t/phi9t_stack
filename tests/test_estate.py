from __future__ import annotations

import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.automata_ops import LocalFilesystemBlobStore, SubprocessBlobStore, estate


class EstateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "original"
        self.dest = self.root / "cold"
        self.store = self.root / "store"
        self.files = ["repo/model", "artifact/weights", "state/cursor"]
        for rel in self.files + ["cache/no", "run/pid", "state/unselected"]:
            file = self.src / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(rel)

    def test_portable(self):
        key = estate.snapshot(self.src, self.store, self.files)
        self.assertEqual(estate.snapshot(self.src, self.store, self.files), key)
        estate.resume(self.store, key, self.dest)
        for rel in self.files:
            self.assertEqual((self.dest / rel).read_text(), rel)
        for rel in ("cache/no", "run/pid", "state/unselected"):
            self.assertFalse((self.dest / rel).exists())
        with self.assertRaises(FileExistsError):
            estate.resume(self.store, key, self.dest)

    def test_bad_object(self):
        key = estate.snapshot(self.src, self.store, self.files)
        next((self.store / "objects").iterdir()).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            estate.resume(self.store, key, self.dest)
        self.assertFalse(self.dest.exists())

    def test_outside(self):
        (self.src / "state/link").symlink_to(self.root)
        for path in (
            "state/link",
            "state/link/original",
            "../original",
            "run/pid",
            "state",
            "/etc",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                estate.snapshot(self.src, self.store, [path])

    def test_checkout_link(self):
        folder = self.src / "repo/project"
        (folder / "nested").mkdir(parents=True)
        (folder / "target").write_text("inside")
        (folder / "nested/ref").symlink_to("../target")
        key = estate.snapshot(self.src, self.store, ["repo/project"])
        estate.resume(self.store, key, self.dest)
        self.assertTrue((self.dest / "repo/project/nested/ref").is_symlink())
        self.assertEqual((self.dest / "repo/project/nested/ref").read_text(), "inside")
        (folder / "escape").symlink_to("../../state/cursor")
        with self.assertRaises(ValueError):
            estate.snapshot(self.src, self.store, ["repo/project"])

    def test_isolated_source_forks(self):
        key = estate.snapshot(self.src, self.store, self.files)
        for name in ("alpha", "beta"):
            estate.fork(self.store, key, self.root / name)
            self.assertFalse((self.root / name / "state/cursor").exists())
            self.assertFalse((self.root / name / "artifact/weights").exists())
        (self.root / "alpha/repo/model").write_text("edit")
        self.assertEqual((self.root / "beta/repo/model").read_text(), "repo/model")

    def test_fork_creates_fresh_jj_change_before_publication(self):

        (self.src / "repo/app/.jj/repo").mkdir(parents=True)
        key = estate.snapshot(self.src, self.store, ["repo/app"])
        with patch.object(estate.subprocess, "run", side_effect=OSError("jj absent")):
            with self.assertRaisesRegex(OSError, "jj absent"):
                estate.fork(self.store, key, self.dest)
        self.assertFalse(self.dest.exists())

    def test_git_metadata_not_portable(self):
        (self.src / "repo/app/.git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            estate.snapshot(self.src, self.store, ["repo/app"])

    def test_manifest_last_and_round_trip(self):
        key = estate.snapshot(self.src, self.store, self.files)
        backend = LocalFilesystemBlobStore(self.root / "remote")
        recorded = []

        class RecordingRemote:
            def put(self, key, local_path):
                backend.put(key, local_path)
                recorded.append(key)

            def get(self, key, local_path):
                backend.get(key, local_path)

        remote = RecordingRemote()
        estate.push(self.store, key, remote)
        self.assertEqual(recorded[-1], f"{key}/manifest")
        self.assertEqual(
            set(recorded[:-1]),
            {f"{key}/{obj}" for obj in estate.read_index(self.store, key).values()},
        )
        store = self.root / "download"
        estate.pull(store, key, remote)
        estate.resume(store, key, self.dest)
        self.assertEqual((self.dest / "state/cursor").read_text(), "state/cursor")
        with self.assertRaises(FileExistsError):
            estate.pull(store, key, remote)
        (self.root / "remote" / recorded[0]).write_bytes(b"corrupt")
        bad = self.root / "bad"
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            estate.pull(bad, key, remote)
        self.assertFalse(bad.exists())
        (self.root / "remote" / recorded[-1]).write_bytes(b"corrupt manifest")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            estate.pull(bad, key, remote)
        self.assertFalse(bad.exists())

    def test_blob_store_rejects_invalid_keys_and_symlinks(self):
        root = self.root / "remote"
        root.mkdir()
        remote = LocalFilesystemBlobStore(root)
        file = self.src / self.files[0]
        (root / "escape").symlink_to(self.src)
        for key in (
            "",
            "/abs",
            "../escape",
            "a/../b",
            "a\\b",
            "a//b",
            "a/",
            "./a",
            "C:/a",
            "escape/value",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                remote.put(key, file)
            with self.subTest(key=key), self.assertRaises(ValueError):
                remote.get(key, file)
        remote.put("a/b", file)
        with self.assertRaises(FileNotFoundError):
            remote.put("a/b", self.root / "missing")
        remote.get("a/b", self.dest)
        self.assertEqual(self.dest.read_bytes(), file.read_bytes())

    def test_subprocess_blob_store_contract_and_errors(self):
        backing = self.root / "sub-remote"
        calls_log = self.root / "calls.log"
        adapter = self.root / "mock-store.py"
        adapter.write_text(
            "#!/usr/bin/env python3\n"
            "import shutil, sys\n"
            "from pathlib import Path\n"
            f"backing = Path({str(backing)!r})\n"
            f"log = Path({str(calls_log)!r})\n"
            "op, key, local = sys.argv[1], sys.argv[2], Path(sys.argv[3])\n"
            "extra = sys.argv[4:]\n"
            "with log.open('a', encoding='utf-8') as fh:\n"
            "    fh.write(' '.join([op, key, *extra]) + '\\n')\n"
            "target = backing / key\n"
            "if op == 'put':\n"
            "    target.parent.mkdir(parents=True, exist_ok=True)\n"
            "    shutil.copy2(local, target)\n"
            "elif op == 'get':\n"
            "    if not target.is_file():\n"
            "        sys.exit(3)\n"
            "    shutil.copy2(target, local)\n"
            "else:\n"
            "    sys.exit(2)\n",
            encoding="utf-8",
        )
        adapter.chmod(0o755)
        remote = SubprocessBlobStore(
            ["python3", str(adapter)], extra_args=("--tag", "v1"), cwd=self.root
        )
        key = estate.snapshot(self.src, self.store, self.files)
        estate.push(self.store, key, remote)
        lines = calls_log.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[-1].startswith(f"put {key}/manifest --tag v1"))
        pulled = self.root / "sub-pulled"
        estate.pull(pulled, key, remote)
        estate.resume(pulled, key, self.dest)
        self.assertEqual((self.dest / "state/cursor").read_text(), "state/cursor")
        with self.assertRaises(ValueError):
            remote.put("../escape", self.src / self.files[0])
        with self.assertRaises(subprocess.CalledProcessError):
            remote.get("missing/obj", self.root / "nope")
        with self.assertRaises(ValueError):
            SubprocessBlobStore([])


JJ = shutil.which("jj") or str(Path.home() / ".local" / "bin" / "jj")


@unittest.skipUnless(Path(JJ).is_file(), "requires jj")
class ColocatedJujutsuTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.src = self.base / "source"
        self.repo = self.src / "repo" / "app"
        self.repo.mkdir(parents=True)
        self.run_in(self.repo, JJ, "git", "init", "--colocate")
        (self.repo / "file").write_text("checked in\n")
        self.run_in(self.repo, JJ, "bookmark", "create", "pilot/main", "-r", "@")
        self.run_in(self.repo, JJ, "new")
        self.store = self.base / "store"
        (self.repo / "relative-link").symlink_to("file")
        self.run_in(self.repo, JJ, "squash")

    @staticmethod
    def run_in(repo, *args):
        return subprocess.check_output(
            args, cwd=repo, text=True, stderr=subprocess.PIPE
        ).strip()

    def commit(self, repo, rev="@"):
        return self.run_in(
            repo,
            JJ,
            "--ignore-working-copy",
            "log",
            "-r",
            rev,
            "--no-graph",
            "-T",
            "commit_id",
        )

    def test_estate_preserves_colocation_and_working_revision(self):
        before = self.commit(self.repo)
        git_head = self.run_in(self.repo, "git", "rev-parse", "HEAD")
        target = self.repo / ".jj/repo/store/git_target"
        original_target = target.read_bytes()
        key = estate.snapshot(self.src, self.store, ["repo/app"])
        self.assertEqual(target.read_bytes(), original_target)
        self.assertTrue((self.repo / ".git").is_dir())
        self.assertEqual(self.commit(self.repo), before)
        for obj in estate.read_index(self.store, key).values():
            with tarfile.open(self.store / "objects" / obj) as archive:
                self.assertTrue(
                    all(".git" not in Path(p).parts for p in archive.getnames())
                )

        resumed, forked = (self.base / name for name in ("resumed", "forked"))
        estate.resume(self.store, key, resumed)
        estate.fork(self.store, key, forked)
        for dest in (resumed, forked):
            repo = dest / "repo/app"
            self.assertTrue((repo / ".git").is_dir())
            self.assertEqual(self.run_in(repo, "git", "status", "--porcelain"), "")
            self.assertIn(
                "The working copy has no changes.", self.run_in(repo, JJ, "status")
            )
            if dest == resumed:
                self.assertEqual(self.commit(repo), before)
                self.assertEqual(
                    self.run_in(repo, "git", "rev-parse", "HEAD"), git_head
                )
            else:
                self.assertNotEqual(self.commit(repo), before)
                self.assertEqual(self.commit(repo, "@-"), before)
                self.assertEqual(self.run_in(repo, "git", "rev-parse", "HEAD"), before)

    def test_fork_keeps_captured_parent_even_with_unsnapshotted_edits(self):
        before = self.commit(self.repo)
        (self.repo / "file").write_text("unsnapshotted edit\n")
        key = estate.snapshot(self.src, self.store, ["repo/app"])
        dest = self.base / "forked"
        estate.fork(self.store, key, dest)
        repo = dest / "repo/app"
        self.assertEqual(self.commit(repo, "@-"), before)
        self.assertEqual((repo / "file").read_text(), "unsnapshotted edit\n")

    def test_rejects_linked_git_worktree_and_its_main_checkout(self):
        linked = self.src / "repo" / "linked"
        self.run_in(
            self.repo, "git", "worktree", "add", "--detach", str(linked), "HEAD"
        )
        for name in ("repo/linked", "repo/app"):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "standalone"),
            ):
                estate.snapshot(self.src, self.store, [name])
