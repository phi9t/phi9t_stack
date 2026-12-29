"""Tests for codified Automata process enforcement, durable landing gate, and workflow lifecycle."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts" / "automata.py"
sys.path.insert(0, str(CLI.parent))
from automata_ops import acceptance  # noqa: E402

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


def _write_stub_temporal(path: Path, inspect_doc: dict[str, object]) -> None:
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
                        "repo": "demo",
                        "base_commit": base_rev,
                        "steps": [{"id": "author", "workdir": str(wt_fail)}],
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
                        "repo": "demo",
                        "base_commit": base_rev,
                        "steps": [{"id": "author", "workdir": str(wt_keep)}],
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
                        "repo": "demo",
                        "base_commit": base_rev,
                        "steps": [{"id": "author", "workdir": str(wt_ok)}],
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

            # workflow gc removes landed worktree + stray history JSON while sparing unlanded worktree.
            wt_landed = work / "landed-wt"
            _jj(canonical, "git", "clone", "--colocate", str(canonical), str(wt_landed))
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


if __name__ == "__main__":
    unittest.main()
