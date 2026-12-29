"""Codified Automata process enforcement, durable workflow lifecycle, and safe retirement."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import agents, protocol

_BANNED_EVERYWHERE = ("gemini-4-neon-xhigh", "claude-fable", "claude-opus")
_BANNED_EXACT = frozenset({"modelhub/gemini-4-neon", "modelhub/gemini-4-neon-sg"})
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_SAFE_BM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_NATIVE_TRANSPORT = getattr(agents, "NATIVE_CODEX", "")


def _run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        cwd=str(cwd) if cwd else None,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _jj(
    jj_bin: str, repo: Path, *args: str, timeout: int = 60
) -> subprocess.CompletedProcess[str]:
    return _run([jj_bin, "--no-pager", "-R", str(repo), *args], timeout=timeout)


def _jj_rev(jj_bin: str, repo: Path, rev: str) -> str | None:
    p = _jj(jj_bin, repo, "log", "--no-graph", "-r", rev, "-T", "commit_id")
    out = p.stdout.strip()
    return out if p.returncode == 0 and _HEX40.fullmatch(out) else None


def _jj_empty(jj_bin: str, repo: Path, rev: str) -> bool:
    p = _jj(jj_bin, repo, "log", "--no-graph", "-r", rev, "-T", "empty")
    return p.returncode == 0 and p.stdout.strip() == "true"


def _atomic_write_json(path: Path, data: object, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".tmp-{uuid.uuid4().hex}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _is_model_disallowed(model: str, backend: str) -> bool:
    low = model.lower()
    if model in _BANNED_EXACT or any(tok in low for tok in _BANNED_EVERYWHERE):
        return True
    return "astra" in low and backend != _NATIVE_TRANSPORT


def _find_hardcoded_agent_names(stack_root: Path, names: list[str]) -> list[str]:
    filtered = [n for n in sorted(names) if n and n != _NATIVE_TRANSPORT]
    if not filtered:
        return []
    pat = re.compile(
        r"\b(?:" + "|".join(re.escape(n) for n in filtered) + r")\b", re.IGNORECASE
    )
    hits: list[str] = []
    for sub in ("scripts", "durable/automata-temporal/src"):
        base = stack_root / sub
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if (
                not p.is_file()
                or p.suffix not in {".py", ".rs", ".sh", ""}
                or "__pycache__" in p.parts
            ):
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if pat.search(line):
                    hits.append(f"{p.relative_to(stack_root)}:{idx}")
                    if len(hits) >= 10:
                        return hits
    return hits


def _check_one_repo(jj_bin: str, repos_root: Path, entry: dict[str, Any]) -> str | None:
    name, branch = entry["name"], entry.get("default_bookmark", "main")
    repo_dir = repos_root / name
    if not repo_dir.is_dir():
        return None
    if not (repo_dir / ".jj").is_dir() or not (repo_dir / ".git").is_dir():
        return f"{name}:not-colocated"
    wt_dir = repo_dir / ".git" / "worktrees"
    if wt_dir.is_dir():
        try:
            extra = sum(1 for _ in os.scandir(wt_dir))
        except OSError:
            extra = 1
        if extra > 0:
            return f"{name}:linked-worktrees={extra + 1}"
    if not _SAFE_BM.fullmatch(branch) or ".." in branch:
        return f"{name}:invalid-bookmark"
    tpl = (
        f'separate(" ", commit_id, empty, conflict, '
        f'if(self.contained_in("{branch}"), "B", "-"), '
        f'if(self.contained_in("@-"), "P", "-"), '
        f'if(self.contained_in("@"), "W", "-")) ++ "\\n"'
    )
    p = _jj(
        jj_bin,
        repo_dir,
        "log",
        "--no-graph",
        "-r",
        f"{branch} | @- | @ | (::{branch} & conflicts())",
        "-T",
        tpl,
    )
    if p.returncode != 0:
        return f"{name}:jj-error"
    b_rev = p_rev = None
    wc_empty = False
    for line in p.stdout.splitlines():
        parts = line.split()
        if len(parts) != 6:
            continue
        cid, empty, conflict, is_b, is_p, is_w = parts
        if conflict == "true":
            return f"{name}:conflicts"
        if is_b == "B":
            b_rev = cid
        if is_p == "P":
            p_rev = cid
        if is_w == "W":
            wc_empty = empty == "true"
    if not b_rev or b_rev != p_rev or not wc_empty:
        return f"{name}:dirty-or-unsynced"
    return None


def enforce_checks(
    *,
    jj_bin: str,
    repos_root: Path,
    repos: list[dict[str, Any]],
    agents_dir: Path | None,
    phi9t_skills_root: Path,
    runs_dir: Path,
    temporal_bin: Path | None,
    host_jj_config: Path,
    parse_toml_fn: Any,
    stack_root: Path | None = None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Run fail-closed codified Automata convention checks (batched & parallel)."""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    present = [e for e in repos if (repos_root / e["name"]).is_dir()]
    with ThreadPoolExecutor(max_workers=16) as pool:
        dirty = [
            r
            for r in pool.map(lambda e: _check_one_repo(jj_bin, repos_root, e), present)
            if r
        ]
    add(
        "canonical_repos_clean",
        not dirty,
        f"{len(present)} checked, all clean" if not dirty else ", ".join(dirty),
    )

    loaded_names: list[str] = []
    if agents_dir is not None and agents_dir.is_dir():
        try:
            profiles = agents.load_profiles(
                agents_dir, phi9t_skills_root=phi9t_skills_root
            )
            backends = agents.load_backends(agents_dir)
            loaded_names = sorted(set(profiles) | set(backends))
            issues = [
                f"{pn}:ambient-skills-enabled"
                for pn, pf in sorted(profiles.items())
                if not pf.hermetic.disable_ambient_skills
            ]
            for pn, pf in sorted(profiles.items()):
                issues.extend(
                    f"{pn}:disallowed-model:{m}"
                    for m in pf.allowed_models
                    if _is_model_disallowed(m, pf.backend_name)
                )
            add(
                "agents_policy",
                not issues,
                f"{len(profiles)} agents valid, ambient disabled, policy clean"
                if not issues
                else ", ".join(issues),
            )
        except protocol.ProtocolError as exc:
            add("agents_policy", False, f"{exc.field}: {exc.message}")
    else:
        add("agents_policy", True, "no agents/ directory configured")

    if stack_root is not None and stack_root.is_dir() and loaded_names:
        hits = _find_hardcoded_agent_names(stack_root, loaded_names)
        add(
            "stack_agent_agnostic",
            not hits,
            "zero hardcoded agent/backend names"
            if not hits
            else f"found: {', '.join(hits)}",
        )
    else:
        add("stack_agent_agnostic", True, "skipped (no stack root or agents)")

    if temporal_bin is not None and temporal_bin.is_file():
        droot = runs_dir / "durable"
        stores = (
            [
                c
                for c in sorted(droot.iterdir())
                if c.is_dir() and (c / "controller.json").is_file()
            ]
            if droot.is_dir()
            else []
        )

        def _ver(c: Path) -> str | None:
            return (
                None
                if _run(
                    [str(temporal_bin), "--state", str(c), "verify"], timeout=30
                ).returncode
                == 0
                else c.name
            )

        with ThreadPoolExecutor(max_workers=16) as pool:
            bad = [b for b in pool.map(_ver, stores) if b]
        add(
            "durable_engine_ready",
            not bad,
            f"binary={temporal_bin} stores_verified={len(stores)}"
            if not bad
            else f"corrupt stores: {', '.join(bad)}",
        )
    else:
        add("durable_engine_ready", False, "automata-temporal binary unavailable")

    vig_dir = repos_root / "vignette"
    if vig_dir.is_dir():
        bad_init = [
            str(p.relative_to(vig_dir))
            for sub in ("models", "model_tests")
            if (vig_dir / sub).is_dir()
            for p in sorted((vig_dir / sub).rglob("__init__.py"))
        ]
        add(
            "pep420_hygiene",
            not bad_init,
            "zero __init__.py under vignette models/ and model_tests/"
            if not bad_init
            else f"found: {', '.join(bad_init)}",
        )
    else:
        add("pep420_hygiene", True, "vignette not cloned")

    if host_jj_config.is_file():
        parsed = parse_toml_fn(host_jj_config)
        user, git_cfg = parsed.get("user", {}), parsed.get("git", {})
        ok = (
            bool(user.get("name"))
            and bool(user.get("email"))
            and git_cfg.get("colocate") is True
        )
        add(
            "jj_host_config",
            ok,
            f"user={user.get('name')} email={user.get('email')} colocate={git_cfg.get('colocate')}",
        )
    else:
        add("jj_host_config", False, f"missing {host_jj_config}")
    return all(c["ok"] for c in checks), checks


