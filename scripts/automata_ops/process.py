"""Codified Automata process enforcement, workflow lifecycle, and safe GC."""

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

_BANNED = ("gemini-4-neon-xhigh", "claude-fable", "claude-opus")
_BANNED_EXACT = frozenset({"modelhub/gemini-4-neon", "modelhub/gemini-4-neon-sg"})
_HEX40 = re.compile(r"^[0-9a-f]{40}$")
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_SAFE_BM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
_NATIVE = getattr(agents, "NATIVE_CODEX", "")


def _run(
    argv: list[str],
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


def _is_ancestor(jj_bin: str, canonical: Path, tip: str, main_rev: str) -> bool:
    anc = _jj(
        jj_bin,
        canonical,
        "log",
        "--no-graph",
        "-r",
        f"({tip}) & ::({main_rev})",
        "-T",
        "commit_id",
    )
    return anc.returncode == 0 and tip in anc.stdout.split()


def _atomic_json(path: Path, data: object, mode: int = 0o600) -> None:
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
        tmp.unlink(missing_ok=True)


def _bad_model(model: str, backend: str) -> bool:
    low = model.lower()
    return (
        model in _BANNED_EXACT
        or any(t in low for t in _BANNED)
        or ("astra" in low and backend != _NATIVE)
    )


def _hardcoded_names(stack_root: Path, names: list[str]) -> list[str]:
    filtered = [n for n in sorted(names) if n and n != _NATIVE]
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


def _check_repo(jj_bin: str, repos_root: Path, entry: dict[str, Any]) -> str | None:
    name, branch = entry["name"], entry.get("default_bookmark", "main")
    repo_dir = repos_root / name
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
    tpl = f'separate(" ", commit_id, empty, conflict, if(self.contained_in("{branch}"), "B", "-"), if(self.contained_in("@-"), "P", "-"), if(self.contained_in("@"), "W", "-")) ++ "\\n"'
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
    return (
        None if (b_rev and b_rev == p_rev and wc_empty) else f"{name}:dirty-or-unsynced"
    )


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
            for r in pool.map(lambda e: _check_repo(jj_bin, repos_root, e), present)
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
            loaded_names = sorted(set(profiles) | set(agents.load_backends(agents_dir)))
            issues = [
                f"{pn}:ambient-skills-enabled"
                for pn, pf in sorted(profiles.items())
                if not pf.hermetic.disable_ambient_skills
            ]
            issues.extend(
                f"{pn}:disallowed-model:{m}"
                for pn, pf in sorted(profiles.items())
                for m in pf.allowed_models
                if _bad_model(m, pf.backend_name)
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
        hits = _hardcoded_names(stack_root, loaded_names)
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
        with ThreadPoolExecutor(max_workers=16) as pool:
            bad = [
                c.name
                for c, r in zip(
                    stores,
                    pool.map(
                        lambda c: _run(
                            [str(temporal_bin), "--state", str(c), "verify"], timeout=30
                        ),
                        stores,
                    ),
                )
                if r.returncode != 0
            ]
        add(
            "durable_engine_ready",
            not bad,
            f"binary={temporal_bin} stores_verified={len(stores)}"
            if not bad
            else f"corrupt stores: {', '.join(bad)}",
        )
    else:
        add("durable_engine_ready", False, "automata-temporal binary unavailable")

    vig = repos_root / "vignette"
    if vig.is_dir():
        bad_init = [
            str(p.relative_to(vig))
            for sub in ("models", "model_tests")
            if (vig / sub).is_dir()
            for p in sorted((vig / sub).rglob("__init__.py"))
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
        add(
            "jj_host_config",
            bool(user.get("name"))
            and bool(user.get("email"))
            and git_cfg.get("colocate") is True,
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
    return (
        {k: _subst(v, workdir) for k, v in obj.items()}
        if isinstance(obj, dict)
        else obj
    )


def _catalog_spec(
    catalog_path: Path, task_id: str, workdir: Path, canonical: Path
) -> dict[str, Any]:
    cat = json.loads(catalog_path.read_text(encoding="utf-8"))
    entry = next(
        (t for t in cat.get("tasks", []) if t.get("id", "").lower() == task_id.lower()),
        None,
    )
    if entry is None:
        raise protocol.ConformanceError(
            "catalog", f"task {task_id} not found in {catalog_path}"
        )
    d = cat.get("defaults", {})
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
    venv = (
        f"UV_PROJECT_ENVIRONMENT={canonical / '.venv'}"
        if (canonical / ".venv").is_dir()
        else ""
    )
    return {
        "wait_on_block": False,
        "steps": [
            {
                "id": "scout",
                "agent": d.get("scout_agent", ""),
                "depends": [],
                "workdir": str(workdir),
                "sandbox": "read-only",
                "timeout_seconds": d.get("scout_timeout", 240),
                "verify_argv": [],
                "prompt": f"Read-only scout for {tid} ({title}) in {workdir} ({ref_line}). Identify finite domains, guards, and counterexample ({ce}). Do not edit files.",
            },
            {
                "id": "author",
                "agent": d.get("author_agent", ""),
                "depends": ["scout"],
                "workdir": str(workdir),
                "sandbox": "workspace-write",
                "timeout_seconds": d.get("author_timeout", 600),
                "verify_argv": [
                    str(workdir / "vig"),
                    "--spec",
                    spec,
                    "verify",
                    "--termination",
                ],
                "prompt": f"Implement {tid} ({title}) in {workdir} ({ref_line}). PEP 420 (no __init__.py). Create `{mod_path}` (`{spec}`) capturing: {ce}. Include explicit require() guards, honest @invariant, reachable @cover, @terminal, no dead branches. Create `{test}` testing refusals, accepted traces, and verify(ir, termination=True). Update TASK.org with counts, digest, and limits. Verify: `{venv} ./vig --spec {spec} verify --termination`, `{venv} uv run --offline --frozen python -m unittest {test} -v`, ruff format/check, ty check.",
            },
            {
                "id": "reaudit",
                "agent": d.get("audit_agent", ""),
                "depends": ["author"],
                "workdir": str(workdir),
                "sandbox": "read-only",
                "timeout_seconds": d.get("audit_timeout", 240),
                "verify_argv": [],
                "prompt": f"Read-only adversarial audit of {tid} ({title}) in {workdir}. Inspect `{mod_path}`, `{test}`, and {tid} in TASK.org for vacuous invariants, weak guards, dead branches, cover semantics, counterexample ({ce}), PEP 420, and honest limits. Return critical/major/minor with path:line.",
            },
        ],
    }


def _clone_colocated(jj_bin: str, canonical: Path, workdir: Path, branch: str) -> None:
    # Prefer shared-object clone (~2.6x faster, shares .git/objects), fall back to full jj clone.
    g1 = _run(
        ["git", "clone", "--shared", "--no-checkout", str(canonical), str(workdir)]
    )
    if g1.returncode == 0:
        if (
            _run(["git", "-C", str(workdir), "checkout", "-q", branch]).returncode == 0
            and _run(
                [jj_bin, "--no-pager", "git", "init", "--colocate", str(workdir)]
            ).returncode
            == 0
        ):
            return
        shutil.rmtree(workdir, ignore_errors=True)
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
    """Prepare an isolated colocated worktree (shared objects + shared .venv) and commit-bound spec."""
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
        _clone_colocated(jj_bin, canonical, workdir, branch)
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
        raw = _catalog_spec(catalog_path, task_id or mission_id, workdir, canonical)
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
    _atomic_json(spec_path, raw)
    shared = str(canonical / ".venv") if (canonical / ".venv").is_dir() else None
    return {
        "schema": "automata.workflow.prepare/v1",
        "mission_id": mission_id,
        "repo": repo,
        "base_commit": base_commit,
        "workdir": str(workdir),
        "state_dir": str(runs_dir / "durable" / mission_id),
        "spec_path": str(spec_path),
        "shared_venv": shared,
    }


def _export_and_replay(
    tbin: Path,
    env: dict[str, str],
    state: Path,
    mid: str,
    hist: Path,
    keep: bool = False,
) -> None:
    h = _run([str(tbin), "--state", str(state), "history", mid], env=env, timeout=60)
    if h.returncode != 0:
        raise protocol.ConformanceError(
            "durable", f"history failed: {h.stderr.strip()}"
        )
    hist.parent.mkdir(parents=True, exist_ok=True)
    hist.write_text(h.stdout, encoding="utf-8")
    os.chmod(hist, 0o600)
    try:
        r = _run([str(tbin), "replay", str(hist)], env=env, timeout=60)
        if r.returncode != 0:
            raise protocol.ConformanceError(
                "durable", f"replay failed: {r.stderr.strip() or r.stdout.strip()}"
            )
    finally:
        if not keep:
            hist.unlink(missing_ok=True)


def _rm_ephemeral(work_dir: Path, repos_root: Path, target: Path) -> bool:
    if not target.is_absolute() or target.is_symlink() or not target.exists():
        return False
    wroot, rroot, res = (
        work_dir.resolve(strict=True),
        repos_root.resolve(strict=True),
        target.resolve(strict=True),
    )
    if res == wroot or not res.is_relative_to(wroot) or res.is_relative_to(rroot):
        return False
    shutil.rmtree(res)
    return True


def _fail_clean(
    jj_bin: str,
    work_dir: Path | None,
    repos_root: Path,
    workdir: Path | None,
    hist: Path | None,
) -> dict[str, Any] | None:
    if hist is not None:
        hist.unlink(missing_ok=True)
    if work_dir is None or not workdir or not workdir.exists():
        return None
    is_jj = (workdir / ".jj").is_dir()
    tip = _jj_rev(jj_bin, workdir, "@") if is_jj else None
    diff = _jj(jj_bin, workdir, "diff", "--stat").stdout.strip()[:2048] if is_jj else ""
    return {
        "cleaned": _rm_ephemeral(work_dir, repos_root, workdir),
        "workdir": str(workdir),
        "tip_commit": tip,
        "diff_stat": diff,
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
    doc = json.loads(spec_path.read_text(encoding="utf-8"))
    mid = doc["mission_id"]
    wd = next(
        (
            Path(s["workdir"])
            for s in doc.get("steps", [])
            if isinstance(s, dict)
            and isinstance(s.get("workdir"), str)
            and Path(s["workdir"]).is_absolute()
        ),
        None,
    )
    run_env = dict(env)
    if doc.get("repo") and (repos_root / doc["repo"] / ".venv").is_dir():
        run_env.setdefault(
            "UV_PROJECT_ENVIRONMENT",
            str((repos_root / doc["repo"] / ".venv").resolve()),
        )
    hist, keep = (
        replay_out or state_dir.parent / f"{mid}-history.json",
        replay_out is not None,
    )
    clean_hist = None if keep else hist
    try:
        proc = _run(
            [str(temporal_bin), "--state", str(state_dir), "run", str(spec_path)],
            env=run_env,
            timeout=1800,
        )
        if proc.returncode != 0:
            pl: dict[str, Any] = {"error": (proc.stderr or proc.stdout).strip()}
            if cleanup_on_failure:
                pl["failure_cleanup"] = _fail_clean(
                    jj_bin, work_dir, repos_root, wd, clean_hist
                )
            return proc.returncode or 1, pl
        receipt = json.loads(proc.stdout)
        if receipt.get("status") != "accepted":
            pl = dict(receipt)
            if cleanup_on_failure:
                pl["failure_cleanup"] = _fail_clean(
                    jj_bin, work_dir, repos_root, wd, clean_hist
                )
            return 1, pl
        _export_and_replay(temporal_bin, run_env, state_dir, mid, hist, keep=keep)
        if (
            _run(
                [str(temporal_bin), "--state", str(state_dir), "verify"],
                env=run_env,
                timeout=60,
            ).returncode
            != 0
        ):
            raise protocol.ConformanceError("durable", "post-run store verify failed")
    except Exception:
        if cleanup_on_failure:
            _fail_clean(jj_bin, work_dir, repos_root, wd, clean_hist)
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
        "mission_id": mid,
        "state_dir": str(state_dir),
        "history_file": str(hist) if keep else None,
        "replay": "passed",
        "verified": True,
        "verified_commit_id": vc,
        "receipt": receipt,
    }
    if auto_promote and promote_fn is not None:
        prc, pres = promote_fn(mid)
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
        _run(
            [str(temporal_bin), "--state", str(state_dir), "verify"],
            env=env,
            timeout=60,
        ).returncode
        != 0
    ):
        raise protocol.ConformanceError("durable", "durable verify failed")
    ins_p = _run(
        [str(temporal_bin), "--state", str(state_dir), "inspect", mission_id],
        env=env,
        timeout=60,
    )
    if ins_p.returncode != 0:
        raise protocol.ConformanceError(
            "durable", f"durable inspect failed: {ins_p.stderr.strip()}"
        )
    ins = json.loads(ins_p.stdout)
    vs = next(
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
    if vs is None:
        raise protocol.ConformanceError(
            "durable",
            "mission has no accepted conflict-free step with verified_commit_id",
        )
    rev = vs["verified_commit_id"]
    wt = (
        worktree
        or Path(
            next(
                (s for s in ins.get("spec_steps", []) if s.get("id") == vs["step_id"]),
                {},
            )["workdir"]
        )
    ).resolve(strict=True)
    _export_and_replay(
        temporal_bin,
        env,
        state_dir,
        mission_id,
        state_dir.parent / f"{mission_id}-promote-history.json",
        keep=False,
    )
    bm = f"candidate/durable-{uuid.uuid4().hex[:12]}"
    if _jj(jj_bin, wt, "bookmark", "set", bm, "-r", rev).returncode != 0:
        raise RuntimeError("failed to create temp bookmark")
    try:
        if _jj(jj_bin, wt, "git", "push", "--bookmark", bm).returncode != 0:
            raise RuntimeError("failed to push candidate to canonical")
        rc = land_fn(rev)
        if rc != 0:
            return rc, {"landed": False, "revision": rev}
    finally:
        _jj(jj_bin, wt, "bookmark", "delete", bm)
        _jj(jj_bin, canonical, "bookmark", "delete", bm)
    retired = (
        retire_worktree(
            jj_bin=jj_bin,
            repos_root=repos_root,
            work_dir=work_dir,
            repo=repo,
            branch=branch,
            worktree=wt,
        )
        if retire
        else None
    )
    return 0, {
        "schema": "automata.workflow.promote/v1",
        "repo": repo,
        "mission_id": mission_id,
        "revision": rev,
        "replay": "passed",
        "landed": True,
        "retired": retired,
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
    """Remove an ephemeral worktree only after verifying it is landed."""
    if not worktree.is_absolute() or worktree.is_symlink() or not worktree.exists():
        raise protocol.ContainmentError(
            "worktree", "worktree must exist, be absolute, and not be a symlink"
        )
    wroot, rroot, res = (
        work_dir.resolve(strict=True),
        repos_root.resolve(strict=True),
        worktree.resolve(strict=True),
    )
    if res == wroot or not res.is_relative_to(wroot) or res.is_relative_to(rroot):
        raise protocol.ContainmentError(
            "worktree", "worktree must reside inside work/ and outside repos/"
        )
    canonical = rroot / repo
    main_rev, tip_rev = (
        _jj_rev(jj_bin, canonical, branch),
        _jj_rev(jj_bin, res, "@-" if _jj_empty(jj_bin, res, "@") else "@"),
    )
    if not main_rev or not tip_rev:
        raise RuntimeError("cannot resolve canonical branch or worktree tip")
    landed = _is_ancestor(jj_bin, canonical, tip_rev, main_rev)
    if not landed and not force_discard:
        raise protocol.ConformanceError(
            "worktree",
            f"unlanded commit {tip_rev[:12]} is not in {repo}:{branch} ({main_rev[:12]}); land first or pass --force-discard",
        )
    shutil.rmtree(res)
    return {
        "schema": "automata.workflow.retire/v1",
        "repo": repo,
        "worktree": str(res),
        "tip_commit": tip_rev,
        "landed": landed,
        "forced_discard": bool(not landed and force_discard),
        "retired": True,
    }


def _match_repo(
    wt: Path, repos_root: Path, repos: list[dict[str, Any]]
) -> dict[str, Any] | None:
    if not (wt / ".git").exists():
        return None
    p = _run(["git", "-C", str(wt), "remote", "get-url", "origin"], timeout=15)
    if p.returncode != 0:
        return None
    origin, by_name = p.stdout.strip().rstrip("/"), {e["name"]: e for e in repos}
    op = Path(origin)
    if op.is_absolute():
        res = op.resolve() if op.exists() else op
        if res.parent == repos_root.resolve() and res.name in by_name:
            return by_name[res.name]
    return by_name.get(origin.rsplit("/", 1)[-1].removesuffix(".git"))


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
    """Prune landed worktrees, temp history JSONs, settled estate tmp/cache contents, and optional build targets."""
    wroot, rroot = work_dir.resolve(strict=True), repos_root.resolve(strict=True)
    landed_wts, skipped, temp_hists, targets = [], [], [], []
    estate_files = 0
    for c in sorted(wroot.iterdir()):
        if (
            c.is_symlink()
            or not c.is_dir()
            or c.name == "integration"
            or c.name.endswith(".worktrees")
        ):
            continue
        if build_targets and c.name.endswith("-cargo-target"):
            if (
                _run(["pgrep", "-x", "cargo"]).returncode != 0
                and _run(["pgrep", "-x", "rustc"]).returncode != 0
            ):
                targets.append(str(c))
                if apply:
                    shutil.rmtree(c)
            continue
        if not (c / ".jj").is_dir():
            continue
        if (c / ".jj" / "automata-land.lock").exists():
            skipped.append({"path": str(c), "reason": "land-lock"})
            continue
        entry = _match_repo(c, rroot, repos)
        if entry is None or not (rroot / entry["name"] / ".jj").is_dir():
            continue
        canon, br = rroot / entry["name"], entry.get("default_bookmark", "main")
        mrev, trev = (
            _jj_rev(jj_bin, canon, br),
            _jj_rev(jj_bin, c, "@-" if _jj_empty(jj_bin, c, "@") else "@"),
        )
        if mrev and trev and _is_ancestor(jj_bin, canon, trev, mrev):
            landed_wts.append(str(c))
            if apply:
                _rm_ephemeral(wroot, rroot, c)
        else:
            skipped.append(
                {
                    "path": str(c),
                    "reason": f"unlanded:{entry['name']}:{(trev or '?')[:12]}",
                }
            )
    ddir = runs_dir / "durable"
    if ddir.is_dir():
        for f in sorted(ddir.iterdir()):
            if f.is_file() and f.name.endswith(
                ("-history.json", "-promote-history.json")
            ):
                temp_hists.append(str(f))
                if apply:
                    f.unlink(missing_ok=True)
    # Clear contents of estate/{tmp,cache} on settled runs while preserving all 0700 directory identities.
    for rdir in sorted(runs_dir.iterdir()) if runs_dir.is_dir() else []:
        if (
            rdir.is_dir()
            and (rdir / "receipt.json").is_file()
            and (rdir / "estate").is_dir()
        ):
            for sub in ("tmp", "cache"):
                sd = rdir / "estate" / sub
                if sd.is_dir() and not sd.is_symlink():
                    for item in sd.iterdir():
                        estate_files += 1
                        if apply:
                            if item.is_dir() and not item.is_symlink():
                                try:
                                    os.chmod(item, 0o700)
                                except OSError:
                                    pass
                                for root_dir, dirs, _ in os.walk(
                                    item, topdown=True, followlinks=False
                                ):
                                    for d in dirs:
                                        dp = Path(root_dir) / d
                                        if not dp.is_symlink():
                                            try:
                                                os.chmod(dp, 0o700)
                                            except OSError:
                                                pass
                                shutil.rmtree(item, ignore_errors=True)
                            else:
                                item.unlink(missing_ok=True)
    return {
        "schema": "automata.workflow.gc/v1",
        "applied": apply,
        "landed_worktrees": landed_wts,
        "temp_histories": temp_hists,
        "estate_scratch_items": estate_files,
        "build_targets": targets,
        "skipped_unlanded": skipped,
    }
