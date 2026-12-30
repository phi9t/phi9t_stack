"""Cohort repository selection, jj auditing/syncing, and provider commands."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

from . import protocol
from .runtime import (
    LEGACY_BOUNDARY,
    Runtime,
    _base_env,
    _checked_child,
    _load_runtime_config,
    _require_boundary,
    _require_known,
    _run_jj,
    _sanitize_error,
    _url_transport,
)

_PROVIDERS = "automata.providers/v1"
_VERIFICATION = "automata.provider-verification/v1"

_DelegateFn = Callable[..., tuple[Optional[dict[str, Any]], dict[str, Any]]]
_ErrorFn = Callable[[dict[str, Any]], int]


def _select_repos(
    cfg: Runtime,
    boundary: str,
    group: str | None = None,
    names: list[str] | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    _require_boundary(cfg, boundary)
    if names:
        _require_known(cfg, names)
    root = cfg.catalog.repos_root or cfg.config.repos_root
    selected = [
        asdict(repo)
        for repo in cfg.catalog.repos.values()
        if (boundary == "all" or repo.boundary == boundary)
        and (not group or repo.group == group)
        and (not names or repo.name in names)
    ]
    if names and set(names) != {r["name"] for r in selected}:
        raise protocol.ConformanceError("repos", "unknown_repos")
    for row in selected:
        _checked_child(root, row["name"], "repo.name")
        row["group"] = row["group"] or "-"
    return root, selected


def _transport_info(url: str) -> tuple[str, str]:
    return _url_transport(url)


def _normalize_origin_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    scheme, _ = _transport_info(cleaned)
    if scheme == "file" or (
        scheme == "unknown" and ":" not in cleaned.split("/", 1)[0]
    ):
        raw = urlsplit(cleaned).path if cleaned.startswith("file://") else cleaned
        try:
            return str(Path(raw).resolve())
        except OSError:
            return raw
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    return cleaned


def _print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(fmt.format(*["-" * w for w in widths]))
    for row in rows:
        print(fmt.format(*row))


def _rev_id(repo_dir: Path, revset: str) -> str | None:
    p = _run_jj(
        ["log", "-r", revset, "--no-graph", "-T", "commit_id"],
        repo=repo_dir,
        timeout=30,
    )
    if p.returncode == 0:
        val = p.stdout.strip()
        # Multiple parents or conflicted bookmarks concatenate IDs in this template.
        if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", val):
            return val
    return None


def _is_ancestor(repo_dir: Path, anc: str, desc: str) -> bool:
    p = _run_jj(
        ["log", "-r", f"({anc}) & ::({desc})", "--no-graph", "-T", "commit_id"],
        repo=repo_dir,
        timeout=30,
    )
    return p.returncode == 0 and bool(p.stdout.strip())


def _is_empty_commit(repo_dir: Path, revset: str) -> bool:
    p = _run_jj(
        ["log", "-r", revset, "--no-graph", "-T", 'if(empty, "EMPTY", "NONEMPTY")'],
        repo=repo_dir,
        timeout=30,
    )
    return p.returncode == 0 and p.stdout.strip() == "EMPTY"


def _unlanded_workspace_tips(
    repo: Path, canonical: Path, main: str
) -> list[str] | None:
    # Read registered snapshots without visiting (or snapshotting) other checkouts.
    # Only peel the ordinary empty working copy, never a merge or described change.
    template = (
        "if(target.empty() && target.parents().len() == 1 && !target.description() "
        "&& !target.conflict(), target.parents().first().commit_id(), "
        'target.commit_id()) ++ "\n"'
    )
    result = _run_jj(
        ["--ignore-working-copy", "workspace", "list", "-T", template],
        repo=repo,
        timeout=30,
    )
    tips = set(result.stdout.splitlines())
    if (
        result.returncode
        or not tips
        or not all(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", tip) for tip in tips)
    ):
        return None
    return sorted(
        tip for tip in tips if tip != main and not _is_ancestor(canonical, tip, main)
    )


def _inspect_staging_dir(staging_dir: Path) -> bool:
    # Inspect each component before descending. A missing optional checkout
    # is different from a dangling redirect or inaccessible metadata.
    marker = staging_dir / ".jj"
    for component in (*reversed(marker.parents), marker):
        try:
            mode = component.lstat().st_mode
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise ValueError("cannot inspect staging path") from exc
        if stat.S_ISLNK(mode):
            raise ValueError("redirected staging path")
        if not stat.S_ISDIR(mode):
            raise ValueError("invalid staging directory")
    return True


def _audit_one(entry: dict[str, Any], repos_root: Path) -> dict[str, Any]:
    name = entry["name"]
    boundary = entry.get("boundary", "unknown")
    group = entry.get("group", "-")
    default_bm = entry.get("default_bookmark", "main")
    repo_dir = repos_root / name
    checks: dict[str, Any] = {
        "exists": repo_dir.is_dir(),
        "jj_dir": (repo_dir / ".jj").is_dir(),
        "git_dir": (repo_dir / ".git").is_dir(),
        "git_is_file": (repo_dir / ".git").is_file(),
        "linked_worktrees": 0,
        "colocated": False,
        "jj_clean": False,
        "local_ok": False,
        "bookmark_tracked": False,
        "bookmark_state": "missing",
        "origin_scheme": "missing",
        "origin_host": "missing",
        "origin_url_matches": False,
        "ssh_ok_for_byted": boundary != LEGACY_BOUNDARY,
        "head": None,
        "remote_head": None,
    }
    errors: list[str] = []

    if not checks["exists"]:
        errors.append("repo directory missing")
        return {
            "name": name,
            "group": group,
            "boundary": boundary,
            "default_bookmark": default_bm,
            "ok": False,
            "checks": checks,
            "errors": errors,
        }

    if checks["git_is_file"]:
        errors.append("linked git worktree (.git is a file)")
    wt_dir = repo_dir / ".git" / "worktrees"
    if wt_dir.is_dir():
        wt_count = sum(1 for item in wt_dir.iterdir() if item.is_dir())
        checks["linked_worktrees"] = wt_count
        if wt_count > 0:
            errors.append(f"{wt_count} linked git worktrees present")

    if not checks["jj_dir"]:
        errors.append(".jj directory missing")
        return {
            "name": name,
            "group": group,
            "boundary": boundary,
            "default_bookmark": default_bm,
            "ok": False,
            "checks": checks,
            "errors": errors,
        }
    if not checks["git_dir"]:
        errors.append(".git directory missing (not colocated)")

    col = _run_jj(["git", "colocation", "status"], repo=repo_dir, timeout=30)
    checks["colocated"] = col.returncode == 0 and "is currently colocated" in (
        col.stdout + col.stderr
    )
    if not checks["colocated"]:
        errors.append("not colocated with git")

    st = _run_jj(["status"], repo=repo_dir, timeout=60)
    checks["jj_clean"] = st.returncode == 0 and "The working copy has no changes." in (
        st.stdout + st.stderr
    )
    if not checks["jj_clean"]:
        errors.append("working copy not clean")

    parent_id = _rev_id(repo_dir, "@-")
    if parent_id:
        checks["head"] = parent_id[:12]

    main = _rev_id(repo_dir, default_bm)
    if not parent_id or parent_id != main:
        errors.append("canonical checkout differs from local bookmark")
    if main:
        # Active task workspaces are expected alongside a clean canonical checkout.
        checks["unlanded_workspace_tips"] = _unlanded_workspace_tips(
            repo_dir, repo_dir, main
        )
        if checks["unlanded_workspace_tips"] is None:
            errors.append("cannot enumerate canonical workspace tips")
    staging_base = repos_root.resolve().parent / "work" / "integration" / name
    try:
        staged = _inspect_staging_dir(staging_base)
    except ValueError as exc:
        errors.append(str(exc))
        staged = False
    if staged:
        tip = _rev_id(staging_base, default_bm)
        if not tip or not main or not _is_ancestor(repo_dir, tip, main):
            errors.append("unlanded integration bookmark")
        if main:
            pending = _unlanded_workspace_tips(staging_base, repo_dir, main)
            checks["unlanded_integration_tips"] = pending
            if pending is None:
                errors.append("cannot enumerate integration workspace tips")
            elif pending:
                errors.append("unlanded integration workspace tips")
    # Local checkout integrity is independent of upstream publication.
    checks["local_ok"] = not errors

    bm_t = _run_jj(
        [
            "bookmark",
            "list",
            "--remote",
            "origin",
            default_bm,
            "-T",
            'name ++ "@" ++ remote ++ " tracked=" ++ tracked ++ "\n"',
        ],
        repo=repo_dir,
        timeout=30,
    )
    if bm_t.returncode == 0:
        checks["bookmark_tracked"] = (
            f"{default_bm}@origin tracked=true" in bm_t.stdout.splitlines()
        )
    if not checks["bookmark_tracked"]:
        errors.append(f"{default_bm}@origin not tracked")
        checks["bookmark_state"] = "untracked"
    else:
        remote_id = _rev_id(repo_dir, f"{default_bm}@origin")
        if remote_id:
            checks["remote_head"] = remote_id[:12]
        if parent_id and remote_id:
            if parent_id == remote_id:
                checks["bookmark_state"] = "synced"
            elif _is_ancestor(repo_dir, parent_id, remote_id):
                checks["bookmark_state"] = "behind"
            elif _is_ancestor(repo_dir, remote_id, parent_id):
                checks["bookmark_state"] = "ahead"
            else:
                checks["bookmark_state"] = "diverged"
        else:
            checks["bookmark_state"] = "unknown"
        state = checks["bookmark_state"]
        if state == "unknown":
            errors.append(f"cannot compare checkout to cached {default_bm}@origin")
        elif state == "diverged":
            errors.append(f"checkout diverged from cached {default_bm}@origin")
        elif state == "behind":
            errors.append(f"checkout is behind cached {default_bm}@origin")

    expected_url = entry.get("url")
    rem = _run_jj(["git", "remote", "list"], repo=repo_dir, timeout=30)
    if rem.returncode == 0:
        for line in rem.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0] == "origin":
                actual_url = parts[1].strip()
                scheme, host = _transport_info(actual_url)
                checks["origin_scheme"] = scheme
                checks["origin_host"] = host
                if expected_url:
                    matches = _normalize_origin_url(
                        actual_url
                    ) == _normalize_origin_url(str(expected_url))
                    checks["origin_url_matches"] = matches
                    if not matches:
                        errors.append("origin url does not match manifest")
                else:
                    checks["origin_url_matches"] = True
                if boundary == LEGACY_BOUNDARY:
                    checks["ssh_ok_for_byted"] = scheme == "ssh"
                    if scheme != "ssh":
                        errors.append(f"byted origin must use ssh (got {scheme})")
                break
    if checks["origin_scheme"] == "missing":
        errors.append("origin remote missing")

    return {
        "name": name,
        "group": group,
        "boundary": boundary,
        "default_bookmark": default_bm,
        "ok": len(errors) == 0,
        "checks": checks,
        "errors": errors,
    }


def _parallel_map(
    fn: Callable[[dict[str, Any]], dict[str, Any]],
    items: list[dict[str, Any]],
    jobs: int,
) -> list[dict[str, Any]]:
    if jobs <= 1 or len(items) <= 1:
        return [fn(item) for item in items]
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=min(jobs, len(items))
    ) as pool:
        return list(pool.map(fn, items))


def _sync_one(
    entry: dict[str, Any], repos_root: Path, advance: bool = False
) -> dict[str, Any]:
    name = entry["name"]
    group = entry.get("group", "-")
    url = entry.get("url")
    default_bm = entry.get("default_bookmark", "main")
    boundary = entry.get("boundary", "unknown")
    repo_dir = repos_root / name
    if not url:
        return {
            "name": name,
            "group": group,
            "boundary": boundary,
            "action": "error",
            "ok": False,
            "error": "missing url in manifest",
        }
    scheme, host = _transport_info(url)
    if boundary == LEGACY_BOUNDARY and scheme != "ssh":
        return {
            "name": name,
            "group": group,
            "boundary": boundary,
            "action": "error",
            "ok": False,
            "error": f"byted url must use ssh (got {scheme})",
        }

    if not repo_dir.exists():
        if entry.get("single_branch"):
            init = _run_jj(
                ["git", "init", "--colocate", str(repo_dir)],
                cwd=repos_root,
                timeout=120,
            )
            if init.returncode != 0:
                shutil.rmtree(repo_dir, ignore_errors=True)
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "jj_init_failed",
                    "ok": False,
                    "error": _sanitize_error(init.stderr, url),
                }
            add_rem = _run_jj(
                ["git", "remote", "add", "origin", url],
                repo=repo_dir,
                timeout=60,
            )
            if add_rem.returncode != 0:
                shutil.rmtree(repo_dir, ignore_errors=True)
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "clone_failed",
                    "ok": False,
                    "error": _sanitize_error(add_rem.stderr, url),
                }
            fetch = _run_jj(
                ["git", "fetch", "--remote", "origin", "--branch", default_bm],
                repo=repo_dir,
                timeout=600,
            )
            if fetch.returncode != 0:
                shutil.rmtree(repo_dir, ignore_errors=True)
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "clone_failed",
                    "ok": False,
                    "error": _sanitize_error(fetch.stderr, url),
                }
            checkout = _run_jj(
                ["new", f"{default_bm}@origin"],
                repo=repo_dir,
                timeout=60,
            )
            if checkout.returncode != 0:
                shutil.rmtree(repo_dir, ignore_errors=True)
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "clone_failed",
                    "ok": False,
                    "error": _sanitize_error(checkout.stderr, url),
                }
        else:
            clone = _run_jj(
                ["git", "clone", "--colocate", url, str(repo_dir)],
                cwd=repos_root,
                timeout=600,
            )
            if clone.returncode != 0:
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "clone_failed",
                    "ok": False,
                    "error": _sanitize_error(clone.stderr, url),
                }
        action = "cloned"
    else:
        st = _run_jj(["status"], repo=repo_dir, timeout=60)
        if st.returncode != 0 or "The working copy has no changes." not in (
            st.stdout + st.stderr
        ):
            return {
                "name": name,
                "group": group,
                "boundary": boundary,
                "action": "skipped_dirty",
                "ok": False,
                "error": "working copy not clean",
            }
        fetch_args = ["git", "fetch", "--remote", "origin"]
        if entry.get("single_branch"):
            fetch_args.extend(["--branch", default_bm])
        fetch = _run_jj(fetch_args, repo=repo_dir, timeout=300)
        if fetch.returncode != 0:
            return {
                "name": name,
                "group": group,
                "boundary": boundary,
                "action": "fetch_failed",
                "ok": False,
                "error": _sanitize_error(fetch.stderr, url),
            }
        action = "fetched"

    col = _run_jj(["git", "colocation", "status"], repo=repo_dir, timeout=30)
    if col.returncode != 0 or "is currently colocated" not in (col.stdout + col.stderr):
        _run_jj(["git", "colocation", "enable"], repo=repo_dir, timeout=60)
    _run_jj(["bookmark", "track", f"{default_bm}@origin"], repo=repo_dir, timeout=30)

    if advance and _is_empty_commit(repo_dir, "@"):
        parent_id = _rev_id(repo_dir, "@-")
        remote_id = _rev_id(repo_dir, f"{default_bm}@origin")
        if (
            parent_id
            and remote_id
            and parent_id != remote_id
            and remote_id == _rev_id(repo_dir, default_bm)
            and _is_ancestor(repo_dir, parent_id, remote_id)
        ):
            adv = _run_jj(["new", remote_id], repo=repo_dir, timeout=60)
            if adv.returncode == 0:
                action = "updated"

    audit = _audit_one(entry, repos_root)
    return {
        "name": name,
        "group": group,
        "boundary": boundary,
        "action": action,
        "origin_scheme": scheme,
        "origin_host": host,
        "ok": audit["ok"],
        "local_ok": audit["checks"]["local_ok"],
        "head": audit["checks"]["head"],
        "remote_head": audit["checks"]["remote_head"],
        "bookmark_state": audit["checks"]["bookmark_state"],
        "errors": audit["errors"],
    }


def _local_status(checks: dict[str, Any]) -> str:
    if "local_ok" not in checks:
        return "-"
    return "OK" if checks["local_ok"] else "FAIL"


def _print_status_table(results: list[dict[str, Any]]) -> None:
    rows = []
    for r in results:
        c = r["checks"]
        rows.append(
            [
                r["name"],
                r["group"],
                r["boundary"],
                "yes" if c["colocated"] else "NO",
                c["head"] or "-",
                _local_status(c),
                c["bookmark_state"],
                "clean" if c["jj_clean"] else "DIRTY",
                "OK" if r["ok"] else "FAIL",
            ]
        )
    _print_table(
        [
            "REPO",
            "GROUP",
            "BOUNDARY",
            "COLOC",
            "HEAD",
            "LOCAL",
            "VS CACHED ORIGIN",
            "WC",
            "STATE",
        ],
        rows,
    )
    passed = sum(1 for r in results if r["ok"])
    print(f"\n{passed}/{len(results)} ok")


def _print_sync_table(results: list[dict[str, Any]]) -> None:
    rows = []
    for r in results:
        rows.append(
            [
                r["name"],
                r["group"],
                r["boundary"],
                r["action"],
                r.get("head") or "-",
                _local_status(r),
                r.get("bookmark_state") or "-",
                "OK"
                if r["ok"]
                else f"FAIL ({'; '.join(r.get('errors') or [r.get('error', '')])})",
            ]
        )
    _print_table(
        [
            "REPO",
            "GROUP",
            "BOUNDARY",
            "ACTION",
            "HEAD",
            "LOCAL",
            "VS CACHED ORIGIN",
            "RESULT",
        ],
        rows,
    )
    passed = sum(1 for r in results if r["ok"])
    print(f"\n{passed}/{len(results)} ok")


def cmd_list(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    repos_root, selected = _select_repos(cfg, args.boundary, args.group, args.repos)
    rows = []
    out = []
    for r in selected:
        scheme, host = _transport_info(r.get("url", ""))
        item = {
            "name": r["name"],
            "group": r.get("group", "-"),
            "boundary": r.get("boundary", "unknown"),
            "default_bookmark": r.get("default_bookmark", "main"),
            "origin_scheme": scheme,
            "origin_host": host,
            "present": (repos_root / r["name"]).is_dir(),
        }
        out.append(item)
        rows.append(
            [
                item["name"],
                item["group"],
                item["boundary"],
                item["default_bookmark"],
                f"{scheme}/{host}",
                "yes" if item["present"] else "no",
            ]
        )
    if args.json:
        print(
            json.dumps(
                {"schema": "automata.list/v1", "count": len(out), "repos": out},
                indent=2,
            )
        )
    else:
        _print_table(
            ["REPO", "GROUP", "BOUNDARY", "BOOKMARK", "ORIGIN", "CLONED"], rows
        )
        print(f"\n{len(out)} repos")
    return 0


def _handle_delegated_collection(
    args: argparse.Namespace,
    cfg: Runtime,
    schema: str,
    boundary: str,
    names: list[str] | None,
    command: list[str],
    *,
    delegate_fn: _DelegateFn,
    error_fn: _ErrorFn,
) -> tuple[list[dict[str, Any]], str | None, int | None]:
    data, receipt = delegate_fn(
        cfg,
        args.via,
        args.command,
        schema,
        boundary,
        args.group,
        names,
        args.jobs,
        extra_args=["--", *command] if command else None,
    )
    if data is None:
        return [], None, error_fn(receipt)
    return data["results"], receipt["run_id"], None


def _restricted_boundaries(cfg: Runtime) -> set[str]:
    return ({r.boundary for r in cfg.refs} | set(cfg.inventory[1])) - {"oss"}


def _cmd_collection(
    args: argparse.Namespace,
    *,
    delegate_fn: _DelegateFn,
    error_fn: _ErrorFn,
) -> int:
    cfg = _load_runtime_config(args)
    subcmd = getattr(args, "repo_action", None) or args.command
    schema = f"automata.{subcmd}/v1"
    command = getattr(args, "cmd", [])
    if subcmd == "exec" and not command:
        print("missing command after --", file=sys.stderr)
        return 2
    boundary = protocol.validate_identifier(args.boundary, "boundary")
    names = [protocol.validate_identifier(n, "repo.name") for n in args.repos]
    root = cfg.config.repos_root
    results: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}
    via = args.via if boundary != "oss" else None
    local = not via or boundary == "all"
    remote = boundary
    local_names = names
    if via:
        cfg.require_worker(via)
        if boundary == "all":
            restricted = _restricted_boundaries(cfg) or {LEGACY_BOUNDARY}
            if len(restricted) == 1:
                remote = next(iter(restricted))
                public = {
                    r.name for r in cfg.catalog.repos.values() if r.boundary == "oss"
                }
                local_names = [n for n in names if n in public]
                names = [n for n in names if n not in public]
                if args.repos:
                    local = bool(local_names)
                    if not names:
                        via = None
            else:
                local = False
    if local:
        root, selected = _select_repos(
            cfg, "oss" if args.via else boundary, args.group, local_names
        )
        if subcmd in ("sync", "update") and selected:
            root.mkdir(parents=True, exist_ok=True)

        def run(entry: dict[str, Any]) -> dict[str, Any]:
            if subcmd == "exec":
                row = _exec_one(entry, root, command)
                if cfg.worker:
                    row.update(boundary=entry["boundary"], group=entry["group"])
                return row
            if subcmd in ("sync", "update"):
                return _sync_one(entry, root, advance=subcmd == "update")
            return _audit_one(entry, root)

        results = _parallel_map(run, selected, args.jobs)
    if via:
        delegated, run_id, error = _handle_delegated_collection(
            args,
            cfg,
            schema,
            remote,
            names,
            command,
            delegate_fn=delegate_fn,
            error_fn=error_fn,
        )
        if error is not None:
            return error
        results.extend(delegated)
        metadata.update(supervision_run_id=run_id, delegated_via=via)
    ok = bool(results) and all(r["ok"] for r in results)
    if args.json or subcmd == "audit":
        if cfg.worker:
            metadata["worker"] = cfg.worker
        if subcmd != "exec":
            metadata.update(boundary=boundary, repos_root=str(root))
        elif cfg.worker:
            metadata.update(boundary=boundary)
        print(
            json.dumps(
                {
                    "schema": schema,
                    **metadata,
                    "ok": ok,
                    "count": len(results),
                    "results": results,
                },
                indent=2,
            )
        )
    else:
        if subcmd == "status":
            _print_status_table(results)
        elif subcmd in ("sync", "update"):
            _print_sync_table(results)
        else:
            for row in results:
                tag = "OK" if row["ok"] else f"EXIT {row['exit_code']}"
                print(f"=== {row['name']} [{tag}] ===")
                if row["stdout"]:
                    print(row["stdout"])
                if row["stderr"]:
                    print(row["stderr"], file=sys.stderr)
        if via:
            print(f"supervised via {via} (run {metadata['supervision_run_id']})")
    return 0 if ok else 1


def _summarize_provider(
    provider: protocol.ProviderResult, catalog: protocol.Catalog
) -> dict[str, Any]:
    if isinstance(provider, protocol.Delegated):
        return asdict(provider)

    def owned(kind: str) -> list[str]:
        return sorted(
            name
            for (key, name), owner in catalog.owners.items()
            if key == kind and owner == provider.name
        )

    return {
        "name": provider.name,
        "boundary": provider.boundary,
        "status": "loaded",
        "manifest_count": len(owned("repo")),
        "profiles": owned("profile"),
        "blobstores": owned("blobstore"),
        "authorized_workers": sorted(provider.spec.authorized_workers or ()),
    }


def _verify_providers(
    cfg: Runtime, name: str | None, probe: str | None
) -> tuple[dict[str, Any], int]:
    selected = [p for p in cfg.providers if not name or p.name == name]
    if not selected:
        if cfg.override and not protocol.boundary_allowed(
            cfg.override.boundary, cfg.allowed
        ):
            raise protocol.BoundaryDenied(
                "provider", "provider identity requires authorization"
            )
        raise protocol.ConformanceError("provider", "no matching providers")
    catalog = cfg.catalog
    target = catalog.owners.get(("blobstore", probe)) if probe else None
    denied = any(isinstance(p, protocol.Delegated) for p in selected)
    if probe and not denied and target not in {p.name for p in selected}:
        raise protocol.ConformanceError("blobstore", "no matching blobstore")
    items = []
    for provider in selected:
        result = protocol.verify_provider(
            provider,
            catalog=catalog,
            host_workers=cfg.known_workers,
            worker=cfg.worker,
        )
        checks = list(result.checks)
        if probe and target == provider.name and result.ok and not denied:
            transport = protocol.verify_blobstore(catalog.blobstores[probe], probe=True)
            checks = [c for c in checks if c.name != "blobstore_probe"]
            checks.extend(transport.checks)
        passed = all(c.status != "fail" for c in checks)
        items.append(
            {
                "name": provider.name,
                "boundary": provider.boundary,
                "status": "verified" if passed else "failed",
                "checks": [
                    {k: v for k, v in asdict(c).items() if v is not None}
                    for c in checks
                ],
            }
        )
    ok = all(item["status"] == "verified" for item in items)
    return {
        "schema": _VERIFICATION,
        "ok": ok,
        "providers": items,
    }, 2 if denied else int(not ok)


def cmd_providers(
    args: argparse.Namespace,
    *,
    delegate_fn: _DelegateFn,
    error_fn: _ErrorFn,
) -> int:
    if not args.verify and (args.name is not None or args.probe_blobstore is not None):
        raise protocol.SchemaError("verify", "selection and probing require --verify")
    for option in (args.name, args.probe_blobstore):
        if option is not None:
            protocol.validate_identifier(option, "verify")
    cfg = _load_runtime_config(args)
    schema = _VERIFICATION if args.verify else _PROVIDERS
    code = 0
    payload: dict[str, Any]
    if args.via:
        data, receipt = delegate_fn(
            cfg,
            args.via,
            "providers",
            schema,
            "all",
            provider_name=args.name,
            probe=args.probe_blobstore,
        )
        if data is None:
            code = error_fn(receipt)
            if args.verify and args.json:
                print(
                    json.dumps(
                        {
                            "schema": schema,
                            "ok": False,
                            "providers": [],
                            "supervision_run_id": receipt.get("run_id"),
                            "delegated_via": args.via,
                            "error": "delegation_failed",
                        },
                        indent=2,
                    )
                )
            return code
        payload = {
            "schema": schema,
            "supervision_run_id": receipt["run_id"],
            "delegated_via": args.via,
            "providers": data["providers"],
        }
        if args.verify:
            payload["ok"] = data["ok"]
            code = int(not data["ok"])
    elif args.verify:
        try:
            payload, code = _verify_providers(cfg, args.name, args.probe_blobstore)
        except protocol.ProtocolError as exc:
            payload = {
                "schema": schema,
                "ok": False,
                "providers": [],
                "error": exc.code,
                "field": exc.field,
                "message": exc.message,
            }
            code = 2 if isinstance(exc, protocol.BoundaryDenied) else 1
    else:
        payload = {
            "schema": schema,
            "providers": [_summarize_provider(p, cfg.catalog) for p in cfg.providers],
        }
    if cfg.worker:
        payload.update(worker=cfg.worker, count=len(payload["providers"]))
    if args.json:
        print(json.dumps(payload, indent=2))
    elif args.verify:
        for item in payload["providers"]:
            print(f"{item['name']} ({item['boundary']}): {item['status']}")
            for check in item["checks"]:
                print(
                    f"  {check['name']}: {check['status']} {check.get('code', '')}".rstrip()
                )
        if payload.get("message"):
            print(payload["message"], file=sys.stderr)
    elif not payload["providers"]:
        print("no providers configured")
    else:
        _print_table(
            ["NAME", "BOUNDARY", "STATUS", "REPOS", "PROFILES", "BLOBSTORES"],
            [
                [
                    p["name"],
                    p["boundary"],
                    p["status"],
                    str(p.get("manifest_count", "-")),
                    ",".join(p.get("profiles") or []) or "-",
                    ",".join(p.get("blobstores") or []) or "-",
                ]
                for p in payload["providers"]
            ],
        )
    if args.via and not args.json:
        print(f"supervised via {args.via} (run {payload['supervision_run_id']})")
    return code


def cmd_path(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    _require_known(cfg, [args.repo])
    if args.repo not in cfg.catalog.repos:
        raise protocol.ConformanceError("repo.name", "unknown_repos")
    target = _checked_child(
        cfg.catalog.repos_root or cfg.config.repos_root, args.repo, "repo.name"
    )
    if not target.is_dir():
        print(f"repo not cloned: {target}", file=sys.stderr)
        return 1
    print((cfg.catalog.repos_root or cfg.config.repos_root) / args.repo)
    return 0


def _exec_one(
    entry: dict[str, Any], repos_root: Path, command: list[str]
) -> dict[str, Any]:
    name = entry["name"]
    repo_dir = repos_root / name
    if not repo_dir.is_dir():
        return {
            "name": name,
            "ok": False,
            "exit_code": 1,
            "stdout": "",
            "stderr": "missing directory",
        }
    p = subprocess.run(
        command,
        cwd=str(repo_dir),
        env=_base_env(),
        capture_output=True,
        text=True,
        timeout=300,
    )
    return {
        "name": name,
        "ok": p.returncode == 0,
        "exit_code": p.returncode,
        "stdout": p.stdout.rstrip(),
        "stderr": p.stderr.rstrip(),
    }