def _subst(obj: Any, workdir: str) -> Any:
    if isinstance(obj, str):
        return obj.replace("__WORKDIR__", workdir)
    if isinstance(obj, list):
        return [_subst(x, workdir) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst(v, workdir) for k, v in obj.items()}
    return obj


def _synthesize_catalog_spec(
    catalog_path: Path, task_id: str, workdir: Path, canonical: Path
) -> dict[str, Any]:
    cat = json.loads(catalog_path.read_text(encoding="utf-8"))
    key = task_id.lower()
    entry = next(
        (t for t in cat.get("tasks", []) if t.get("id", "").lower() == key), None
    )
    if entry is None:
        raise protocol.ConformanceError(
            "catalog", f"task {task_id} not found in {catalog_path}"
        )
    d = cat.get("defaults", {})
    scout_agent, author_agent, audit_agent = (
        d.get("scout_agent", ""),
        d.get("author_agent", ""),
        d.get("audit_agent", ""),
    )
    tid, title, spec, test, ce = (
        entry["id"].upper(),
        entry["title"],
        entry["spec"],
        entry["test"],
        entry["counterexample"],
    )
    mod_path = spec.split(":")[0].replace(".", "/") + ".py"
    ref_line = (
        f"local ref: {entry['ref']}"
        if entry.get("ref")
        else "no local ref (symbolic contract)"
    )
    venv_env = (
        f"UV_PROJECT_ENVIRONMENT={canonical / '.venv'}"
        if (canonical / ".venv").is_dir()
        else ""
    )
    verify_argv = [str(workdir / "vig"), "--spec", spec, "verify", "--termination"]
    return {
        "wait_on_block": False,
        "steps": [
            {
                "id": "scout",
                "agent": scout_agent,
                "depends": [],
                "workdir": str(workdir),
                "sandbox": "read-only",
                "timeout_seconds": d.get("scout_timeout", 240),
                "verify_argv": [],
                "prompt": f"Read-only scout for {tid} ({title}) in {workdir}. Read MODELING.md, AGENTS.md, OSS_DOGFOODING.md ({tid}); {ref_line}. Identify smallest finite domains, state vars, guards, and counterexample ({ce}). Do not edit files.",
            },
            {
                "id": "author",
                "agent": author_agent,
                "depends": ["scout"],
                "workdir": str(workdir),
                "sandbox": "workspace-write",
                "timeout_seconds": d.get("author_timeout", 600),
                "verify_argv": verify_argv,
                "prompt": f"Implement {tid} ({title}) in {workdir} ({ref_line}). PEP 420 strictly: NEVER add __init__.py! Create `{mod_path}` for `{spec}` capturing counterexample: {ce}. Include explicit `require(...)` guards, honest `@invariant` checks, reachable `@cover` witnesses matching names, `@terminal` closed states, no dead branches. Create `{test}` testing refusals, accepted traces, and `verify(ir, termination=True)`. Update TASK.org with counts, digest, and unmodeled limits. Verify with: `{venv_env} ./vig --spec {spec} verify --termination`, `{venv_env} uv run --offline --frozen python -m unittest {test} -v`, `ruff format --check` / `ruff check` / `ty check` on the two new files. Do not touch repos/ or mutate git.",
            },
            {
                "id": "reaudit",
                "agent": audit_agent,
                "depends": ["author"],
                "workdir": str(workdir),
                "sandbox": "read-only",
                "timeout_seconds": d.get("audit_timeout", 240),
                "verify_argv": [],
                "prompt": f"Read-only adversarial audit of {tid} ({title}) in {workdir}. Inspect `{mod_path}`, `{test}`, and {tid} in TASK.org. Check vacuous invariants, weak guards, dead branches, cover semantics, unconditional refusal hatches, counterexample test ({ce}), PEP 420 (no __init__.py), and honest unmodeled limits. Return prioritized findings (critical/major/minor) with path:line. Do not edit files.",
            },
        ],
    }


