#!/usr/bin/env python3
"""Boundary-enforcing colocated-jj cohort CLI with supervised worker delegation."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from automata_ops import (
    agents,
    protocol,
    tasks,
)
from automata_ops import cohort as cohort
from automata_ops import health as health
from automata_ops import landing as landing
from automata_ops import runtime as runtime
from automata_ops import supervise as supervise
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
from automata_ops.health import _durable_env as _durable_env
from automata_ops.health import _instance_automata_bin as _instance_automata_bin
from automata_ops.health import _parse_simple_toml_values as _parse_simple_toml_values
from automata_ops.health import _resolve_temporal_bin as _resolve_temporal_bin
from automata_ops.health import (
    _validate_durable_state_dir as _validate_durable_state_dir,
)
from automata_ops.health import cmd_durable as cmd_durable
from automata_ops.health import cmd_enforce as cmd_enforce
from automata_ops.landing import _assemble as _assemble
from automata_ops.landing import _blob_store_root as _blob_store_root
from automata_ops.landing import _hydrate_input as _hydrate_input
from automata_ops.landing import _land_authorize as _land_authorize
from automata_ops.landing import _land_locked as _land_locked
from automata_ops.landing import _resolve_blobstore as _resolve_blobstore
from automata_ops.landing import _resolve_estate_key as _resolve_estate_key
from automata_ops.landing import _resolve_profile as _resolve_profile
from automata_ops.landing import cmd_assemble as cmd_assemble
from automata_ops.landing import cmd_estate as cmd_estate
from automata_ops.landing import cmd_hydrate as cmd_hydrate
from automata_ops.landing import cmd_hydrate_profile as cmd_hydrate_profile
from automata_ops.landing import cmd_land as cmd_land
from automata_ops.landing import cmd_mainline as cmd_mainline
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


def cmd_providers(args: argparse.Namespace) -> int:
    return cohort.cmd_providers(
        args,
        delegate_fn=_delegate_byted_subcommand,
        error_fn=_delegation_error,
    )


def cmd_doctor(args: argparse.Namespace) -> int:
    return health.cmd_doctor(
        args,
        delegate_fn=_delegate_byted_subcommand,
        error_fn=_delegation_error,
    )


def cmd_check(args: argparse.Namespace) -> int:
    return health.cmd_check(
        args,
        doctor_fn=cmd_doctor,
        enforce_fn=cmd_enforce,
        providers_fn=cmd_providers,
    )


def cmd_workflow(args: argparse.Namespace) -> int:
    return health.cmd_workflow(args, land_cmd=cmd_land)


def cmd_task(args: argparse.Namespace) -> int:
    return health.cmd_task(args, run_delegation_fn=_run_supervised_delegation)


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
    landing.configure_land(
        repo_sub.add_parser(
            "land", help="Verify canonical revision or fast-forward with --apply"
        ),
        add_access=_add_access,
        func=cmd_land,
    )
    landing.configure_mainline(
        repo_sub.add_parser(
            "mainline", help="Audit or apply guarded Git fast-forward reconciliation"
        ),
        func=cmd_mainline,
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
    health.configure_workflow(
        p_wf,
        include_low_level=True,
        workflow_func=cmd_workflow,
        durable_func=cmd_durable,
        task_func=cmd_task,
    )

    p_est = sub.add_parser(
        "estate",
        help="Workspace assembly and snapshots (snapshot, resume, fork, push, pull, assemble, hydrate, profile)",
    )
    landing.configure_estate(
        p_est,
        include_workspace=True,
        add_access=_add_access,
        estate_func=cmd_estate,
        assemble_func=cmd_assemble,
        hydrate_func=cmd_hydrate,
        profile_func=cmd_hydrate_profile,
    )

    p_check = sub.add_parser(
        "check",
        help="Verify host health, process invariants, and providers",
    )
    health.configure_check(p_check, add_access=_add_access, func=cmd_check)

    # Hidden legacy top-level aliases (kept for compatibility, omitted from -h)
    _configure_list(sub.add_parser("list"))
    for _col_name in ("status", "audit", "sync", "update", "exec"):
        _configure_collection(sub.add_parser(_col_name))
    health.configure_doctor(
        sub.add_parser("doctor"), add_access=_add_access, func=cmd_doctor
    )
    landing.configure_hydrate_profile(
        sub.add_parser("hydrate-profile"),
        add_access=_add_access,
        func=cmd_hydrate_profile,
    )
    landing.configure_assemble(
        sub.add_parser("assemble"), add_access=_add_access, func=cmd_assemble
    )
    landing.configure_hydrate(sub.add_parser("hydrate"), func=cmd_hydrate)
    _configure_providers(sub.add_parser("providers"))
    landing.configure_mainline(sub.add_parser("mainline"), func=cmd_mainline)
    landing.configure_land(
        sub.add_parser("land"), add_access=_add_access, func=cmd_land
    )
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
    health.configure_durable(sub.add_parser("durable"), func=cmd_durable)
    health.configure_enforce(sub.add_parser("enforce"), func=cmd_enforce)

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
