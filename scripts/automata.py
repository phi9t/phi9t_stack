#!/usr/bin/env python3
"""Boundary-enforcing colocated-jj cohort CLI with supervised worker delegation."""

from __future__ import annotations

import argparse
import fcntl
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable, Mapping
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

from automata_ops import (
    LocalFilesystemBlobStore,
    SubprocessBlobStore,
    acceptance,
    agents,
    estate,
    mainline,
    process,
    protocol,
    tasks,
    workspace,
)
from automata_ops import cohort as cohort
from automata_ops import runtime as runtime
from automata_ops import supervise as supervise
from automata_ops.blobstore import (
    _absolute_root,
    _key_parts,
    _publish_directory,
)
from automata_ops.cohort import _PROVIDERS as _PROVIDERS
from automata_ops.cohort import _VERIFICATION as _VERIFICATION
from automata_ops.cohort import _audit_one as _audit_one
from automata_ops.cohort import _exec_one as _exec_one
from automata_ops.cohort import _inspect_staging_dir as _inspect_staging_dir
from automata_ops.cohort import _is_ancestor as _is_ancestor
from automata_ops.cohort import _is_empty_commit as _is_empty_commit
from automata_ops.cohort import _local_status as _local_status
from automata_ops.cohort import _normalize_origin_url as _normalize_origin_url
from automata_ops.cohort import _parallel_map as _parallel_map
from automata_ops.cohort import _print_status_table as _print_status_table
from automata_ops.cohort import _print_sync_table as _print_sync_table
from automata_ops.cohort import _print_table as _print_table
from automata_ops.cohort import _restricted_boundaries as _restricted_boundaries
from automata_ops.cohort import _rev_id as _rev_id
from automata_ops.cohort import _select_repos as _select_repos
from automata_ops.cohort import _summarize_provider as _summarize_provider
from automata_ops.cohort import _sync_one as _sync_one
from automata_ops.cohort import _transport_info as _transport_info
from automata_ops.cohort import _unlanded_workspace_tips as _unlanded_workspace_tips
from automata_ops.cohort import _verify_providers as _verify_providers
from automata_ops.cohort import cmd_list as cmd_list
from automata_ops.cohort import cmd_path as cmd_path
from automata_ops.runtime import _REDACTION_PATTERNS as _REDACTION_PATTERNS
from automata_ops.runtime import DEFAULT_CONFIG_PATH as DEFAULT_CONFIG_PATH
from automata_ops.runtime import DEFAULT_JJ_BIN as DEFAULT_JJ_BIN
from automata_ops.runtime import DEFAULT_OSS_MANIFEST as DEFAULT_OSS_MANIFEST
from automata_ops.runtime import HOST_JJ_CONFIG as HOST_JJ_CONFIG
from automata_ops.runtime import LEGACY_BOUNDARY as LEGACY_BOUNDARY
from automata_ops.runtime import REPO_ROOT as REPO_ROOT
from automata_ops.runtime import SCRIPT_DIR as SCRIPT_DIR
from automata_ops.runtime import Runtime as Runtime
from automata_ops.runtime import _atomic_write as _atomic_write
from automata_ops.runtime import _base_env as _base_env
from automata_ops.runtime import _base_profiles as _base_profiles
from automata_ops.runtime import _check_root as _check_root
from automata_ops.runtime import _checked_child as _checked_child
from automata_ops.runtime import _detect_instance_root as _detect_instance_root
from automata_ops.runtime import _jj_exe as _jj_exe
from automata_ops.runtime import _load_known_boundaries as _load_known_boundaries
from automata_ops.runtime import _load_runtime_config as _load_runtime_config
from automata_ops.runtime import _require_boundary as _require_boundary
from automata_ops.runtime import _require_known as _require_known
from automata_ops.runtime import _resolve_config_source as _resolve_config_source
from automata_ops.runtime import _run_jj as _run_jj
from automata_ops.runtime import _sanitize_error as _sanitize_error
from automata_ops.runtime import _sanitize_text as _sanitize_text
from automata_ops.runtime import _url_transport as _url_transport
from automata_ops.runtime import _utc_now as _utc_now
from automata_ops.supervise import _ESTATE_CHILDREN as _ESTATE_CHILDREN
from automata_ops.supervise import _RESULT_LIMIT as _RESULT_LIMIT
from automata_ops.supervise import (
    UnsupportedWorkerLauncher as UnsupportedWorkerLauncher,
)
from automata_ops.supervise import _append_ledger as _append_ledger
from automata_ops.supervise import _delegation_error as _delegation_error
from automata_ops.supervise import _estate_intact as _estate_intact
from automata_ops.supervise import _extract_final_output as _extract_final_output
from automata_ops.supervise import _find_executable as _find_executable
from automata_ops.supervise import _inspect_without_receipt as _inspect_without_receipt
from automata_ops.supervise import _live_status_model as _live_status_model
from automata_ops.supervise import _pin_estate as _pin_estate
from automata_ops.supervise import _probe_status_command as _probe_status_command
from automata_ops.supervise import _project as _project
from automata_ops.supervise import _read_handoff as _read_handoff
from automata_ops.supervise import (
    _read_inspect_observation as _read_inspect_observation,
)
from automata_ops.supervise import _read_inspect_record as _read_inspect_record
from automata_ops.supervise import _read_runs as _read_runs
from automata_ops.supervise import _repo_result as _repo_result
from automata_ops.supervise import _require as _require
from automata_ops.supervise import (
    _resolve_worker_executable as _resolve_worker_executable,
)
from automata_ops.supervise import _strings as _strings
from automata_ops.supervise import _validate_provider_rows as _validate_provider_rows
from automata_ops.supervise import _validate_response as _validate_response
from automata_ops.supervise import _worker_estate as _worker_estate
from automata_ops.supervise import _worker_launcher as _worker_launcher
from automata_ops.supervise import _write_receipt_artifacts as _write_receipt_artifacts
from automata_ops.supervise import cmd_runs as cmd_runs
from automata_ops.supervise import sh_quote as sh_quote


