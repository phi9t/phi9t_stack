"""Tests for codified Automata process enforcement, durable landing gate, and workflow lifecycle."""

from __future__ import annotations

import ast
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "scripts" / "automata.py"
sys.path.insert(0, str(CLI.parent))
from automata_ops import acceptance, process, protocol  # noqa: E402

JJ_BIN = (
    str(Path.home() / ".local" / "bin" / "jj")
    if (Path.home() / ".local" / "bin" / "jj").is_file()
    else "jj"
)


def _jj(repo: Path, *args: str) -> str:
    res = subprocess.run(
        [JJ_BIN, "--no-pager", "-R", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _write_stub_temporal(path: Path, inspect_doc: Mapping[str, object]) -> None:
    payload = json.dumps(inspect_doc)
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"DOC = {payload!r}\n"
        "args = sys.argv[1:]\n"
        "if 'verify' in args:\n"
        "    print(json.dumps({'verified': True, 'workflow_store': 'sqlite', 'missions': 1}))\n"
        "    sys.exit(0)\n"
        "if 'inspect' in args:\n"
        "    print(DOC)\n"
        "    sys.exit(0)\n"
        "if 'history' in args:\n"
        "    print(json.dumps({'events': []}))\n"
        "    sys.exit(0)\n"
        "if 'replay' in args:\n"
        "    print(json.dumps({'replay': 'passed'}))\n"
        "    sys.exit(0)\n"
        "sys.exit(2)\n",
        encoding="utf-8",
    )
    path.chmod(stat.S_IRWXU)


class ProcessEnforcementTests(unittest.TestCase):
    def _setup_instance(self, root: Path) -> tuple[Path, Path, Path, Path]:
        instance = root / "automata"
        repos = instance / "repos"
        runs = instance / "runs"
        work = instance / "work"
        cache = instance / "cache"
        agents_dir = instance / "agents"
        tools_bin = instance / "tools" / "bin"
        for d in (repos, runs, work, cache, agents_dir, tools_bin):
            d.mkdir(parents=True)
        os.chmod(runs, 0o700)

        canonical = repos / "demo"
        canonical.mkdir()
        subprocess.run(
            [JJ_BIN, "--no-pager", "git", "init", "--colocate", str(canonical)],
            capture_output=True,
            text=True,
            check=True,
        )
        (canonical / "a.txt").write_text("base\n", encoding="utf-8")
        _jj(canonical, "describe", "-m", "base")
        _jj(canonical, "bookmark", "set", "main", "-r", "@")
        _jj(canonical, "new", "main")

        manifest = instance / "oss.json"
        manifest.write_text(
            json.dumps(
                {
                    "schema": "automata.manifest/v1",
                    "repos_root": str(repos),
                    "repos": [
                        {
                            "name": "demo",
                            "boundary": "oss",
                            "group": "spec",
                            "default_bookmark": "main",
                            "transport": "https",
                            "url": "https://example.invalid/demo.git",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        cfg = instance / "automata.json"
        cfg.write_text(
            json.dumps(
                {
                    "schema": "automata.config/v1",
                    "repos_root": "repos",
                    "runs_dir": "runs",
                    "work_dir": "work",
                    "cache_dir": "cache",
                    "agents_dir": "agents",
                    "allowed_boundaries": ["oss"],
                }
            ),
            encoding="utf-8",
        )
        return instance, cfg, manifest, canonical

    def _run_cli(
        self, cfg: Path, manifest: Path, args: list[str]
    ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "HOME": str(cfg.parent)}
        env.pop("AUTOMATA_TEMPORAL_BIN", None)
        return subprocess.run(
            [
                sys.executable,
                str(CLI),
                "--config",
                str(cfg),
                "--manifest",
                str(manifest),
                *args,
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _write_receipt(
        self, runs: Path, run_id: str, scope: str, agent: str, digest: str
    ) -> None:
        rdir = runs / run_id
        rdir.mkdir(parents=True)
        (rdir / "receipt.json").write_text(
            json.dumps(
                {
                    "schema": "automata.delegation/v1",
                    "run_id": run_id,
                    "scope": scope,
                    "worker": agent,
                    "agent_digest": digest,
                    "verdict": "ok",
                    "ok": True,
                    "timed_out": False,
                    "exit_code": 0,
                }
            ),
            encoding="utf-8",
        )

    def test_durable_acceptance_gate_and_retire_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            runs = instance / "runs"
            state_dir = runs / "durable" / "m-demo"
            state_dir.mkdir(parents=True)
            os.chmod(state_dir, 0o700)

            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            wt = instance / "work" / "m-demo"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt))
            (wt / "a.txt").write_text("feature\n", encoding="utf-8")
            _jj(wt, "describe", "-m", "feature")
            cand_rev = _jj(wt, "log", "--no-graph", "-r", "@", "-T", "commit_id")

            # Retiring unlanded worktree must fail closed.
            ref = self._run_cli(
                cfg,
                manifest,
                ["workflow", "retire", "--repo", "demo", "--worktree", str(wt)],
            )
            self.assertNotEqual(ref.returncode, 0)
            self.assertTrue(wt.exists())

            run_id = "20261229T000000Z-builder-abcdef"
            self._write_receipt(
                runs, run_id, "durable-m-demo-author-a1", "builder", "a" * 64
            )
            inspect_doc = {
                "mission_id": "m-demo",
                "sha256": "b" * 64,
                "repo": "demo",
                "base_commit": base_rev,
                "spec_steps": [
                    {
                        "id": "author",
                        "agent": "builder",
                        "sandbox": "workspace-write",
                        "workdir": str(wt),
                        "has_verifier": True,
                    }
                ],
                "steps": [
                    {
                        "step_id": "author",
                        "agent": "builder",
                        "state": "accepted",
                        "attempt": 1,
                        "scope": "durable-m-demo-author-a1",
                        "automata_run_id": run_id,
                        "agent_digest": "a" * 64,
                        "verify_passed": True,
                        "verified_conflicts": False,
                        "verified_commit_id": cand_rev,
                    }
                ],
            }
            temporal_bin = instance / "tools" / "bin" / "automata-temporal"
            _write_stub_temporal(temporal_bin, inspect_doc)

            # Tampered candidate hash must be refused.
            with self.assertRaises(ValueError):
                acceptance.authorize_durable(
                    state_dir, "m-demo", temporal_bin, runs, "demo", base_rev, "0" * 40
                )

            # Missing durable flags on land --apply must be refused.
            _jj(wt, "bookmark", "set", "cand", "-r", cand_rev)
            _jj(wt, "git", "push", "--bookmark", "cand")
            bad_land = self._run_cli(
                cfg, manifest, ["land", "--apply", "demo", cand_rev]
            )
            self.assertEqual(bad_land.returncode, 1)

            # Valid durable proof promotes cleanly and then allows safe retirement.
            good_land = self._run_cli(
                cfg,
                manifest,
                [
                    "land",
                    "--apply",
                    "--durable-state",
                    str(state_dir),
                    "--mission",
                    "m-demo",
                    "demo",
                    cand_rev,
                ],
            )
            self.assertEqual(good_land.returncode, 0, good_land.stderr)
            self.assertTrue(json.loads(good_land.stdout)["landed"])
            _jj(canonical, "bookmark", "delete", "cand")

            ok_retire = self._run_cli(
                cfg,
                manifest,
                ["workflow", "retire", "--repo", "demo", "--worktree", str(wt)],
            )
            self.assertEqual(ok_retire.returncode, 0, ok_retire.stderr)
            self.assertFalse(wt.exists())

    def test_workflow_prepare_catalog_shared_venv_and_promote_retire(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            # Pre-warmed canonical .venv (ignored) must be reused without invoking uv sync.
            (canonical / ".gitignore").write_text(".venv/\n", encoding="utf-8")
            (canonical / "pyproject.toml").write_text(
                "[project]\nname='demo'\n", encoding="utf-8"
            )
            (canonical / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            _jj(canonical, "describe", "-m", "add pyproject")
            _jj(canonical, "bookmark", "set", "main", "-r", "@")
            _jj(canonical, "new", "main")
            (canonical / ".venv").mkdir()
            catalog = instance / "catalog.json"
            catalog.write_text(
                json.dumps(
                    {
                        "defaults": {
                            "scout_agent": "rev",
                            "author_agent": "mod",
                            "audit_agent": "rev",
                        },
                        "tasks": [
                            {
                                "id": "vig-999",
                                "title": "Catalog smoke",
                                "spec": "models.demo.smoke:Smoke",
                                "test": "model_tests/test_smoke.py",
                                "counterexample": "unsafe transition accepted",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            prep = self._run_cli(
                cfg,
                manifest,
                [
                    "workflow",
                    "prepare",
                    "--repo",
                    "demo",
                    "--id",
                    "m-cat",
                    "--catalog",
                    str(catalog),
                    "--task-id",
                    "vig-999",
                    "--json",
                ],
            )
            self.assertEqual(prep.returncode, 0, prep.stderr)
            pdoc = json.loads(prep.stdout)
            self.assertEqual(pdoc["shared_venv"], str(canonical / ".venv"))
            spec_doc = json.loads(Path(pdoc["spec_path"]).read_text(encoding="utf-8"))
            self.assertEqual(
                [s["id"] for s in spec_doc["steps"]], ["scout", "author", "reaudit"]
            )
            self.assertIn("UV_PROJECT_ENVIRONMENT=", spec_doc["steps"][1]["prompt"])

            wt = Path(pdoc["workdir"])
            (wt / "a.txt").write_text("promoted\n", encoding="utf-8")
            _jj(wt, "describe", "-m", "promoted")
            cand_rev = _jj(wt, "log", "--no-graph", "-r", "@", "-T", "commit_id")
            runs = instance / "runs"
            state_dir = Path(pdoc["state_dir"])
            state_dir.mkdir(parents=True)
            os.chmod(state_dir, 0o700)
            rid = "20261229T000001Z-mod-abcdef"
            self._write_receipt(runs, rid, "durable-m-cat-author-a1", "mod", "c" * 64)
            inspect_doc = {
                "mission_id": "m-cat",
                "sha256": "d" * 64,
                "repo": "demo",
                "base_commit": pdoc["base_commit"],
                "spec_steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "sandbox": "workspace-write",
                        "workdir": str(wt),
                        "has_verifier": True,
                    }
                ],
                "steps": [
                    {
                        "step_id": "author",
                        "agent": "mod",
                        "state": "accepted",
                        "attempt": 1,
                        "scope": "durable-m-cat-author-a1",
                        "automata_run_id": rid,
                        "agent_digest": "c" * 64,
                        "verify_passed": True,
                        "verified_conflicts": False,
                        "verified_commit_id": cand_rev,
                    }
                ],
            }
            _write_stub_temporal(
                instance / "tools" / "bin" / "automata-temporal", inspect_doc
            )
            prom = self._run_cli(
                cfg,
                manifest,
                [
                    "workflow",
                    "promote",
                    "--repo",
                    "demo",
                    "--state",
                    str(state_dir),
                    "--mission",
                    "m-cat",
                    "--retire",
                    "--json",
                ],
            )
            self.assertEqual(prom.returncode, 0, prom.stderr)
            prom_doc = json.loads(prom.stdout)
            self.assertTrue(prom_doc["landed"])
            self.assertTrue(prom_doc["retired"]["retired"])
            self.assertFalse(wt.exists())

    def test_workflow_cleanup_on_failure_and_gc(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            runs = instance / "runs"
            work = instance / "work"
            durable = runs / "durable"
            durable.mkdir(parents=True)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )

            # 1. Stub temporal returning status=failed on run, accepted on run --promote.
            temporal = instance / "tools" / "bin" / "automata-temporal"
            temporal.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "if 'run' in args:\n"
                "    spec = json.load(open(args[-1]))\n"
                "    if os.environ.get('STUB_OUTCOME') == 'fail':\n"
                "        print(json.dumps({'mission_id': spec['mission_id'], 'status': 'failed', 'steps': []}))\n"
                "        sys.exit(0)\n"
                "    print(json.dumps({'mission_id': spec['mission_id'], 'status': 'accepted', 'steps': json.loads(os.environ['STUB_STEPS'])}))\n"
                "    sys.exit(0)\n"
                "if 'verify' in args:\n"
                "    print(json.dumps({'verified': True, 'workflow_store': 'sqlite', 'missions': 1}))\n"
                "    sys.exit(0)\n"
                "if 'inspect' in args:\n"
                "    print(os.environ['STUB_INSPECT'])\n"
                "    sys.exit(0)\n"
                "if 'history' in args:\n"
                "    print(json.dumps({'events': []}))\n"
                "    sys.exit(0)\n"
                "if 'replay' in args:\n"
                "    print(json.dumps({'replay': 'passed'}))\n"
                "    sys.exit(0)\n"
                "sys.exit(2)\n",
                encoding="utf-8",
            )
            temporal.chmod(stat.S_IRWXU)

            # Failure path cleans up worktree by default.
            wt_fail = work / "fail-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_fail))
            (wt_fail / "a.txt").write_text("bad\n", encoding="utf-8")
            spec_fail = durable / "m-fail-spec.json"
            spec_fail.write_text(
                json.dumps(
                    {
                        "schema": "automata.durable/v1",
                        "mission_id": "m-fail",
                        "automata_bin": str(CLI),
                        "repo": "demo",
                        "base_commit": base_rev,
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "workdir": str(wt_fail),
                                "prompt": "implement change",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            st_fail = durable / "m-fail"
            st_fail.mkdir(mode=0o700)
            env_fail = {**os.environ, "HOME": str(cfg.parent), "STUB_OUTCOME": "fail"}
            env_fail.pop("AUTOMATA_TEMPORAL_BIN", None)
            r_fail = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--config",
                    str(cfg),
                    "--manifest",
                    str(manifest),
                    "workflow",
                    "run",
                    "--state",
                    str(st_fail),
                    "--spec",
                    str(spec_fail),
                    "--json",
                ],
                env=env_fail,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_fail.returncode, 1)
            self.assertFalse(wt_fail.exists())
            self.assertTrue(json.loads(r_fail.stdout)["failure_cleanup"]["cleaned"])
            self.assertTrue(st_fail.exists())

            # --keep-worktree opts out of failure cleanup.
            wt_keep = work / "keep-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_keep))
            spec_keep = durable / "m-keep-spec.json"
            spec_keep.write_text(
                json.dumps(
                    {
                        "schema": "automata.durable/v1",
                        "mission_id": "m-keep",
                        "automata_bin": str(CLI),
                        "repo": "demo",
                        "base_commit": base_rev,
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "workdir": str(wt_keep),
                                "prompt": "implement change",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            r_keep = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--config",
                    str(cfg),
                    "--manifest",
                    str(manifest),
                    "workflow",
                    "run",
                    "--state",
                    str(st_fail),
                    "--spec",
                    str(spec_keep),
                    "--keep-worktree",
                    "--json",
                ],
                env=env_fail,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_keep.returncode, 1)
            self.assertTrue(wt_keep.exists())

            # workflow run --promote lands, retires worktree, and leaves zero *-history.json files.
            wt_ok = work / "ok-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_ok))
            (wt_ok / "a.txt").write_text("good\n", encoding="utf-8")
            _jj(wt_ok, "describe", "-m", "good")
            cand_rev = _jj(wt_ok, "log", "--no-graph", "-r", "@", "-T", "commit_id")
            rid = "20261229T000002Z-mod-abcdef"
            self._write_receipt(runs, rid, "durable-m-ok-author-a1", "mod", "e" * 64)
            steps = [
                {
                    "step_id": "author",
                    "agent": "mod",
                    "state": "accepted",
                    "attempt": 1,
                    "scope": "durable-m-ok-author-a1",
                    "automata_run_id": rid,
                    "agent_digest": "e" * 64,
                    "verify_passed": True,
                    "verified_conflicts": False,
                    "verified_commit_id": cand_rev,
                }
            ]
            ins = {
                "mission_id": "m-ok",
                "sha256": "f" * 64,
                "repo": "demo",
                "base_commit": base_rev,
                "spec_steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(wt_ok),
                        "has_verifier": True,
                    }
                ],
                "steps": steps,
            }
            spec_ok = durable / "m-ok-spec.json"
            spec_ok.write_text(
                json.dumps(
                    {
                        "schema": "automata.durable/v1",
                        "mission_id": "m-ok",
                        "automata_bin": str(CLI),
                        "repo": "demo",
                        "base_commit": base_rev,
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "workdir": str(wt_ok),
                                "prompt": "implement change",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            st_ok = durable / "m-ok"
            st_ok.mkdir(mode=0o700)
            env_ok = {
                **os.environ,
                "HOME": str(cfg.parent),
                "STUB_OUTCOME": "ok",
                "STUB_STEPS": json.dumps(steps),
                "STUB_INSPECT": json.dumps(ins),
            }
            env_ok.pop("AUTOMATA_TEMPORAL_BIN", None)
            r_ok = subprocess.run(
                [
                    sys.executable,
                    str(CLI),
                    "--config",
                    str(cfg),
                    "--manifest",
                    str(manifest),
                    "workflow",
                    "run",
                    "--state",
                    str(st_ok),
                    "--spec",
                    str(spec_ok),
                    "--promote",
                    "--json",
                ],
                env=env_ok,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
            self.assertFalse(wt_ok.exists())
            self.assertTrue(json.loads(r_ok.stdout)["promoted"]["landed"])
            self.assertEqual(list(durable.glob("*-history.json")), [])

            # workflow gc removes explicitly landed worktree + stray history JSON while sparing unlanded worktree.
            wt_landed = work / "landed-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_landed))
            (wt_landed / ".jj" / "automata-checkout.json").write_text(
                json.dumps(
                    {
                        "schema": "automata.checkout/v1",
                        "repo": "demo",
                        "branch": "main",
                        "mission_id": "m-landed",
                        "base_commit": base_rev,
                        "state": "landed",
                        "landed_commit": base_rev,
                    }
                ),
                encoding="utf-8",
            )
            wt_unlanded = work / "unlanded-wt"
            _jj(
                canonical,
                "git",
                "clone",
                "--colocate",
                str(canonical),
                str(wt_unlanded),
            )
            (wt_unlanded / "a.txt").write_text("wip\n", encoding="utf-8")
            _jj(wt_unlanded, "describe", "-m", "wip")
            stray = durable / "stray-history.json"
            stray.write_text("{}", encoding="utf-8")
            gc_res = self._run_cli(
                cfg, manifest, ["workflow", "gc", "--apply", "--json"]
            )
            self.assertEqual(gc_res.returncode, 0, gc_res.stderr)
            gdoc = json.loads(gc_res.stdout)
            self.assertIn(str(wt_landed), gdoc["landed_worktrees"])
            self.assertIn(str(stray), gdoc["temp_histories"])
            self.assertFalse(wt_landed.exists())
            self.assertFalse(stray.exists())
            self.assertTrue(wt_unlanded.exists())

    def test_enforce_detects_dirty_repo_and_passes_when_clean(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            # Minimal host jj config inside fake HOME.
            jj_cfg = instance / ".config" / "jj"
            jj_cfg.mkdir(parents=True)
            (jj_cfg / "config.toml").write_text(
                '[user]\nname = "test"\nemail = "test@example.invalid"\n[git]\ncolocate = true\n',
                encoding="utf-8",
            )
            temporal_bin = instance / "tools" / "bin" / "automata-temporal"
            _write_stub_temporal(temporal_bin, {})

            ok_res = self._run_cli(
                cfg, manifest, ["enforce", "--repo", "demo", "--json"]
            )
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout)
            self.assertTrue(json.loads(ok_res.stdout)["ok"])

            # Dirty canonical checkout must fail enforce.
            (canonical / "dirty.txt").write_text("oops\n", encoding="utf-8")
            bad_res = self._run_cli(
                cfg, manifest, ["enforce", "--repo", "demo", "--json"]
            )
            self.assertEqual(bad_res.returncode, 1)
            report = json.loads(bad_res.stdout)
            self.assertFalse(report["ok"])
            checks = {c["check"]: c["ok"] for c in report["checks"]}
            self.assertFalse(checks["canonical_repos_clean"])

    def test_standalone_checkout_survives_moving_source_repo_and_zero_raw_git_calls(
        self,
    ) -> None:
        process_src = (
            Path(__file__).resolve().parents[1]
            / "scripts"
            / "automata_ops"
            / "process.py"
        )
        tree = ast.parse(process_src.read_text(encoding="utf-8"))
        raw_git_calls: list[int] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and node.args:
                first_arg = node.args[0]
                if isinstance(first_arg, ast.List) and first_arg.elts:
                    head = first_arg.elts[0]
                    if isinstance(head, ast.Constant) and head.value == "git":
                        raw_git_calls.append(node.lineno)
        self.assertEqual(raw_git_calls, [], f"raw git calls at lines {raw_git_calls}")

        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            tpl = instance / "tpl.json"
            tpl.write_text(
                json.dumps(
                    {
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "prompt": "edit in ${WORKDIR}",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            prep = self._run_cli(
                cfg,
                manifest,
                [
                    "workflow",
                    "prepare",
                    "--repo",
                    "demo",
                    "--id",
                    "m-standalone",
                    "--spec",
                    str(tpl),
                    "--json",
                ],
            )
            self.assertEqual(prep.returncode, 0, prep.stderr)
            wt = Path(json.loads(prep.stdout)["workdir"])
            marker = wt / ".jj" / "automata-checkout.json"
            self.assertTrue(marker.is_file())
            self.assertEqual(stat.S_IMODE(marker.stat().st_mode), 0o600)
            self.assertEqual(
                json.loads(marker.read_text(encoding="utf-8")),
                {
                    "schema": "automata.checkout/v1",
                    "repo": "demo",
                    "branch": "main",
                    "mission_id": "m-standalone",
                    "base_commit": base_rev,
                    "state": "active",
                },
            )
            moved = canonical.parent / "demo-moved"
            canonical.rename(moved)
            self.assertEqual(
                _jj(wt, "log", "--no-graph", "-r", "@-", "-T", "commit_id"),
                base_rev,
            )
            self.assertEqual((wt / "a.txt").read_text(encoding="utf-8"), "base\n")

    def test_gc_retirement_evidence_active_unmarked_landed_dirty_locked(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            runs = instance / "runs"
            work = instance / "work"
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            tpl = instance / "tpl.json"
            tpl.write_text(
                json.dumps(
                    {
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "prompt": "edit in ${WORKDIR}",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            # 1. Fresh active checkout created by prepare_workflow must be spared.
            prep_active = self._run_cli(
                cfg,
                manifest,
                [
                    "workflow",
                    "prepare",
                    "--repo",
                    "demo",
                    "--id",
                    "m-active",
                    "--spec",
                    str(tpl),
                    "--json",
                ],
            )
            self.assertEqual(prep_active.returncode, 0, prep_active.stderr)
            wt_active = Path(json.loads(prep_active.stdout)["workdir"])

            # 2. Unmarked ad-hoc clone must be spared with no-retirement-evidence.
            wt_adhoc = work / "adhoc-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_adhoc))

            # 3. Explicitly landed checkout (promoted without --retire) must be reaped.
            prep_land = self._run_cli(
                cfg,
                manifest,
                [
                    "workflow",
                    "prepare",
                    "--repo",
                    "demo",
                    "--id",
                    "m-land",
                    "--spec",
                    str(tpl),
                    "--json",
                ],
            )
            self.assertEqual(prep_land.returncode, 0, prep_land.stderr)
            pdoc = json.loads(prep_land.stdout)
            wt_land = Path(pdoc["workdir"])
            (wt_land / "a.txt").write_text("landed\n", encoding="utf-8")
            _jj(wt_land, "describe", "-m", "landed change")
            cand_rev = _jj(wt_land, "log", "--no-graph", "-r", "@", "-T", "commit_id")
            rid = "20261229T000003Z-mod-123456"
            self._write_receipt(runs, rid, "durable-m-land-author-a1", "mod", "d" * 64)
            state_dir = Path(pdoc["state_dir"])
            state_dir.mkdir(parents=True, mode=0o700)
            _write_stub_temporal(
                instance / "tools" / "bin" / "automata-temporal",
                {
                    "mission_id": "m-land",
                    "sha256": "a" * 64,
                    "repo": "demo",
                    "base_commit": base_rev,
                    "spec_steps": [
                        {
                            "id": "author",
                            "agent": "mod",
                            "sandbox": "workspace-write",
                            "workdir": str(wt_land),
                            "has_verifier": True,
                        }
                    ],
                    "steps": [
                        {
                            "step_id": "author",
                            "agent": "mod",
                            "state": "accepted",
                            "attempt": 1,
                            "scope": "durable-m-land-author-a1",
                            "automata_run_id": rid,
                            "agent_digest": "d" * 64,
                            "verify_passed": True,
                            "verified_conflicts": False,
                            "verified_commit_id": cand_rev,
                        }
                    ],
                },
            )
            prom = self._run_cli(
                cfg,
                manifest,
                [
                    "workflow",
                    "promote",
                    "--repo",
                    "demo",
                    "--state",
                    str(state_dir),
                    "--mission",
                    "m-land",
                    "--no-retire",
                    "--json",
                ],
            )
            self.assertEqual(prom.returncode, 0, prom.stderr)
            land_marker = json.loads(
                (wt_land / ".jj" / "automata-checkout.json").read_text(encoding="utf-8")
            )
            self.assertEqual(land_marker["state"], "landed")
            self.assertEqual(land_marker["landed_commit"], cand_rev)

            # 4. Dirty checkout (even with landed marker) must be spared.
            wt_dirty = work / "dirty-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_dirty))
            (wt_dirty / "a.txt").write_text("dirty-unlanded\n", encoding="utf-8")
            (wt_dirty / ".jj" / "automata-checkout.json").write_text(
                json.dumps(
                    {
                        "schema": "automata.checkout/v1",
                        "repo": "demo",
                        "branch": "main",
                        "mission_id": "m-dirty",
                        "base_commit": base_rev,
                        "state": "landed",
                        "landed_commit": cand_rev,
                    }
                ),
                encoding="utf-8",
            )

            # 5. Locked checkout (even with landed marker) must be spared.
            wt_locked = work / "locked-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_locked))
            (wt_locked / ".jj" / "automata-checkout.json").write_text(
                json.dumps(
                    {
                        "schema": "automata.checkout/v1",
                        "repo": "demo",
                        "branch": "main",
                        "mission_id": "m-locked",
                        "base_commit": base_rev,
                        "state": "landed",
                        "landed_commit": cand_rev,
                    }
                ),
                encoding="utf-8",
            )
            (wt_locked / ".jj" / "automata-land.lock").write_text("", encoding="utf-8")

            gc_res = self._run_cli(
                cfg, manifest, ["workflow", "gc", "--apply", "--json"]
            )
            self.assertEqual(gc_res.returncode, 0, gc_res.stderr)
            gdoc = json.loads(gc_res.stdout)
            self.assertEqual(gdoc["landed_worktrees"], [str(wt_land)])
            self.assertFalse(wt_land.exists())

            reasons = {
                item["path"]: item["reason"] for item in gdoc["skipped_unlanded"]
            }
            self.assertEqual(reasons[str(wt_active)], "active-checkout")
            self.assertEqual(reasons[str(wt_adhoc)], "no-retirement-evidence")
            self.assertTrue(reasons[str(wt_dirty)].startswith("unlanded:demo:"))
            self.assertEqual(reasons[str(wt_locked)], "land-lock")
            for spared in (wt_active, wt_adhoc, wt_dirty, wt_locked):
                self.assertTrue(spared.exists())

    def test_invalid_spec_raises_schema_error_and_preserves_dirty_worktree(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, cfg, manifest, canonical = self._setup_instance(base)
            runs = instance / "runs"
            work = instance / "work"
            durable = runs / "durable"
            durable.mkdir(parents=True)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )

            sentinel = instance / "temporal-was-called"
            temporal = instance / "tools" / "bin" / "automata-temporal"
            temporal.write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                f"Path({str(sentinel)!r}).write_text('called')\n"
                "raise SystemExit(1)\n",
                encoding="utf-8",
            )
            temporal.chmod(stat.S_IRWXU)

            wt_dirty = work / "dirty-spec-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_dirty))
            dirty_file = wt_dirty / "dirty.txt"
            dirty_file.write_text("do not delete\n", encoding="utf-8")

            invalid_specs = [
                {
                    "schema": "automata.durable/v1",
                    "mission_id": "m-bad-top",
                    "automata_bin": str(CLI),
                    "repo": "demo",
                    "base_commit": base_rev,
                    "unexpected_top_key": True,
                    "steps": [
                        {
                            "id": "author",
                            "agent": "mod",
                            "workdir": str(wt_dirty),
                            "prompt": "work",
                        }
                    ],
                },
                {
                    "schema": "automata.durable/v1",
                    "mission_id": "m-bad-step",
                    "automata_bin": str(CLI),
                    "repo": "demo",
                    "base_commit": base_rev,
                    "steps": [
                        {
                            "id": "author",
                            "agent": "mod",
                            "workdir": str(wt_dirty),
                            "prompt": "work",
                            "unexpected_step_key": 123,
                        }
                    ],
                },
                {
                    "schema": "automata.durable/v1",
                    "mission_id": "m-missing-prompt",
                    "automata_bin": str(CLI),
                    "steps": [
                        {
                            "id": "author",
                            "agent": "mod",
                            "workdir": str(wt_dirty),
                        }
                    ],
                },
            ]

            state_dir = durable / "m-invalid"
            state_dir.mkdir(mode=0o700)
            for idx, bad_doc in enumerate(invalid_specs):
                spec_path = durable / f"bad-{idx}-spec.json"
                spec_path.write_text(json.dumps(bad_doc), encoding="utf-8")
                with self.assertRaises(protocol.SchemaError):
                    process.run_workflow(
                        jj_bin=JJ_BIN,
                        temporal_bin=temporal,
                        env=dict(os.environ),
                        repos_root=instance / "repos",
                        state_dir=state_dir,
                        spec_path=spec_path,
                        work_dir=work,
                        cleanup_on_failure=True,
                    )
                cli_res = self._run_cli(
                    cfg,
                    manifest,
                    [
                        "workflow",
                        "run",
                        "--state",
                        str(state_dir),
                        "--spec",
                        str(spec_path),
                        "--json",
                    ],
                )
                self.assertEqual(cli_res.returncode, 1)
                self.assertEqual(json.loads(cli_res.stderr)["error"], "invalid_schema")

            self.assertFalse(sentinel.exists())
            self.assertTrue(wt_dirty.exists())
            self.assertEqual(dirty_file.read_text(encoding="utf-8"), "do not delete\n")

    def test_oversized_unknown_and_cyclic_specs_rejected_without_deleting_dirty_worktree(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            runs = instance / "runs"
            work = instance / "work"
            durable = runs / "durable"
            durable.mkdir(parents=True)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )

            sentinel = instance / "temporal-was-called"
            temporal = instance / "tools" / "bin" / "automata-temporal"
            temporal.write_text(
                "#!/usr/bin/env python3\n"
                "from pathlib import Path\n"
                f"Path({str(sentinel)!r}).write_text('called')\n"
                "raise SystemExit(1)\n",
                encoding="utf-8",
            )
            temporal.chmod(stat.S_IRWXU)

            wt_dirty = work / "dirty-dag-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_dirty))
            dirty_file = wt_dirty / "dirty.txt"
            dirty_file.write_text("do not delete\n", encoding="utf-8")

            oversized_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-oversized",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(wt_dirty),
                        "prompt": "x" * (256 * 1024 + 1024),
                    }
                ],
            }
            unknown_dep_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-unknown-dep",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(wt_dirty),
                        "prompt": "work",
                        "depends": ["nonexistent"],
                    }
                ],
            }
            self_dep_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-self-dep",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(wt_dirty),
                        "prompt": "work",
                        "depends": ["author"],
                    }
                ],
            }
            cyclic_dep_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-cyclic-dep",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "step-a",
                        "agent": "mod",
                        "workdir": str(wt_dirty),
                        "prompt": "work a",
                        "depends": ["step-b"],
                    },
                    {
                        "id": "step-b",
                        "agent": "mod",
                        "workdir": str(wt_dirty),
                        "prompt": "work b",
                        "depends": ["step-a"],
                    },
                ],
            }

            with self.assertRaises(protocol.SchemaError):
                process._validate_mission_spec(oversized_doc)

            state_dir = durable / "m-invalid-dag"
            state_dir.mkdir(mode=0o700)
            for label, bad_doc in (
                ("oversized", oversized_doc),
                ("unknown", unknown_dep_doc),
                ("self", self_dep_doc),
                ("cyclic", cyclic_dep_doc),
            ):
                spec_path = durable / f"{label}-spec.json"
                spec_path.write_text(json.dumps(bad_doc), encoding="utf-8")
                with self.assertRaises(protocol.SchemaError) as ctx:
                    process.run_workflow(
                        jj_bin=JJ_BIN,
                        temporal_bin=temporal,
                        env=dict(os.environ),
                        repos_root=instance / "repos",
                        state_dir=state_dir,
                        spec_path=spec_path,
                        work_dir=work,
                        cleanup_on_failure=True,
                    )
                if label == "cyclic":
                    self.assertIn("cycle", str(ctx.exception))

            self.assertFalse(sentinel.exists())
            self.assertTrue(wt_dirty.exists())
            self.assertEqual(dirty_file.read_text(encoding="utf-8"), "do not delete\n")

    def test_gc_workspace_build_targets_spares_vcs_checkout_named_cargo_target(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            work = instance / "work"
            wt_target = work / "demo-cargo-target"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_target))
            keep_file = wt_target / "keep.txt"
            keep_file.write_text("keep\n", encoding="utf-8")

            result = process.gc_workspace(
                jj_bin=JJ_BIN,
                repos_root=instance / "repos",
                work_dir=work,
                runs_dir=instance / "runs",
                repos=[{"name": "demo", "default_bookmark": "main"}],
                apply=True,
                build_targets=True,
            )

            self.assertTrue(wt_target.exists())
            self.assertEqual(keep_file.read_text(encoding="utf-8"), "keep\n")
            self.assertNotIn(str(wt_target), result["build_targets"])
            reasons = {
                item["path"]: item["reason"] for item in result["skipped_unlanded"]
            }
            self.assertEqual(reasons[str(wt_target)], "no-retirement-evidence")

    def test_prepare_workflow_rejects_invalid_template_without_freezing_or_blocking_retry(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, _ = self._setup_instance(base)
            runs = instance / "runs"
            work = instance / "work"
            tmpl = base / "template.json"
            tmpl.write_text(
                json.dumps(
                    {
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "prompt": "work",
                                "depends": ["missing-step"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            with self.assertRaises(protocol.SchemaError):
                process.prepare_workflow(
                    jj_bin=JJ_BIN,
                    repos_root=instance / "repos",
                    work_dir=work,
                    runs_dir=runs,
                    automata_bin=CLI,
                    repo="demo",
                    branch="main",
                    mission_id="m-retry",
                    template_path=tmpl,
                )

            spec_path = runs / "durable" / "m-retry-spec.json"
            wt_path = work / "m-retry"
            self.assertFalse(spec_path.exists())
            self.assertFalse(wt_path.exists())

            tmpl.write_text(
                json.dumps(
                    {
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "prompt": "work",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            prepared = process.prepare_workflow(
                jj_bin=JJ_BIN,
                repos_root=instance / "repos",
                work_dir=work,
                runs_dir=runs,
                automata_bin=CLI,
                repo="demo",
                branch="main",
                mission_id="m-retry",
                template_path=tmpl,
            )
            self.assertEqual(prepared["mission_id"], "m-retry")
            self.assertTrue(spec_path.is_file())
            self.assertTrue((wt_path / ".jj").is_dir())

    def test_non_ascii_prompt_exceeding_encoded_spec_limit_rejected_cleanly(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            prompt = "é" * 140_000
            doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-nonascii",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(instance / "work" / "m-nonascii"),
                        "prompt": prompt,
                    }
                ],
            }
            with self.assertRaises(protocol.SchemaError):
                process._validate_mission_spec(doc)

            runs = instance / "runs"
            work = instance / "work"
            tmpl = base / "nonascii-template.json"
            tmpl.write_text(
                json.dumps(
                    {
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "prompt": prompt,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with self.assertRaises(protocol.SchemaError):
                process.prepare_workflow(
                    jj_bin=JJ_BIN,
                    repos_root=instance / "repos",
                    work_dir=work,
                    runs_dir=runs,
                    automata_bin=CLI,
                    repo="demo",
                    branch="main",
                    mission_id="m-nonascii",
                    template_path=tmpl,
                )

            self.assertFalse((runs / "durable" / "m-nonascii-spec.json").exists())
            self.assertFalse((work / "m-nonascii").exists())

    def test_duplicate_json_keys_rejected_in_run_and_prepare_without_cleanup(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            work = instance / "work"
            runs = instance / "runs"
            durable = runs / "durable"
            durable.mkdir(parents=True, mode=0o700)

            wt_dirty = work / "m-dup-dirty"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_dirty))
            dirty_file = wt_dirty / "dirty.txt"
            dirty_file.write_text("keep me\n", encoding="utf-8")

            top_dup_json = (
                "{"
                '"schema": "automata.durable/v1", '
                '"mission_id": "m-dup-top", '
                '"mission_id": "m-dup-top", '
                f'"automata_bin": {json.dumps(str(CLI))}, '
                '"repo": "demo", '
                f'"base_commit": {json.dumps(base_rev)}, '
                '"steps": [{"id": "s1", "agent": "mod", '
                f'"workdir": {json.dumps(str(wt_dirty))}, '
                '"prompt": "work"}]'
                "}"
            )
            nested_dup_json = (
                "{"
                '"schema": "automata.durable/v1", '
                '"mission_id": "m-dup-nested", '
                f'"automata_bin": {json.dumps(str(CLI))}, '
                '"repo": "demo", '
                f'"base_commit": {json.dumps(base_rev)}, '
                '"steps": [{"id": "s1", "agent": "mod", '
                f'"workdir": {json.dumps(str(wt_dirty))}, '
                '"prompt": "work", "prompt": "override"}]'
                "}"
            )

            state_dir = durable / "m-dup-state"
            state_dir.mkdir(mode=0o700)
            temporal = base / "fake-temporal"

            with mock.patch.object(
                process, "_fail_clean", wraps=process._fail_clean
            ) as fail_clean_mock:
                for label, payload in (
                    ("top", top_dup_json),
                    ("nested", nested_dup_json),
                ):
                    spec_path = durable / f"dup-{label}-spec.json"
                    spec_path.write_text(payload, encoding="utf-8")
                    with self.assertRaises(protocol.SchemaError) as ctx:
                        process.run_workflow(
                            jj_bin=JJ_BIN,
                            temporal_bin=temporal,
                            env=dict(os.environ),
                            repos_root=instance / "repos",
                            state_dir=state_dir,
                            spec_path=spec_path,
                            work_dir=work,
                            cleanup_on_failure=True,
                        )
                    self.assertIn("duplicate JSON key", str(ctx.exception))
                fail_clean_mock.assert_not_called()

            self.assertTrue(wt_dirty.exists())
            self.assertEqual(dirty_file.read_text(encoding="utf-8"), "keep me\n")

            dup_tmpl = base / "dup-template.json"
            dup_tmpl.write_text(
                '{"steps": [{"id": "s1", "agent": "mod", "prompt": "a", "prompt": "b"}]}',
                encoding="utf-8",
            )
            with self.assertRaises(protocol.SchemaError) as ctx:
                process.prepare_workflow(
                    jj_bin=JJ_BIN,
                    repos_root=instance / "repos",
                    work_dir=work,
                    runs_dir=runs,
                    automata_bin=CLI,
                    repo="demo",
                    branch="main",
                    mission_id="m-dup-tmpl",
                    template_path=dup_tmpl,
                )
            self.assertIn("duplicate JSON key", str(ctx.exception))
            self.assertFalse((durable / "m-dup-tmpl-spec.json").exists())
            self.assertFalse((work / "m-dup-tmpl").exists())

    def test_run_workflow_computes_dynamic_outer_timeout_for_long_multi_step_spec(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            durable = instance / "runs" / "durable"
            durable.mkdir(parents=True, mode=0o700)
            state_dir = durable / "m-long-timeout"
            state_dir.mkdir(mode=0o700)
            spec_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-long-timeout",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "step-1",
                        "agent": "mod",
                        "workdir": str(instance / "work" / "m-long-timeout"),
                        "prompt": "first step",
                        "timeout_seconds": 1200,
                    },
                    {
                        "id": "step-2",
                        "agent": "mod",
                        "workdir": str(instance / "work" / "m-long-timeout"),
                        "prompt": "second step",
                        "depends": ["step-1"],
                        "timeout_seconds": 1500,
                    },
                    {
                        "id": "step-3",
                        "agent": "mod",
                        "workdir": str(instance / "work" / "m-long-timeout"),
                        "prompt": "third step default timeout",
                        "depends": ["step-2"],
                    },
                ],
            }
            spec_path = durable / "m-long-timeout-spec.json"
            spec_path.write_text(
                json.dumps(spec_doc, indent=2) + "\n", encoding="utf-8"
            )

            step_timeouts = (1200, 1500, 600)
            expected_timeout = max(
                1800,
                sum(
                    step_timeout + 120 + max(step_timeout, 900) + 60
                    for step_timeout in step_timeouts
                )
                + 120,
            )
            self.assertGreater(expected_timeout, 1800)

            recorded_timeouts: list[int] = []

            def fake_run(
                argv: list[str],
                cwd: Path | None = None,
                env: dict[str, str] | None = None,
                timeout: int = 120,
            ) -> subprocess.CompletedProcess[str]:
                recorded_timeouts.append(timeout)
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="stopped")

            with mock.patch.object(process, "_run", side_effect=fake_run):
                rc, payload = process.run_workflow(
                    jj_bin=JJ_BIN,
                    temporal_bin=base / "fake-temporal",
                    env=dict(os.environ),
                    repos_root=instance / "repos",
                    state_dir=state_dir,
                    spec_path=spec_path,
                    work_dir=instance / "work",
                    cleanup_on_failure=False,
                )

            self.assertEqual(rc, 1)
            self.assertEqual(payload["error"], "stopped")
            self.assertEqual(recorded_timeouts, [expected_timeout])

    def test_validate_mission_spec_rejects_unhashable_sandbox_values(self) -> None:
        base_rev = "a" * 40
        for bad_sandbox in (["read-only"], {}):
            doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-bad-sandbox",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(CLI.parent),
                        "prompt": "work",
                        "sandbox": bad_sandbox,
                    }
                ],
            }
            with self.assertRaises(protocol.SchemaError):
                process._validate_mission_spec(doc)

    def test_lone_surrogate_rejected_in_prepare_and_run_without_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            work = instance / "work"
            runs = instance / "runs"
            durable = runs / "durable"
            durable.mkdir(parents=True, mode=0o700)

            tmpl = base / "surrogate-template.json"
            tmpl.write_text(
                json.dumps(
                    {
                        "steps": [
                            {
                                "id": "author",
                                "agent": "mod",
                                "prompt": "bad \ud800 surrogate",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(protocol.SchemaError):
                process.prepare_workflow(
                    jj_bin=JJ_BIN,
                    repos_root=instance / "repos",
                    work_dir=work,
                    runs_dir=runs,
                    automata_bin=CLI,
                    repo="demo",
                    branch="main",
                    mission_id="m-surrogate-prep",
                    template_path=tmpl,
                )
            self.assertFalse((durable / "m-surrogate-prep-spec.json").exists())
            self.assertFalse((work / "m-surrogate-prep").exists())

            wt_dirty = work / "m-surrogate-dirty"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_dirty))
            dirty_file = wt_dirty / "dirty.txt"
            dirty_file.write_text("keep me\n", encoding="utf-8")

            spec_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-surrogate-run",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(wt_dirty),
                        "prompt": "\ud800",
                    }
                ],
            }
            spec_path = durable / "m-surrogate-run-spec.json"
            spec_path.write_text(json.dumps(spec_doc) + "\n", encoding="utf-8")

            state_dir = durable / "m-surrogate-state"
            state_dir.mkdir(mode=0o700)

            with mock.patch.object(
                process, "_fail_clean", wraps=process._fail_clean
            ) as fail_clean_mock:
                with self.assertRaises(protocol.SchemaError):
                    process.run_workflow(
                        jj_bin=JJ_BIN,
                        temporal_bin=base / "fake-temporal",
                        env=dict(os.environ),
                        repos_root=instance / "repos",
                        state_dir=state_dir,
                        spec_path=spec_path,
                        work_dir=work,
                        cleanup_on_failure=True,
                    )
                fail_clean_mock.assert_not_called()

            self.assertTrue(wt_dirty.is_dir())
            self.assertEqual(dirty_file.read_text(encoding="utf-8"), "keep me\n")

    def test_run_workflow_accepts_compact_utf8_spec_under_limit_when_indented_exceeds(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            durable = instance / "runs" / "durable"
            durable.mkdir(parents=True, mode=0o700)
            state_dir = durable / "m-compact-utf8"
            state_dir.mkdir(mode=0o700)
            spec_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-compact-utf8",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "author",
                        "agent": "mod",
                        "workdir": str(instance / "work" / "m-compact-utf8"),
                        "prompt": "é" * 115_000,
                        "verify_argv": ["/usr/bin/true"] + ["x"] * 5000,
                    }
                ],
            }
            compact_bytes = json.dumps(
                spec_doc, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
            self.assertLessEqual(len(compact_bytes), process._MAX_SPEC_BYTES)
            self.assertGreater(
                len(process._encode_json_bytes(spec_doc)), process._MAX_SPEC_BYTES
            )
            spec_path = durable / "m-compact-utf8-spec.json"
            spec_path.write_bytes(compact_bytes)

            def fake_run(
                argv: list[str],
                cwd: Path | None = None,
                env: dict[str, str] | None = None,
                timeout: int = 120,
            ) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="stopped")

            with mock.patch.object(process, "_run", side_effect=fake_run) as run_mock:
                rc, payload = process.run_workflow(
                    jj_bin=JJ_BIN,
                    temporal_bin=base / "fake-temporal",
                    env=dict(os.environ),
                    repos_root=instance / "repos",
                    state_dir=state_dir,
                    spec_path=spec_path,
                    work_dir=instance / "work",
                    cleanup_on_failure=False,
                )

            self.assertEqual(rc, 1)
            self.assertEqual(payload["error"], "stopped")
            run_mock.assert_called_once()

    def test_catalog_spec_rejects_duplicate_json_keys(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            catalog_path = base / "catalog.json"
            catalog_path.write_text(
                '{"defaults": {}, "tasks": [{"id": "t1", "id": "t2", "title": "x"}]}',
                encoding="utf-8",
            )
            with self.assertRaises(protocol.SchemaError) as ctx:
                process._catalog_spec(
                    catalog_path, "t1", base / "work", base / "canonical"
                )
            self.assertIn("duplicate JSON key", str(ctx.exception))

    def test_run_workflow_uses_minimum_outer_timeout_for_single_short_step(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as raw:
            base = Path(raw).resolve()
            instance, _, _, canonical = self._setup_instance(base)
            base_rev = _jj(
                canonical, "log", "--no-graph", "-r", "main", "-T", "commit_id"
            )
            durable = instance / "runs" / "durable"
            durable.mkdir(parents=True, mode=0o700)
            state_dir = durable / "m-short-timeout"
            state_dir.mkdir(mode=0o700)
            spec_doc = {
                "schema": "automata.durable/v1",
                "mission_id": "m-short-timeout",
                "automata_bin": str(CLI),
                "repo": "demo",
                "base_commit": base_rev,
                "steps": [
                    {
                        "id": "step-1",
                        "agent": "mod",
                        "workdir": str(instance / "work" / "m-short-timeout"),
                        "prompt": "short step",
                        "timeout_seconds": 60,
                    }
                ],
            }
            spec_path = durable / "m-short-timeout-spec.json"
            spec_path.write_text(
                json.dumps(spec_doc, indent=2) + "\n", encoding="utf-8"
            )

            recorded_timeouts: list[int] = []

            def fake_run(
                argv: list[str],
                cwd: Path | None = None,
                env: dict[str, str] | None = None,
                timeout: int = 120,
            ) -> subprocess.CompletedProcess[str]:
                recorded_timeouts.append(timeout)
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="stopped")

            with mock.patch.object(process, "_run", side_effect=fake_run):
                rc, payload = process.run_workflow(
                    jj_bin=JJ_BIN,
                    temporal_bin=base / "fake-temporal",
                    env=dict(os.environ),
                    repos_root=instance / "repos",
                    state_dir=state_dir,
                    spec_path=spec_path,
                    work_dir=instance / "work",
                    cleanup_on_failure=False,
                )

            self.assertEqual(rc, 1)
            self.assertEqual(payload["error"], "stopped")
            self.assertEqual(recorded_timeouts, [1800])


if __name__ == "__main__":
    unittest.main()
