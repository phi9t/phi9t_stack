"""Workspace assembly, hydration, estate snapshots, mainline reconciliation, and canonical landing."""

from __future__ import annotations

import argparse
import fcntl
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import (
    LocalFilesystemBlobStore,
    SubprocessBlobStore,
    acceptance,
    estate,
    mainline,
    protocol,
    workspace,
)
from .blobstore import _absolute_root, _key_parts, _publish_directory
from .cohort import (
    _inspect_staging_dir,
    _is_ancestor,
    _is_empty_commit,
    _rev_id,
    _select_repos,
)
from .health import _resolve_temporal_bin
from .runtime import (
    Runtime,
    _atomic_write,
    _check_root,
    _checked_child,
    _load_runtime_config,
    _run_jj,
    _sanitize_text,
)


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
    args: Any, runs: Path, temporal_bin: Path | None, base: str, target: str
) -> dict[str, Any]:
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


def _land_locked(
    args: Any,
    dest: Path,
    source: Path,
    branch: str,
    runs: Path,
    temporal_bin: Path | None = None,
) -> int:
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


def configure_hydrate_profile(
    p: argparse.ArgumentParser,
    *,
    add_access: Callable[..., None],
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument("profile", help="Profile name in cohort/profiles/")
    p.add_argument("--root", help="Checkout root directory")
    add_access(p)
    p.add_argument("--out", help="Write profile JSON to file")
    p.set_defaults(func=func)


def configure_assemble(
    p: argparse.ArgumentParser,
    *,
    add_access: Callable[..., None],
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument("profile", help="Profile name in cohort/profiles/")
    p.add_argument("--mode", choices=("hydrate", "estate"), default="hydrate")
    p.add_argument("--root", help="Checkout root directory")
    p.add_argument("--dest", help="New output directory. Existing paths are refused.")
    p.add_argument("--devx-worktree", help=argparse.SUPPRESS)
    add_access(p)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=func)


def configure_hydrate(
    p: argparse.ArgumentParser,
    *,
    func: Callable[[argparse.Namespace], int],
) -> None:
    p.add_argument("--profile", required=True, help="Profile JSON file or catalog name")
    p.add_argument("--checkout-root", required=True, help="Checkout root directory")
    p.add_argument("--output", required=True, help="Fresh output directory")
    p.add_argument("--examples-dir", default=None, help="Optional examples source")
    p.add_argument("--output-name", default=None, help="Optional workspace filename")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=func)


def configure_mainline(
    p: argparse.ArgumentParser,
    *,
    func: Callable[[argparse.Namespace], int],
) -> None:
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
        p_ml_cmd.set_defaults(func=func)


def configure_land(
    p: argparse.ArgumentParser,
    *,
    add_access: Callable[..., None],
    func: Callable[[argparse.Namespace], int],
) -> None:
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
    add_access(p)
    p.set_defaults(func=func)


def configure_estate(
    p: argparse.ArgumentParser,
    *,
    include_workspace: bool = False,
    add_access: Callable[..., None],
    estate_func: Callable[[argparse.Namespace], int],
    assemble_func: Callable[[argparse.Namespace], int],
    hydrate_func: Callable[[argparse.Namespace], int],
    profile_func: Callable[[argparse.Namespace], int],
) -> None:
    est_sub = p.add_subparsers(dest="estate_action", required=True)
    p_est_snap = est_sub.add_parser(
        "snapshot", help="Capture a content-addressed snapshot"
    )
    p_est_snap.add_argument("archive_dir")
    p_est_snap.add_argument("source_root")
    p_est_snap.add_argument("selections", nargs="+")
    p_est_snap.add_argument("--json", action="store_true")
    p_est_snap.set_defaults(func=estate_func)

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
        p_est_rf.set_defaults(func=estate_func)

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
        add_access(p_est_pp)
        p_est_pp.add_argument("--key", help="64-hex snapshot manifest digest")
        p_est_pp.add_argument("--json", action="store_true")
        p_est_pp.set_defaults(func=estate_func)

    if include_workspace:
        configure_assemble(
            est_sub.add_parser(
                "assemble", help="Assemble a workspace (hydrate or estate snapshot)"
            ),
            add_access=add_access,
            func=assemble_func,
        )
        configure_hydrate(
            est_sub.add_parser(
                "hydrate", help="Hydrate a workspace directory from a profile JSON"
            ),
            func=hydrate_func,
        )
        configure_hydrate_profile(
            est_sub.add_parser("profile", help="Emit a workspace profile for hydrate"),
            add_access=add_access,
            func=profile_func,
        )
