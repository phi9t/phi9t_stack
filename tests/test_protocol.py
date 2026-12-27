from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from scripts.automata_ops import protocol as p
from scripts.automata_ops import workspace


def row(name="library", boundary="private"):
    return {
        "name": name,
        "boundary": boundary,
        "group": "tools",
        "transport": "https",
        "url": "https://example.invalid/source.git",
    }


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.checkouts = self.root / "checkouts"
        self.base = p.Manifest((), self.checkouts)
        self.ref = p.ProviderRef("sample", "private", self.root / "provider.json")
        self.document = {
            "schema": "automata.provider/v1",
            "name": "sample",
            "boundary": "private",
            "manifest": "inventory.json",
            "profiles_dir": "profiles",
            "authorized_workers": ["worker", "guest"],
            "blobstores": {"cache": {"command": [sys.executable, "./adapter.py"]}},
        }
        write(self.ref.provider_manifest, self.document)
        write(self.root / "inventory.json", {"repos": [row()]})
        write(self.root / "profiles/pilot.json", {"repos": ["library"]})
        (self.root / "adapter.py").write_text("raise SystemExit(1)\n")

    def load(self):
        return p.load_provider(self.ref, {"private"})

    def test_config_defaults_legacy_path_and_version(self):
        descriptor = {
            "name": "sample",
            "boundary": "private",
            "provider_manifest": str(self.ref.provider_manifest),
        }
        data = {
            "providers": [descriptor],
            "private_manifest": "private.json",
            "unused_worktree": False,
            "repos_root": "repos",
        }
        with patch.object(Path, "resolve", side_effect=AssertionError):
            config = p.validate_config(data)
        self.assertEqual(config.providers, (self.ref,))
        self.assertEqual(config.repos_root, Path("repos"))
        self.assertEqual(config.legacy_boundary, "private")
        self.assertEqual(config.legacy_manifest, Path("private.json"))
        self.assertEqual(
            config, p.validate_config(dict(data, schema="automata.config/v1"))
        )
        self.assertEqual(p.validate_config({}).providers, ())
        for workers in ([], ["worker-a", "worker-b"]):
            configured = dict(descriptor, authorized_workers=workers)
            with patch.object(Path, "resolve", side_effect=AssertionError):
                ref = p.validate_config({"providers": [configured]}).providers[0]
            self.assertEqual(ref.authorized_workers, frozenset(workers))
        for invalid in (
            None,
            {"schema": None},
            {"schema": "automata.config/v2"},
            {"runs_dir": []},
            {"providers": {}},
            {"providers": [{}]},
            {"providers": [dict(descriptor, name="-bad")]},
            {"providers": [dict(descriptor, provider_manifest=123)]},
            {"providers": [dict(descriptor, authorized_workers=None)]},
            {"providers": [dict(descriptor, authorized_workers="worker")]},
            {"providers": [dict(descriptor, authorized_workers=["../worker"])]},
            dict(data, second_manifest="ambiguous"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(p.SchemaError):
                p.validate_config(invalid)

    def test_identifier_and_sanitized_errors(self):
        self.assertEqual(p.validate_identifier("run-1.2_a", "run_id"), "run-1.2_a")
        for value in (
            None,
            1,
            "",
            ".",
            "..",
            "a/b",
            "a\\b",
            "x\0",
            "x\n",
            "a b",
            "a\x7f",
            "-arg",
            "a\u200b",
            "C:drive",
        ):
            with self.subTest(value=value), self.assertRaises(p.SchemaError) as caught:
                p.validate_identifier(value, "run_id")
            self.assertEqual(caught.exception.code, "invalid_schema")
            self.assertEqual(caught.exception.field, "run_id")
        self.ref.provider_manifest.write_text("invalid-content")
        with self.assertRaises(p.ProtocolError) as error:
            self.load()
        self.assertNotIn("invalid-content", str(error.exception))
        self.assertNotIn(str(self.root), repr(error.exception))

    def test_containment_rejects_lexical_traversal_before_resolution(self):
        for value in (
            "",
            "/absolute",
            "C:/file",
            "a/../b",
            "../b",
            "a\\b",
            "a\0b",
            None,
        ):
            with (
                self.subTest(value=value),
                patch.object(Path, "resolve", side_effect=AssertionError),
                self.assertRaises(p.ContainmentError),
            ):
                p.resolve_contained_path(self.root, value, "manifest")
        (self.root / "escape").symlink_to(self.root.parent)
        with self.assertRaises(p.ContainmentError):
            p.resolve_contained_path(self.root, "escape/file", "manifest")
        self.assertEqual(
            p.resolve_contained_path(self.root, "sub/file", "manifest"),
            self.root / "sub/file",
        )

    def test_denied_descriptors_have_zero_filesystem_calls(self):
        self.assertTrue(p.boundary_allowed("oss", ()))
        self.assertFalse(p.boundary_allowed("all", {"all"}))
        self.assertFalse(p.boundary_allowed("team", "teams"))
        with ExitStack() as stack:
            for method in (
                "resolve",
                "stat",
                "lstat",
                "exists",
                "is_file",
                "is_dir",
                "is_symlink",
                "glob",
                "iterdir",
                "open",
                "read_text",
                "read_bytes",
            ):
                stack.enter_context(
                    patch.object(Path, method, side_effect=AssertionError(method))
                )
            for method in ("open", "stat", "lstat", "listdir", "scandir"):
                stack.enter_context(
                    patch.object(os, method, side_effect=AssertionError(method))
                )
            stack.enter_context(
                patch("builtins.open", side_effect=AssertionError("open"))
            )
            for scope in ("private", "other", "zone.84", "arbitrary-tenant", "all"):
                for grants in ((), {"all"}, {"unrelated"}, {scope.upper()}):
                    ref = replace(self.ref, boundary=scope)
                    bindings = p.SourceBindings(
                        [ref], {}, self.root.parent / "oss.json"
                    )
                    denied = p.load_provider(
                        ref, grants, provisional_name=True, bindings=bindings
                    )
                    self.assertEqual(
                        asdict(denied),
                        {"name": "sample", "boundary": scope, "status": "delegated"},
                    )
                    catalog = p.build_catalog(self.base, {}, [denied])
                    self.assertFalse(catalog.providers)
                    self.assertFalse(p.verify_provider(denied, catalog=catalog).ok)
        self.assertIsInstance(self.load(), p.Provider)
        write(self.ref.provider_manifest, dict(self.document, boundary="oss"))
        self.assertIsInstance(
            p.load_provider(replace(self.ref, boundary="oss"), ()), p.Provider
        )

    def test_provider_binding_worker_and_command_validation(self):
        provider = self.load()
        self.assertEqual(provider.root, self.root)
        self.assertEqual(provider.spec.authorized_workers, {"worker", "guest"})
        self.assertEqual(provider.spec.manifest, self.root / "inventory.json")
        self.assertEqual(
            provider.spec.blobstores["cache"].command,
            (sys.executable, str(self.root / "adapter.py")),
        )
        provisional = replace(self.ref, name="folder")
        with self.assertRaises(p.SchemaError):
            p.load_provider(provisional, {"private"})
        self.assertEqual(
            p.load_provider(provisional, {"private"}, provisional_name=True), provider
        )
        with self.assertRaises(p.BoundaryDenied):
            p.load_provider(
                replace(self.ref, boundary="oss"), (), provisional_name=True
            )
        for change in (
            {"schema": None},
            {"schema": "automata.provider/v2"},
            {"name": "../bad"},
            {"authorized_workers": "worker"},
            {"authorized_workers": [True]},
            {"authorized_workers": ["-option"]},
            {"blobstores": []},
            {"blobstores": {"../store": {"command": ["exe"]}}},
            {"blobstores": {"store": {"command": []}}},
            {"blobstores": {"store": {"command": [0]}}},
            {"blobstores": {"store": {"command": "shell"}}},
        ):
            with self.subTest(change=change), self.assertRaises(p.SchemaError):
                p.validate_provider({**self.document, **change}, ref=self.ref)
        with self.assertRaises(p.SchemaError):
            p.validate_provider({"name": "sample", "boundary": "private"}, ref=self.ref)
        (self.root / "outside").symlink_to(self.root.parent)
        for change in (
            {"manifest": "a/../b"},
            {"profiles_dir": "/absolute"},
            {"blobstores": {"store": {"command": ["./outside/file"]}}},
            {"blobstores": {"store": {"command": ["exe", "./a/../b"]}}},
        ):
            with self.subTest(change=change), self.assertRaises(p.ContainmentError):
                p.validate_provider({**self.document, **change}, ref=self.ref)

    def test_manifest_required_types_versions_and_provenance(self):
        data = {"repos": [row()]}
        manifest = p.validate_manifest(data, boundary="private")
        self.assertEqual(manifest.repos[0].default_bookmark, "main")
        self.assertFalse(manifest.repos[0].single_branch)
        self.assertEqual(
            manifest,
            p.validate_manifest(
                dict(data, schema="automata.manifest/v1"), boundary="private"
            ),
        )
        for transport, url in (
            ("file", "/tmp/repository"),
            ("file", "file:///tmp/repository"),
            ("ssh", "git@example.invalid:project/repo"),
            ("ssh", "ssh://example.invalid/path"),
        ):
            p.validate_manifest(
                {"repos": [dict(row(), transport=transport, url=url)]},
                boundary="private",
            )
        for change in (
            {"name": "-name"},
            {"name": ".."},
            {"name": 0},
            {"group": False},
            {"boundary": None},
            {"default_bookmark": 2},
            {"default_bookmark": "-bad"},
            {"default_bookmark": "a..b"},
            {"transport": "unsupported"},
            {"transport": "ssh"},
            {"url": 2},
            {"url": "-option"},
            {"url": "https://[bad"},
            {"single_branch": 1},
            {"single_branch": "false"},
        ):
            with self.subTest(change=change), self.assertRaises(p.SchemaError):
                p.validate_manifest(
                    {"repos": [{**row(), **change}]}, boundary="private"
                )
        for invalid in (
            [],
            {},
            {"repos": [None]},
            {"repos": {}},
            dict(data, schema=""),
            dict(data, schema="automata.manifest/v2"),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(p.SchemaError):
                p.validate_manifest(invalid, boundary="private")
        with self.assertRaises(p.BoundaryDenied):
            p.validate_manifest({"repos": [row(boundary="oss")]}, boundary="private")
        with self.assertRaises(p.CollisionError):
            p.validate_manifest({"repos": [row(), row()]}, boundary="private")

    def test_profiles_normalize_to_one_workspace_shape(self):
        catalog = p.build_catalog(self.base, {}, [self.load()])
        expected = {
            "name": "pilot",
            "title": "pilot",
            "repositories": [
                {
                    "path": str(self.checkouts / "library"),
                    "label": "library",
                    "branch": "main",
                }
            ],
        }
        for data in (
            {"repos": ["library"]},
            {"repositories": [{"path": "library"}]},
            {
                "repositories": [
                    {"path": str(self.checkouts / "library"), "branch": "main"}
                ]
            },
        ):
            for tag in ({}, {"schema": "automata.profile/v1"}):
                profile = p.validate_profile({**tag, **data}, default_name="pilot")
                spec = p.resolve_profile(
                    profile, root=self.checkouts, repos=catalog.repos
                )
                self.assertEqual(workspace.read_profile(spec.as_dict()), expected)
        self.assertEqual(catalog.profiles["pilot"].repos, ("library",))

    def test_distributed_models_require_the_complete_owner_set(self):
        file = (
            Path(__file__).resolve().parents[1] / "cohort/profiles/vignette-models.json"
        )
        profile = p.validate_profile(json.loads(file.read_text(encoding="utf-8")))
        owners = ("vignette", "devx", "cashmere", "ciel", "authsmith", "waystone")
        write(self.root / "inventory.json", {"repos": [row(name) for name in owners]})
        repos = p.build_catalog(self.base, {}, [self.load()]).repos
        spec = p.resolve_profile(profile, root=self.checkouts, repos=repos)
        folders = workspace.read_profile(spec.as_dict())["repositories"]
        self.assertEqual(spec.name, "vignette-models")
        self.assertCountEqual([entry["label"] for entry in folders], owners)
        for missing in owners:
            subset = {k: v for k, v in repos.items() if k != missing}
            with self.subTest(missing=missing), self.assertRaises(p.BoundaryDenied):
                p.resolve_profile(profile, root=self.checkouts, repos=subset)

    def test_invalid_profiles_never_produce_partial_workspaces(self):
        catalog = p.build_catalog(self.base, {}, [self.load()])
        for data in (
            {},
            {"repos": []},
            {"repos": "library"},
            {"repos": ["library"], "repositories": []},
            {"repos": ["library"], "schema": "automata.profile/v2"},
            {"repos": ["library"], "schema": None},
            {"repos": ["../library"]},
            {"repos": ["-flag"]},
            {"repositories": [{"path": "a/b"}]},
            {"repositories": [{"path": "library", "label": 1}]},
            {"repositories": [{"path": str(self.checkouts / "a/../library")}]},
        ):
            with self.subTest(data=data), self.assertRaises(p.ProtocolError):
                p.validate_profile(data, default_name="pilot")
        for data, failure in (
            ({"repos": ["library", "unknown"]}, p.BoundaryDenied),
            ({"repositories": [{"path": "unknown"}]}, p.BoundaryDenied),
            (
                {"repositories": [{"path": str(self.root / "library")}]},
                p.ContainmentError,
            ),
            (
                {"repositories": [{"path": "library", "branch": "old"}]},
                p.ConformanceError,
            ),
            (
                {
                    "repositories": [
                        {"path": "library"},
                        {"path": str(self.checkouts / "library")},
                    ]
                },
                p.CollisionError,
            ),
        ):
            profile = p.validate_profile(data, default_name="pilot")
            with self.subTest(data=data), self.assertRaises(failure):
                p.resolve_profile(profile, root=self.checkouts, repos=catalog.repos)
        self.checkouts.mkdir()
        (self.checkouts / "library").symlink_to(self.checkouts / "other")
        with self.assertRaises(p.ContainmentError):
            p.resolve_profile(
                catalog.profiles["pilot"], root=self.checkouts, repos=catalog.repos
            )

    def test_profile_membership_precedes_probes_and_root_must_not_redirect(self):
        catalog = p.build_catalog(self.base, {}, [self.load()])
        unknown = p.validate_profile(
            {"repos": ["library", "other"]}, default_name="pilot"
        )
        with (
            patch.object(Path, "resolve", side_effect=AssertionError),
            patch.object(Path, "is_symlink", side_effect=AssertionError),
            self.assertRaises(p.BoundaryDenied),
        ):
            p.resolve_profile(unknown, root=self.checkouts, repos=catalog.repos)
        self.checkouts.symlink_to(self.root)
        with self.assertRaises(p.ContainmentError):
            p.resolve_profile(
                catalog.profiles["pilot"], root=self.checkouts, repos=catalog.repos
            )

    def test_catalog_deduplicates_only_identical_authorized_bindings(self):
        provider = self.load()
        alias = self.root / "alias.json"
        alias.symlink_to(self.ref.provider_manifest)
        same = p.load_provider(replace(self.ref, provider_manifest=alias), {"private"})
        result = p.build_catalog(
            self.base, {}, [provider, same, p.Delegated("sample", "other")]
        )
        self.assertEqual(list(result.providers), ["sample"])
        self.assertEqual(list(result.repos), ["library"])
        self.assertEqual(list(result.blobstores), ["cache"])
        other = replace(self.ref, provider_manifest=self.root / "other.json")
        write(other.provider_manifest, self.document)
        with self.assertRaises(p.CollisionError):
            p.build_catalog(
                self.base, {}, [provider, p.load_provider(other, {"private"})]
            )
        changed = replace(provider, spec=replace(provider.spec, name="second"))
        with self.assertRaises(p.CollisionError):
            p.build_catalog(self.base, {}, [provider, changed])

    def test_catalog_owner_collisions_and_unsafe_profile_files(self):
        provider = self.load()
        base = p.validate_manifest({"repos": [row(boundary="oss")]}, boundary="oss")
        profile = p.validate_profile({"name": "pilot", "repos": ["library"]})
        for base_manifest, profiles in ((base, {}), (self.base, {"pilot": profile})):
            with self.assertRaises(p.CollisionError):
                p.build_catalog(base_manifest, profiles, [provider])
        for field in ("manifest", "profiles_dir", "blobstores"):
            other = replace(
                self.ref, name="second", provider_manifest=self.root / "second.json"
            )
            data = {k: self.document[k] for k in ("schema", "boundary", field)}
            write(other.provider_manifest, dict(data, name=other.name))
            second = p.load_provider(other, {"private"})
            for providers in ([provider, second], [second, provider]):
                with self.subTest(field=field), self.assertRaises(p.CollisionError):
                    p.build_catalog(self.base, {}, providers)
        (self.root / "profiles/alias.json").symlink_to("pilot.json")
        with self.assertRaises(p.ContainmentError):
            p.build_catalog(self.base, {}, [provider])

    def test_provider_verification_rechecks_evidence_and_worker_intersection(self):
        provider = self.load()
        catalog = p.build_catalog(self.base, {}, [provider])

        def verify(worker="worker"):
            return p.verify_provider(
                provider,
                catalog=catalog,
                host_workers=("worker", "host"),
                worker=worker,
            )

        result = verify()
        self.assertTrue(result.ok, result)
        self.assertEqual(
            {c.name for c in result.checks if c.status == "skipped"},
            {"blobstore_probe"},
        )
        for worker in ("guest", "host", "nobody"):
            self.assertFalse(verify(worker).ok)
        self.assertFalse(
            p.verify_provider(provider, catalog=catalog, worker="worker").ok
        )
        self.assertTrue(p.verify_provider(provider, catalog=catalog).ok)
        duplicate = p.build_catalog(
            p.validate_manifest({"repos": [row(boundary="oss")]}, boundary="oss"),
            {},
            [],
        )
        self.assertFalse(p.verify_provider(provider, catalog=duplicate).ok)
        for filename, replacement in (
            ("provider.json", dict(self.document, schema="unknown")),
            ("inventory.json", {"repos": [row(boundary="oss")]}),
            ("inventory.json", None),
            ("profiles/pilot.json", {"repos": ["absent"]}),
            ("profiles/pilot.json", {"schema": "bad", "repos": ["library"]}),
            ("adapter.py", None),
        ):
            path = self.root / filename
            original = path.read_bytes()
            if replacement is None:
                path.unlink()
            else:
                write(path, replacement)
            with self.subTest(filename=filename):
                failed = verify()
                self.assertFalse(failed.ok)
                self.assertIn("fail", [c.status for c in failed.checks])
                self.assertNotIn(str(self.root), repr(failed))
            path.write_bytes(original)

    def test_empty_and_absent_worker_lists_are_distinct(self):
        for workers, expected in (({}, True), ({"authorized_workers": []}, False)):
            write(
                self.ref.provider_manifest,
                {
                    "schema": "automata.provider/v1",
                    "name": "sample",
                    "boundary": "private",
                    **workers,
                },
            )
            provider = self.load()
            result = p.verify_provider(
                provider,
                catalog=p.build_catalog(self.base, {}, []),
                host_workers=["worker"],
                worker="worker",
            )
            self.assertEqual(result.ok, expected)

    def test_provider_resource_redirect_after_loading_is_refused(self):
        provider = self.load()
        catalog = p.build_catalog(self.base, {}, [provider])
        inventory = self.root / "inventory.json"
        inventory.unlink()
        inventory.symlink_to(self.root.parent / "outside.json")
        with self.assertRaises(p.ContainmentError):
            p.build_catalog(self.base, {}, [provider])
        failed = p.verify_provider(provider, catalog=catalog)
        self.assertFalse(failed.ok)
        self.assertIn(p.ContainmentError.code, [check.code for check in failed.checks])


ADAPTER = """
from pathlib import Path
import sys

mode, op, key, filename, tag = sys.argv[1:]
assert tag == '--probe'
target = Path('objects') / key
local = Path(filename)
if mode == 'failed':
    sys.exit('adapter-diagnostic')
if op == 'put':
    if target.exists():
        if mode == 'once':
            sys.exit(2)
        if mode != 'overwrite' and target.read_bytes() != local.read_bytes():
            sys.exit(3)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(local.read_bytes())
elif target.exists():
    local.write_bytes(b'wrong' if mode == 'corrupt' else target.read_bytes())
elif mode == 'missing':
    local.write_bytes(b'surprise')
elif mode != 'noop':
    sys.exit(4)
"""


class AdapterVerificationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.adapter = self.root / "adapter.py"
        self.adapter.write_text(ADAPTER)

    def store(self, mode):
        return p.BlobStoreSpec((sys.executable, str(self.adapter), mode), self.root)

    def test_static_verification_never_spawns_and_requires_executable(self):
        with patch("subprocess.run", side_effect=AssertionError):
            result = p.verify_blobstore(self.store("ok"))
            self.assertTrue(result.ok)
            self.assertEqual([c.status for c in result.checks], ["pass", "skipped"])
            for exe in ("./missing", "./adapter.py", str(self.root)):
                failure = p.verify_blobstore(
                    p.BlobStoreSpec((exe,), self.root), probe=True
                )
                self.assertFalse(failure.ok)
                self.assertEqual(failure.checks[1].status, "skipped")
            missing = p.BlobStoreSpec((sys.executable, "./missing.py"), self.root)
            self.assertFalse(p.verify_blobstore(missing).ok)
        self.assertFalse((self.root / "objects").exists())

    def test_live_probe_requires_repeatable_immutable_bytes_and_missing_failure(self):
        for mode in ("ok", "failed", "once", "overwrite", "corrupt", "missing", "noop"):
            with self.subTest(mode=mode):
                result = p.verify_blobstore(
                    self.store(mode), probe=True, extra_args=["--probe"]
                )
                self.assertEqual(result.ok, mode == "ok", result)
                self.assertNotIn("adapter-diagnostic", repr(result))
                self.assertNotIn(str(self.root), repr(result))
