"""Host health checks, durable engine forwarding, workflow lifecycle, and task dispatch."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from . import agents, process, protocol, tasks
from .blobstore import _absolute_root
from .cohort import _print_table, _select_repos, cmd_providers
from .runtime import (
    HOST_JJ_CONFIG,
    LEGACY_BOUNDARY,
    REPO_ROOT,
    SCRIPT_DIR,
    Runtime,
    _base_env,
    _jj_exe,
    _load_runtime_config,
    _require_boundary,
    _sanitize_text,
)
from .supervise import (
    _delegate_byted_subcommand,
    _delegation_error,
    _run_supervised_delegation,
)


def _parse_simple_toml_values(path: Path) -> dict[str, dict[str, Any]]:
    """Minimal TOML section parser for simple ~/.config/jj/config.toml (Python 3.9 compatible)."""
    sections: dict[str, dict[str, Any]] = {}
    current = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            sections.setdefault(current, {})
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip()
            val: Any
            if v.lower() == "true":
                val = True
            elif v.lower() == "false":
                val = False
            elif len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                val = v[1:-1]
            else:
                val = v
            sections.setdefault(current, {})[k] = val
    return sections


def _resolve_temporal_bin(config: protocol.Config) -> Path | None:
    override = os.environ.get("AUTOMATA_TEMPORAL_BIN")
    if override:
        cand = Path(override)
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand.resolve()
        return None
    if config.instance_root is not None:
        cand = config.instance_root / "tools" / "bin" / "automata-temporal"
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    found = shutil.which("automata-temporal")
    if found:
        return Path(found)
    return None


def _validate_durable_state_dir(raw: str, config: protocol.Config) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        raise protocol.ContainmentError("state", "durable --state must be absolute")
    if ".." in path.parts:
        raise protocol.ContainmentError(
            "state", "durable --state must not contain '..'"
        )
    if path.exists() and path.is_symlink():
        raise protocol.ContainmentError(
            "state", "durable --state must not be a symlink"
        )
    # Reject symlink ancestors between existing parent and root.
    cur = path
    while not cur.exists():
        if cur.parent == cur:
            break
        cur = cur.parent
    if cur.is_symlink() or cur.resolve() != _absolute_root(cur):
        raise protocol.ContainmentError(
            "state", "durable --state has a symlink ancestor"
        )
    if config.instance_root is not None:
        runs_root = _absolute_root(config.runs_dir)
        resolved = (
            cur.resolve() / path.relative_to(cur) if cur != path else cur.resolve()
        )
        if not resolved.is_relative_to(runs_root):
            raise protocol.ContainmentError(
                "state",
                "durable --state must reside under the configured runs directory",
            )
    return path


def _instance_automata_bin(cfg: Runtime) -> Path:
    if cfg.config.instance_root is not None:
        cand = cfg.config.instance_root / "automata"
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return (SCRIPT_DIR / "automata.py").resolve()


def _durable_env(cfg: Runtime) -> dict[str, str]:
    env = _base_env()
    if cfg.config.instance_root is not None:
        env["AUTOMATA_INSTANCE_ROOT"] = str(cfg.config.instance_root)
    if cfg.config.agents_dir is not None:
        env["AUTOMATA_AGENTS_DIR"] = str(cfg.config.agents_dir)
    return env


def cmd_doctor(
    args: argparse.Namespace,
    *,
    delegate_fn: Callable[..., tuple[dict[str, Any] | None, dict[str, Any]]] = (
        _delegate_byted_subcommand
    ),
    error_fn: Callable[[dict[str, Any]], int] = _delegation_error,
) -> int:
    cfg = _load_runtime_config(args)
    via = args.via
    if via and args.boundary != "oss":
        protocol.validate_identifier(args.boundary, "boundary")
        cfg.require_worker(via)
    else:
        _require_boundary(cfg, args.boundary)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": _sanitize_text(detail)[0]})

    try:
        jj = _jj_exe()
        v = subprocess.run(
            [jj, "--version"], capture_output=True, text=True, timeout=15
        )
        add("jj_binary", v.returncode == 0, v.stdout.strip() or v.stderr.strip())
    except Exception as exc:
        add("jj_binary", False, str(exc))

    if cfg.config.instance_root is not None:
        add(
            "instance_root",
            True,
            f"root={cfg.config.instance_root} config={cfg.config_path or 'defaults'}",
        )

    if cfg.config.agents_dir is not None and cfg.config.agents_dir.exists():
        try:
            loaded_profiles = agents.load_profiles(
                cfg.config.agents_dir, phi9t_skills_root=REPO_ROOT / "skills"
            )
            add(
                "agent_profiles",
                True,
                f"{len(loaded_profiles)} valid ({', '.join(sorted(loaded_profiles)) or 'none'})",
            )
        except protocol.ProtocolError as exc:
            add("agent_profiles", False, f"{exc.field}: {exc.message}")

    host_jj_config = Path.home() / ".config" / "jj" / "config.toml"
    if not host_jj_config.is_file() and HOST_JJ_CONFIG.is_file():
        host_jj_config = HOST_JJ_CONFIG
    if host_jj_config.is_file():
        parsed = _parse_simple_toml_values(host_jj_config)
        user = parsed.get("user", {})
        git_cfg = parsed.get("git", {})
        cfg_ok = (
            bool(user.get("name"))
            and bool(user.get("email"))
            and git_cfg.get("colocate") is True
        )
        add(
            "jj_host_config",
            cfg_ok,
            f"user={user.get('name')} email={user.get('email')} colocate={git_cfg.get('colocate')}",
        )
    else:
        add("jj_host_config", False, f"missing {host_jj_config}")

    gh = shutil.which("gh")
    if gh:
        ga = subprocess.run(
            [gh, "auth", "status"], capture_output=True, text=True, timeout=15
        )
        add(
            "gh_auth",
            ga.returncode == 0,
            "authenticated" if ga.returncode == 0 else "not authenticated",
        )
    else:
        add("gh_auth", False, "gh not on PATH")

    if via and args.boundary != "oss":
        report, receipt = delegate_fn(
            cfg, via, "doctor", "automata.doctor/v1", args.boundary
        )
        if report is None:
            return error_fn(receipt)
        label = LEGACY_BOUNDARY if args.boundary == "all" else args.boundary
        add(
            f"{label}_doctor_delegated",
            report["ok"],
            f"via={via} run={receipt['run_id']}",
        )
    elif LEGACY_BOUNDARY in cfg.allowed:
        kl = subprocess.run(
            ["/usr/bin/klist", "-s"], capture_output=True, text=True, timeout=10
        )
        add(
            "kerberos_tgt",
            kl.returncode == 0,
            "valid" if kl.returncode == 0 else "missing or expired",
        )

    configured = [f"{p.name}({p.boundary})" for p in cfg.refs]
    add(
        "providers_configured",
        True,
        ", ".join(configured)
        if configured
        else "none (OSS-only; native automata_ops active)",
    )

    du = shutil.disk_usage(
        cfg.config.repos_root if cfg.config.repos_root.exists() else Path.home()
    )
    free_gib = du.free / (1024**3)
    add("disk_free_gib", free_gib >= 5.0, f"{free_gib:.1f} GiB free")

    temporal_bin = _resolve_temporal_bin(cfg.config)
    durable_info: dict[str, Any] = {
        "available": temporal_bin is not None,
        "binary": str(temporal_bin) if temporal_bin is not None else None,
        "engine": "tokeira-sqlite",
    }

    ok = all(c["ok"] for c in checks)
    if args.json:
        report_data: dict[str, Any] = {
            "schema": "automata.doctor/v1",
            "ok": ok,
            "checks": checks,
            "durable_engine": durable_info,
        }
        if cfg.worker:
            report_data.update(
                worker=cfg.worker, count=len(checks), boundary=args.boundary
            )
        print(json.dumps(report_data, indent=2))
    else:
        _print_table(
            ["CHECK", "STATUS", "DETAIL"],
            [[c["check"], "OK" if c["ok"] else "FAIL", c["detail"]] for c in checks],
        )
    return 0 if ok else 1


def cmd_durable(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    temporal_bin = _resolve_temporal_bin(cfg.config)
    if temporal_bin is None:
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "durable_engine_unavailable",
                    "message": "automata-temporal binary not found; set AUTOMATA_TEMPORAL_BIN or install under tools/bin/automata-temporal",
                }
            ),
            file=sys.stderr,
        )
        return 2

    subcmd = args.durable_command
    if subcmd == "replay":
        if len(args.durable_args) != 1:
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "invalid_arguments",
                        "message": "durable replay requires a single history JSON path",
                    }
                ),
                file=sys.stderr,
            )
            return 2
        argv = [str(temporal_bin), "replay", args.durable_args[0]]
    else:
        state_val: str | None = args.state
        forwarded: list[str] = []
        raw_rest = list(args.durable_args)
        idx = 0
        while idx < len(raw_rest):
            tok = raw_rest[idx]
            if tok == "--state":
                if idx + 1 >= len(raw_rest) or state_val is not None:
                    print(
                        json.dumps(
                            {
                                "schema": "automata.error/v1",
                                "error": "invalid_arguments",
                                "message": "durable --state requires exactly one directory path",
                            }
                        ),
                        file=sys.stderr,
                    )
                    return 2
                state_val = raw_rest[idx + 1]
                idx += 2
                continue
            if tok.startswith("--state="):
                if state_val is not None:
                    print(
                        json.dumps(
                            {
                                "schema": "automata.error/v1",
                                "error": "invalid_arguments",
                                "message": "durable --state specified more than once",
                            }
                        ),
                        file=sys.stderr,
                    )
                    return 2
                state_val = tok.split("=", 1)[1]
                idx += 1
                continue
            forwarded.append(tok)
            idx += 1
        if not state_val:
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "invalid_arguments",
                        "message": f"durable {subcmd} requires --state DIR",
                    }
                ),
                file=sys.stderr,
            )
            return 2
        state_dir = _validate_durable_state_dir(state_val, cfg.config)
        argv = [str(temporal_bin), "--state", str(state_dir), subcmd, *forwarded]

    env = _base_env()
    if cfg.config.instance_root is not None:
        env["AUTOMATA_INSTANCE_ROOT"] = str(cfg.config.instance_root)
    if cfg.config.agents_dir is not None:
        env["AUTOMATA_AGENTS_DIR"] = str(cfg.config.agents_dir)
    proc = subprocess.run(argv, env=env, check=False)
    return proc.returncode


def cmd_enforce(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    names = [args.repo] if args.repo else None
    repos_root, selected = _select_repos(cfg, "oss", names=names)
    host_jj_cfg = Path.home() / ".config" / "jj" / "config.toml"
    if not host_jj_cfg.is_file() and HOST_JJ_CONFIG.is_file():
        host_jj_cfg = HOST_JJ_CONFIG
    stack_dir = repos_root / "phi9t_stack"
    ok, checks = process.enforce_checks(
        jj_bin=_jj_exe(),
        repos_root=repos_root,
        repos=selected,
        agents_dir=cfg.config.agents_dir,
        phi9t_skills_root=REPO_ROOT / "skills",
        runs_dir=cfg.config.runs_dir,
        temporal_bin=_resolve_temporal_bin(cfg.config),
        host_jj_config=host_jj_cfg,
        parse_toml_fn=_parse_simple_toml_values,
        stack_root=stack_dir if stack_dir.is_dir() else None,
    )
    if args.json:
        print(
            json.dumps(
                {"schema": "automata.enforce/v1", "ok": ok, "checks": checks},
                indent=2,
            )
        )
    else:
        _print_table(
            ["CHECK", "STATUS", "DETAIL"],
            [[c["check"], "OK" if c["ok"] else "FAIL", c["detail"]] for c in checks],
        )
    return 0 if ok else 1


def cmd_check(
    args: argparse.Namespace,
    *,
    doctor_fn: Callable[[argparse.Namespace], int] = cmd_doctor,
    enforce_fn: Callable[[argparse.Namespace], int] = cmd_enforce,
    providers_fn: Callable[[argparse.Namespace], int] | None = None,
) -> int:
    selected = [
        k for k in ("doctor", "enforce", "providers") if getattr(args, k, False)
    ]
    resolved_providers = providers_fn or (
        lambda a: cmd_providers(
            a,
            delegate_fn=_delegate_byted_subcommand,
            error_fn=_delegation_error,
        )
    )
    dispatch = {
        "doctor": doctor_fn,
        "enforce": enforce_fn,
        "providers": resolved_providers,
    }
    if len(selected) == 1:
        return dispatch[selected[0]](args)
    targets = selected or ["doctor", "enforce"]
    all_ok = True
    if args.json:
        results: dict[str, Any] = {}
        for target in targets:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = dispatch[target](args)
            all_ok = all_ok and rc == 0
            raw = buf.getvalue().strip()
            try:
                results[target] = json.loads(raw) if raw else {"ok": rc == 0}
            except ValueError:
                results[target] = {"ok": rc == 0, "output": raw}
        print(
            json.dumps(
                {"schema": "automata.check/v1", "ok": all_ok, **results}, indent=2
            )
        )
        return 0 if all_ok else 1
    for idx, target in enumerate(targets):
        if idx:
            print()
        print(f"== {target.upper()} ==")
        rc = dispatch[target](args)
        all_ok = all_ok and rc == 0
    return 0 if all_ok else 1


def cmd_workflow(
    args: argparse.Namespace,
    *,
    land_cmd: Callable[[argparse.Namespace], int],
) -> int:
    cfg = _load_runtime_config(args)
    action, jj_bin = args.workflow_action, _jj_exe()

    def emit_res(obj: object) -> None:
        print(json.dumps(obj, indent=2) if args.json else json.dumps(obj))

    if action == "prepare":
        if cfg.config.work_dir is None:
            raise protocol.ConformanceError(
                "work_dir", "workflow prepare requires work_dir in automata.json"
            )
        repos_root, (entry,) = _select_repos(cfg, "oss", names=[args.repo])
        emit_res(
            process.prepare_workflow(
                jj_bin=jj_bin,
                repos_root=repos_root,
                work_dir=cfg.config.work_dir,
                runs_dir=cfg.config.runs_dir,
                automata_bin=_instance_automata_bin(cfg),
                repo=entry["name"],
                branch=entry.get("default_bookmark", "main"),
                mission_id=args.id,
                template_path=Path(args.spec).resolve(strict=True)
                if args.spec
                else None,
                catalog_path=Path(args.catalog).resolve(strict=True)
                if args.catalog
                else None,
                task_id=args.task_id,
                worktree_name=args.worktree,
                description=args.description,
            )
        )
        return 0

    if action == "retire":
        if cfg.config.work_dir is None:
            raise protocol.ConformanceError(
                "work_dir", "workflow retire requires work_dir in automata.json"
            )
        repos_root, (entry,) = _select_repos(cfg, "oss", names=[args.repo])
        emit_res(
            process.retire_worktree(
                jj_bin=jj_bin,
                repos_root=repos_root,
                work_dir=cfg.config.work_dir,
                repo=entry["name"],
                branch=entry.get("default_bookmark", "main"),
                worktree=Path(args.worktree),
                force_discard=args.force_discard,
            )
        )
        return 0

    if action == "gc":
        if cfg.config.work_dir is None:
            raise protocol.ConformanceError(
                "work_dir", "workflow gc requires work_dir in automata.json"
            )
        repos_root, selected = _select_repos(cfg, "oss", names=None)
        emit_res(
            process.gc_workspace(
                jj_bin=jj_bin,
                repos_root=repos_root,
                work_dir=cfg.config.work_dir,
                runs_dir=cfg.config.runs_dir,
                repos=selected,
                apply=args.apply,
                build_targets=args.build_targets,
            )
        )
        return 0

    temporal_bin = _resolve_temporal_bin(cfg.config)
    if temporal_bin is None:
        raise protocol.ConformanceError(
            "durable_engine", "automata-temporal binary unavailable"
        )
    env, state_dir = (
        _durable_env(cfg),
        _validate_durable_state_dir(args.state, cfg.config),
    )

    def _make_promote_fn(
        repos_root: Path,
        entry: dict[str, Any],
        wt_override: Path | None,
        do_retire: bool,
    ) -> Callable[[str], tuple[int, dict[str, Any]]]:
        assert cfg.config.work_dir is not None
        work_dir = cfg.config.work_dir

        def _do(mission_id: str) -> tuple[int, dict[str, Any]]:
            def _land(rev: str) -> int:
                with redirect_stdout(io.StringIO()):
                    return land_cmd(
                        argparse.Namespace(
                            command="land",
                            config=args.config,
                            manifest=args.manifest,
                            boundary="oss",
                            allow_byted=False,
                            allow_boundary=[],
                            provider=None,
                            provider_boundary=None,
                            repo=entry["name"],
                            revision=rev,
                            apply=True,
                            db=None,
                            task=None,
                            durable_state=state_dir,
                            mission=mission_id,
                        )
                    )

            return process.promote_workflow(
                jj_bin=jj_bin,
                temporal_bin=temporal_bin,
                env=env,
                repos_root=repos_root,
                work_dir=work_dir,
                repo=entry["name"],
                branch=entry.get("default_bookmark", "main"),
                state_dir=state_dir,
                mission_id=mission_id,
                worktree=wt_override,
                retire=do_retire,
                land_fn=_land,
            )

        return _do

    if action == "run":
        repos_root, selected = _select_repos(cfg, "oss", names=None)
        spec_path = Path(args.spec).resolve(strict=True)
        promote_fn = None
        if args.promote:
            if cfg.config.work_dir is None:
                raise protocol.ConformanceError(
                    "work_dir",
                    "workflow run --promote requires work_dir in automata.json",
                )
            spec_repo = json.loads(spec_path.read_text(encoding="utf-8")).get("repo")
            entry = next((e for e in selected if e["name"] == spec_repo), None)
            if entry is None:
                raise protocol.ConformanceError(
                    "repo",
                    f"workflow run --promote requires valid repo in spec: {spec_repo}",
                )
            promote_fn = _make_promote_fn(repos_root, entry, None, True)
        rc, payload = process.run_workflow(
            jj_bin=jj_bin,
            temporal_bin=temporal_bin,
            env=env,
            repos_root=repos_root,
            state_dir=state_dir,
            spec_path=spec_path,
            replay_out=Path(args.replay_out) if args.replay_out else None,
            work_dir=cfg.config.work_dir,
            cleanup_on_failure=not args.keep_worktree,
            auto_promote=args.promote,
            promote_fn=promote_fn,
        )
        emit_res(payload)
        return rc

    if action == "promote":
        if cfg.config.work_dir is None:
            raise protocol.ConformanceError(
                "work_dir", "workflow promote requires work_dir in automata.json"
            )
        repos_root, (entry,) = _select_repos(cfg, "oss", names=[args.repo])
        pfn = _make_promote_fn(
            repos_root,
            entry,
            Path(args.worktree) if args.worktree else None,
            not args.no_retire,
        )
        rc, payload = pfn(args.mission)
        emit_res(payload)
        return rc

    raise protocol.SchemaError("workflow", f"unknown action: {action}")


def cmd_task(
    args: argparse.Namespace,
    *,
    run_delegation_fn: Callable[..., dict[str, Any]] = _run_supervised_delegation,
) -> int:
    cfg = _load_runtime_config(args)

    def launch(attempt: tasks.Attempt) -> dict:
        task_def = attempt.task
        return run_delegation_fn(
            cfg,
            task_def["worker"],
            "",
            attempt.current()["scope"],
            timeout=args.timeout,
            model=task_def.get("model"),
            effort=task_def.get("effort"),
            sandbox=task_def.get("sandbox"),
            workdir=Path(task_def["workdir"]) if task_def.get("workdir") else None,
            env_grants=frozenset(task_def.get("grants") or ()),
            prompt_builder=attempt.start,
            task=attempt,
        )

    try:
        data, code = tasks.command(
            args, cfg.config.runs_dir, set(cfg.known_workers), launch
        )
    except (ValueError, protocol.ProtocolError) as exc:
        data, code = {"error": str(exc)}, 2
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        data, code = (
            {
                "error": type(exc).__name__,
                "action": "check the ledger and supervisor before retrying",
            },
            1,
        )

    def clean(value: Any) -> Any:
        if isinstance(value, str):
            return _sanitize_text(value)[0]
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, dict):
            return {k: clean(v) for k, v in value.items()}
        return value

    print(json.dumps(clean(data)))
    return code


def configure_doctor(
    p: argparse.ArgumentParser,
    *,
    add_access: Callable[..., None],
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument("--boundary", default="oss")
    add_access(p)
    p.add_argument("--via", help="Delegate checks to a configured worker")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=func)


def configure_durable(
    p: argparse.ArgumentParser,
    *,
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument(
        "durable_command",
        choices=(
            "init",
            "serve",
            "run",
            "submit",
            "status",
            "wait",
            "resume",
            "history",
            "inspect",
            "verify",
            "replay",
        ),
    )
    p.add_argument("--state", help="Private durable state directory under runs/")
    p.add_argument(
        "durable_args",
        nargs=argparse.REMAINDER,
        help="Arguments forwarded to automata-temporal",
    )
    p.set_defaults(func=func)


def configure_enforce(
    p: argparse.ArgumentParser,
    *,
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument("--repo", help="Optional single OSS repo name to check")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=func)


def configure_check(
    p: argparse.ArgumentParser,
    *,
    add_access: Callable[..., None],
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument("--doctor", action="store_true", help="Run doctor checks")
    p.add_argument(
        "--enforce", action="store_true", help="Run process invariant checks"
    )
    p.add_argument(
        "--providers", action="store_true", help="Inspect configured providers"
    )
    p.add_argument("--repo", help="Optional single OSS repo name for --enforce")
    p.add_argument("--boundary", default="oss", help="Boundary scope for doctor checks")
    add_access(p)
    p.add_argument("--verify", action="store_true", help="Verify provider files")
    p.add_argument("--name", help="Verify only the named provider")
    p.add_argument(
        "--probe-blobstore",
        metavar="STORE",
        help="With --providers --verify, write and read a disposable test object",
    )
    p.add_argument("--via", help="Delegate checks to a configured worker")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=func)


def configure_workflow(
    p: argparse.ArgumentParser,
    *,
    include_low_level: bool = False,
    workflow_func: Callable[[argparse.Namespace], int],
    durable_func: Callable[[argparse.Namespace], int],
    task_func: Callable[[argparse.Namespace], int],
) -> None:
    metavar = (
        "{prepare,run,promote,retire,gc,engine}"
        if include_low_level
        else "{prepare,run,promote,retire,gc}"
    )
    wf_sub = p.add_subparsers(
        dest="workflow_action",
        required=True,
        metavar=metavar,
    )

    p_wf_prep = wf_sub.add_parser(
        "prepare",
        help="Create isolated colocated jj worktree and commit-bound durable mission spec",
    )
    p_wf_prep.add_argument("--repo", required=True)
    p_wf_prep.add_argument("--id", required=True, help="Mission ID")
    p_wf_prep.add_argument("--spec", help="Template mission JSON path")
    p_wf_prep.add_argument("--catalog", help="Compact catalog JSON path")
    p_wf_prep.add_argument("--task-id", help="Task ID inside catalog JSON")
    p_wf_prep.add_argument("--worktree", help="Optional worktree dir name under work/")
    p_wf_prep.add_argument("--description", help="Optional jj commit description")
    p_wf_prep.add_argument("--json", action="store_true")
    p_wf_prep.set_defaults(func=workflow_func)

    p_wf_run = wf_sub.add_parser(
        "run",
        help="Run durable mission, verify replay/store, clean up on failure, optionally promote+retire",
    )
    p_wf_run.add_argument("--state", required=True)
    p_wf_run.add_argument("--spec", required=True)
    p_wf_run.add_argument(
        "--replay-out", help="Optional path to keep exported history JSON"
    )
    p_wf_run.add_argument(
        "--promote", action="store_true", help="Auto-land and retire worktree on accept"
    )
    p_wf_run.add_argument(
        "--keep-worktree",
        action="store_true",
        help="Opt out of automatic worktree cleanup on failure",
    )
    p_wf_run.add_argument("--json", action="store_true")
    p_wf_run.set_defaults(func=workflow_func)

    p_wf_prom = wf_sub.add_parser(
        "promote",
        help="Verify replay, push verified commit, land via durable gate, and retire worktree",
    )
    p_wf_prom.add_argument("--repo", required=True)
    p_wf_prom.add_argument("--state", required=True)
    p_wf_prom.add_argument("--mission", required=True)
    p_wf_prom.add_argument("--worktree", help="Optional override worktree path")
    p_wf_prom.add_argument(
        "--retire", action="store_true", help="Retire worktree after landing (default)"
    )
    p_wf_prom.add_argument(
        "--no-retire", action="store_true", help="Keep worktree after landing"
    )
    p_wf_prom.add_argument("--json", action="store_true")
    p_wf_prom.set_defaults(func=workflow_func)

    p_wf_ret = wf_sub.add_parser(
        "retire",
        help="Remove an ephemeral worktree only after verifying it is landed",
    )
    p_wf_ret.add_argument("--repo", required=True)
    p_wf_ret.add_argument("--worktree", required=True)
    p_wf_ret.add_argument("--force-discard", action="store_true")
    p_wf_ret.add_argument("--json", action="store_true")
    p_wf_ret.set_defaults(func=workflow_func)

    p_wf_gc = wf_sub.add_parser(
        "gc",
        help="Safely prune landed ephemeral worktrees, temp histories, and optional build targets",
    )
    p_wf_gc.add_argument("--apply", action="store_true")
    p_wf_gc.add_argument("--build-targets", action="store_true")
    p_wf_gc.add_argument("--json", action="store_true")
    p_wf_gc.set_defaults(func=workflow_func)

    if include_low_level:
        configure_durable(
            wf_sub.add_parser(
                "engine",
                help="Low-level embedded tokeira-sqlite mission commands",
            ),
            func=durable_func,
        )
        p_wf_task = wf_sub.add_parser("task")
        tasks.parser(p_wf_task)
        p_wf_task.set_defaults(func=task_func)