def _discover_workers(
    profiles: Mapping[str, agents.AgentProfile],
) -> list[dict[str, Any]]:
    return supervise._discover_workers(
        profiles, which_fn=shutil.which, run_fn=subprocess.run
    )


def _build_worker_cmd(
    profile: agents.AgentProfile,
    prompt: str,
    model: str | None = None,
    *,
    launch: agents.ResolvedLaunch | None = None,
    run_dir: Path | None = None,
    estate_root: Path | None = None,
    worker_env: dict[str, str] | None = None,
    bundle: agents.MaterializedBundle | None = None,
) -> tuple[list[str] | None, str | None, str | None]:
    return supervise._build_worker_cmd(
        profile,
        prompt,
        model=model,
        launch=launch,
        run_dir=run_dir,
        estate_root=estate_root,
        worker_env=worker_env,
        bundle=bundle,
        which_fn=shutil.which,
        run_fn=subprocess.run,
    )


def _run_supervised_delegation(*args: Any, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("append_ledger_fn", _append_ledger)
    kwargs.setdefault("which_fn", shutil.which)
    kwargs.setdefault("run_fn", subprocess.run)
    return supervise._run_supervised_delegation(*args, **kwargs)


def _delegate_byted_subcommand(
    *args: Any, **kwargs: Any
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    kwargs.setdefault("run_delegation_fn", _run_supervised_delegation)
    return supervise._delegate_byted_subcommand(*args, **kwargs)


def cmd_agents(args: argparse.Namespace) -> int:
    return supervise.cmd_agents(args, which_fn=shutil.which, run_fn=subprocess.run)


def cmd_workers(args: argparse.Namespace) -> int:
    return supervise.cmd_workers(args, which_fn=shutil.which, run_fn=subprocess.run)


def cmd_delegate(args: argparse.Namespace) -> int:
    return supervise.cmd_delegate(args, run_delegation_fn=_run_supervised_delegation)


def cmd_inspect(args: argparse.Namespace) -> int:
    return supervise.cmd_inspect(args, read_record_fn=_read_inspect_record)


def _handle_delegated_collection(
    args: argparse.Namespace,
    cfg: Runtime,
    schema: str,
    boundary: str,
    names: list[str] | None,
    command: list[str],
) -> tuple[list[dict[str, Any]], str | None, int | None]:
    return cohort._handle_delegated_collection(
        args,
        cfg,
        schema,
        boundary,
        names,
        command,
        delegate_fn=_delegate_byted_subcommand,
        error_fn=_delegation_error,
    )


def _cmd_collection(args: argparse.Namespace) -> int:
    return cohort._cmd_collection(
        args,
        delegate_fn=_delegate_byted_subcommand,
        error_fn=_delegation_error,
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


def cmd_doctor(args: argparse.Namespace) -> int:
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
        report, receipt = _delegate_byted_subcommand(
            cfg, via, "doctor", "automata.doctor/v1", args.boundary
        )
        if report is None:
            return _delegation_error(receipt)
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


def _resolve_profile(profile_name: str, cfg: Runtime, root: Path) -> dict[str, Any]:
    protocol.validate_identifier(profile_name, "profile.name")
    profile = cfg.catalog.profiles.get(profile_name)
    if profile is None:
        if cfg.hidden:
            raise protocol.BoundaryDenied(
                "profile", "profile may belong to a restricted provider"
            )
        raise protocol.ConformanceError("profile", "profile_not_found")
    return protocol.resolve_profile(
        profile, root=root, repos=cfg.catalog.repos
    ).as_dict()


def cmd_hydrate_profile(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    root = Path(args.root) if args.root else cfg.config.repos_root
    data = _resolve_profile(args.profile, cfg, root)
    rendered = json.dumps(data, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        _atomic_write(out_path, rendered)
    else:
        print(rendered, end="")
    return 0


def _resolve_estate_key(archive_dir: Path, explicit_key: str | None) -> str:
    if explicit_key:
        return explicit_key
    candidates = sorted(
        p.name
        for p in archive_dir.iterdir()
        if p.is_file() and re.fullmatch(r"[a-f0-9]{64}", p.name)
    )
    if len(candidates) == 1:
        return candidates[0]
    raise ValueError(
        f"expected --key (found {len(candidates)} manifest files in {archive_dir})"
    )


def _blob_store_root(store_dir: str, key_prefix: str | None) -> Path:
    return (
        Path(store_dir).joinpath(*_key_parts(key_prefix))
        if key_prefix
        else Path(store_dir)
    )


def _assemble(profile: dict[str, Any], root: Path, dest: Path, mode: str) -> str:
    target = _absolute_root(dest)
    _check_root(target, "dest")
    if target.exists():
        raise FileExistsError("output already exists")
    sources = [(row["label"], Path(row["path"])) for row in profile["repositories"]]
    if any(target.is_relative_to(source) for _, source in sources):
        raise ValueError("cannot stage inside a source checkout")
    workspace.checkout_folders(sources)
    for row, (_, source) in zip(profile["repositories"], sources):
        if not workspace._on_branch(source, row["branch"]):
            raise ValueError("checkout does not match the requested branch or bookmark")

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".assemble-", dir=target.parent) as tmp:
        stage = Path(tmp) / "publish"
        stage.mkdir(mode=0o700)
        if mode == "hydrate":
            _atomic_write(stage / "profile.json", json.dumps(profile, indent=2) + "\n")
            output = workspace.hydrate(root, stage / "workspace", profile=profile)
            result = str(dest / output.relative_to(stage))
        else:
            estate_src = stage / "estate-src"
            selections = []
            for _, source in sources:
                selection = f"repo/{source.name}"
                shutil.copytree(source, estate_src / selection, symlinks=True)
                selections.append(selection)
            result = estate.snapshot(estate_src, stage / "archive", selections)
        _publish_directory(stage, target)
    return result


def cmd_assemble(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    root = Path(args.root) if args.root else cfg.config.repos_root
    profile = _resolve_profile(args.profile, cfg, root)
    dest = (
        Path(args.dest)
        if args.dest
        else cfg.config.repos_root.parent / "sandbox" / f"assemble-{args.profile}"
    )
    names = [Path(item["path"]).name for item in profile["repositories"]]
    engine = "workspace" if args.mode == "hydrate" else "estate"
    try:
        output = _assemble(profile, root, dest, args.mode)
        code, error = 0, ""
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        code, output, error = 1, "", _sanitize_text(str(exc))[0][:1000]
    payload: dict[str, Any] = {
        "schema": "automata.assemble/v1",
        "mode": args.mode,
        "engine": f"automata_ops.{engine}",
        "profile": args.profile,
        "repo_count": len(names),
        "dest": str(dest),
        "ok": code == 0,
        "exit_code": code,
        "stdout": output,
        "stderr": error,
    }
    if args.mode == "estate":
        payload.update(repos=names, key=output)
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        tag = "OK" if not code else "FAIL"
        print(f"{tag} {args.mode} {args.profile} ({len(names)} repos) -> {dest}")
        if error:
            print(error, file=sys.stderr)
    return code


def _resolve_blobstore(
    cfg: Runtime, store_name: str, extra_args: list[str]
) -> SubprocessBlobStore:
    protocol.validate_identifier(store_name, "blobstore.name")
    spec = cfg.catalog.blobstores.get(store_name)
    if spec is None:
        if cfg.hidden:
            raise protocol.BoundaryDenied(
                "blobstore", "blobstore may belong to a restricted provider"
            )
        raise protocol.ConformanceError("blobstore", "blobstore_not_found")
    return SubprocessBlobStore(spec.command, extra_args=extra_args, cwd=spec.cwd)


def cmd_providers(args: argparse.Namespace) -> int:
    return cohort.cmd_providers(
        args,
        delegate_fn=_delegate_byted_subcommand,
        error_fn=_delegation_error,
    )


def _hydrate_input(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    source = Path(args.profile)
    if (
        source.name == args.profile
        and source.suffix != ".json"
        and not source.is_file()
    ):
        return _resolve_profile(args.profile, _load_runtime_config(args), root)

    document = protocol._read_json(source, "profile")
    profile = protocol.validate_profile(document)
    if args.config or args.manifest or args.provider:
        catalog = _load_runtime_config(args).catalog
        return protocol.resolve_profile(
            profile, root=root, repos=catalog.repos
        ).as_dict()

    # A standalone file supplies its own checkout selection and optional pins.
    if not profile.repositories or not isinstance(document, dict):
        raise protocol.SchemaError("repositories", "expected explicit checkouts")
    for entry in profile.repositories:
        path = Path(entry.path)
        if path.is_absolute() and path.parent not in (
            root.absolute(),
            _absolute_root(root),
        ):
            raise protocol.ContainmentError("path", "expected a direct checkout")
        _checked_child(root, path.name, "path")
    return document


def cmd_hydrate(args: argparse.Namespace) -> int:
    try:
        root = Path(args.checkout_root)
        document = _hydrate_input(args, root)
        workspace_file = workspace.hydrate(
            root,
            Path(args.output),
            profile=document,
            example_source=Path(args.examples_dir) if args.examples_dir else None,
            output_name=args.output_name,
        )
        payload: dict[str, Any] = {
            "schema": "automata.hydrate/v1",
            "engine": "automata_ops.workspace",
            "ok": True,
            "workspace_file": str(workspace_file),
        }
        code = 0
    except Exception as exc:
        payload = {
            "schema": "automata.hydrate/v1",
            "engine": "automata_ops.workspace",
            "ok": False,
            "error": _sanitize_text(str(exc))[0],
        }
        code = 2 if isinstance(exc, protocol.BoundaryDenied) else 1
    if args.json:
        print(json.dumps(payload, indent=2))
    elif code == 0:
        print(payload["workspace_file"])
    else:
        print(f"FAIL hydrate: {payload['error']}", file=sys.stderr)
    return code


def cmd_estate(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    action = args.estate_action
    archive_dir = Path(args.archive_dir)
    failure_code = 1
    try:
        if action == "snapshot":
            key = estate.snapshot(
                Path(args.source_root), archive_dir, list(args.selections)
            )
            payload: dict[str, Any] = {
                "schema": "automata.estate/v1",
                "action": "snapshot",
                "archive_dir": str(archive_dir),
                "key": key,
                "ok": True,
            }
        elif action in ("resume", "fork"):
            key = _resolve_estate_key(archive_dir, args.key)
            materialize = estate.resume if action == "resume" else estate.fork
            budget = (
                tuple(args.disk_budget_bytes)
                if args.disk_budget_bytes is not None
                else None
            )
            materialize(
                archive_dir, key, Path(args.dest_root), disk_budget_bytes=budget
            )
            payload = {
                "schema": "automata.estate/v1",
                "action": action,
                "archive_dir": str(archive_dir),
                "key": key,
                "dest_root": str(args.dest_root),
                "ok": True,
            }
        elif action in ("push", "pull"):
            if bool(args.store_dir) == bool(args.blobstore):
                print(
                    json.dumps(
                        {
                            "schema": "automata.error/v1",
                            "error": "invalid_store_args",
                            "message": "specify exactly one of --store-dir or --blobstore",
                        }
                    ),
                    file=sys.stderr,
                )
                return 2
            if action == "pull" and not args.key:
                failure_code = 2
                raise ValueError("estate pull requires --key <sha256>")
            if args.blobstore:
                store_obj: Any = _resolve_blobstore(
                    cfg, args.blobstore, list(args.blobstore_arg or [])
                )
                target_desc: dict[str, str] = {"blobstore": args.blobstore}
            else:
                store_obj = LocalFilesystemBlobStore(
                    _blob_store_root(args.store_dir, args.key_prefix)
                )
                target_desc = {
                    "store_dir": str(args.store_dir),
                    "key_prefix": args.key_prefix or "",
                }
            key = (
                args.key
                if action == "pull"
                else _resolve_estate_key(archive_dir, args.key)
            )
            if action == "push":
                estate.push(archive_dir, key, store_obj)
            else:
                estate.pull(archive_dir, key, store_obj)
            payload = {
                "schema": "automata.estate/v1",
                "action": action,
                "archive_dir": str(archive_dir),
                "key": key,
                **target_desc,
                "ok": True,
            }
        else:
            raise ValueError(f"unknown estate action: {action}")
    except protocol.ProtocolError:
        raise
    except Exception as exc:
        err_payload = {
            "schema": "automata.estate/v1",
            "action": action,
            "ok": False,
            "error": _sanitize_text(str(exc))[0],
        }
        if args.json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"FAIL estate {action}: {err_payload['error']}", file=sys.stderr)
        return failure_code

    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"OK estate {action} key={payload['key']}")
    return 0


def cmd_mainline(args: argparse.Namespace) -> int:
    action = args.mainline_action
    apply_changes = action == "apply"
    bundle = Path(args.bundle) if args.bundle else None
    try:
        result = mainline.reconcile(
            Path(args.repo_path),
            expected_url=args.remote_url,
            branch=args.branch,
            bundle=bundle,
            revision=args.rev,
            apply=apply_changes,
        )
        ok = True
        err_msg = ""
    except Exception as exc:
        result = {}
        ok = False
        err_msg = _sanitize_text(str(exc))[0]
    payload: dict[str, Any] = {
        "schema": "automata.mainline/v1",
        "action": action,
        "repo_path": str(args.repo_path),
        "branch": args.branch,
        "ok": ok,
        "result": result,
    }
    if not ok:
        payload["error"] = err_msg
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        if ok:
            print(
                f"OK mainline {action} branch={args.branch} status={result.get('state', '-')}"
            )
        else:
            print(f"FAIL mainline {action}: {err_msg}", file=sys.stderr)
    return 0 if ok else 1


def cmd_land(args: argparse.Namespace) -> int:
    """Only a clean canonical checkout at the requested revision counts."""
    cfg = _load_runtime_config(args)
    root, (entry,) = _select_repos(cfg, args.boundary, names=[args.repo])
    canonical_root = root.resolve()
    dest = canonical_root / entry["name"]
    source = canonical_root.parent / "work" / "integration" / entry["name"]
    branch = entry.get("default_bookmark", "main")
    if not re.fullmatch(r"[0-9a-f]{12,40}", args.revision):
        raise ValueError("expected commit id")
    if dest.resolve() != dest:
        raise ValueError("redirected path")
    _inspect_staging_dir(source)

    with (dest / ".jj" / "automata-land.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _land_locked(
            args,
            dest,
            source,
            branch,
            cfg.config.runs_dir,
            _resolve_temporal_bin(cfg.config),
        )


def _land_authorize(
    args, runs: Path, temporal_bin: Path | None, base: str, target: str
) -> dict:
    has_task = bool(args.db or args.task)
    has_durable = bool(args.durable_state or args.mission)
    if has_task and has_durable:
        raise ValueError("cannot mix --db/--task with --durable-state/--mission")
    if has_durable:
        return acceptance.authorize_durable(
            args.durable_state,
            args.mission,
            temporal_bin,
            runs,
            args.repo,
            base,
            target,
        )
    return acceptance.authorize(args.db, args.task, runs, args.repo, base, target)


def _land_locked(args, dest, source, branch, runs, temporal_bin=None):
    def checked(*cmd: str) -> None:
        result = _run_jj(list(cmd), repo=dest, timeout=90)
        if result.returncode:
            raise RuntimeError("jj operation failed")

    def clean() -> str:
        old = _rev_id(dest, branch)
        if (
            not old
            or len(old) != 40
            or old != _rev_id(dest, "@-")
            or not _is_empty_commit(dest, "@")
        ):
            raise RuntimeError(
                "canonical checkout must be clean and match its bookmark"
            )
        return old

    pending = dest / ".jj" / "automata-land.pending.json"
    if pending.exists() and args.apply:
        intent = json.loads(pending.read_bytes())
        base, candidate = intent["base"], intent["candidate"]
        if not all(re.fullmatch(r"[0-9a-f]{40}", v) for v in (base, candidate)):
            raise ValueError("invalid landing intent")
        if not candidate.startswith(args.revision) or intent["branch"] != branch:
            raise RuntimeError("different landing in progress")
        proof = _land_authorize(args, runs, temporal_bin, base, candidate)
        if proof != intent["decision"] or not _is_ancestor(dest, base, candidate):
            raise RuntimeError("landing decision changed")
        current = _rev_id(dest, branch)
        parent = _rev_id(dest, "@-")
        if current == candidate and parent == candidate:
            if clean() != candidate:
                raise RuntimeError("checkout changed")
        else:
            if (
                current not in (base, candidate)
                or parent != base
                or not _is_empty_commit(dest, "@")
                or _rev_id(dest, "@") != intent["checkout"]
            ):
                raise RuntimeError("intervening checkout change")
            if current == base:
                checked("bookmark", "set", branch, "-r", candidate)
            checked("new", candidate)
        if clean() != candidate:
            raise RuntimeError("landing incomplete")
        temporary = intent.get("temporary")
        if temporary:
            if not re.fullmatch(r"candidate/staging-[0-9a-f]{32}", temporary):
                raise ValueError("unexpected temporary bookmark")
            if _rev_id(dest, temporary) == candidate:
                checked("bookmark", "delete", temporary)
        pending.unlink()
        print(
            json.dumps(
                dict(
                    repo=args.repo,
                    revision=candidate,
                    canonical=str(dest),
                    landed=True,
                    acceptance=proof,
                )
            )
        )
        return 0

    old = clean()
    staged = _inspect_staging_dir(source)
    if staged:
        target = _rev_id(source, branch)
    else:
        target = _rev_id(dest, args.revision)
    if not target or len(target) != 40 or not target.startswith(args.revision):
        print("revision does not match the selected landing", file=sys.stderr)
        return 1
    decision = None
    if args.apply and (
        target != old or args.db or args.task or args.durable_state or args.mission
    ):
        try:
            decision = _land_authorize(args, runs, temporal_bin, old, target)
        except (
            ValueError,
            OSError,
            sqlite3.Error,
            KeyError,
            TypeError,
            AttributeError,
        ):
            print(
                "refusing promotion: require matching accepted (--db/--task or --durable-state/--mission), exact base, candidate, checks and receipt",
                file=sys.stderr,
            )
            return 1
    if args.apply and target != old:
        if staged:
            remote = "staging-" + uuid.uuid4().hex
            checked("git", "remote", "add", remote, str(source))
            try:
                checked("git", "fetch", "--remote", remote, "-b", branch)
                if _rev_id(dest, f"{branch}@{remote}") != target:
                    raise RuntimeError("staging moved")
                checked("bookmark", "create", "candidate/" + remote, "-r", target)
            finally:
                checked("git", "remote", "remove", remote)
        conflicts = _run_jj(
            [
                "log",
                "--no-graph",
                "-r",
                f"({old}..{target}) & conflicts()",
                "-T",
                "commit_id",
            ],
            repo=dest,
        )
        if (
            clean() != old
            or not _is_ancestor(dest, old, target)
            or conflicts.returncode
            or conflicts.stdout.strip()
        ):
            print("refusing divergent or conflicted landing", file=sys.stderr)
            return 1
        checkout = _rev_id(dest, "@")
        if not checkout or clean() != old:
            raise RuntimeError("checkout changed before landing")
        _atomic_write(
            pending,
            json.dumps(
                dict(
                    base=old,
                    candidate=target,
                    decision=decision,
                    branch=branch,
                    checkout=checkout,
                    temporary="candidate/" + remote if staged else None,
                )
            ),
        )
        checked("bookmark", "set", branch, "-r", target)
        checked("new", target)
        if staged:
            checked("bookmark", "delete", "candidate/" + remote)
        if clean() != target:
            raise RuntimeError("landing incomplete")
        pending.unlink()
    landed = clean() == target
    print(
        json.dumps(
            dict(
                repo=args.repo,
                revision=target,
                canonical=str(dest),
                landed=landed,
                acceptance=decision,
            )
        )
    )
    return 0 if landed else 1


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


def _instance_automata_bin(cfg: Runtime) -> Path:
    if cfg.config.instance_root is not None:
        cand = cfg.config.instance_root / "automata"
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return Path(__file__).resolve()


def _durable_env(cfg: Runtime) -> dict[str, str]:
    env = _base_env()
    if cfg.config.instance_root is not None:
        env["AUTOMATA_INSTANCE_ROOT"] = str(cfg.config.instance_root)
    if cfg.config.agents_dir is not None:
        env["AUTOMATA_AGENTS_DIR"] = str(cfg.config.agents_dir)
    return env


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


def cmd_check(args: argparse.Namespace) -> int:
    selected = [
        k for k in ("doctor", "enforce", "providers") if getattr(args, k, False)
    ]
    dispatch = {
        "doctor": cmd_doctor,
        "enforce": cmd_enforce,
        "providers": cmd_providers,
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


def cmd_workflow(args: argparse.Namespace) -> int:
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
                    return cmd_land(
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


def cmd_task(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)

    def launch(attempt: tasks.Attempt) -> dict:
        task_def = attempt.task
        return _run_supervised_delegation(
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


def _add_access(p: argparse.ArgumentParser, *, global_options: bool = False) -> None:
    hide = argparse.SUPPRESS if global_options else None
    p.add_argument(
        "--allow-byted",
        action="store_true",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )
    p.add_argument(
        "--allow-boundary",
        action="append",
        metavar="NAME",
        dest="global_grants" if global_options else "allow_boundary",
        help=hide or "Grant one exact boundary name. Repeat for additional boundaries.",
    )
    p.add_argument(
        "--provider",
        default=argparse.SUPPRESS,
        help=hide or "Additional provider manifest path",
    )
    p.add_argument(
        "--provider-boundary",
        default=argparse.SUPPRESS,
        help=argparse.SUPPRESS,
    )


def _add_common_selection(p: argparse.ArgumentParser, with_via: bool = False) -> None:
    p.add_argument("repos", nargs="*", help="Optional explicit repo names")
    p.add_argument("--group", help="Filter by semantic group")
    p.add_argument("--boundary", default="oss")
    _add_access(p)
    if with_via:
        p.add_argument(
            "--via",
            help="Delegate the restricted selection to a configured authorized worker",
        )
    p.add_argument("--json", action="store_true", help="Emit JSON output")


def _configure_list(p: argparse.ArgumentParser) -> None:
    _add_common_selection(p)
    p.set_defaults(func=cmd_list)


def _configure_collection(p: argparse.ArgumentParser) -> None:
    _add_common_selection(p, with_via=True)
    p.add_argument("-j", "--jobs", type=int, default=6, help="Parallel workers")
    p.set_defaults(func=_cmd_collection)


def _configure_doctor(p: argparse.ArgumentParser) -> None:
    p.add_argument("--boundary", default="oss")
    _add_access(p)
    p.add_argument("--via", help="Delegate checks to a configured worker")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_doctor)


def _configure_hydrate_profile(p: argparse.ArgumentParser) -> None:
    p.add_argument("profile", help="Profile name in cohort/profiles/")
    p.add_argument("--root", help="Checkout root directory")
    _add_access(p)
    p.add_argument("--out", help="Write profile JSON to file")
    p.set_defaults(func=cmd_hydrate_profile)


def _configure_assemble(p: argparse.ArgumentParser) -> None:
    p.add_argument("profile", help="Profile name in cohort/profiles/")
    p.add_argument("--mode", choices=("hydrate", "estate"), default="hydrate")
    p.add_argument("--root", help="Checkout root directory")
    p.add_argument("--dest", help="New output directory. Existing paths are refused.")
    p.add_argument("--devx-worktree", help=argparse.SUPPRESS)
    _add_access(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_assemble)


def _configure_hydrate(p: argparse.ArgumentParser) -> None:
    p.add_argument("--profile", required=True, help="Profile JSON file or catalog name")
    p.add_argument("--checkout-root", required=True, help="Checkout root directory")
    p.add_argument("--output", required=True, help="Fresh output directory")
    p.add_argument("--examples-dir", default=None, help="Optional examples source")
    p.add_argument("--output-name", default=None, help="Optional workspace filename")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_hydrate)


def _configure_providers(p: argparse.ArgumentParser) -> None:
    _add_access(p)
    p.add_argument(
        "--verify",
        action="store_true",
        help="Check provider files, ownership, workers and adapters",
    )
    p.add_argument("--name", help="Verify only the named provider")
    p.add_argument(
        "--probe-blobstore",
        metavar="STORE",
        help="With --verify, write and read a disposable test object. The object remains in the store.",
    )
    p.add_argument("--via", help="Delegate provider inspection to a configured worker")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_providers)


def _configure_mainline(p: argparse.ArgumentParser) -> None:
    ml_sub = p.add_subparsers(dest="mainline_action", required=True)
    for ml_act in ("audit", "apply"):
        p_ml_cmd = ml_sub.add_parser(
            ml_act, help=f"{ml_act.title()} mainline reconciliation"
        )
        p_ml_cmd.add_argument("repo_path")
        p_ml_cmd.add_argument("--remote-url", default=None)
        p_ml_cmd.add_argument("--branch", required=True)
        p_ml_cmd.add_argument("--bundle", default=None)
        p_ml_cmd.add_argument("--rev", default=None)
        p_ml_cmd.add_argument("--json", action="store_true")
        p_ml_cmd.set_defaults(func=cmd_mainline)


def _configure_land(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo")
    p.add_argument("revision")
    p.add_argument("--boundary", default="oss")
    p.add_argument("--apply", action="store_true")
    p.add_argument(
        "--db", type=Path, help="Private mission ledger for an advancing --apply"
    )
    p.add_argument("--task", help="Accepted task bound to this candidate")
    p.add_argument(
        "--durable-state",
        type=Path,
        help="Private embedded Temporal state dir for an advancing --apply",
    )
    p.add_argument(
        "--mission",
        help="Accepted durable mission ID bound to this candidate",
    )
    _add_access(p)
    p.set_defaults(func=cmd_land)


def _configure_path(p: argparse.ArgumentParser) -> None:
    p.add_argument("repo")
    _add_access(p)
    p.set_defaults(func=cmd_path)


def _configure_delegate(
    p: argparse.ArgumentParser, *, positional_agent: bool = False
) -> None:
    _add_access(p)
    if positional_agent:
        p.add_argument(
            "worker",
            metavar="AGENT",
            help="Configured agent name under agents/",
        )
    else:
        p.add_argument(
            "--agent",
            "--worker",
            dest="worker",
            required=True,
            help="Configured agent name under agents/",
        )
    p.add_argument("--model", help="Optional model override")
    p.add_argument(
        "--effort",
        choices=sorted(agents.VALID_EFFORTS),
        help="Optional reasoning effort override",
    )
    p.add_argument(
        "--sandbox",
        choices=sorted(agents.VALID_SANDBOXES),
        help="Sandbox policy (default from agent profile or workspace-write)",
    )
    p.add_argument(
        "--workdir",
        help="Optional absolute working root passed to codex exec -C",
    )
    p.add_argument(
        "--add-dir",
        action="append",
        default=[],
        help="Additional writable directory passed to codex exec --add-dir",
    )
    p.add_argument(
        "--output-schema",
        help="Optional JSON Schema file path for final response",
    )
    p.add_argument(
        "--grant",
        action="append",
        choices=sorted(agents.VALID_GRANTS),
        default=[],
        help="Explicitly grant env access (ssh, kerberos, proxy) if permitted by profile",
    )
    p.add_argument(
        "--run-id",
        help="Unique dispatch-<32 lowercase hex> for subsequent inspect after a lost reply",
    )
    p.add_argument("--scope", default="ad-hoc", help="Short task scope label")
    p.add_argument("--timeout", type=int, default=300, help="Timeout in seconds")
    p.add_argument("--verify-cmd", help="Optional independent verifier shell command")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_delegate)


def _configure_runs(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--current-thread",
        action="store_true",
        help="Only runs launched by this Codex thread",
    )
    p.add_argument(
        "--include-incomplete",
        action="store_true",
        help="Show starts without a matching finish as unknown",
    )
    p.add_argument(
        "--worker",
        action="append",
        metavar="NAME",
        help="Match a recorded worker name before --last (repeat for any of several)",
    )
    p.add_argument("--last", type=int, default=20, help="Max recent runs to show")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_runs)


def _configure_inspect(p: argparse.ArgumentParser) -> None:
    p.add_argument("run_id")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect)


def _configure_durable(p: argparse.ArgumentParser) -> None:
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
    p.set_defaults(func=cmd_durable)


def _configure_enforce(p: argparse.ArgumentParser) -> None:
    p.add_argument("--repo", help="Optional single OSS repo name to check")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_enforce)


def _configure_estate(
    p: argparse.ArgumentParser, *, include_workspace: bool = False
) -> None:
    est_sub = p.add_subparsers(dest="estate_action", required=True)
    p_est_snap = est_sub.add_parser(
        "snapshot", help="Capture a content-addressed snapshot"
    )
    p_est_snap.add_argument("archive_dir")
    p_est_snap.add_argument("source_root")
    p_est_snap.add_argument("selections", nargs="+")
    p_est_snap.add_argument("--json", action="store_true")
    p_est_snap.set_defaults(func=cmd_estate)

    for est_act in ("resume", "fork"):
        p_est_rf = est_sub.add_parser(
            est_act, help=f"{est_act.title()} a snapshot into a fresh directory"
        )
        p_est_rf.add_argument("archive_dir")
        p_est_rf.add_argument("dest_root")
        p_est_rf.add_argument("--key", help="64-hex snapshot manifest digest")
        p_est_rf.add_argument(
            "--disk-budget-bytes",
            nargs=2,
            type=int,
            metavar=("PEAK", "RESERVE"),
            help="Require at least PEAK + RESERVE free bytes on the output volume before extraction",
        )
        p_est_rf.add_argument("--json", action="store_true")
        p_est_rf.set_defaults(func=cmd_estate)

    for est_act in ("push", "pull"):
        p_est_pp = est_sub.add_parser(
            est_act,
            help=f"{est_act.title()} snapshot via LocalFilesystemBlobStore or provider blobstore",
        )
        p_est_pp.add_argument("archive_dir")
        p_est_pp.add_argument("--store-dir", default=None)
        p_est_pp.add_argument("--key-prefix", default="")
        p_est_pp.add_argument("--blobstore", default=None)
        p_est_pp.add_argument(
            "--blobstore-arg",
            action="append",
            default=[],
            help="Repeatable trailing argument forwarded to the blobstore CLI",
        )
        _add_access(p_est_pp)
        p_est_pp.add_argument("--key", help="64-hex snapshot manifest digest")
        p_est_pp.add_argument("--json", action="store_true")
        p_est_pp.set_defaults(func=cmd_estate)

    if include_workspace:
        _configure_assemble(
            est_sub.add_parser(
                "assemble", help="Assemble a workspace (hydrate or estate snapshot)"
            )
        )
        _configure_hydrate(
            est_sub.add_parser(
                "hydrate", help="Hydrate a workspace directory from a profile JSON"
            )
        )
        _configure_hydrate_profile(
            est_sub.add_parser("profile", help="Emit a workspace profile for hydrate")
        )


def _configure_workflow(
    p: argparse.ArgumentParser, *, include_low_level: bool = False
) -> None:
    wf_sub = p.add_subparsers(dest="workflow_action", required=True)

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
    p_wf_prep.set_defaults(func=cmd_workflow)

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
    p_wf_run.set_defaults(func=cmd_workflow)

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
    p_wf_prom.set_defaults(func=cmd_workflow)

    p_wf_ret = wf_sub.add_parser(
        "retire",
        help="Remove an ephemeral worktree only after verifying it is landed",
    )
    p_wf_ret.add_argument("--repo", required=True)
    p_wf_ret.add_argument("--worktree", required=True)
    p_wf_ret.add_argument("--force-discard", action="store_true")
    p_wf_ret.add_argument("--json", action="store_true")
    p_wf_ret.set_defaults(func=cmd_workflow)

    p_wf_gc = wf_sub.add_parser(
        "gc",
        help="Safely prune landed ephemeral worktrees, temp histories, and optional build targets",
    )
    p_wf_gc.add_argument("--apply", action="store_true")
    p_wf_gc.add_argument("--build-targets", action="store_true")
    p_wf_gc.add_argument("--json", action="store_true")
    p_wf_gc.set_defaults(func=cmd_workflow)

    if include_low_level:
        _configure_durable(
            wf_sub.add_parser(
                "engine",
                help="Low-level embedded tokeira-sqlite mission commands",
            )
        )
        p_wf_task = wf_sub.add_parser(
            "task", help="Schedule and verify supervised repository tasks"
        )
        tasks.parser(p_wf_task)
        p_wf_task.set_defaults(func=cmd_task)


def _normalize_blobstore_args(argv: list[str]) -> list[str]:
    """Allow `--blobstore-arg --flag` without argparse treating --flag as an option."""
    out: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] == "--blobstore-arg" and i + 1 < len(argv):
            out.append(f"--blobstore-arg={argv[i + 1]}")
            i += 2
        else:
            out.append(argv[i])
            i += 1
    return out


def main() -> int:
    raw_argv = sys.argv[1:]
    trailing: list[str] = []
    if "--" in raw_argv:
        sep = raw_argv.index("--")
        trailing = raw_argv[sep + 1 :]
        raw_argv = raw_argv[:sep]
    raw_argv = _normalize_blobstore_args(raw_argv)

    parser = argparse.ArgumentParser(
        prog="automata",
        description="Automata engineering workspace CLI",
    )
    parser.add_argument("--config", help="Optional path to automata.json")
    parser.add_argument("--manifest", help=argparse.SUPPRESS)
    _add_access(parser, global_options=True)
    parser.set_defaults(provider=None, provider_boundary=None)
    parser.add_argument("--supervised-worker", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(
        dest="command",
        required=True,
        metavar="{repo,agent,run,workflow,estate,check}",
    )

    # 6 visible primary nouns
    p_repo = sub.add_parser(
        "repo",
        help="Manage cohort repositories (list, status, sync, update, path, exec, land, audit, mainline)",
    )
    repo_sub = p_repo.add_subparsers(dest="repo_action", required=True)
    _configure_list(repo_sub.add_parser("list", help="List manifest repos"))
    _configure_collection(
        repo_sub.add_parser("status", help="Parallel colocated-jj status table")
    )
    _configure_collection(
        repo_sub.add_parser("audit", help="Read-only offline compliance audit (JSON)")
    )
    _configure_collection(
        repo_sub.add_parser(
            "sync", help="Clone missing + fetch clean + track default bookmarks"
        )
    )
    _configure_collection(
        repo_sub.add_parser(
            "update", help="Sync + advance empty clean @ to <default>@origin"
        )
    )
    _configure_path(
        repo_sub.add_parser("path", help="Print absolute path to a repo checkout")
    )
    _configure_collection(
        repo_sub.add_parser("exec", help="Run a command across matching repos")
    )
    _configure_land(
        repo_sub.add_parser(
            "land", help="Verify canonical revision or fast-forward with --apply"
        )
    )
    _configure_mainline(
        repo_sub.add_parser(
            "mainline", help="Audit or apply guarded Git fast-forward reconciliation"
        )
    )

    p_agent = sub.add_parser(
        "agent",
        help="Discover, inspect, and launch configured agents (list, show, run, status)",
    )
    p_agent.add_argument("--repo", help="Filter agents matching a repository")
    p_agent.add_argument("--boundary", help="Filter agents authorized for a boundary")
    p_agent.add_argument(
        "--capability", help="Filter agents declaring a capability tag"
    )
    p_agent.add_argument("--json", action="store_true")
    agent_sub = p_agent.add_subparsers(dest="agent_action")
    p_agent_list = agent_sub.add_parser("list", help="List configured agents")
    p_agent_list.add_argument("--repo", default=argparse.SUPPRESS)
    p_agent_list.add_argument("--boundary", default=argparse.SUPPRESS)
    p_agent_list.add_argument("--capability", default=argparse.SUPPRESS)
    p_agent_list.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_agent_list.set_defaults(func=cmd_agents)
    p_agent_show = agent_sub.add_parser("show", help="Inspect one configured agent")
    p_agent_show.add_argument("name", help="Agent name")
    p_agent_show.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    p_agent_show.set_defaults(func=cmd_agents)
    p_agent_run = agent_sub.add_parser(
        "run", help="Dispatch a supervised task to a configured agent"
    )
    _configure_delegate(p_agent_run, positional_agent=True)
    p_agent_status = agent_sub.add_parser(
        "status", help="List configured agent profiles and transport status"
    )
    p_agent_status.add_argument(
        "--json", action="store_true", default=argparse.SUPPRESS
    )
    p_agent_status.set_defaults(func=cmd_workers)
    p_agent.set_defaults(func=cmd_agents)

    p_run = sub.add_parser(
        "run",
        help="Inspect supervised run ledger and receipts (list, show)",
    )
    run_sub = p_run.add_subparsers(dest="run_action", required=True)
    _configure_runs(
        run_sub.add_parser("list", help="Show supervised delegation run ledger")
    )
    _configure_inspect(
        run_sub.add_parser("show", help="Inspect a supervised run by ID")
    )

    p_wf = sub.add_parser(
        "workflow",
        help="Durable workflow lifecycle (prepare, run, promote, retire, gc, engine, task)",
    )
    _configure_workflow(p_wf, include_low_level=True)

    p_est = sub.add_parser(
        "estate",
        help="Workspace assembly and snapshots (snapshot, resume, fork, push, pull, assemble, hydrate, profile)",
    )
    _configure_estate(p_est, include_workspace=True)

    p_check = sub.add_parser(
        "check",
        help="Verify host health, process invariants, and providers",
    )
    p_check.add_argument("--doctor", action="store_true", help="Run doctor checks")
    p_check.add_argument(
        "--enforce", action="store_true", help="Run process invariant checks"
    )
    p_check.add_argument(
        "--providers", action="store_true", help="Inspect configured providers"
    )
    p_check.add_argument("--repo", help="Optional single OSS repo name for --enforce")
    p_check.add_argument(
        "--boundary", default="oss", help="Boundary scope for doctor checks"
    )
    _add_access(p_check)
    p_check.add_argument("--verify", action="store_true", help="Verify provider files")
    p_check.add_argument("--name", help="Verify only the named provider")
    p_check.add_argument(
        "--probe-blobstore",
        metavar="STORE",
        help="With --providers --verify, write and read a disposable test object",
    )
    p_check.add_argument("--via", help="Delegate checks to a configured worker")
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(func=cmd_check)

    # Hidden legacy top-level aliases (kept for compatibility, omitted from -h)
    _configure_list(sub.add_parser("list"))
    for _col_name in ("status", "audit", "sync", "update", "exec"):
        _configure_collection(sub.add_parser(_col_name))
    _configure_doctor(sub.add_parser("doctor"))
    _configure_hydrate_profile(sub.add_parser("hydrate-profile"))
    _configure_assemble(sub.add_parser("assemble"))
    _configure_hydrate(sub.add_parser("hydrate"))
    _configure_providers(sub.add_parser("providers"))
    _configure_mainline(sub.add_parser("mainline"))
    _configure_land(sub.add_parser("land"))
    _configure_path(sub.add_parser("path"))

    p_agt_legacy = sub.add_parser("agents")
    p_agt_legacy.add_argument("--repo")
    p_agt_legacy.add_argument("--boundary")
    p_agt_legacy.add_argument("--capability")
    p_agt_legacy.add_argument("--json", action="store_true")
    agt_legacy_sub = p_agt_legacy.add_subparsers(dest="agents_action")
    p_agt_legacy_show = agt_legacy_sub.add_parser("show")
    p_agt_legacy_show.add_argument("name")
    p_agt_legacy_show.add_argument("--json", action="store_true")
    p_agt_legacy_show.set_defaults(func=cmd_agents)
    p_agt_legacy.set_defaults(func=cmd_agents)

    p_wrk_legacy = sub.add_parser("workers")
    p_wrk_legacy.add_argument("--json", action="store_true")
    p_wrk_legacy.set_defaults(func=cmd_workers)

    _configure_delegate(sub.add_parser("delegate"), positional_agent=False)
    p_task_legacy = sub.add_parser("task")
    tasks.parser(p_task_legacy)
    p_task_legacy.set_defaults(func=cmd_task)
    _configure_runs(sub.add_parser("runs"))
    _configure_inspect(sub.add_parser("inspect"))
    _configure_durable(sub.add_parser("durable"))
    _configure_enforce(sub.add_parser("enforce"))

    args = parser.parse_args(raw_argv)
    if args.command == "exec" or (
        args.command == "repo" and getattr(args, "repo_action", None) == "exec"
    ):
        args.cmd = trailing
    if args.command == "delegate" or (
        args.command == "agent" and getattr(args, "agent_action", None) == "run"
    ):
        args.prompt = trailing
    try:
        return args.func(args)
    except protocol.ProtocolError as exc:
        code = (
            2
            if isinstance(exc, protocol.BoundaryDenied)
            or exc.field
            in {"run_id", "repo.name", "profile.name", "verify", "boundary", "provider"}
            and isinstance(exc, protocol.SchemaError)
            else 1
        )
        error = (
            exc.message
            if exc.message
            in {"unknown_repos", "profile_not_found", "blobstore_not_found"}
            else exc.code
        )
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": error,
                    "field": exc.field,
                    "message": exc.message,
                }
            ),
            file=sys.stderr,
        )
        return code
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print(
            json.dumps({"schema": "automata.error/v1", "error": "operation_failed"}),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
