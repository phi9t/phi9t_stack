from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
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

    def test_output_volume_budget(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "destination-volume"
        parent.mkdir()
        for operation in (estate.resume, estate.fork):
            dest = parent / operation.__name__
            with (
                self.subTest(operation=operation.__name__),
                patch.object(estate.shutil, "disk_usage", autospec=True) as usage,
            ):
                # A check on the source or working directory would appear to pass.
                usage.side_effect = lambda path: SimpleNamespace(
                    free=99 if path == parent else 1000
                )
                with patch.object(estate.tempfile, "TemporaryDirectory") as stage:
                    with self.assertRaisesRegex(OSError, "required=100 available=99"):
                        operation(self.store, key, dest, disk_budget_bytes=(60, 40))
                    stage.assert_not_called()
                self.assertFalse(dest.exists())
                usage.assert_called_once_with(parent)
                usage.side_effect = None
                usage.return_value.free = 100  # Exact boundary admits.
                operation(self.store, key, dest, disk_budget_bytes=(60, 40))
                self.assertEqual((dest / "repo/model").read_text(), "repo/model")
                self.assertEqual(
                    (dest / "state/cursor").exists(), operation is estate.resume
                )

    def test_concurrent_two_writer_headroom_admits_one_and_refuses_second(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "shared-volume"
        parent.mkdir()
        peak = 8 * 1024**3
        reserve = 20 * 1024**3
        free_bytes = int(34.8 * 1024**3)
        dest_a = parent / "writer-a"
        dest_b = parent / "writer-b"

        start_barrier = threading.Barrier(2)
        other_finished = threading.Event()
        real_publish = estate._publish_directory
        results: list[tuple[str, Path, str]] = []
        results_lock = threading.Lock()

        def hold_during_publish(stage: Path, dest: Path) -> None:
            other_finished.wait(timeout=5.0)
            real_publish(stage, dest)

        def worker(dest: Path) -> None:
            try:
                start_barrier.wait(timeout=5.0)
                estate.resume(self.store, key, dest, disk_budget_bytes=(peak, reserve))
                with results_lock:
                    results.append(("ok", dest, ""))
            except OSError as exc:
                with results_lock:
                    results.append(("err", dest, str(exc)))
            finally:
                other_finished.set()

        with (
            patch.object(
                estate.shutil,
                "disk_usage",
                return_value=SimpleNamespace(free=free_bytes),
            ),
            patch.object(estate, "_publish_directory", side_effect=hold_during_publish),
        ):
            threads = [
                threading.Thread(target=worker, args=(dest_a,)),
                threading.Thread(target=worker, args=(dest_b,)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10.0)
                self.assertFalse(thread.is_alive())

        succeeded = [dest for status, dest, _ in results if status == "ok"]
        refused = [(dest, msg) for status, dest, msg in results if status == "err"]
        self.assertEqual(len(succeeded), 1)
        self.assertEqual(len(refused), 1)
        winner = succeeded[0]
        loser, loser_msg = refused[0]
        unspent_match = re.search(r"unspent=(\d+)", loser_msg)
        self.assertIsNotNone(unspent_match, loser_msg)
        assert unspent_match is not None
        extracted_total = sum(len(rel.encode("utf-8")) for rel in self.files)
        self.assertGreaterEqual(int(unspent_match.group(1)), peak - extracted_total)
        self.assertLessEqual(int(unspent_match.group(1)), peak)
        self.assertTrue((winner / "repo/model").is_file())
        self.assertFalse(loser.exists())
        self.assertEqual([p.name for p in parent.iterdir()], [winner.name])
        dev = os.stat(parent).st_dev
        ledger = self.store / f".headroom-dev-{dev}.json"
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), [])

    def test_headroom_release_allows_subsequent_writer(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "sequential-volume"
        parent.mkdir()
        budget = (8 * 1024**3, 20 * 1024**3)
        free_bytes = int(34.8 * 1024**3)
        first = parent / "first"
        second = parent / "second"
        with patch.object(
            estate.shutil,
            "disk_usage",
            return_value=SimpleNamespace(free=free_bytes),
        ):
            estate.resume(self.store, key, first, disk_budget_bytes=budget)
            estate.resume(self.store, key, second, disk_budget_bytes=budget)
        self.assertEqual((first / "repo/model").read_text(), "repo/model")
        self.assertEqual((second / "repo/model").read_text(), "repo/model")

    def test_unreleased_reservation_blocks_without_auto_reaping(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "stale-reservation-volume"
        parent.mkdir()
        dev = os.stat(parent).st_dev
        ledger = self.store / f".headroom-dev-{dev}.json"
        active = [
            {
                "id": "unreleased-1",
                "peak": 8 * 1024**3,
                "written": 0,
                "pid": 999999999,
                "created_at": 0.0,
            }
        ]
        ledger.write_text(json.dumps(active), encoding="utf-8")
        dest = parent / "blocked"
        with (
            patch.object(
                estate.shutil,
                "disk_usage",
                return_value=SimpleNamespace(free=int(34.8 * 1024**3)),
            ),
            patch.object(estate.tempfile, "TemporaryDirectory") as stage,
        ):
            with self.assertRaisesRegex(OSError, f"unspent={8 * 1024**3}"):
                estate.resume(
                    self.store,
                    key,
                    dest,
                    disk_budget_bytes=(8 * 1024**3, 20 * 1024**3),
                )
            stage.assert_not_called()
        self.assertFalse(dest.exists())
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), active)

    def test_empty_or_truncated_headroom_ledger_fails_closed(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "corrupt-ledger-volume"
        parent.mkdir()
        dev = os.stat(parent).st_dev
        ledger = self.store / f".headroom-dev-{dev}.json"
        for raw_payload in ("", "   \n\t  ", '[{"id": "trunc"'):
            with self.subTest(payload=raw_payload):
                ledger.write_text(raw_payload, encoding="utf-8")
                dest = parent / f"dest-{abs(hash(raw_payload))}"
                with (
                    patch.object(
                        estate.shutil,
                        "disk_usage",
                        return_value=SimpleNamespace(free=10**9),
                    ),
                    patch.object(estate.tempfile, "TemporaryDirectory") as stage,
                ):
                    with self.assertRaisesRegex(ValueError, "corrupt headroom ledger"):
                        estate.resume(
                            self.store, key, dest, disk_budget_bytes=(100, 50)
                        )
                    stage.assert_not_called()
                self.assertFalse(dest.exists())
                self.assertEqual(ledger.read_text(encoding="utf-8"), raw_payload)

    def test_advance_headroom_written_monotonic_and_avoids_double_counting(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "partial-written-volume"
        parent.mkdir()
        with patch.object(
            estate.shutil,
            "disk_usage",
            return_value=SimpleNamespace(free=120),
        ):
            lock_path, ledger_path, res_id = estate._reserve_headroom(
                self.store, parent, (100, 20)
            )
            estate._advance_headroom_written(lock_path, ledger_path, res_id, 60)
            entries = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(entries[0]["written"], 60)

            # Smaller values must not decrease written.
            estate._advance_headroom_written(lock_path, ledger_path, res_id, 30)
            entries = json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(entries[0]["written"], 60)

            # Second writer sees only unspent = 100 - 60 = 40, so 120 - 40 = 80 >= 60 + 20.
            lock2, ledger2, res_id2 = estate._reserve_headroom(
                self.store, parent, (60, 20)
            )
            self.assertEqual(lock2, lock_path)
            self.assertEqual(ledger2, ledger_path)

            # Written is capped at peak, and absent reservation ids are ignored.
            estate._advance_headroom_written(lock_path, ledger_path, res_id, 999)
            estate._advance_headroom_written(lock_path, ledger_path, "missing-id", 50)
            entries = json.loads(ledger_path.read_text(encoding="utf-8"))
            by_id = {entry["id"]: entry for entry in entries}
            self.assertEqual(by_id[res_id]["written"], 100)
            self.assertEqual(by_id[res_id2]["written"], 0)

            estate._release_headroom(lock_path, ledger_path, res_id)
            estate._release_headroom(lock_path, ledger_path, res_id2)

        dest = parent / "restored"
        expected_bytes = sum(len(rel.encode("utf-8")) for rel in self.files)
        with (
            patch.object(
                estate.shutil,
                "disk_usage",
                return_value=SimpleNamespace(free=10**6),
            ),
            patch.object(
                estate,
                "_advance_headroom_written",
                wraps=estate._advance_headroom_written,
            ) as advance_spy,
        ):
            estate.resume(self.store, key, dest, disk_budget_bytes=(1000, 100))
        self.assertEqual(advance_spy.call_count, len(self.files))
        self.assertEqual(advance_spy.call_args_list[-1].args[3], expected_bytes)

    def test_reserve_headroom_rolls_back_when_fsync_dir_fails_after_replace(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "fsync-fail-volume"
        parent.mkdir()
        dev = os.stat(parent).st_dev
        ledger = self.store / f".headroom-dev-{dev}.json"
        dest = parent / "dest"
        budget = (8 * 1024**3, 20 * 1024**3)
        free_bytes = int(34.8 * 1024**3)

        with (
            patch.object(
                estate.shutil,
                "disk_usage",
                return_value=SimpleNamespace(free=free_bytes),
            ),
            patch.object(
                estate,
                "_fsync_dir",
                side_effect=OSError("simulated fsync_dir failure"),
            ),
        ):
            with self.assertRaisesRegex(OSError, "simulated fsync_dir failure"):
                estate.resume(self.store, key, dest, disk_budget_bytes=budget)

        self.assertFalse(dest.exists())
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), [])

        with patch.object(
            estate.shutil,
            "disk_usage",
            return_value=SimpleNamespace(free=free_bytes),
        ):
            estate.resume(self.store, key, dest, disk_budget_bytes=budget)
        self.assertEqual((dest / "repo/model").read_text(), "repo/model")
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), [])

    def test_restore_exception_during_extraction_releases_headroom_reservation(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "extract-fail-volume"
        parent.mkdir()
        dev = os.stat(parent).st_dev
        ledger = self.store / f".headroom-dev-{dev}.json"
        dest = parent / "dest"
        budget = (8 * 1024**3, 20 * 1024**3)
        free_bytes = int(34.8 * 1024**3)

        with (
            patch.object(
                estate.shutil,
                "disk_usage",
                return_value=SimpleNamespace(free=free_bytes),
            ),
            patch.object(
                estate.shutil,
                "copyfileobj",
                side_effect=RuntimeError("extraction exploded"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "extraction exploded"):
                estate.resume(self.store, key, dest, disk_budget_bytes=budget)

        self.assertFalse(dest.exists())
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), [])

        with patch.object(
            estate.shutil,
            "disk_usage",
            return_value=SimpleNamespace(free=free_bytes),
        ):
            estate.resume(self.store, key, dest, disk_budget_bytes=budget)
        self.assertEqual((dest / "repo/model").read_text(), "repo/model")

    def test_invalid_disk_budget_values_rejected(self):
        key = estate.snapshot(self.src, self.store, self.files)
        parent = self.root / "invalid-budget-volume"
        parent.mkdir()
        for bad_budget in (
            (True, 0),
            (0, False),
            (-1, 0),
            (0, -1),
            (1.5, 0),
            (0, 2.5),
            (None, 0),
            (0, None),
        ):
            with (
                self.subTest(budget=bad_budget),
                self.assertRaises(ValueError),
            ):
                estate.resume(
                    self.store,
                    key,
                    parent / "dest",
                    disk_budget_bytes=bad_budget,  # type: ignore[arg-type]
                )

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
        downloads = []

        class RecordingRemote:
            def put(self, key, local_path):
                backend.put(key, local_path)
                recorded.append(key)

            def get(self, key, local_path):
                downloads.append(
                    (local_path, local_path.exists(), local_path.parent.stat().st_mode)
                )
                backend.get(key, local_path)

        remote = RecordingRemote()
        estate.push(self.store, key, remote)
        self.assertEqual(recorded[-1], f"{key}/manifest")
        self.assertEqual(
            set(recorded[:-1]),
            {f"{key}/{obj}" for obj in estate.read_index(self.store, key).values()},
        )
        self.assertEqual(len(downloads), len(recorded))
        for path, existed, mode in downloads:
            self.assertFalse(existed)
            self.assertEqual(mode & 0o077, 0)
            self.assertFalse(path.parent.exists())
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

    def test_push_rejects_corrupt_remote_object_or_manifest(self):
        key = estate.snapshot(self.src, self.store, self.files)
        last = max(estate.read_index(self.store, key).values())
        manifest = f"{key}/manifest"

        class CorruptingStore(LocalFilesystemBlobStore):
            def put(self, key, local_path):
                super().put(key, local_path)
                if key == damaged:
                    (root / key).write_bytes(b"corrupt")

        for damaged in (f"{key}/{last}", manifest):
            with self.subTest(damaged=damaged), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with self.assertRaisesRegex(ValueError, "digest mismatch"):
                    estate.push(self.store, key, CorruptingStore(root))
                self.assertEqual((root / damaged).read_bytes(), b"corrupt")
                self.assertEqual((root / manifest).exists(), damaged == manifest)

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

    def test_local_store_rejects_symlinks_at_root_prefix_and_leaf(self):
        backing = self.root / "objects"
        backing.mkdir()
        original = backing / "blob"
        original.write_bytes(b"original")
        alias = self.root / "alias"
        alias.symlink_to(backing)
        (backing / "leaf").symlink_to(original)
        for root, key in (
            (alias, "blob"),
            (alias / "prefix", "blob"),
            (self.root, "alias/blob"),
            (backing, "leaf"),
        ):
            remote = LocalFilesystemBlobStore(root)
            with self.subTest(key=key), self.assertRaises(ValueError):
                remote.put(key, self.src / self.files[0])
            with self.subTest(key=key), self.assertRaises(ValueError):
                remote.get(key, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertFalse((backing / "prefix").exists())
        self.assertEqual(original.read_bytes(), b"original")

    def test_local_store_repeated_put_cannot_replace_different_bytes(self):
        remote = LocalFilesystemBlobStore(self.store)
        for _ in range(2):
            remote.put("key", self.src / self.files[0])
        with self.assertRaises(ValueError):
            remote.put("key", self.src / self.files[1])
        remote.get("key", self.dest)
        self.assertEqual(
            self.dest.read_bytes(), (self.src / self.files[0]).read_bytes()
        )

    def test_subprocess_get_only_publishes_new_regular_file_on_success(self):
        self.dest.write_bytes(b"complete")
        before = self.dest.stat().st_ino
        adapter = self.root / "download.py"
        adapter.write_text(
            "import sys, time\n"
            "from pathlib import Path\n"
            "op, mode, filename = sys.argv[1:]\n"
            "out = Path(filename)\n"
            "assert op == 'get' and out.is_absolute() and not out.exists()\n"
            "assert out.parent.stat().st_mode & 0o077 == 0\n"
            "assert out.parent.parent == Path.cwd()\n"
            "if mode == 'noop': sys.exit(0)\n"
            "if mode == 'link': out.symlink_to(__file__); sys.exit(0)\n"
            "if mode == 'directory': out.mkdir(); sys.exit(0)\n"
            "out.write_bytes(b'new')\n"
            "if mode == 'partial': sys.exit(4)\n"
            "if mode == 'slow': time.sleep(30)\n"
        )
        contents = set(self.root.iterdir())
        for mode in ("partial", "noop", "link", "directory", "slow"):
            remote = SubprocessBlobStore(
                [sys.executable, str(adapter)],
                cwd=self.root,
                timeout=0.2 if mode == "slow" else 5,
            )
            with (
                self.subTest(mode=mode),
                self.assertRaises(subprocess.CalledProcessError),
            ):
                remote.get(mode, self.dest)
            self.assertEqual(self.dest.stat().st_ino, before)
            self.assertEqual(self.dest.read_bytes(), b"complete")
            self.assertEqual(set(self.root.iterdir()), contents)
        remote = SubprocessBlobStore([sys.executable, str(adapter)], cwd=self.root)
        remote.get("success", self.dest)
        self.assertEqual(self.dest.read_bytes(), b"new")
        self.assertNotEqual(self.dest.stat().st_ino, before)

    def test_no_spawn_for_option_keys_or_symlink_destination(self):
        remote = SubprocessBlobStore(["unused"])
        self.dest.symlink_to(self.src / self.files[0])
        with patch.object(subprocess, "run", side_effect=AssertionError):
            for key in ("-option", "a/--help", "a/-b/c"):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    remote.put(key, self.src / self.files[0])
                with self.subTest(key=key), self.assertRaises(ValueError):
                    remote.get(key, self.root / "unused")
            with self.assertRaises(ValueError):
                remote.get("key", self.dest)
        self.assertTrue(self.dest.is_symlink())

    def test_noisy_adapter_writes_to_null_streams(self):
        code = (
            "import os, sys\n"
            "for stream in (sys.stdout, sys.stderr):\n"
            "    assert os.path.samestat(os.fstat(stream.fileno()), os.stat(os.devnull))\n"
            "    stream.write('x' * ((1 << 20) + 1))\n"
        )
        remote = SubprocessBlobStore([sys.executable, "-c", code], cwd=self.root)
        remote.put("noisy", self.src / self.files[0])

    def test_subprocess_failure_has_no_command_or_diagnostics(self):
        code = (
            "import sys\n"
            "print('output-marker')\n"
            "print('diagnostic-marker', file=sys.stderr)\n"
            "sys.exit(7)\n"
        )
        source = self.src / self.files[0]
        remote = SubprocessBlobStore(
            [sys.executable, "-c", code], cwd=self.root, extra_args=["argument-marker"]
        )
        with patch.object(subprocess, "run", wraps=subprocess.run) as run:
            with self.assertRaises(subprocess.CalledProcessError) as caught:
                remote.put("key-marker", Path(os.path.relpath(source)))
        args, kwargs = run.call_args
        self.assertEqual(args[0][-2], str(source.resolve()))
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertFalse(kwargs["shell"])
        error = caught.exception
        self.assertEqual(error.returncode, 7)
        self.assertIsNone(error.stdout)
        self.assertIsNone(error.stderr)
        self.assertIsNone(error.__context__)
        public = str(error) + repr(error) + repr(vars(error))
        for marker in ("-marker", sys.executable, str(self.root)):
            self.assertNotIn(marker, public)
        missing = SubprocessBlobStore([str(self.root / "missing")])
        with self.assertRaises(subprocess.CalledProcessError) as launch:
            missing.get("key", self.dest)
        self.assertNotIn(str(self.root), str(launch.exception))
        self.assertIsNone(launch.exception.__context__)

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
            [sys.executable, str(adapter)], extra_args=("--tag", "v1"), cwd=self.root
        )
        key = estate.snapshot(self.src, self.store, self.files)
        estate.push(self.store, key, remote)
        lines = calls_log.read_text(encoding="utf-8").splitlines()
        objects = sorted(set(estate.read_index(self.store, key).values()))
        self.assertEqual(
            lines,
            [
                f"{op} {key}/{name} --tag v1"
                for name in [*objects, "manifest"]
                for op in ("put", "get")
            ],
        )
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
        linked.mkdir()
        metadata = self.repo / ".git/worktrees/linked"
        metadata.mkdir(parents=True)
        (linked / ".git").write_text(f"gitdir: {metadata}\n")
        (metadata / "gitdir").write_text(f"{linked / '.git'}\n")
        (metadata / "commondir").write_text("../..\n")
        (metadata / "HEAD").write_text(self.commit(self.repo, "@-") + "\n")
        for name in ("repo/linked", "repo/app"):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, "standalone"),
            ):
                estate.snapshot(self.src, self.store, [name])