def prepare_workflow(
    *,
    jj_bin: str,
    repos_root: Path,
    work_dir: Path,
    runs_dir: Path,
    automata_bin: Path,
    repo: str,
    branch: str,
    mission_id: str,
    template_path: Path | None = None,
    catalog_path: Path | None = None,
    task_id: str | None = None,
    worktree_name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Prepare an isolated colocated worktree and commit-bound durable mission spec."""
    if not _SAFE_ID.fullmatch(mission_id):
        raise protocol.SchemaError("id", "invalid mission_id")
    if bool(template_path) == bool(catalog_path):
        raise protocol.SchemaError("spec", "specify exactly one of --spec or --catalog")
    canonical = (repos_root / repo).resolve()
    if not (canonical / ".jj").is_dir():
        raise protocol.ConformanceError("repo", f"canonical repo missing: {repo}")
    base_commit = _jj_rev(jj_bin, canonical, branch)
    if (
        not base_commit
        or base_commit != _jj_rev(jj_bin, canonical, "@-")
        or not _jj_empty(jj_bin, canonical, "@")
    ):
        raise protocol.ConformanceError(
            "repo", f"canonical {repo} must be clean and match {branch}"
        )

    wt_name = worktree_name or mission_id
    if not _SAFE_ID.fullmatch(wt_name):
        raise protocol.SchemaError("worktree", "invalid worktree name")
    workdir = work_dir.resolve() / wt_name
    if workdir.is_symlink():
        raise protocol.ContainmentError("worktree", "worktree path is a symlink")
    if not workdir.exists():
        if (
            _jj(
                jj_bin,
                canonical,
                "git",
                "clone",
                "--colocate",
                str(canonical),
                str(workdir),
            ).returncode
            != 0
        ):
            raise RuntimeError(f"jj git clone failed for {workdir}")
        # Share canonical .venv when pre-warmed (0ms setup); fall back to offline sync otherwise.
        if (
            not (canonical / ".venv").is_dir()
            and (workdir / "pyproject.toml").is_file()
            and (workdir / "uv.lock").is_file()
        ):
            uv_bin = shutil.which("uv")
            if (
                uv_bin
                and _run(
                    [uv_bin, "sync", "--managed-python", "--offline", "--frozen"],
                    cwd=workdir,
                    timeout=180,
                ).returncode
                != 0
            ):
                raise RuntimeError("uv sync failed")
        _jj(
            jj_bin,
            workdir,
            "describe",
            "-m",
            description or f"{mission_id}: durable Automata workflow",
        )
    elif not (workdir / ".jj").is_dir():
        raise protocol.ConformanceError(
            "worktree", f"existing path is not a jj checkout: {workdir}"
        )

    if catalog_path is not None:
        raw = _synthesize_catalog_spec(
            catalog_path, task_id or mission_id, workdir, canonical
        )
    else:
        assert template_path is not None
        raw = _subst(
            json.loads(template_path.read_text(encoding="utf-8")), str(workdir)
        )
    if not isinstance(raw, dict):
        raise protocol.SchemaError("spec", "expected JSON object template")
    raw.update(
        {
            "schema": "automata.durable/v1",
            "mission_id": mission_id,
            "automata_bin": str(automata_bin),
            "repo": repo,
            "base_commit": base_commit,
        }
    )
    for step in raw.get("steps", []):
        if isinstance(step, dict) and not step.get("workdir"):
            step["workdir"] = str(workdir)
    spec_path = runs_dir / "durable" / f"{mission_id}-spec.json"
    _atomic_write_json(spec_path, raw, mode=0o600)
    return {
        "schema": "automata.workflow.prepare/v1",
        "mission_id": mission_id,
        "repo": repo,
        "base_commit": base_commit,
        "workdir": str(workdir),
        "state_dir": str(runs_dir / "durable" / mission_id),
        "spec_path": str(spec_path),
        "shared_venv": str(canonical / ".venv")
        if (canonical / ".venv").is_dir()
        else None,
    }


def _run_temporal(
    temporal_bin: Path, env: dict[str, str], argv: list[str], timeout: int = 1800
) -> subprocess.CompletedProcess[str]:
    return _run([str(temporal_bin), *argv], env=env, timeout=timeout)


def _export_and_replay(
    temporal_bin: Path,
    env: dict[str, str],
    state_dir: Path,
    mission_id: str,
    hist_path: Path,
    *,
    keep_file: bool = False,
) -> None:
    h = _run_temporal(
        temporal_bin, env, ["--state", str(state_dir), "history", mission_id], 60
    )
    if h.returncode != 0:
        raise protocol.ConformanceError(
            "durable", f"history failed: {h.stderr.strip()}"
        )
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    hist_path.write_text(h.stdout, encoding="utf-8")
    os.chmod(hist_path, 0o600)
    try:
        r = _run_temporal(temporal_bin, env, ["replay", str(hist_path)], 60)
        if r.returncode != 0:
            raise protocol.ConformanceError(
                "durable", f"replay failed: {r.stderr.strip() or r.stdout.strip()}"
            )
    finally:
        if not keep_file and hist_path.exists():
            hist_path.unlink(missing_ok=True)


def _cleanup_ephemeral_workdir(work_dir: Path, repos_root: Path, target: Path) -> bool:
    if not target.is_absolute() or target.is_symlink() or not target.exists():
        return False
    work_root = work_dir.resolve(strict=True)
    repos_resolved = repos_root.resolve(strict=True)
    resolved = target.resolve(strict=True)
    if (
        resolved == work_root
        or not resolved.is_relative_to(work_root)
        or resolved.is_relative_to(repos_resolved)
    ):
        return False
    shutil.rmtree(resolved)
    return True


def _spec_workdir(spec_doc: dict[str, Any]) -> Path | None:
    for step in spec_doc.get("steps", []):
        if isinstance(step, dict) and isinstance(step.get("workdir"), str):
            p = Path(step["workdir"])
            if p.is_absolute():
                return p
    return None


def _cleanup_on_failure(
    *,
    jj_bin: str,
    work_dir: Path | None,
    repos_root: Path,
    workdir: Path | None,
    temp_hist: Path | None,
) -> dict[str, Any] | None:
    if temp_hist is not None and temp_hist.exists():
        temp_hist.unlink(missing_ok=True)
    if work_dir is None or not workdir or not workdir.exists():
        return None
    tip = _jj_rev(jj_bin, workdir, "@") if (workdir / ".jj").is_dir() else None
    diff_stat = ""
    if (workdir / ".jj").is_dir():
        dp = _jj(jj_bin, workdir, "diff", "--stat")
        if dp.returncode == 0:
            diff_stat = dp.stdout.strip()[:2048]
    removed = _cleanup_ephemeral_workdir(work_dir, repos_root, workdir)
    return {
        "cleaned": removed,
        "workdir": str(workdir),
        "tip_commit": tip,
        "diff_stat": diff_stat,
    }


def run_workflow(
    *,
    jj_bin: str = "jj",
    temporal_bin: Path,
    env: dict[str, str],
    repos_root: Path,
    state_dir: Path,
    spec_path: Path,
    replay_out: Path | None = None,
    work_dir: Path | None = None,
    cleanup_on_failure: bool = True,
    auto_promote: bool = False,
    promote_fn: Callable[[str], tuple[int, dict[str, Any]]] | None = None,
) -> tuple[int, dict[str, Any]]:
    spec_doc = json.loads(spec_path.read_text(encoding="utf-8"))
    mission_id = spec_doc["mission_id"]
    workdir = _spec_workdir(spec_doc)
    run_env = dict(env)
    if spec_doc.get("repo") and (repos_root / spec_doc["repo"] / ".venv").is_dir():
        run_env.setdefault(
            "UV_PROJECT_ENVIRONMENT",
            str((repos_root / spec_doc["repo"] / ".venv").resolve()),
        )
    hist_path = replay_out or state_dir.parent / f"{mission_id}-history.json"
    keep_hist = replay_out is not None
    try:
        proc = _run_temporal(
            temporal_bin, run_env, ["--state", str(state_dir), "run", str(spec_path)]
        )
        if proc.returncode != 0:
            payload: dict[str, Any] = {"error": (proc.stderr or proc.stdout).strip()}
            if cleanup_on_failure:
                payload["failure_cleanup"] = _cleanup_on_failure(
                    jj_bin=jj_bin,
                    work_dir=work_dir,
                    repos_root=repos_root,
                    workdir=workdir,
                    temp_hist=None if keep_hist else hist_path,
                )
            return proc.returncode or 1, payload
        receipt = json.loads(proc.stdout)
        if receipt.get("status") != "accepted":
            payload = dict(receipt)
            if cleanup_on_failure:
                payload["failure_cleanup"] = _cleanup_on_failure(
                    jj_bin=jj_bin,
                    work_dir=work_dir,
                    repos_root=repos_root,
                    workdir=workdir,
                    temp_hist=None if keep_hist else hist_path,
                )
            return 1, payload
        _export_and_replay(
            temporal_bin,
            run_env,
            state_dir,
            mission_id,
            hist_path,
            keep_file=keep_hist,
        )
        if (
            _run_temporal(
                temporal_bin, run_env, ["--state", str(state_dir), "verify"], 60
            ).returncode
            != 0
        ):
            raise protocol.ConformanceError("durable", "post-run store verify failed")
    except Exception:
        if cleanup_on_failure:
            _cleanup_on_failure(
                jj_bin=jj_bin,
                work_dir=work_dir,
                repos_root=repos_root,
                workdir=workdir,
                temp_hist=None if keep_hist else hist_path,
            )
        raise
    vc = next(
        (
            s.get("verified_commit_id")
            for s in receipt.get("steps", [])
            if s.get("verify_passed") is True and s.get("verified_commit_id")
        ),
        None,
    )
    out: dict[str, Any] = {
        "schema": "automata.workflow.run/v1",
        "mission_id": mission_id,
        "state_dir": str(state_dir),
        "history_file": str(hist_path) if keep_hist else None,
        "replay": "passed",
        "verified": True,
        "verified_commit_id": vc,
        "receipt": receipt,
    }
    if auto_promote and promote_fn is not None:
        prc, pres = promote_fn(mission_id)
        out["promoted"] = pres
        if prc != 0:
            return prc, out
    return 0, out


def promote_workflow(
    *,
    jj_bin: str,
    temporal_bin: Path,
    env: dict[str, str],
    repos_root: Path,
    work_dir: Path,
    repo: str,
    branch: str,
    state_dir: Path,
    mission_id: str,
    worktree: Path | None,
    retire: bool,
    land_fn: Callable[[str], int],
) -> tuple[int, dict[str, Any]]:
    canonical = repos_root.resolve() / repo
    if (
        _run_temporal(
            temporal_bin, env, ["--state", str(state_dir), "verify"], 60
        ).returncode
        != 0
    ):
        raise protocol.ConformanceError("durable", "durable verify failed")
    ins_p = _run_temporal(
        temporal_bin, env, ["--state", str(state_dir), "inspect", mission_id], 60
    )
    if ins_p.returncode != 0:
        raise protocol.ConformanceError(
            "durable", f"durable inspect failed: {ins_p.stderr.strip()}"
        )
    ins = json.loads(ins_p.stdout)
    vstep = next(
        (
            s
            for s in ins.get("steps", [])
            if s.get("state") == "accepted"
            and s.get("verify_passed") is True
            and s.get("verified_conflicts") is False
            and s.get("verified_commit_id")
        ),
        None,
    )
    if vstep is None:
        raise protocol.ConformanceError(
            "durable",
            "mission has no accepted conflict-free step with verified_commit_id",
        )
    target_rev = vstep["verified_commit_id"]
    spec_step = next(
        (s for s in ins.get("spec_steps", []) if s.get("id") == vstep["step_id"]), {}
    )
    wt_path = (worktree or Path(spec_step["workdir"])).resolve(strict=True)
    _export_and_replay(
        temporal_bin,
        env,
        state_dir,
        mission_id,
        state_dir.parent / f"{mission_id}-promote-history.json",
        keep_file=False,
    )
    temp_bm = f"candidate/durable-{uuid.uuid4().hex[:12]}"
    if (
        _jj(jj_bin, wt_path, "bookmark", "set", temp_bm, "-r", target_rev).returncode
        != 0
    ):
        raise RuntimeError("failed to create temp bookmark")
    try:
        if _jj(jj_bin, wt_path, "git", "push", "--bookmark", temp_bm).returncode != 0:
            raise RuntimeError("failed to push candidate to canonical")
        rc = land_fn(target_rev)
        if rc != 0:
            return rc, {"landed": False, "revision": target_rev}
    finally:
        _jj(jj_bin, wt_path, "bookmark", "delete", temp_bm)
        _jj(jj_bin, canonical, "bookmark", "delete", temp_bm)
    retired = (
        retire_worktree(
            jj_bin=jj_bin,
            repos_root=repos_root,
            work_dir=work_dir,
            repo=repo,
            branch=branch,
            worktree=wt_path,
            force_discard=False,
        )
        if retire
        else None
    )
    return 0, {
        "schema": "automata.workflow.promote/v1",
        "repo": repo,
        "mission_id": mission_id,
        "revision": target_rev,
        "replay": "passed",
        "landed": True,
        "retired": retired,
    }


def _match_canonical_repo(
    wt: Path, repos_root: Path, repos: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not (wt / ".git").exists():
        return None
    p = _run(["git", "-C", str(wt), "remote", "get-url", "origin"], timeout=15)
    if p.returncode != 0:
        return None
    origin = p.stdout.strip().rstrip("/")
    by_name = {e["name"]: e for e in repos}
    origin_path = Path(origin)
    if origin_path.is_absolute():
        try:
            resolved = origin_path.resolve()
        except OSError:
            resolved = origin_path
        if resolved.parent == repos_root.resolve() and resolved.name in by_name:
            return by_name[resolved.name]
    tail = origin.rsplit("/", 1)[-1].removesuffix(".git")
    return by_name.get(tail)


def gc_workspace(
    *,
    jj_bin: str,
    repos_root: Path,
    work_dir: Path,
    runs_dir: Path,
    repos: list[dict[str, Any]],
    apply: bool = False,
    build_targets: bool = False,
) -> dict[str, Any]:
    """Safely prune landed ephemeral worktrees, temp history JSONs, and optional build targets."""
    work_root = work_dir.resolve(strict=True)
    repos_resolved = repos_root.resolve(strict=True)
    landed_wts: list[str] = []
    skipped_unlanded: list[dict[str, str]] = []
    temp_histories: list[str] = []
    targets: list[str] = []

    for child in sorted(work_root.iterdir()):
        if child.is_symlink() or not child.is_dir():
            continue
        if child.name == "integration" or child.name.endswith(".worktrees"):
            continue
        if build_targets and child.name.endswith("-cargo-target"):
            active_rust = (
                _run(["pgrep", "-x", "cargo"]).returncode == 0
                or _run(["pgrep", "-x", "rustc"]).returncode == 0
            )
            if not active_rust:
                targets.append(str(child))
                if apply:
                    shutil.rmtree(child)
            continue
        if not (child / ".jj").is_dir():
            continue
        if (child / ".jj" / "automata-land.lock").exists():
            skipped_unlanded.append({"path": str(child), "reason": "land-lock"})
            continue
        entry = _match_canonical_repo(child, repos_resolved, repos)
        if entry is None:
            continue
        canonical = repos_resolved / entry["name"]
        if not (canonical / ".jj").is_dir():
            continue
        branch = entry.get("default_bookmark", "main")
        main_rev = _jj_rev(jj_bin, canonical, branch)
        tip_rev = _jj_rev(jj_bin, child, "@-" if _jj_empty(jj_bin, child, "@") else "@")
        if not main_rev or not tip_rev:
            skipped_unlanded.append({"path": str(child), "reason": "unresolved-rev"})
            continue
        anc = _jj(
            jj_bin,
            canonical,
            "log",
            "--no-graph",
            "-r",
            f"({tip_rev}) & ::({main_rev})",
            "-T",
            "commit_id",
        )
        if anc.returncode == 0 and tip_rev in anc.stdout.split():
            landed_wts.append(str(child))
            if apply:
                _cleanup_ephemeral_workdir(work_root, repos_resolved, child)
        else:
            skipped_unlanded.append(
                {
                    "path": str(child),
                    "reason": f"unlanded:{entry['name']}:{tip_rev[:12]}",
                }
            )

    durable_dir = runs_dir / "durable"
    if durable_dir.is_dir():
        for f in sorted(durable_dir.iterdir()):
            if f.is_file() and (
                f.name.endswith("-history.json")
                or f.name.endswith("-promote-history.json")
            ):
                temp_histories.append(str(f))
                if apply:
                    f.unlink(missing_ok=True)

    return {
        "schema": "automata.workflow.gc/v1",
        "applied": apply,
        "landed_worktrees": landed_wts,
        "temp_histories": temp_histories,
        "build_targets": targets,
        "skipped_unlanded": skipped_unlanded,
    }


def retire_worktree(
    *,
    jj_bin: str,
    repos_root: Path,
    work_dir: Path,
    repo: str,
    branch: str,
    worktree: Path,
    force_discard: bool = False,
) -> dict[str, Any]:
    """Safely remove an ephemeral worktree only after verifying landing."""
    if not worktree.is_absolute() or worktree.is_symlink():
        raise protocol.ContainmentError(
            "worktree", "worktree path must be absolute and non-symlink"
        )
    if not worktree.exists():
        raise protocol.ConformanceError(
            "worktree", f"worktree does not exist: {worktree}"
        )
    work_root, repos_resolved, resolved = (
        work_dir.resolve(strict=True),
        repos_root.resolve(strict=True),
        worktree.resolve(strict=True),
    )
    if (
        resolved == work_root
        or not resolved.is_relative_to(work_root)
        or resolved.is_relative_to(repos_resolved)
    ):
        raise protocol.ContainmentError(
            "worktree", "worktree must reside inside work/ and outside repos/"
        )
    canonical = repos_resolved / repo
    main_rev = _jj_rev(jj_bin, canonical, branch)
    tip_rev = _jj_rev(
        jj_bin, resolved, "@-" if _jj_empty(jj_bin, resolved, "@") else "@"
    )
    if not main_rev or not tip_rev:
        raise RuntimeError("cannot resolve canonical branch or worktree tip")
    anc = _jj(
        jj_bin,
        canonical,
        "log",
        "--no-graph",
        "-r",
        f"({tip_rev}) & ::({main_rev})",
        "-T",
        "commit_id",
    )
    landed = anc.returncode == 0 and tip_rev in anc.stdout.split()
    if not landed and not force_discard:
        raise protocol.ConformanceError(
            "worktree",
            f"unlanded commit {tip_rev[:12]} is not in {repo}:{branch} ({main_rev[:12]}); land first or pass --force-discard",
        )
    shutil.rmtree(resolved)
    return {
        "schema": "automata.workflow.retire/v1",
        "repo": repo,
        "worktree": str(resolved),
        "tip_commit": tip_rev,
        "landed": landed,
        "forced_discard": bool(not landed and force_discard),
        "retired": True,
    }
