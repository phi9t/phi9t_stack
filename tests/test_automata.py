"""Unit tests for scripts/automata.py cohort CLI and supervised delegation."""

from __future__ import annotations

import hashlib
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.cohort import audit_result, write_agent_profile, write_worker

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI = REPO_ROOT / "scripts" / "automata.py"


def _find_jj() -> Path:
    found = shutil.which("jj")
    if found:
        return Path(found)
    return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local" / "bin" / "jj"


JJ = _find_jj()


def _run(
    cmd: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
    )


def _make_local_origin(
    tmp: Path, name: str, branch: str = "main", env: dict[str, str] | None = None
) -> Path:
    seed = tmp / f"{name}-seed"
    seed.mkdir()
    _run([str(JJ), "--no-pager", "git", "init", "--colocate"], cwd=seed, env=env)
    (seed / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    _run([str(JJ), "--no-pager", "describe", "-m", f"init {name}"], cwd=seed, env=env)
    _run(
        [str(JJ), "--no-pager", "bookmark", "set", branch, "-r", "@"],
        cwd=seed,
        env=env,
    )
    _run([str(JJ), "--no-pager", "new", branch], cwd=seed, env=env)
    return seed


class AutomataCliTests(unittest.TestCase):
    WORKER = "fixture-worker"

    def setUp(self) -> None:
        self.td = tempfile.TemporaryDirectory(prefix="automata-test-")
        self.tmp = Path(self.td.name)
        self.repos_root = self.tmp / "repos"
        self.runs_dir = self.tmp / "runs"
        self.agents_dir = self.tmp / "agents"
        self.repos_root.mkdir()
        write_agent_profile(
            self.agents_dir,
            self.WORKER,
            executable=self.WORKER,
            exec_args=["codex", "exec"],
            transport=self.WORKER,
            discovery={"mode": "executable"},
            default_model="fixture-model",
            allowed_models=["fixture-model"],
            boundaries=["oss", "byted", "private"],
            ignore_user_config=True,
        )
        self.env = dict(os.environ)
        self.env["HOME"] = str(self.tmp)
        self.env["AUTOMATA_AGENTS_DIR"] = str(self.agents_dir)
        self.env.pop("AUTOMATA_ALLOW_BYTED", None)
        self.env.pop("AUTOMATA_ALLOW_BOUNDARIES", None)
        self.env.pop("AUTOMATA_REPOS_ROOT", None)
        self.env.pop("AUTOMATA_RUNS_DIR", None)
        self.env.pop("AUTOMATA_BYTED_MANIFEST", None)
        self.env.pop("AUTOMATA_CONFIG", None)
        self.env.pop("AUTOMATA_INSTANCE_ROOT", None)
        jj_cfg = self.tmp / "jj-config.toml"
        jj_cfg.write_text(
            '[user]\nname = "Test User"\nemail = "test@example.invalid"\n\n[git]\ncolocate = true\n',
            encoding="utf-8",
        )
        self.env["JJ_CONFIG"] = str(jj_cfg)
        self.env["PATH"] = str(JJ.parent) + os.pathsep + self.env.get("PATH", "")
        self.remote_oss = _make_local_origin(self.tmp, "demo_oss", "main", env=self.env)
        self.manifest = self.tmp / "oss.json"
        self.legacy_manifest = self.tmp / "byted.json"
        self.config_path = self.tmp / "config.json"
        self.manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos_root": str(self.repos_root),
                    "byted_manifest": str(self.legacy_manifest),
                    "repos": [
                        {
                            "name": "demo_oss",
                            "boundary": "oss",
                            "group": "spec",
                            "default_bookmark": "main",
                            "transport": "file",
                            "url": str(self.remote_oss),
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.legacy_manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "demo_byted",
                            "boundary": "byted",
                            "group": "substrate",
                            "default_bookmark": "main",
                            "transport": "https",
                            "url": "https://code.byted.org/example/demo_byted.git",
                        }
                    ],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        self.config_path.write_text(
            json.dumps(
                {
                    "repos_root": str(self.repos_root),
                    "runs_dir": str(self.runs_dir),
                    "agents_dir": str(self.agents_dir),
                    "oss_manifest": str(self.manifest),
                    "profiles_dir": str(self.tmp / "profiles"),
                    "byted_manifest": str(self.legacy_manifest),
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.td.cleanup()

    def _cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return _run(
            [sys.executable, str(CLI), "--config", str(self.config_path), *args],
            env=self.env,
        )

    def _worker(self, body):
        tools = self.tmp / "workers"
        tools.mkdir(exist_ok=True)
        worker = tools / self.WORKER
        write_worker(worker, body)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]

    def _worker_result(self, payload, inner=0, outer=0):
        self._worker(
            f"out.write_text({json.dumps(payload)!r})\n"
            f"print(json.dumps({{'exit_code': {inner!r}}}))\n"
            f"sys.exit({outer})\n"
        )

    def _worker_cli(self):
        self._worker(
            "assert '--config' in args and args[args.index('--config')+1] == "
            f"{str(self.config_path)!r}\n"
            "with out.open('w') as stream:\n"
            "    result = subprocess.run(args, stdout=stream)\n"
            "print(json.dumps({'exit_code': result.returncode}))\n"
        )

    def _provider(
        self, name="sample", boundary="private", *, descriptor_workers=None, **fields
    ):
        root = self.tmp / name
        root.mkdir(exist_ok=True)
        source = root / "provider.json"
        provider = {
            "schema": "automata.provider/v1",
            "name": name,
            "boundary": boundary,
            **fields,
        }
        source.write_text(json.dumps(provider))
        cfg = json.loads(self.config_path.read_text())
        descriptor = {
            "name": name,
            "boundary": boundary,
            "provider_manifest": str(source),
        }
        if descriptor_workers is not None:
            descriptor["authorized_workers"] = descriptor_workers
        cfg.setdefault("providers", []).append(descriptor)
        self.config_path.write_text(json.dumps(cfg))
        return source

    def test_restricted_paths_receive_no_filesystem_calls(self):
        self._worker("raise AssertionError('unexpected dispatch')\n")
        source = self._provider()
        override = self.tmp / "override" / "file.json"
        sibling = source.parent / "inventory.json"
        sibling.write_text(json.dumps({"repos": []}))
        alias = self.tmp / "alias"
        alias.symlink_to(source.parent)
        link = self.tmp / "alias.json"
        link.symlink_to(alias / source.name)
        hardlink = self.tmp / "hardlink.json"
        os.link(sibling, hardlink)
        protected = [
            str(source.parent),
            str(self.legacy_manifest),
            str(override.parent),
        ]
        protected += [str(Path(p).resolve()) for p in protected]
        harness = f"""
import automata, builtins, io, os, sys
from pathlib import Path
from unittest.mock import patch
from contextlib import ExitStack

def guard(original):
    def call(path, *args, **kwargs):
        if any(str(path) == p or str(path).startswith(p + '/') for p in protected):
            raise AssertionError(original.__name__)
        return original(path, *args, **kwargs)
    return call

protected = {protected!r}
with ExitStack() as stack:
    for obj, names in [
        (Path, ('resolve', 'stat', 'is_file', 'is_dir', 'exists', 'glob', 'iterdir', 'open')),
        (os, ('open', 'stat', 'lstat', 'scandir', 'listdir', 'readlink')),
        (io, ('open',)), (builtins, ('open',))
    ]:
        for name in names:
            stack.enter_context(patch.object(obj, name, guard(getattr(obj, name))))
    sys.exit(automata.main())
"""
        for args, expected in [
            (["providers", "--json", "--allow-boundary", "all"], 0),
            (["--manifest", str(source), "list"], 2),
            (["--manifest", str(sibling), "list"], 2),
            (["--manifest", "/" + str(sibling), "list"], 2),
            (["--manifest", str(source.parent / "nested/file"), "list"], 2),
            (["--manifest", str(alias / sibling.name), "list"], 2),
            (["--manifest", str(link), "list"], 2),
            (["--manifest", str(hardlink), "list"], 2),
            (["--manifest", str(self.legacy_manifest), "list"], 2),
            (["list", "unknown"], 2),
            (["path", "unknown"], 2),
            (["providers", "--verify", "--json"], 2),
            (["providers", "--verify", "--via", self.WORKER, "--json"], 2),
            (["audit", "--boundary", "private"], 2),
            (["estate", "push", "unused", "--blobstore", "hidden"], 2),
            *[
                (
                    [
                        "providers",
                        "--provider",
                        str(path),
                        "--provider-boundary",
                        "oss",
                    ],
                    2,
                )
                for path in (source, sibling, alias / source.name, link)
            ],
        ]:
            with self.subTest(args=args):
                result = _run(
                    [
                        sys.executable,
                        "-c",
                        harness,
                        "--config",
                        str(self.config_path),
                        "--provider",
                        str(override),
                        "--provider-boundary",
                        "private",
                        *args,
                    ],
                    cwd=CLI.parent,
                    env=self.env,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                if expected == 0:
                    rows = json.loads(result.stdout)["providers"]
                    self.assertEqual(len(rows), 2)
                    for row in rows:
                        self.assertEqual(set(row), {"name", "boundary", "status"})
                        self.assertEqual(row["status"], "delegated")
                elif "--manifest" in args or "--provider" in args:
                    self.assertIn("boundary_denied", result.stderr)
                self.assertFalse(self.runs_dir.exists())

    def test_trusted_sibling_inventories_do_not_authorize_overrides(self):
        source = self._provider()
        config = json.loads(self.config_path.read_text())
        public = source.parent / "public.json"
        public.write_bytes(self.manifest.read_bytes())
        config["oss_manifest"] = str(public)
        self.config_path.write_text(json.dumps(config))
        listed = self._cli("providers", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(
            json.loads(listed.stdout)["providers"][0]["status"], "delegated"
        )
        denied = self._cli("--manifest", str(public), "list")
        self.assertEqual(denied.returncode, 2, denied.stderr)

    def test_boundary_grants_binding_and_deduplication(self):
        source = self._provider()
        self._provider("other", "limited")
        self.env["AUTOMATA_ALLOW_BOUNDARIES"] = "all, limited"
        alias = self.tmp / "public-link"
        alias.symlink_to(self.manifest)
        public = self._cli("--manifest", str(alias), "list", "--json")
        self.assertEqual(public.returncode, 0, public.stderr)
        global_grant = self._cli("--allow-boundary", "private", "providers", "--json")
        self.assertEqual(global_grant.returncode, 0, global_grant.stderr)
        self.assertEqual(
            json.loads(global_grant.stdout)["providers"][0]["status"], "loaded"
        )
        args = (
            "providers",
            "--json",
            "--provider",
            str(source),
            "--provider-boundary",
            "private",
        )
        result = self._cli(
            *args, "--allow-boundary", "private", "--allow-boundary", "extra"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)["providers"]
        self.assertEqual([p["name"] for p in rows], ["sample", "other"])
        self.assertEqual([p["status"] for p in rows], ["loaded", "loaded"])
        self.assertEqual(
            json.loads(self._cli(*args).stdout)["providers"][0]["status"], "delegated"
        )
        doc = json.loads(source.read_text())
        source.write_text(json.dumps({**doc, "boundary": "oss"}))
        denied = self._cli(*args, "--allow-boundary", "private")
        self.assertEqual(denied.returncode, 2)
        self.assertIn("boundary_denied", denied.stderr)
        source.write_text(json.dumps({**doc, "name": "impostor"}))
        self.assertNotEqual(
            self._cli(*args, "--allow-boundary", "private").returncode, 0
        )

    def test_catalog_refuses_competing_owners(self):
        original = self.config_path.read_text()
        for kind in ("provider", "blobstore", "repo", "profile", "spoof"):
            with self.subTest(kind=kind):
                self.config_path.write_text(original)
                for name in ("first", "second"):
                    fields = {}
                    root = self.tmp / name
                    root.mkdir(exist_ok=True)
                    if kind == "blobstore":
                        fields["blobstores"] = {"store": {"command": ["test"]}}
                    elif kind in ("repo", "spoof"):
                        fields["manifest"] = "repos.json"
                        repo = {
                            "name": "common",
                            "boundary": "oss" if kind == "spoof" else "private",
                            "transport": "file",
                            "url": "local",
                        }
                        (root / "repos.json").write_text(json.dumps({"repos": [repo]}))
                    elif kind == "profile":
                        fields["profiles_dir"] = "profiles"
                        (root / "profiles").mkdir()
                        (root / "profiles" / "both.json").write_text(
                            json.dumps({"repos": ["demo_oss"]})
                        )
                    source = self._provider(name, **fields)
                if kind == "provider":
                    cfg = json.loads(self.config_path.read_text())
                    cfg["providers"][-1]["name"] = "first"
                    self.config_path.write_text(json.dumps(cfg))
                    source.write_text(
                        (self.tmp / "first" / "provider.json").read_text()
                    )
                result = self._cli("providers", "--json", "--allow-boundary", "private")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    "boundary_denied" if kind == "spoof" else "collision", result.stderr
                )

    def test_traversal_unknown_repo_and_symlink_refusal(self):
        for command in ("inspect", "path", "hydrate-profile"):
            result = self._cli(command, "../x")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid identifier", result.stderr)
        self._profile("demo", ["demo_oss"])
        (self.repos_root / "demo_oss").symlink_to(self.tmp)
        self.runs_dir.mkdir()
        (self.runs_dir / "outside").symlink_to(self.tmp)
        (self.tmp / "profiles" / "alias.json").symlink_to(self.manifest)
        for args in (("inspect", "outside"), ("hydrate-profile", "alias")):
            self.assertIn("path_not_contained", self._cli(*args).stderr)
        (self.tmp / "profiles" / "alias.json").unlink()
        for args in (("path", "demo_oss"), ("list",), ("hydrate-profile", "demo")):
            self.assertIn("path_not_contained", self._cli(*args).stderr)
        inventory = json.loads(self.manifest.read_text())
        inventory["repos"][0]["name"] = "../escape"
        self.manifest.write_text(json.dumps(inventory))
        self.assertIn("invalid identifier", self._cli("list").stderr)

    def test_assemble_preserves_existing_output_and_rejects_redirects(self):
        self._profile("sample", ["demo_oss"])
        dest = self.tmp / "original"
        for marker in (
            "profile.json",
            "workspace/keep",
            "archive/keep",
            "estate-src/keep",
        ):
            path = dest / marker
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("original")
        link = self.tmp / "redirect"
        link.symlink_to(dest)
        for mode in ("hydrate", "estate"):
            for target in (dest, link / "escape", self.tmp / "fresh"):
                r = self._cli(
                    "assemble",
                    "sample",
                    "--mode",
                    mode,
                    "--dest",
                    str(target),
                    "--json",
                )
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assertFalse(json.loads(r.stdout)["ok"])
            self.assertFalse((dest / "escape").exists())
            self.assertFalse((self.tmp / "fresh").exists())
            self.assertEqual(
                [p.read_text() for p in dest.rglob("*") if p.is_file()],
                ["original"] * 4,
            )

    def test_boundary_guard_denies_byted_and_all(self) -> None:
        for cmd in (
            ("audit", "--boundary", "byted"),
            ("status", "--boundary", "all"),
            ("sync", "--boundary", "byted"),
            ("list", "demo_byted"),
            ("path", "demo_byted"),
        ):
            r = self._cli(*cmd)
            self.assertEqual(
                r.returncode,
                2,
                f"expected exit 2 for {cmd}, got {r.returncode}: {r.stderr}",
            )
            self.assertIn("boundary_denied", r.stderr)

    def test_byted_rejects_https_url(self) -> None:
        r = self._cli("sync", "--boundary", "byted", "--allow-byted", "--json")
        self.assertEqual(r.returncode, 1)
        data = json.loads(r.stdout)
        self.assertFalse(data["ok"])
        self.assertIn("must use ssh", data["results"][0]["error"])

    def test_ephemeral_repo_root_is_rejected(self):
        self.env["AUTOMATA_REPOS_ROOT"] = str(self.tmp / "automata/work/integration")
        self.assertNotEqual(self._cli("list").returncode, 0)

    def test_reject_redirected_staging(self):
        self.assertEqual(self._cli("sync").returncode, 0)
        repo = self.repos_root / "demo_oss"
        stage = self.tmp / "work" / "integration" / "demo_oss"
        stage.mkdir(parents=True)
        head = _run(
            [str(JJ), "log", "--no-graph", "-r", "main", "-T", "commit_id"],
            cwd=repo,
            env=self.env,
        )
        self.assertEqual(head.returncode, 0, head.stderr)
        land = ("land", "demo_oss", head.stdout.strip())
        self.assertEqual(self._cli(*land).returncode, 0)
        self.assertEqual(self._cli("audit", "demo_oss").returncode, 0)

        # A dangling marker must not select the unstaged landing path.
        marker = stage / ".jj"
        marker.symlink_to(self.tmp / "missing")
        with self.subTest("marker"):
            result = self._cli(*land)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stderr)["error"], "operation_failed")
        with self.subTest("audit marker"):
            result = self._cli("audit", "demo_oss")
            self.assertEqual(result.returncode, 1, result.stdout)
            self.assertFalse(
                json.loads(result.stdout)["results"][0]["checks"]["local_ok"]
            )
        marker.rename(stage / "saved-link")
        stage.rename(self.tmp / "placeholder")
        stage.symlink_to(repo, target_is_directory=True)
        with self.subTest("checkout"):
            result = self._cli("audit", "demo_oss")
            self.assertEqual(result.returncode, 1, result.stdout)
            row = json.loads(result.stdout)["results"][0]
            self.assertFalse(row["checks"]["local_ok"])
            self.assertIn("redirect", " ".join(row["errors"]))

    def test_audit_workspace_tips_without_moving_main(self):
        self.assertEqual(self._cli("sync").returncode, 0)
        repo = self.repos_root / "demo_oss"
        stage = self.tmp / "work" / "integration" / "demo_oss"
        stage.parent.mkdir(parents=True)

        def jj(cwd, *args):
            r = _run([str(JJ), *args], cwd=cwd, env=self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        def audit(code):
            result = self._cli("audit", "demo_oss", "--json")
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            return json.loads(result.stdout)["results"][0]["checks"]

        jj(self.tmp, "git", "clone", "--colocate", str(repo), str(stage))
        linked = self.tmp / "linked"
        jj(stage, "workspace", "add", "--no-colocate", "-r", "main", str(linked))
        self.assertTrue(audit(0)["local_ok"])
        (linked / "draft").write_text("unique")
        jj(linked, "commit", "-m", "detached")
        tip = jj(linked, "log", "--no-graph", "-r", "@-", "-T", "commit_id")
        checks = audit(1)
        self.assertFalse(checks["local_ok"])
        self.assertEqual(checks["bookmark_state"], "synced")
        self.assertEqual(checks["unlanded_integration_tips"], [tip])

        (stage / "draft").write_text("another")
        other = jj(stage, "log", "--no-graph", "-r", "@", "-T", "commit_id")
        self.assertEqual(audit(1)["unlanded_integration_tips"], sorted([tip, other]))

    def test_audit_reports_active_task_separately(self):
        self.assertEqual(self._cli("sync").returncode, 0)
        repo = self.repos_root / "demo_oss"
        task = self.tmp / "task"
        result = _run(
            [str(JJ), "workspace", "add", "--no-colocate", "-r", "main", str(task)],
            cwd=repo,
            env=self.env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        (task / "work").write_text("keep")
        tip = _run(
            [str(JJ), "log", "--no-graph", "-r", "@", "-T", "commit_id"],
            cwd=task,
            env=self.env,
        )
        self.assertEqual(tip.returncode, 0, tip.stderr)
        result = self._cli("audit", "demo_oss", "--json")
        self.assertEqual(result.returncode, 0, result.stdout)
        checks = json.loads(result.stdout)["results"][0]["checks"]
        self.assertTrue(checks["local_ok"])
        self.assertEqual(checks["unlanded_workspace_tips"], [tip.stdout.strip()])

    def test_canonical_landing(self):
        self.assertEqual(self._cli("sync").returncode, 0)
        dest = self.repos_root / "demo_oss"
        stage = self.tmp / "work" / "integration" / "demo_oss"
        stage.parent.mkdir(parents=True)

        def jj(cwd, *args):
            r = _run([str(JJ), *args], cwd=cwd, env=self.env)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        jj(self.tmp, "git", "clone", "--colocate", str(dest), str(stage))
        (stage / "change").write_text("verified")
        jj(stage, "commit", "-m", "candidate")
        jj(stage, "bookmark", "set", "main", "-r", "@-")
        tip = jj(stage, "log", "--no-graph", "-r", "main", "-T", "commit_id")
        args = ("land", "demo_oss", tip)
        self.assertNotEqual(self._cli(*args).returncode, 0)
        self.assertIn("unlanded integration", self._cli("audit", "--json").stdout)
        (dest / "local").write_text("pending")
        self.assertNotEqual(self._cli(*args, "--apply").returncode, 0)
        (dest / "local").unlink()
        self.assertFalse((dest / "change").exists())
        # Promotion without accepted evidence (--db/--task or --durable-state/--mission) must fail closed.
        refused = self._cli(*args, "--apply")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("refusing promotion", refused.stderr)
        self.assertFalse((dest / "change").exists())

    def test_sync_audit_status_update_exec_and_dirty_skip(self) -> None:
        s = self._cli("sync", "--boundary", "oss", "--json")
        self.assertEqual(s.returncode, 0, s.stdout + s.stderr)
        sdata = json.loads(s.stdout)
        self.assertTrue(sdata["ok"])
        self.assertEqual(sdata["results"][0]["action"], "cloned")

        a = self._cli("audit", "--boundary", "oss", "--json")
        self.assertEqual(a.returncode, 0, a.stdout)
        adata = json.loads(a.stdout)
        self.assertTrue(adata["ok"])
        chk = adata["results"][0]["checks"]
        self.assertTrue(chk["colocated"])
        self.assertTrue(chk["jj_clean"])
        self.assertTrue(chk["bookmark_tracked"])
        self.assertEqual(chk["bookmark_state"], "synced")

        seed = self.tmp / "demo_oss-seed"
        _run([str(JJ), "--no-pager", "new", "main"], cwd=seed, env=self.env)
        (seed / "NEXT.md").write_text("next\n", encoding="utf-8")
        _run(
            [str(JJ), "--no-pager", "describe", "-m", "second commit"],
            cwd=seed,
            env=self.env,
        )
        _run(
            [str(JJ), "--no-pager", "bookmark", "set", "main", "-r", "@"],
            cwd=seed,
            env=self.env,
        )
        new_head = _run(
            [
                str(JJ),
                "--no-pager",
                "log",
                "-r",
                "main",
                "--no-graph",
                "-T",
                "commit_id",
            ],
            cwd=seed,
            env=self.env,
        ).stdout.strip()

        u = self._cli("update", "--boundary", "oss", "--json")
        self.assertEqual(u.returncode, 0, u.stdout + u.stderr)
        udata = json.loads(u.stdout)
        self.assertEqual(udata["results"][0]["action"], "updated")
        self.assertEqual(udata["results"][0]["head"], new_head[:12])

        p = self._cli("path", "demo_oss")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(Path(p.stdout.strip()), self.repos_root / "demo_oss")
        ex = self._cli("exec", "--group", "spec", "--", "cat", "NEXT.md")
        self.assertEqual(ex.returncode, 0, ex.stderr)
        self.assertIn("next", ex.stdout)
        ls = self._cli("list", "--json")
        self.assertEqual(ls.returncode, 0)
        self.assertEqual(json.loads(ls.stdout)["count"], 1)

        (self.repos_root / "demo_oss" / "DIRTY.txt").write_text(
            "dirty\n", encoding="utf-8"
        )
        sd = self._cli("sync", "--boundary", "oss", "--json")
        self.assertEqual(sd.returncode, 1)
        self.assertEqual(json.loads(sd.stdout)["results"][0]["action"], "skipped_dirty")
        ad = self._cli("audit", "--boundary", "oss", "--json")
        self.assertEqual(ad.returncode, 1)
        self.assertFalse(json.loads(ad.stdout)["results"][0]["checks"]["jj_clean"])

    def test_linked_git_worktree_rejected_by_audit(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        repo_dir = self.repos_root / "demo_oss"
        (repo_dir / ".git" / "worktrees" / "linked").mkdir(parents=True)
        ad = self._cli("audit", "--boundary", "oss", "--json")
        self.assertEqual(ad.returncode, 1)
        errs = json.loads(ad.stdout)["results"][0]["errors"]
        self.assertTrue(any("linked git worktree" in e for e in errs), errs)

    def test_hydrate_profile_respects_boundary(self) -> None:
        inventory = json.loads(self.manifest.read_text())
        names = [r["name"] for r in inventory["repos"]]
        self._profile("sample", names)
        hp = self._cli("hydrate-profile", "sample")
        self.assertEqual(hp.returncode, 0, hp.stderr)
        data = json.loads(hp.stdout)
        self.assertEqual([r["label"] for r in data["repositories"]], names)
        restricted = json.loads(self.legacy_manifest.read_text())["repos"][0]["name"]
        self._profile("mixed", [*names, restricted])
        denied = self._cli("hydrate-profile", "mixed")
        self.assertEqual(denied.returncode, 2)
        self.assertIn("boundary_denied", denied.stderr)
        self.assertFalse(denied.stdout)

    def _profile(self, name, repos):
        profiles = self.tmp / "profiles"
        profiles.mkdir(exist_ok=True)
        (profiles / f"{name}.json").write_text(
            json.dumps({"name": name, "repos": repos})
        )
        cfg = json.loads(self.config_path.read_text())
        cfg["profiles_dir"] = str(profiles)
        self.config_path.write_text(json.dumps(cfg))

    def test_hydrate_distinguishes_standalone_and_catalog_profiles(self):
        source = self.tmp / "profile.json"
        dest = self.tmp / "workspace"

        def hydrate_args(profile, output):
            return [
                "hydrate",
                "--profile",
                str(profile),
                "--checkout-root",
                str(self.repos_root),
                "--output",
                str(output),
                "--json",
            ]

        args = hydrate_args(source, dest)
        source.write_text(
            json.dumps({"name": "custom", "repositories": [{"path": "external"}]})
        )
        (self.repos_root / "external").symlink_to(self.remote_oss)
        denied = self._cli(*args)
        self.assertEqual(denied.returncode, 2, denied.stdout + denied.stderr)
        self.assertIn("authorized inventory", json.loads(denied.stdout)["error"])
        self.assertFalse(dest.exists())
        (self.repos_root / "external").unlink()
        self.remote_oss.rename(self.repos_root / "external")
        standalone = _run(
            [sys.executable, str(CLI), *args, "--output-name", "external"], env=self.env
        )
        self.assertEqual(
            standalone.returncode, 0, standalone.stdout + standalone.stderr
        )
        self.assertTrue((dest / "external.code-workspace").is_file())
        (self.repos_root / "external").rename(self.repos_root / "demo_oss")
        self._profile("named", ["demo_oss"])
        source.write_text(
            json.dumps({"name": "custom", "repositories": [{"path": "demo_oss"}]})
        )
        manifest = json.loads(self.manifest.read_text())
        manifest["repos"][0]["default_bookmark"] = "unavailable"
        self.manifest.write_text(json.dumps(manifest))
        target = self.tmp / "bound"
        for profile in (source, "named"):
            failed = self._cli(*hydrate_args(profile, target))
            self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
            self.assertIn("bookmark", json.loads(failed.stdout)["error"])
            self.assertFalse(target.exists())
        manifest["repos"][0]["default_bookmark"] = "main"
        self.manifest.write_text(json.dumps(manifest))
        success = self._cli(*hydrate_args("named", target))
        self.assertEqual(success.returncode, 0, success.stdout + success.stderr)
        self.assertTrue((target / "named.code-workspace").is_file())

    def test_estate_disk_budget_is_opt_in(self):
        source, archive = self.tmp / "source", self.tmp / "archive"
        (source / "repo").mkdir(parents=True)
        (source / "repo/item").write_text("fixture")
        snap = self._cli(
            "estate", "snapshot", str(archive), str(source), "repo/item", "--json"
        )
        self.assertEqual(snap.returncode, 0, snap.stderr)
        for action in ("resume", "fork"):
            dest = self.tmp / action
            args = ("estate", action, str(archive), str(dest), "--json")
            for budget, message in (
                ((str(2**80), "0"), "required="),
                (("0", "-1"), "nonnegative"),
            ):
                refused = self._cli(*args, "--disk-budget-bytes", *budget)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn(message, json.loads(refused.stdout)["error"])
                self.assertFalse(dest.exists())
            allowed = self._cli(*args, "--disk-budget-bytes", "1", "0")
            self.assertEqual(allowed.returncode, 0, allowed.stderr)
            self.assertEqual((dest / "repo/item").read_text(), "fixture")
        no_budget = self.tmp / "without-budget"
        default = self._cli("estate", "resume", str(archive), str(no_budget), "--json")
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertEqual((no_budget / "repo/item").read_text(), "fixture")

    def test_pull_requires_key_with_estate_envelope(self):
        result = self._cli(
            "estate", "pull", "unused", "--store-dir", "unused", "--json"
        )
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        error = json.loads(result.stdout)
        self.assertEqual(error["schema"], "automata.estate/v1")
        self.assertFalse(error["ok"])
        self.assertIn("--key", error["error"])

    def test_doctor_oss_reports_github_auth_result(self) -> None:
        tools = self.tmp / "tools"
        tools.mkdir()
        gh = tools / "gh"
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]
        for gh_rc in (0, 1):
            with self.subTest(gh_rc=gh_rc):
                gh.write_text(f"#!/bin/sh\nexit {gh_rc}\n", encoding="utf-8")
                gh.chmod(0o700)
                d = self._cli("doctor", "--boundary", "oss", "--json")
                data = json.loads(d.stdout)
                checks = {check["check"]: check["ok"] for check in data["checks"]}
                self.assertEqual(checks["gh_auth"], gh_rc == 0)
                self.assertNotIn("kerberos_tgt", checks)
                self.assertEqual(data["ok"], all(checks.values()))
                self.assertEqual(d.returncode, 0 if data["ok"] else 1)

        self._worker_cli()
        result = self._cli(
            "doctor", "--boundary", "private", "--via", self.WORKER, "--json"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        checks = {
            row["check"]: row["ok"] for row in json.loads(result.stdout)["checks"]
        }
        self.assertFalse(checks["private_doctor_delegated"])

    def test_worker_cannot_substitute_a_fresh_artifact_directory(self):
        worker = self.tmp / self.WORKER
        worker.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\n"
            "p = Path('artifacts')\n"
            "p.rename('original')\n"
            "p.mkdir(mode=0o700)\n"
            "print('unverified output')\n"
        )
        worker.chmod(0o700)
        self.env["PATH"] = str(self.tmp) + os.pathsep + self.env["PATH"]
        result = self._cli("delegate", "--worker", self.WORKER, "--json", "--", "probe")
        self.assertEqual(result.returncode, 1)
        receipt = json.loads(result.stdout)
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["verdict"], "estate_invalid")
        self.assertNotIn("unverified output", result.stdout)
        self.assertEqual(
            json.loads(self._cli("runs", "--json").stdout)["runs"][0]["verdict"],
            "estate_invalid",
        )

    def test_worker_history_filters_reconciled_runs_before_last(self):
        self.runs_dir.mkdir(exist_ok=True)
        ledger = self.runs_dir / "ledger.jsonl"

        def event(run_id, worker, kind="finished"):
            return dict(run_id=run_id, worker=worker, event=kind, verdict="ok")

        events = [
            event("one", "former", "started"),
            event("two", self.WORKER, "started"),
            event("one", "former"),
            event("three", "former", "started"),
            event("two", self.WORKER),
            # A changed label in the final record must not leave a phantom start.
            event("four", "former", "started"),
            event("four", "renamed"),
            *(event(f"more-{i}", "former-extra") for i in range(21)),
        ]
        ledger.write_text("".join(json.dumps(e) + "\n" for e in events) + '{"event":')

        def ids(*args):
            reply = self._cli("runs", "--worker", "former", *args, "--json")
            self.assertEqual(reply.returncode, 0, reply.stderr)
            data = json.loads(reply.stdout)
            self.assertEqual(data["diagnostic"], "incomplete_tail")
            return [r["run_id"] for r in data["runs"]]

        self.assertEqual(ids(), ["one"])
        self.assertEqual(ids("--include-incomplete", "--last", "2"), ["one", "three"])
        self.assertEqual(ids("--worker", self.WORKER, "--last", "1"), ["two"])
        self.assertEqual(
            ids("--worker", "former", "--worker", "renamed"), ["one", "four"]
        )
        self.assertEqual(len(ids("--worker", "former-extra", "--last", "0")), 22)
        text = self._cli("runs", "--worker", "former", "--include-incomplete")
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertIn("three", text.stdout)
        self.assertIn("unknown", text.stdout)
        self.assertNotIn("more-", text.stdout)
        self.assertIn("incomplete_tail", text.stderr)

    def test_unfinished_launch_is_unknown_until_matching_finish(self):
        self.env["CODEX_THREAD_ID"] = "mine"
        self.runs_dir.mkdir(exist_ok=True)
        ledger = self.runs_dir / "ledger.jsonl"
        start = dict(
            event="started",
            run_id="a",
            worker=self.WORKER,
            thread_sha256=hashlib.sha256(b"mine").hexdigest(),
        )
        other = dict(
            start, run_id="b", thread_sha256=hashlib.sha256(b"other").hexdigest()
        )
        ledger.write_text(json.dumps(start) + "\n" + json.dumps(other) + "\n")
        self.assertEqual(json.loads(self._cli("runs", "--json").stdout)["runs"], [])

        def rows():
            res = self._cli(
                "runs", "--include-incomplete", "--current-thread", "--json"
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            return json.loads(res.stdout)["runs"]

        self.assertEqual(rows(), [dict(start, verdict="unknown")])
        finish = dict(start, event="finished", verdict="ok")
        with ledger.open("a") as f:
            print(json.dumps(finish), file=f)
        self.assertEqual(rows(), [finish])

    def test_torn_ledger_tail_preserves_read_only_recovery(self):
        run = self.runs_dir / "attempt-1"
        run.mkdir(parents=True)
        ledger = self.runs_dir / "ledger.jsonl"
        start = dict(run_id=run.name, worker=self.WORKER, event="started")
        finish = dict(start, event="finished", verdict="ok", scope="café")
        receipt = run / "receipt.json"
        receipt.write_text(json.dumps(finish))
        prefix = (json.dumps(start) + "\n").encode()
        complete = json.dumps(finish, ensure_ascii=False).encode()
        torn = complete[: complete.index(b"\xc3") + 1]
        for flags in (["--json"], []):
            with self.subTest(flags=flags):
                for tail in (b'{"event":', torn):
                    ledger.write_bytes(prefix + tail)
                    result = self._cli("runs", "--include-incomplete", *flags)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    if flags:
                        data = json.loads(result.stdout)
                        self.assertEqual(data["diagnostic"], "incomplete_tail")
                        self.assertEqual(data["runs"], [dict(start, verdict="unknown")])
                    else:
                        self.assertIn("incomplete_tail", result.stderr)
                        self.assertIn(run.name, result.stdout)
                        self.assertIn("unknown", result.stdout)
                    inspected = self._cli("inspect", run.name, *flags)
                    self.assertEqual(inspected.returncode, 0, inspected.stderr)
                    self.assertIn("ok", inspected.stdout)
                    self.assertEqual(ledger.read_bytes(), prefix + tail)
                    self.assertEqual(receipt.read_text(), json.dumps(finish))

                ledger.write_bytes(prefix + torn)
                with ledger.open("ab") as stream:
                    stream.write(complete[len(torn) :])
                for ending in (b"", b"\n"):
                    with ledger.open("ab") as stream:
                        stream.write(ending)
                    result = self._cli("runs", "--include-incomplete", *flags)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertNotIn("incomplete_tail", result.stdout + result.stderr)
                    if flags:
                        self.assertEqual(json.loads(result.stdout)["runs"], [finish])
                    else:
                        self.assertEqual(result.stdout.count(run.name), 1)
                        self.assertIn("ok", result.stdout)
                        self.assertNotIn("unknown", result.stdout)
                    self.assertEqual(ledger.read_bytes(), prefix + complete + ending)

                for bad_line in (
                    b"{\n",
                    torn + b"\n",
                    b"{\n" + complete,
                    torn + b"\n" + complete,
                ):
                    ledger.write_bytes(prefix + bad_line)
                    result = self._cli("runs", "--include-incomplete", *flags)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(
                        json.loads(result.stderr)["error"], "operation_failed"
                    )
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(ledger.read_bytes(), prefix + bad_line)

    def test_private_worker_estates(self):
        worker = self.tmp / self.WORKER
        worker.write_text(
            f"#!{sys.executable}\n"
            + """
import json, os, sys, tempfile
from pathlib import Path
root = Path.cwd()
assert "--skip-git-repo-check" in sys.argv
for key in ("XDG_CACHE_HOME", "XDG_STATE_HOME"):
    assert f"shell_environment_policy.set.{key}={json.dumps(os.environ[key], ensure_ascii=False)}" in sys.argv
assert root == Path(os.environ["AUTOMATA_ESTATE_ROOT"])
assert root.parent.name == os.environ["AUTOMATA_RUN_ID"]
assert Path(tempfile.gettempdir()) == root / "tmp"
assert all(os.environ[k] == str(root / "tmp") for k in ("TEMP", "TMP"))
assert Path(os.environ["XDG_CACHE_HOME"]) == root / "cache"
assert Path(os.environ["XDG_STATE_HOME"]) == root / "state"
assert not {"UNRELATED_SECRET", "CODEX_THREAD_ID", "CODEX_TOOL_CALL_ID"} & os.environ.keys()
with Path("artifacts/result").open("x") as f:
    f.write("ok")
print("done")
"""
        )
        worker.chmod(0o700)
        self.env.update(
            PATH=str(self.tmp) + os.pathsep + self.env["PATH"],
            UNRELATED_SECRET="private",
            CODEX_THREAD_ID="thread",
            CODEX_TOOL_CALL_ID="call",
            AUTOMATA_RUN_ID="parent_run",
        )
        for _ in range(2):
            res = self._cli(
                "delegate", "--worker", self.WORKER, "--json", "--", "probe"
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            receipt = json.loads(res.stdout)
            run = self.runs_dir / receipt["run_id"]
            estate = run / receipt["estate"]
            self.assertEqual(estate, run / "estate")
            self.assertEqual(stat.S_IMODE(estate.stat().st_mode), 0o700)
            self.assertEqual(
                stat.S_IMODE((estate / "artifacts/result").stat().st_mode), 0o600
            )
            events = [
                json.loads(line)
                for line in (self.runs_dir / "ledger.jsonl").read_text().splitlines()
            ][-2:]
            for record in [
                receipt,
                json.loads((run / "run.json").read_text()),
                *events,
            ]:
                for key in ("thread", "call", "parent_run"):
                    self.assertEqual(
                        record[key + "_sha256"],
                        hashlib.sha256(key.encode()).hexdigest(),
                    )

        def current_runs():
            return self._cli("runs", "--current-thread", "--json")

        self.assertEqual(len(json.loads(current_runs().stdout)["runs"]), 2)
        self.env["CODEX_THREAD_ID"] = "different"
        self.assertEqual(json.loads(current_runs().stdout)["runs"], [])
        del self.env["CODEX_THREAD_ID"]
        self.assertEqual(current_runs().returncode, 2)

    def test_inspect_distinguishes_missing_pending_and_published_receipts(self):
        run_id = "offline-start"
        run = self.runs_dir / run_id
        start = {
            "schema": "automata.run/v1",
            "run_id": run_id,
            "worker": self.WORKER,
            "status": "running",
            "prompt_preview": "private-start-preview",
        }
        missing = {
            "schema": "automata.error/v1",
            "error": "run_not_found",
            "run_id": run_id,
        }
        result = self._cli("inspect", run_id, "--json")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(json.loads(result.stderr), missing)
        self.assertFalse(self.runs_dir.exists())

        run.mkdir(parents=True)
        result = self._cli("inspect", run_id, "--json")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(json.loads(result.stderr), missing)
        self.assertEqual(list(run.iterdir()), [])

        (run / "run.json").write_text(json.dumps(start))
        (run / "raw.out").write_text("private-worker-output")
        before = {
            path.name: (path.read_bytes(), path.stat().st_mode, path.stat().st_mtime_ns)
            for path in run.iterdir()
        }
        for flags in ((), ("--json",)):
            result = self._cli("inspect", run_id, *flags)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertEqual(
                json.loads(result.stderr),
                dict(missing, error="receipt_pending", state="unknown"),
            )
        self.assertEqual(
            {
                path.name: (
                    path.read_bytes(),
                    path.stat().st_mode,
                    path.stat().st_mtime_ns,
                )
                for path in run.iterdir()
            },
            before,
        )

        for verdict, exit_code in (("ok", 0), ("failed", 1)):
            with self.subTest(verdict=verdict):
                receipt = {
                    "schema": "automata.delegation/v1",
                    "run_id": run_id,
                    "worker": self.WORKER,
                    "verdict": verdict,
                    "ok": exit_code == 0,
                    "exit_code": exit_code,
                }
                (run / "receipt.json").write_text(json.dumps(receipt))
                result = self._cli("inspect", run_id, "--json")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(json.loads(result.stdout), receipt)

        (run / "run.json").unlink()
        (run / "run.json").symlink_to("missing-preview")
        result = self._cli("inspect", run_id, "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["verdict"], "failed")

    def test_inspect_observes_receipt_published_after_initial_miss(self):
        run_id = "offline-publication"
        run = self.runs_dir / run_id
        run.mkdir(parents=True)
        start = {
            "schema": "automata.run/v1",
            "run_id": run_id,
            "worker": self.WORKER,
            "status": "running",
            "prompt_preview": "private-start-preview",
        }
        metadata = run / "run.json"
        metadata.write_text(json.dumps(start))
        receipt = {
            "schema": "automata.delegation/v1",
            "run_id": run_id,
            "worker": self.WORKER,
            "verdict": "failed",
            "ok": False,
            "exit_code": 1,
        }
        terminal = dict(start, status="failed", finished_at="2026-12-26T00:00:00Z")
        inspect_during_publication = f"""
from pathlib import Path
from unittest.mock import patch

import automata

read_record = automata._read_inspect_record
published = False

def publish_on_miss(directory, name, field):
    global published
    try:
        return read_record(directory, name, field)
    except FileNotFoundError:
        if name == "receipt.json" and not published:
            automata._atomic_write(Path({str(run / "receipt.json")!r}), {json.dumps(receipt)!r})
            automata._atomic_write(Path({str(metadata)!r}), {json.dumps(terminal)!r})
            published = True
        raise

with patch.object(automata, "_read_inspect_record", publish_on_miss):
    raise SystemExit(automata.main())
"""
        result = _run(
            [
                sys.executable,
                "-c",
                inspect_during_publication,
                "--config",
                str(self.config_path),
                "inspect",
                run_id,
                "--json",
            ],
            cwd=CLI.parent,
            env=self.env,
        )
        self.assertEqual(json.loads(metadata.read_text()), terminal)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout), receipt)

    def test_inspect_refuses_invalid_and_redirected_metadata(self):
        run_id = "offline-start"
        run = self.runs_dir / run_id
        run.mkdir(parents=True)
        metadata = run / "run.json"
        receipt = run / "receipt.json"
        start = {
            "schema": "automata.run/v1",
            "run_id": run_id,
            "worker": self.WORKER,
            "status": "running",
            "prompt_preview": "private-start-preview",
        }

        def check_refusal(error):
            result = self._cli("inspect", run_id, "--json")
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertEqual(json.loads(result.stderr)["error"], error)
            self.assertNotIn(start["prompt_preview"], result.stderr)

        for invalid in (
            "{private-start-preview",
            json.dumps(None),
            json.dumps(dict(start, schema="automata.run/v2")),
            json.dumps(dict(start, run_id="other-start")),
            json.dumps(dict(start, status="ok")),
            json.dumps(dict(start, worker="")),
            json.dumps(dict(start, worker=3)),
            json.dumps({k: v for k, v in start.items() if k != "worker"}),
        ):
            with self.subTest(invalid=invalid):
                metadata.write_text(invalid)
                check_refusal("invalid_schema")
        metadata.unlink()
        metadata.mkdir()
        check_refusal("nonconforming")
        metadata.rmdir()

        target = self.tmp / "foreign.json"
        target.write_text(json.dumps(start))
        metadata.symlink_to(target)
        check_refusal("path_not_contained")
        target.unlink()
        check_refusal("path_not_contained")
        metadata.unlink()

        metadata.write_text(json.dumps(start))
        receipt.symlink_to(target)
        check_refusal("path_not_contained")
        receipt.unlink()
        receipt.write_text("{")
        check_refusal("invalid_schema")

        receipt.unlink()
        moved = self.tmp / "other-runs"
        self.runs_dir.rename(moved)
        self.runs_dir.symlink_to(moved, target_is_directory=True)
        check_refusal("path_not_contained")

    def test_receipt_records_worker_launcher_without_host_path(self):
        fake = self.tmp / self.WORKER
        self.env["PATH"] = str(self.tmp) + os.pathsep + self.env["PATH"]
        for header, body, expected in (
            ("#!/usr/bin/env python3", "print('fixture')", "managed_python"),
            ("#!/bin/sh", "echo fixture", "executable"),
        ):
            with self.subTest(expected=expected):
                fake.write_text(header + "\n" + body + "\n")
                fake.chmod(0o700)
                result = self._cli(
                    "delegate", "--worker", self.WORKER, "--json", "--", "fixture"
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                receipt = json.loads(result.stdout)
                self.assertEqual(receipt["launcher_mode"], expected)
                if expected == "managed_python":
                    self.assertEqual(
                        receipt["launcher_python_version"],
                        ".".join(map(str, sys.version_info[:3])),
                    )
                else:
                    self.assertNotIn("launcher_python_version", receipt)

    def test_delegate_allowlist_redaction_ledger_and_inspect(self) -> None:
        # Unauthorized worker is refused
        bad = self._cli("delegate", "--worker", "rogue", "--", "echo hi")
        self.assertEqual(bad.returncode, 2)

        # Fake authorized worker prints a leaked URL + email + token
        tools = self.tmp / "fake-workers"
        tools.mkdir()
        fake = tools / self.WORKER
        fake.write_text(
            "#!/bin/sh\n"
            "printf 'codex\\n"
            "repo=git@code.byted.org:secret/repo.git user=alice@bytedance.com "
            "tok=ghp_123456789012345678901234\\n"
            "tokens used\\n10\\n'\n",
            encoding="utf-8",
        )
        fake.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]

        res = self._cli(
            "delegate",
            "--worker",
            self.WORKER,
            "--scope",
            "unit-redaction",
            "--verify-cmd",
            "true",
            "--json",
            "--",
            "probe",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        receipt = json.loads(res.stdout)
        self.assertEqual(receipt["verdict"], "ok")
        self.assertEqual(receipt["verify_exit"], 0)
        self.assertIn("byted_ssh_url", receipt["leak_flags"])
        self.assertIn("corp_email", receipt["leak_flags"])
        self.assertIn("github_token", receipt["leak_flags"])
        self.assertNotIn("secret/repo.git", receipt["sanitized_summary"])
        self.assertNotIn("alice@bytedance.com", receipt["sanitized_summary"])
        self.assertNotIn("ghp_123456789012345678901234", receipt["sanitized_summary"])

        # Raw logs are 0600
        raw_out = Path(receipt["run_dir"]) / "raw.out"
        self.assertEqual(stat.S_IMODE(raw_out.stat().st_mode), 0o600)

        # runs & inspect expose the recorded receipt
        runs = self._cli("runs", "--json")
        self.assertEqual(runs.returncode, 0)
        run_list = json.loads(runs.stdout)["runs"]
        self.assertEqual(len(run_list), 1)
        self.assertEqual(run_list[0]["run_id"], receipt["run_id"])
        ins = self._cli("inspect", receipt["run_id"], "--json")
        self.assertEqual(ins.returncode, 0)
        self.assertEqual(json.loads(ins.stdout)["scope"], "unit-redaction")

    def test_empty_collections_and_unknown_names_fail_closed(self):
        for action in ("audit", "status", "sync", "update", "exec"):
            args = ("--", "unused") if action == "exec" else ()
            result = self._cli(action, "--group", "absent", "--json", *args)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout)["count"], 0)
            self.assertFalse(json.loads(result.stdout)["ok"])
        self.manifest.write_text(json.dumps({"repos": []}))
        self.config_path.write_text(
            json.dumps(
                {"oss_manifest": str(self.manifest), "repos_root": str(self.repos_root)}
            )
        )
        (self.repos_root / "unknown").mkdir()
        result = self._cli("path", "unknown")
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown_repos", result.stderr)

    def test_worker_policy_is_enforced_before_creating_a_run(self):
        self._worker("raise AssertionError('worker must not run')\n")
        source = self._provider(authorized_workers=[])
        for workers in ([], ["other"]):
            doc = json.loads(source.read_text())
            doc["authorized_workers"] = workers
            source.write_text(json.dumps(doc))
            for args in (
                ("providers", "--verify", "--via", self.WORKER),
                ("audit", "--boundary", "private", "--via", self.WORKER),
                ("delegate", "--worker", self.WORKER, "--", "hello"),
            ):
                r = self._cli(
                    args[0], "--allow-boundary", "private", "--json", *args[1:]
                )
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertFalse(self.runs_dir.exists())
        config = json.loads(self.config_path.read_text())
        source.unlink()
        denied = self._cli("providers", "--verify", "--via", self.WORKER, "--json")
        self.assertEqual(denied.returncode, 2, denied.stdout + denied.stderr)
        self.assertEqual(json.loads(denied.stderr)["verdict"], "refused")
        self.assertFalse(self.runs_dir.exists())
        for workers in ([], ["other"]):
            config["providers"][0]["authorized_workers"] = workers
            self.config_path.write_text(json.dumps(config))
            for args in (
                ("providers", "--verify", "--via", self.WORKER),
                ("audit", "--boundary", "private", "--via", self.WORKER),
                ("delegate", "--worker", self.WORKER, "--", "hello"),
            ):
                refused = self._cli(*args)
                self.assertEqual(refused.returncode, 2, refused.stderr)
                self.assertFalse(self.runs_dir.exists())

    def test_delegation_without_default_config(self):
        self._worker(
            "assert '--config' not in args\n"
            "with out.open('w') as stream:\n"
            "    result = subprocess.run(args, stdout=stream)\n"
            "print(json.dumps({'exit_code': result.returncode}))\n"
        )
        source = self._provider(boundary="oss")
        result = _run(
            [
                sys.executable,
                str(CLI),
                "providers",
                "--provider",
                str(source),
                "--provider-boundary",
                "oss",
                "--via",
                self.WORKER,
                "--json",
            ],
            env={**self.env, "AUTOMATA_RUNS_DIR": str(self.runs_dir)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["providers"][0]["name"], "sample")

    def test_delegated_handoff_and_exit_validation(self):
        good = audit_result(self.WORKER)
        row = good["results"][0]
        args = ("audit", "sample", "--boundary", "private", "--via", self.WORKER)
        victim = self.tmp / "victim"
        victim.write_text(json.dumps(good))
        victim.chmod(0o644)
        for body in (
            f"out.symlink_to({str(victim)!r})",
            "with out.open('wb') as f: f.truncate(16 * 1024 * 1024 + 1)",
            "os.mkfifo(out)",
            "out.touch()",
            "out.write_text('{')",
            "pass",
        ):
            with self.subTest(body=body):
                self._worker(body + "\nprint(json.dumps({'exit_code':0}))\n")
                result = self._cli(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("delegation_failed", result.stderr)
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o644)
        self.assertEqual(json.loads(victim.read_text()), good)
        for changes, inner, outer in (
            ({"schema": "automata.status/v1"}, 0, 0),
            ({"count": 2}, 0, 0),
            ({"count": True}, 0, 0),
            ({"count": 0, "results": []}, 0, 0),
            ({"boundary": "oss"}, 0, 0),
            ({"worker": "other"}, 0, 0),
            ({"results": [1]}, 0, 0),
            ({"results": [{**row, "ok": "true"}]}, 0, 0),
            ({"results": [{**row, "boundary": "oss"}]}, 0, 0),
            ({"results": [{**row, "name": "another"}]}, 0, 0),
            ({}, 0, 7),
            ({}, 2, 7),
            ({}, 1, 0),
            ({}, 3, 0),
            ({}, False, 0),
        ):
            with self.subTest(changes=changes, inner=inner, outer=outer):
                self._worker_result({**good, **changes}, inner, outer)
                result = self._cli(*args)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(result.stdout, "")
                error = json.loads(result.stderr)
                self.assertEqual(error["verdict"], "failed")
                directory = self.runs_dir / error["supervision_run_id"]
                receipt = json.loads((directory / "receipt.json").read_text())
                self.assertFalse(receipt["ok"])
                self.assertEqual(receipt["exit_code"], outer)
                if type(inner) is int:
                    self.assertEqual(receipt["inner_exit_code"], inner)
                self.assertEqual(
                    json.loads((directory / "run.json").read_text())["status"], "failed"
                )
        self._worker(f"print({json.dumps(good)!r})\n")
        self.assertEqual(self._cli(*args).returncode, 1)
        failed = audit_result(self.WORKER, ok=False)
        self._worker_result(failed, inner=1)
        result = self._cli(*args)
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["results"], failed["results"])
        receipt = json.loads(
            self._cli("inspect", data["supervision_run_id"], "--json").stdout
        )
        self.assertFalse(receipt["ok"])
        self.assertEqual(receipt["inner_exit_code"], 1)
        self.assertEqual(receipt["exit_code"], 0)
        self._worker_result({k: v for k, v in good.items() if k != "worker"})
        self.assertEqual(self._cli(*args).returncode, 1)
        extra = {
            **row,
            "extra": "untrusted",
            "checks": {**row["checks"], "extra": "untrusted"},
        }
        self._worker_result({**good, "results": [extra]})
        accepted = self._cli(*args)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertEqual(json.loads(accepted.stdout)["results"], [row])
        self._worker_result(good, inner=2)
        self.assertEqual(self._cli(*args).returncode, 2)

    def _supervisor_timeout_result(self, body, *, gate_on_print):
        """Run audit with timeout=1; optionally gate the first deadline on a marker.

        With gate_on_print, the harness intercepts only the supervisor's first
        communicate(timeout=1): it waits (bounded) until the worker has flushed
        its line and touched estate/tmp/printed, then raises TimeoutExpired.
        The supervisor's real killpg/collect path still runs, so receipt
        collection is exercised exactly as on a genuine timeout, but the
        output-before-deadline ordering no longer depends on interpreter
        startup racing the 1s deadline.
        """
        self._worker(body)
        harness = """
import subprocess, sys, time
from pathlib import Path
import automata
run = automata._run_supervised_delegation
def short_timeout(**kwargs):
    kwargs["timeout"] = 1
    return run(**kwargs)
automata._run_supervised_delegation = short_timeout
"""
        if gate_on_print:
            harness += f"""
_orig_communicate = subprocess.Popen.communicate
_gated = False
def gated_communicate(self, input=None, timeout=None):
    global _gated
    if timeout == 1 and not _gated:
        _gated = True
        deadline = time.monotonic() + 10
        while not list(Path({str(self.runs_dir)!r}).glob("*/estate/tmp/printed")):
            if time.monotonic() > deadline:
                break
            time.sleep(0.01)
        raise subprocess.TimeoutExpired(self.args, timeout)
    return _orig_communicate(self, input=input, timeout=timeout)
subprocess.Popen.communicate = gated_communicate
"""
        harness += "sys.exit(automata.main())\n"
        result = _run(
            [
                sys.executable,
                "-c",
                harness,
                "--config",
                str(self.config_path),
                "audit",
                "--boundary",
                "private",
                "--via",
                self.WORKER,
            ],
            cwd=CLI.parent,
            env=self.env,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        error = json.loads(result.stderr)
        self.assertEqual(error["verdict"], "timeout")
        receipt = json.loads(
            (self.runs_dir / error["supervision_run_id"] / "receipt.json").read_text()
        )
        self.assertTrue(receipt["timed_out"])
        self.assertEqual(receipt["exit_code"], 124)
        if gate_on_print:
            marker = self.runs_dir / error["supervision_run_id"] / "estate/tmp/printed"
            self.assertTrue(marker.is_file(), "worker did not reach output gate")
        return receipt

    def test_supervisor_timeout_overrides_inner_usage_error(self):
        receipt = self._supervisor_timeout_result(
            "import signal\n"
            "print(json.dumps({'exit_code': 2}), flush=True)\n"
            "Path('tmp/printed').touch()\n"
            "while True: signal.pause()\n",
            gate_on_print=True,
        )
        self.assertEqual(receipt["inner_exit_code"], 2)

    def test_supervisor_timeout_without_output_has_no_inner_exit_code(self):
        # The worker waits indefinitely and cannot emit an inner outcome.
        receipt = self._supervisor_timeout_result(
            "import signal\nwhile True: signal.pause()\n",
            gate_on_print=False,
        )
        self.assertNotIn("inner_exit_code", receipt)

    def test_delegated_collection_round_trips(self):
        self._worker_cli()
        source = self._provider(
            manifest="inventory.json",
            authorized_workers=[self.WORKER],
            descriptor_workers=[self.WORKER],
        )
        repo = {
            "boundary": "private",
            "name": "unit",
            "transport": "file",
            "url": str(self.remote_oss),
        }
        (source.parent / "inventory.json").write_text(json.dumps({"repos": [repo]}))
        for command in ("status", "sync", "audit", "exec", "update"):
            extra = (
                ("--", sys.executable, "-c", "print('hello')")
                if command == "exec"
                else ()
            )
            result = self._cli(
                command, "--boundary", "private", "--via", self.WORKER, "--json", *extra
            )
            self.assertEqual(
                result.returncode,
                int(command == "status"),
                result.stdout + result.stderr,
            )
            data = json.loads(result.stdout)
            self.assertEqual(data["schema"], f"automata.{command}/v1")
            self.assertEqual(data["count"], 1)
            self.assertEqual(data["results"][0]["name"], "unit")
            self.assertEqual(data["ok"], command != "status")

    def test_provider_verification_and_supervised_discovery(self):
        self._worker_cli()
        source = self._provider(
            authorized_workers=[self.WORKER], descriptor_workers=[self.WORKER]
        )
        args = ("providers", "--verify", "--name", "sample", "--json")
        denied = self._cli(*args)
        self.assertEqual(denied.returncode, 2)
        self.assertFalse(json.loads(denied.stdout)["ok"])
        for grant in (("--allow-boundary", "private"), ("--via", self.WORKER)):
            report = self._cli(*args, *grant)
            self.assertEqual(report.returncode, 0, report.stderr)
            data = json.loads(report.stdout)
            self.assertEqual(data["schema"], "automata.provider-verification/v1")
            self.assertTrue(data["ok"])
            self.assertEqual(data["providers"][0]["status"], "verified")
        listed = self._cli(
            "providers",
            "--via",
            self.WORKER,
            "--json",
            "--provider",
            str(source),
            "--provider-boundary",
            "private",
        )
        self.assertEqual(listed.returncode, 0, listed.stderr)
        data = json.loads(listed.stdout)
        self.assertEqual(data["schema"], "automata.providers/v1")
        self.assertEqual(data["delegated_via"], self.WORKER)
        self.assertEqual(len(data["providers"]), 1)
        self.assertEqual(data["providers"][0]["status"], "loaded")
        for rows in (
            [],
            [{"name": "sample", "boundary": "private", "status": "delegated"}],
            [
                {
                    "name": "other",
                    "boundary": "private",
                    "status": "verified",
                    "checks": [{"name": "manifest", "status": "pass"}],
                }
            ],
        ):
            self._worker_result(
                {
                    "schema": "automata.provider-verification/v1",
                    "worker": self.WORKER,
                    "count": len(rows),
                    "ok": True,
                    "providers": rows,
                }
            )
            failed = self._cli(*args, "--via", self.WORKER)
            self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertEqual(self._cli("providers", "--name", "sample").returncode, 2)
        self._worker_result({"schema": "automata.providers/v1", "providers": []})
        self.assertEqual(
            self._cli("providers", "--via", self.WORKER, "--json").returncode, 1
        )
        self._worker_cli()
        doc = json.loads(source.read_text())
        doc["blobstores"] = {"cache": {"command": ["./missing"]}}
        source.write_text(json.dumps(doc))
        result = self._cli(*args, "--via", self.WORKER)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["providers"][0]["status"], "failed")

    def test_supervised_provider_metadata_checks_and_projection(self):
        self._provider(descriptor_workers=[self.WORKER])
        args = ("providers", "--via", self.WORKER, "--json")
        base = {"name": "sample", "boundary": "private"}
        summary = dict(
            base,
            status="loaded",
            manifest_count=0,
            profiles=[],
            blobstores=[],
            authorized_workers=[],
        )
        handoff = {
            "schema": "automata.providers/v1",
            "worker": self.WORKER,
            "count": 1,
            "providers": [summary],
        }
        for missing in ("schema", "worker", "count"):
            with self.subTest(missing=missing):
                self._worker_result({k: v for k, v in handoff.items() if k != missing})
                result = self._cli(*args)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self._worker_result(dict(handoff, providers=[dict(summary, extra="untrusted")]))
        listed = self._cli(*args)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(json.loads(listed.stdout)["providers"], [summary])
        checks = [
            {"name": name, "status": "pass"}
            for name in (
                "provider",
                "manifest",
                "collisions",
                "profiles",
                "worker",
                "adapter.cache",
            )
        ]
        handoff.update(schema="automata.provider-verification/v1", ok=True)
        verified = dict(base, status="verified", checks=checks)
        for partial in (
            [checks[1]],
            *[[c for c in checks if c != omitted] for omitted in checks],
        ):
            with self.subTest(partial=partial):
                self._worker_result(
                    dict(handoff, providers=[dict(verified, checks=partial)])
                )
                rejected = self._cli(*args, "--verify")
                self.assertEqual(
                    rejected.returncode, 1, rejected.stdout + rejected.stderr
                )
                self.assertFalse(json.loads(rejected.stdout)["ok"])
        extras = dict(
            verified,
            extra="untrusted",
            checks=[dict(c, extra="untrusted") for c in checks],
        )
        self._worker_result(dict(handoff, providers=[extras]))
        accepted = self._cli(*args, "--verify")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        data = json.loads(accepted.stdout)
        self.assertEqual(data["providers"], [verified])
        self.assertNotIn("count", data)
        self.assertNotIn("worker", data)
        saved = self.runs_dir / data["supervision_run_id"] / "delegated_result.json"
        self.assertNotIn("untrusted", saved.read_text())

    def test_provider_probe_is_opt_in_and_checks_immutable_round_trip(self):
        source = self._provider(
            descriptor_workers=[self.WORKER],
            blobstores={"cache": {"command": [sys.executable, "./adapter.py"]}},
        )
        args = ("providers", "--verify", "--json", "--allow-boundary", "private")
        missing = self._cli(*args)
        self.assertEqual(missing.returncode, 1)
        self.assertFalse(json.loads(missing.stdout)["ok"])
        adapter = source.parent / "adapter.py"
        adapter.write_text(
            "import sys\nfrom pathlib import Path\n"
            "op, key, path = sys.argv[1:]\n"
            "target = Path('store') / key\n"
            "with Path('events').open('a') as f: print(op, file=f)\n"
            "if op == 'put':\n"
            "    target.parent.mkdir(parents=True, exist_ok=True)\n"
            "    data = Path(path).read_bytes()\n"
            "    if target.exists() and target.read_bytes() != data: sys.exit(1)\n"
            "    target.write_bytes(data)\n"
            "else:\n"
            "    if not target.exists(): sys.exit(1)\n"
            "    Path(path).write_bytes(target.read_bytes())\n"
        )
        static = self._cli(*args)
        self.assertEqual(static.returncode, 0, static.stderr)
        events = source.parent / "events"
        self.assertFalse(events.exists())
        probe = self._cli(*args, "--probe-blobstore", "cache")
        self.assertEqual(probe.returncode, 0, probe.stdout + probe.stderr)
        checks = json.loads(probe.stdout)["providers"][0]["checks"]
        self.assertIn({"name": "blobstore_probe", "status": "pass"}, checks)
        self.assertEqual(events.read_text().splitlines(), ["put", "get"] * 3 + ["get"])
        self._worker_cli()
        delegated = self._cli(
            "providers",
            "--verify",
            "--probe-blobstore",
            "cache",
            "--via",
            self.WORKER,
            "--json",
        )
        self.assertEqual(delegated.returncode, 0, delegated.stdout + delegated.stderr)
        self.assertEqual(len(events.read_text().splitlines()), 14)
        adapter.write_text("pass\n")
        failed = self._cli(*args, "--probe-blobstore", "cache")
        self.assertEqual(failed.returncode, 1)
        self.assertFalse(json.loads(failed.stdout)["ok"])

    def test_multiline_redaction_before_truncation(self):
        header = "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5
        key = header + "\nnever-print-this\n" + header.replace("BEGIN", "END")
        worker = self.tmp / self.WORKER
        worker.write_text(f"#!{sys.executable}\nprint({key!r})\n")
        worker.chmod(0o700)
        self.env["PATH"] = str(self.tmp) + os.pathsep + self.env["PATH"]
        result = self._cli("delegate", "--worker", self.WORKER, "--json", "--", key)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["sanitized_summary"], "[redacted:private_key]")
        self.assertIn("private_key", receipt["leak_flags"])
        test = _run(
            [
                sys.executable,
                "-c",
                "import automata, sys\n"
                "print(automata._sanitize_error('fatal: ' + 'x' * 180 + sys.argv[1]))\n"
                "print(automata._sanitize_error('fatal: ' + 'x' * 180 + 'sk-' + 'a' * 40))",
                key,
            ],
            cwd=CLI.parent,
            env=self.env,
        )
        self.assertEqual(test.returncode, 0, test.stderr)
        self.assertNotIn("never-print-this", test.stdout)
        self.assertNotIn("sk-", test.stdout)
        self.assertNotIn("BEGIN", test.stdout)

    def test_delegate_timeout_and_merged_via_audit(self) -> None:
        tools = self.tmp / "fake-via"
        tools.mkdir()
        slow = tools / self.WORKER
        slow.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
        slow.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]
        tout = self._cli(
            "delegate",
            "--worker",
            self.WORKER,
            "--timeout",
            "1",
            "--json",
            "--",
            "sleep",
        )
        self.assertEqual(tout.returncode, 1)
        self.assertEqual(json.loads(tout.stdout)["verdict"], "timeout")

        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        fake_byted_payload = json.dumps(
            {
                "schema": "automata.audit/v1",
                "worker": self.WORKER,
                "boundary": "byted",
                "ok": True,
                "count": 1,
                "results": [
                    {
                        "name": "demo_byted",
                        "group": "substrate",
                        "boundary": "byted",
                        "default_bookmark": "main",
                        "ok": True,
                        "checks": {
                            "colocated": True,
                            "jj_clean": True,
                            "bookmark_state": "synced",
                            "head": "abc123def456",
                        },
                        "errors": [],
                    }
                ],
            }
        )
        self._worker_result(json.loads(fake_byted_payload))
        merged = self._cli("audit", "--boundary", "all", "--via", self.WORKER)
        self.assertEqual(merged.returncode, 0, merged.stderr)
        mdata = json.loads(merged.stdout)
        self.assertTrue(mdata["ok"])
        self.assertEqual(mdata["count"], 2)
        self.assertEqual(mdata["delegated_via"], self.WORKER)
        self.assertTrue(mdata["supervision_run_id"])
        self.assertEqual(
            sorted(r["name"] for r in mdata["results"]),
            ["demo_byted", "demo_oss"],
        )

    def test_delegate_file_backed_large_payload_and_redaction(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        tools = self.tmp / "fake-file-via"
        tools.mkdir()
        worker = tools / self.WORKER
        # Worker extracts the delegated_result.json path from the prompt and writes >25KB JSON
        # containing a secret SSH URL to verify both no-truncation and file-level redaction.
        worker.write_text(
            "#!/usr/bin/env python3\n"
            "import json, re, sys\n"
            "from pathlib import Path\n"
            "prompt = sys.argv[-1]\n"
            f"assert 'Supervised `--via {self.WORKER}` delegation.' in prompt, prompt\n"
            "assert 'Verify your own runtime identity' in prompt, prompt\n"
            "m = re.search(r'>\\s*(\\S+delegated_result\\.json)', prompt)\n"
            "assert m, prompt\n"
            'out = Path(m.group(1).strip("\'"))\n'
            "padding = 'x' * 28000\n"
            "payload = {\n"
            "    'schema': 'automata.audit/v1',\n"
            f"    'worker': {self.WORKER!r},\n"
            "    'boundary': 'byted',\n"
            "    'ok': True,\n"
            "    'count': 1,\n"
            "    'results': [{\n"
            "        'name': 'demo_byted_large',\n"
            "        'group': 'substrate',\n"
            "        'boundary': 'byted',\n"
            "        'default_bookmark': 'main',\n"
            "        'ok': True,\n"
            "        'checks': {'colocated': True, 'jj_clean': True, 'bookmark_state': 'synced', 'head': 'abc123def456'},\n"
            "        'errors': ['git@code.byted.org:secret/large.git', padding],\n"
            "    }],\n"
            "}\n"
            "out.write_text(json.dumps(payload), encoding='utf-8')\n"
            "print('codex\\n{\"exit_code\":0}\\ntokens used\\n12')\n",
            encoding="utf-8",
        )
        worker.chmod(0o700)
        self.env["PATH"] = str(tools) + os.pathsep + self.env["PATH"]

        merged = self._cli("audit", "--boundary", "all", "--via", self.WORKER)
        self.assertEqual(merged.returncode, 0, merged.stderr)
        mdata = json.loads(merged.stdout)
        self.assertTrue(mdata["ok"])
        self.assertEqual(mdata["count"], 2)
        run_id = mdata["supervision_run_id"]
        by_name = {r["name"]: r for r in mdata["results"]}
        self.assertIn("demo_byted_large", by_name)
        self.assertEqual(
            by_name["demo_byted_large"]["errors"][0], "ssh://code.byted.org/[redacted]"
        )
        self.assertEqual(len(by_name["demo_byted_large"]["errors"][1]), 28000)

        ins = self._cli("inspect", run_id, "--json")
        self.assertEqual(ins.returncode, 0)
        receipt = json.loads(ins.stdout)
        self.assertIn("byted_ssh_url", receipt["leak_flags"])
        result_file = Path(receipt["run_dir"]) / "delegated_result.json"
        self.assertEqual(stat.S_IMODE(result_file.stat().st_mode), 0o600)
        self.assertNotIn("secret/large.git", result_file.read_text(encoding="utf-8"))

    def test_native_assemble_estate_and_mainline_without_devx(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        # Point config at a nonexistent devx worktree + custom profile containing demo_oss
        profiles = self.tmp / "profiles"
        profiles.mkdir()
        (profiles / "demo.json").write_text(
            json.dumps({"name": "demo", "title": "Demo OSS", "repos": ["demo_oss"]}),
            encoding="utf-8",
        )
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg["profiles_dir"] = str(profiles)
        cfg["devx_worktree"] = str(self.tmp / "no-such-devx")
        self.config_path.write_text(json.dumps(cfg), encoding="utf-8")

        hyd_dest = self.tmp / "hyd-out"
        hyd = self._cli(
            "assemble", "demo", "--mode", "hydrate", "--dest", str(hyd_dest), "--json"
        )
        self.assertEqual(hyd.returncode, 0, hyd.stderr)
        hdata = json.loads(hyd.stdout)
        self.assertTrue(hdata["ok"])
        self.assertEqual(hdata["engine"], "automata_ops.workspace")
        self.assertTrue((hyd_dest / "workspace" / "demo.code-workspace").is_file())

        est_dest = self.tmp / "est-out"
        est = self._cli(
            "assemble", "demo", "--mode", "estate", "--dest", str(est_dest), "--json"
        )
        self.assertEqual(est.returncode, 0, est.stderr)
        edata = json.loads(est.stdout)
        self.assertTrue(edata["ok"])
        self.assertEqual(edata["engine"], "automata_ops.estate")
        key = edata["key"]
        self.assertEqual(len(key), 64)

        # Standalone estate push -> pull -> resume -> fork
        blob_dir = self.tmp / "blobstore"
        pulled_archive = self.tmp / "pulled-archive"
        archive_dir = est_dest / "archive"
        push = self._cli(
            "estate",
            "push",
            str(archive_dir),
            "--store-dir",
            str(blob_dir),
            "--key-prefix",
            "unit/v1",
            "--json",
        )
        self.assertEqual(push.returncode, 0, push.stderr)
        pull = self._cli(
            "estate",
            "pull",
            str(pulled_archive),
            "--store-dir",
            str(blob_dir),
            "--key-prefix",
            "unit/v1",
            "--key",
            key,
            "--json",
        )
        self.assertEqual(pull.returncode, 0, pull.stderr)
        resumed = self.tmp / "resumed"
        res = self._cli("estate", "resume", str(pulled_archive), str(resumed), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue((resumed / "repo" / "demo_oss" / "README.md").is_file())
        forked = self.tmp / "forked"
        frk = self._cli(
            "estate", "fork", str(pulled_archive), str(forked), "--key", key, "--json"
        )
        self.assertEqual(frk.returncode, 0, frk.stderr)
        self.assertTrue((forked / "repo" / "demo_oss" / "README.md").is_file())

        # A colocated jj checkout on main reports current without mutating HEAD.
        git_remote = self.remote_oss.resolve()
        git_wt = self.repos_root / "demo_oss"
        ml_audit = self._cli(
            "mainline",
            "audit",
            str(git_wt),
            "--remote-url",
            str(git_remote),
            "--branch",
            "main",
            "--json",
        )
        self.assertEqual(ml_audit.returncode, 0, ml_audit.stderr)
        self.assertTrue(json.loads(ml_audit.stdout)["ok"])
        ml_apply = self._cli(
            "mainline",
            "apply",
            str(git_wt),
            "--remote-url",
            str(git_remote),
            "--branch",
            "main",
            "--json",
        )
        self.assertEqual(ml_apply.returncode, 0, ml_apply.stderr)
        self.assertEqual(json.loads(ml_apply.stdout)["result"]["state"], "current")
        self.assertEqual(
            json.loads(ml_audit.stdout)["result"], json.loads(ml_apply.stdout)["result"]
        )
        human = self._cli(
            "mainline",
            "audit",
            str(git_wt),
            "--remote-url",
            str(git_remote),
            "--branch",
            "main",
        )
        self.assertEqual(human.returncode, 0, human.stderr)
        self.assertIn("status=current", human.stdout)

    def test_provider_protocol_hydrate_and_blobstore(self) -> None:
        self.assertEqual(self._cli("sync", "--boundary", "oss").returncode, 0)
        # 1. Restricted provider pointing to a nonexistent file is NEVER opened without --allow-byted
        cfg_data = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg_data.pop("byted_manifest", None)
        cfg_data["providers"] = [
            {
                "name": "fake-byted",
                "boundary": "byted",
                "provider_manifest": str(
                    self.tmp / "nonexistent" / "automata.provider.json"
                ),
            }
        ]
        self.config_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        p_del = self._cli("providers", "--json")
        self.assertEqual(p_del.returncode, 0, p_del.stderr)
        pdata = json.loads(p_del.stdout)
        self.assertEqual(len(pdata["providers"]), 1)
        self.assertEqual(pdata["providers"][0]["status"], "delegated")
        # Blobstore usage without --allow-byted fails closed with exit 2
        denied_bs = self._cli(
            "estate",
            "push",
            str(self.tmp / "unused"),
            "--blobstore",
            "mock-store",
            "--json",
        )
        self.assertEqual(denied_bs.returncode, 2)
        self.assertIn("boundary_denied", denied_bs.stderr)

        # 2. Valid synthetic provider manifest loaded with --allow-byted
        prov_root = self.tmp / "prov"
        (prov_root / "cohorts" / "profiles").mkdir(parents=True)
        (prov_root / "scripts").mkdir(parents=True)
        backing = self.tmp / "mock-backing"
        (prov_root / "cohorts" / "private.json").write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "priv_repo",
                            "boundary": "byted",
                            "group": "substrate",
                            "default_bookmark": "main",
                            "transport": "ssh",
                            "url": "git@code.byted.org:example/priv_repo.git",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (prov_root / "cohorts" / "profiles" / "fleet.json").write_text(
            json.dumps({"name": "fleet", "title": "Fleet", "repos": ["priv_repo"]}),
            encoding="utf-8",
        )
        adapter = prov_root / "scripts" / "mock-store"
        adapter.write_text(
            "#!/usr/bin/env python3\n"
            "import shutil, sys\n"
            "from pathlib import Path\n"
            f"backing = Path({str(backing)!r})\n"
            "op, key, local = sys.argv[1], sys.argv[2], Path(sys.argv[3])\n"
            "extra = sys.argv[4:]\n"
            "assert extra == ['--tag', 'v1'], extra\n"
            "target = backing / key\n"
            "if op == 'put':\n"
            "    target.parent.mkdir(parents=True, exist_ok=True)\n"
            "    shutil.copy2(local, target)\n"
            "elif op == 'get':\n"
            "    shutil.copy2(target, local)\n"
            "else:\n"
            "    sys.exit(2)\n",
            encoding="utf-8",
        )
        adapter.chmod(0o755)
        prov_manifest = prov_root / "automata.provider.json"
        prov_manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.provider/v1",
                    "name": "fake-byted",
                    "boundary": "byted",
                    "manifest": "cohorts/private.json",
                    "profiles_dir": "cohorts/profiles",
                    "authorized_workers": [self.WORKER],
                    "blobstores": {
                        "mock-store": {"command": ["python3", "./scripts/mock-store"]}
                    },
                }
            ),
            encoding="utf-8",
        )
        cfg_data["providers"] = [
            {
                "name": "fake-byted",
                "boundary": "byted",
                "provider_manifest": str(prov_manifest),
            }
        ]
        self.config_path.write_text(json.dumps(cfg_data), encoding="utf-8")

        p_ok = self._cli("providers", "--allow-byted", "--json")
        self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
        self.assertNotIn("code.byted.org", p_ok.stdout)
        info = json.loads(p_ok.stdout)["providers"][0]
        self.assertEqual(info["status"], "loaded")
        self.assertEqual(info["manifest_count"], 1)
        self.assertEqual(info["profiles"], ["fleet"])
        self.assertEqual(info["blobstores"], ["mock-store"])

        # Provider manifest & profile resolution work through automata
        hp = self._cli("hydrate-profile", "fleet", "--allow-byted")
        self.assertEqual(hp.returncode, 0, hp.stderr)
        self.assertEqual(json.loads(hp.stdout)["repositories"][0]["label"], "priv_repo")

        # Direct `automata hydrate --profile ... --output-name custom`
        custom_profile = self.tmp / "custom-profile.json"
        custom_profile.write_text(
            json.dumps(
                {
                    "name": "custom",
                    "title": "Custom",
                    "repositories": [
                        {"path": "demo_oss", "label": "demo_oss", "branch": "main"}
                    ],
                }
            ),
            encoding="utf-8",
        )
        hyd_out = self.tmp / "custom-ws"
        hyd = self._cli(
            "hydrate",
            "--profile",
            str(custom_profile),
            "--checkout-root",
            str(self.repos_root),
            "--output",
            str(hyd_out),
            "--output-name",
            "renamed",
            "--json",
        )
        self.assertEqual(hyd.returncode, 0, hyd.stderr)
        self.assertTrue((hyd_out / "renamed.code-workspace").is_file())

        # estate push/pull via provider blobstore (with --provider & --allow-byted after subcommand)
        src_dir = self.tmp / "est-src"
        (src_dir / "state").mkdir(parents=True)
        (src_dir / "state" / "note.txt").write_text("hello", encoding="utf-8")
        arc_dir = self.tmp / "est-arc"
        snap = self._cli(
            "estate", "snapshot", str(arc_dir), str(src_dir), "state/note.txt", "--json"
        )
        self.assertEqual(snap.returncode, 0, snap.stderr)
        key = json.loads(snap.stdout)["key"]
        push = self._cli(
            "estate",
            "push",
            str(arc_dir),
            "--key",
            key,
            "--blobstore",
            "mock-store",
            "--blobstore-arg",
            "--tag",
            "--blobstore-arg",
            "v1",
            "--provider",
            str(prov_manifest),
            "--allow-byted",
            "--json",
        )
        self.assertEqual(push.returncode, 0, push.stderr)
        pulled_arc = self.tmp / "est-pulled"
        pull = self._cli(
            "estate",
            "pull",
            str(pulled_arc),
            "--key",
            key,
            "--blobstore",
            "mock-store",
            "--blobstore-arg",
            "--tag",
            "--blobstore-arg",
            "v1",
            "--provider",
            str(prov_manifest),
            "--allow-byted",
            "--json",
        )
        self.assertEqual(pull.returncode, 0, pull.stderr)
        restored = self.tmp / "est-restored"
        res = self._cli("estate", "resume", str(pulled_arc), str(restored), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(
            (restored / "state" / "note.txt").read_text(encoding="utf-8"), "hello"
        )

    def test_oss_selection_ignores_legacy_overlay_and_unlisted_directories(self):
        checkout = self.repos_root / "demo_oss"
        checkout.mkdir()
        (self.repos_root / "unlisted").mkdir()
        self.legacy_manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "demo_oss",
                            "boundary": "byted",
                            "transport": "ssh",
                            "url": "git@example.invalid:org/demo_oss.git",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        listed = self._cli("list", "demo_oss", "--json")
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(json.loads(listed.stdout)["count"], 1)
        result = self._cli("path", "demo_oss")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(checkout))
        for name, expected_error in (
            ("unlisted", "boundary_denied"),
            ("../repos", "invalid_schema"),
            (str(checkout), "invalid_schema"),
        ):
            with self.subTest(name=name):
                res = self._cli("path", name)
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertEqual(json.loads(res.stderr)["error"], expected_error)
                self.assertFalse(res.stdout)

    def test_named_profiles_use_visible_repos_before_assembly(self):
        profiles = self.tmp / "profiles"
        profiles.mkdir()
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        cfg["profiles_dir"] = str(profiles)
        cfg.pop("byted_manifest", None)
        cfg["providers"] = [
            {"name": "hidden", "boundary": "private", "provider_manifest": "missing"}
        ]
        self.config_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "demo_oss",
                            "boundary": "oss",
                            "default_bookmark": "main",
                            "transport": "file",
                            "url": str(self.repos_root / "demo_oss"),
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        traversal = self._cli("hydrate-profile", "../profiles/mixed")
        self.assertNotEqual(traversal.returncode, 0)
        dest = self.tmp / "assembled"
        previous = dest / "workspace" / "previous"
        previous.parent.mkdir(parents=True)
        previous.write_text("keep", encoding="utf-8")
        mixed = profiles / "mixed.json"
        for rows in (
            {"repositories": [{"path": "unlisted", "label": "demo_oss"}]},
            {"repos": ["demo_oss", "unlisted"]},
        ):
            with self.subTest(rows=rows):
                mixed.write_text(
                    json.dumps({"name": "mixed", **rows}), encoding="utf-8"
                )
                res = self._cli("assemble", "mixed", "--dest", str(dest))
                self.assertEqual(res.returncode, 2, res.stderr)
                self.assertEqual(json.loads(res.stderr)["error"], "boundary_denied")
                self.assertEqual(previous.read_text(encoding="utf-8"), "keep")
                self.assertFalse((dest / "profile.json").exists())

    def test_oss_manifest_matches_joint_inventory_contract(self):
        oss_path = CLI.parents[1] / "cohort" / "oss.json"
        data = json.loads(oss_path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "automata.manifest/v1")
        allowed_keys = {
            "name",
            "boundary",
            "group",
            "default_bookmark",
            "transport",
            "url",
            "single_branch",
        }
        names = []
        for row in data["repos"]:
            self.assertNotIn("pilot", row, f"unexpected pilot key in {row['name']}")
            self.assertEqual(set(row) - allowed_keys, set(), row["name"])
            self.assertEqual(row["boundary"], "oss")
            names.append(row["name"])
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("pattern-engine", names)
        self.assertIn("joint-dispatch", names)
        self.assertIn("glamour", names)
        self.assertIn("pelagos", names)
        self.assertIn("codex", names)
        self.assertEqual(len(names), 28)

    def test_profiles_cover_declared_public_repository_groups(self):
        cohort = REPO_ROOT / "cohort"
        entries = json.loads((cohort / "oss.json").read_text())["repos"]
        for group in ("all", "substrate"):
            profile = json.loads((cohort / "profiles" / f"{group}.json").read_text())
            expected = {e["name"] for e in entries if group in {"all", e["group"]}}
            names = profile["repos"]
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(expected - set(names), set())
            self.assertNotRegex(profile["title"], r"\(\d+\)")

    def test_audit_refuses_ambiguous_parents_and_untracked_origin(self):
        self.assertEqual(self._cli("sync", "demo_oss").returncode, 0)
        repo = self.repos_root / "demo_oss"

        def jj(*args):
            result = _run([str(JJ), "--no-pager", *args], cwd=repo, env=self.env)
            self.assertEqual(result.returncode, 0, result.stderr)

        for name in ("left", "right"):
            jj("new", "main")
            (repo / name).write_text(name)
            jj("bookmark", "create", name, "-r", "@")
        jj("new", "left", "right")
        unknown = self._cli("audit", "demo_oss")
        self.assertEqual(unknown.returncode, 1)
        checks = json.loads(unknown.stdout)["results"][0]["checks"]
        self.assertFalse(checks["local_ok"])
        self.assertIsNone(checks["head"])
        self.assertEqual(checks["bookmark_state"], "unknown")

        jj("new", "main")
        jj("bookmark", "untrack", "main@origin")
        untracked = self._cli("audit", "demo_oss")
        self.assertEqual(untracked.returncode, 1)
        checks = json.loads(untracked.stdout)["results"][0]["checks"]
        self.assertTrue(checks["local_ok"])
        self.assertEqual(checks["bookmark_state"], "untracked")

    def test_audit_separates_local_bookmark_from_cached_upstream(self):
        bare = _make_local_origin(self.tmp, "strict_repo", "main", env=self.env)
        other_bare = _make_local_origin(self.tmp, "other_repo", "main", env=self.env)
        self.manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "strict_repo",
                            "boundary": "oss",
                            "group": "spec",
                            "default_bookmark": "main",
                            "transport": "file",
                            "url": str(bare),
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        synced = self._cli("sync", "strict_repo", "--json")
        self.assertEqual(synced.returncode, 0, synced.stderr)
        repo_dir = self.repos_root / "strict_repo"

        # A clean commit off the local default bookmark is still unlanded.
        (repo_dir / "local.txt").write_text("ahead\n", encoding="utf-8")
        _run(
            [str(JJ), "--no-pager", "commit", "-m", "local ahead"],
            cwd=repo_dir,
            env=self.env,
        )
        ahead = self._cli("audit", "strict_repo", "--json")
        self.assertEqual(ahead.returncode, 1, ahead.stdout)
        ahead_row = json.loads(ahead.stdout)["results"][0]
        self.assertFalse(ahead_row["ok"])
        self.assertEqual(ahead_row["checks"]["bookmark_state"], "ahead")
        self.assertFalse(ahead_row["checks"]["local_ok"])
        self.assertIn(
            "canonical checkout differs from local bookmark", ahead_row["errors"]
        )

        # The same checkout is valid once the local default bookmark contains it.
        moved = _run(
            [str(JJ), "--no-pager", "bookmark", "set", "main", "-r", "@-"],
            cwd=repo_dir,
            env=self.env,
        )
        self.assertEqual(moved.returncode, 0, moved.stderr)
        for verb in ("audit", "status", "sync", "update"):
            with self.subTest(verb=verb):
                result = self._cli(verb, "strict_repo", "--json")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                row = json.loads(result.stdout)["results"][0]
                checks = row.get("checks", row)
                self.assertTrue(checks["local_ok"])
                self.assertEqual(checks["bookmark_state"], "ahead")
                self.assertEqual(checks["head"], ahead_row["checks"]["head"])
                self.assertEqual(
                    checks["remote_head"], ahead_row["checks"]["remote_head"]
                )
                self.assertNotEqual(checks["head"], checks["remote_head"])
                self.assertEqual(row["errors"], [])
                self.assertEqual((repo_dir / "local.txt").read_text(), "ahead\n")

        # A conflicting advance in the upstream repository must still fail.
        (bare / "remote.txt").write_text("remote\n", encoding="utf-8")
        _run(
            [str(JJ), "--no-pager", "describe", "-m", "remote advance"],
            cwd=bare,
            env=self.env,
        )
        _run(
            [str(JJ), "--no-pager", "bookmark", "set", "main", "-r", "@"],
            cwd=bare,
            env=self.env,
        )
        _run([str(JJ), "--no-pager", "new", "main"], cwd=bare, env=self.env)
        _run(
            [str(JJ), "--no-pager", "git", "fetch", "--remote", "origin"],
            cwd=repo_dir,
            env=self.env,
        )
        diverged = self._cli("audit", "strict_repo", "--json")
        self.assertEqual(diverged.returncode, 1, diverged.stdout)
        div_row = json.loads(diverged.stdout)["results"][0]
        self.assertFalse(div_row["ok"])
        self.assertEqual(div_row["checks"]["bookmark_state"], "diverged")

        # A checkout behind upstream must still fail.
        _run(
            [str(JJ), "--no-pager", "new", "main@origin-"],
            cwd=repo_dir,
            env=self.env,
        )
        behind = self._cli("audit", "strict_repo", "--json")
        self.assertEqual(behind.returncode, 1, behind.stdout)
        beh_row = json.loads(behind.stdout)["results"][0]
        self.assertFalse(beh_row["ok"])
        self.assertEqual(beh_row["checks"]["bookmark_state"], "behind")

        self.assertIn("checkout is behind cached main@origin", beh_row["errors"])
        # Fetching cannot advance the checkout across a conflicting local bookmark.
        update = self._cli("update", "strict_repo", "--json")
        self.assertEqual(update.returncode, 1, update.stdout)
        after = json.loads(update.stdout)["results"][0]
        self.assertEqual(after["head"], beh_row["checks"]["head"])
        self.assertNotEqual(after["action"], "updated")

        # Restore the bookmark in this disposable fixture before checking the URL.
        fixed = _run(
            [
                str(JJ),
                "--no-pager",
                "bookmark",
                "set",
                "main",
                "-r",
                "main@origin",
                "--allow-backwards",
            ],
            cwd=repo_dir,
            env=self.env,
        )
        self.assertEqual(fixed.returncode, 0, fixed.stderr)
        # Synced with wrong origin URL -> audit must fail
        _run(
            [str(JJ), "--no-pager", "new", "main@origin"],
            cwd=repo_dir,
            env=self.env,
        )
        _run(
            [
                str(JJ),
                "--no-pager",
                "git",
                "remote",
                "set-url",
                "origin",
                str(other_bare),
            ],
            cwd=repo_dir,
            env=self.env,
        )
        wrong = self._cli("audit", "strict_repo", "--json")
        self.assertEqual(wrong.returncode, 1, wrong.stdout)
        wrong_row = json.loads(wrong.stdout)["results"][0]
        self.assertFalse(wrong_row["ok"])
        self.assertFalse(wrong_row["checks"]["origin_url_matches"])
        self.assertTrue(wrong_row["checks"]["local_ok"])
        self.assertEqual(wrong_row["checks"]["bookmark_state"], "synced")
        self.assertIn("origin url does not match manifest", wrong_row["errors"])

    def test_sync_single_branch_uses_jj_colocated_clone(self):
        bare = _make_local_origin(self.tmp, "sb_repo", "main", env=self.env)
        (bare / "extra.txt").write_text("extra\n", encoding="utf-8")
        _run(
            [str(JJ), "--no-pager", "describe", "-m", "extra"],
            cwd=bare,
            env=self.env,
        )
        _run(
            [str(JJ), "--no-pager", "bookmark", "set", "extra-branch", "-r", "@"],
            cwd=bare,
            env=self.env,
        )
        _run([str(JJ), "--no-pager", "new", "main"], cwd=bare, env=self.env)
        self.manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos": [
                        {
                            "name": "sb_repo",
                            "boundary": "oss",
                            "group": "reference",
                            "default_bookmark": "main",
                            "transport": "file",
                            "url": str(bare),
                            "single_branch": True,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        synced = self._cli("sync", "sb_repo", "--json")
        self.assertEqual(synced.returncode, 0, synced.stderr)
        row = json.loads(synced.stdout)["results"][0]
        self.assertTrue(row["ok"], row)
        self.assertEqual(row["bookmark_state"], "synced")
        repo_dir = self.repos_root / "sb_repo"
        bms = _run(
            [
                str(JJ),
                "--no-pager",
                "bookmark",
                "list",
                "--all-remotes",
                "-T",
                'name ++ "@" ++ remote ++ "\n"',
            ],
            cwd=repo_dir,
            env=self.env,
        )
        self.assertIn("main@origin", bms.stdout)
        self.assertNotIn("extra-branch", bms.stdout)


if __name__ == "__main__":
    unittest.main()
