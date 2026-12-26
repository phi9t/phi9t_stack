#!/usr/bin/env python3
"""Boundary-enforcing colocated-jj cohort CLI with supervised worker delegation."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from automata_ops import (
    LocalFilesystemBlobStore,
    SubprocessBlobStore,
    estate,
    mainline,
    workspace,
)

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "automata" / "config.json"
DEFAULT_AUTOMATA_ROOT = Path.home() / "automata"
DEFAULT_OSS_MANIFEST = REPO_ROOT / "cohort" / "oss.json"
DEFAULT_PROFILES_DIR = REPO_ROOT / "cohort" / "profiles"
DEFAULT_JJ_BIN = Path.home() / ".local" / "bin" / "jj"
DEFAULT_DEVX_WORKTREE = (
    Path.home() / "workspace" / "devx" / ".worktrees" / "automata-jj-colocate"
)
PAIMODEX_JJ_CONFIG = (
    Path.home()
    / ".local"
    / "share"
    / "paimon-isolated"
    / "home"
    / ".config"
    / "jj"
    / "config.toml"
)
HOST_JJ_CONFIG = Path.home() / ".config" / "jj" / "config.toml"

AUTHORIZED_WORKERS = ("paimodex", "inkodex", "dsrv", "qwendo", "mustang")

_REDACTION_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
        "[redacted:private_key]",
    ),
    (
        "github_token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
        "[redacted:token]",
    ),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "[redacted:api_key]"),
    (
        "byted_ssh_url",
        re.compile(r"git@code\.byted\.org:[^\s\"'<>]+"),
        "ssh://code.byted.org/[redacted]",
    ),
    (
        "byted_http_url",
        re.compile(r"https?://code\.byted\.org/[^\s\"'<>]+"),
        "https://code.byted.org/[redacted]",
    ),
    (
        "corp_email",
        re.compile(r"[A-Za-z0-9._%+-]+@bytedance\.com", re.IGNORECASE),
        "[redacted:email]",
    ),
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _load_runtime_config(args: argparse.Namespace) -> dict[str, Any]:
    cfg_path = (
        Path(args.config) if getattr(args, "config", None) else DEFAULT_CONFIG_PATH
    )
    cfg: dict[str, Any] = {}
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    env_repos = os.environ.get("AUTOMATA_REPOS_ROOT")
    env_runs = os.environ.get("AUTOMATA_RUNS_DIR")
    env_byted = os.environ.get("AUTOMATA_BYTED_MANIFEST")
    providers = list(cfg.get("providers") or [])
    cli_provider = getattr(args, "provider", None)
    if cli_provider:
        providers.append(
            {
                "name": Path(cli_provider).resolve().parent.name,
                "boundary": "byted",
                "provider_manifest": str(cli_provider),
            }
        )
    return {
        "config_path": str(cfg_path),
        "repos_root": Path(
            env_repos or cfg.get("repos_root") or str(DEFAULT_AUTOMATA_ROOT / "repos")
        ),
        "runs_dir": Path(
            env_runs or cfg.get("runs_dir") or str(DEFAULT_AUTOMATA_ROOT / "runs")
        ),
        "oss_manifest": Path(
            getattr(args, "manifest", None)
            or cfg.get("oss_manifest")
            or str(DEFAULT_OSS_MANIFEST)
        ),
        "profiles_dir": Path(cfg.get("profiles_dir") or str(DEFAULT_PROFILES_DIR)),
        "byted_manifest": (
            Path(env_byted or cfg["byted_manifest"])
            if (env_byted or cfg.get("byted_manifest"))
            else None
        ),
        "devx_worktree": Path(cfg.get("devx_worktree") or str(DEFAULT_DEVX_WORKTREE)),
        "providers": providers,
    }


def _jj_exe() -> str:
    if DEFAULT_JJ_BIN.is_file():
        return str(DEFAULT_JJ_BIN)
    found = shutil.which("jj")
    if not found:
        raise RuntimeError("jj binary not found")
    return found


def _base_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=10")
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    return env


def _run_jj(
    args: list[str],
    cwd: Path | None = None,
    repo: Path | None = None,
    timeout: int = 300,
) -> subprocess.CompletedProcess[str]:
    cmd = [_jj_exe(), "--no-pager"]
    if repo is not None:
        cmd.extend(["-R", str(repo)])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=_base_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _allow_byted(args: argparse.Namespace) -> bool:
    return (
        bool(getattr(args, "allow_byted", False))
        or os.environ.get("AUTOMATA_ALLOW_BYTED") == "1"
    )


def _read_manifest_file(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_contained_path(root: Path, rel: str, label: str) -> Path:
    if (
        not isinstance(rel, str)
        or not rel
        or "\\" in rel
        or "\0" in rel
        or Path(rel).is_absolute()
    ):
        raise ValueError(f"invalid provider {label} path")
    resolved_root = root.resolve()
    candidate = (resolved_root / rel).resolve()
    if not candidate.is_relative_to(resolved_root):
        raise ValueError(f"provider {label} path escapes provider root")
    return candidate


def _load_provider_manifest(
    manifest_path: Path, expected_name: str | None = None
) -> dict[str, Any]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "automata.provider/v1":
        raise ValueError("invalid provider schema (expected automata.provider/v1)")
    name = data.get("name")
    boundary = data.get("boundary")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("provider name must be a non-empty string")
    if not isinstance(boundary, str) or not boundary.strip():
        raise ValueError("provider boundary must be a non-empty string")
    root = manifest_path.resolve().parent
    manifest_file: Path | None = None
    if data.get("manifest") is not None:
        manifest_file = _resolve_contained_path(root, data["manifest"], "manifest")
    profiles_dir: Path | None = None
    if data.get("profiles_dir") is not None:
        profiles_dir = _resolve_contained_path(
            root, data["profiles_dir"], "profiles_dir"
        )
    workers = data.get("authorized_workers", [])
    if not isinstance(workers, list) or not all(
        isinstance(w, str) and w.strip() for w in workers
    ):
        raise ValueError("provider authorized_workers must be a list of strings")
    raw_stores = data.get("blobstores", {})
    if not isinstance(raw_stores, dict):
        raise ValueError("provider blobstores must be an object")
    blobstores: dict[str, dict[str, Any]] = {}
    for store_name, spec in raw_stores.items():
        if not isinstance(store_name, str) or not store_name.strip():
            raise ValueError("invalid blobstore name")
        if not isinstance(spec, dict):
            raise ValueError(f"invalid blobstore entry: {store_name}")
        cmd = spec.get("command")
        if (
            not isinstance(cmd, list)
            or not cmd
            or not all(isinstance(tok, str) and tok for tok in cmd)
        ):
            raise ValueError(f"invalid blobstore command: {store_name}")
        resolved_cmd: list[str] = []
        for tok in cmd:
            if tok.startswith("./"):
                resolved_cmd.append(
                    str(
                        _resolve_contained_path(
                            root, tok[2:], f"blobstore:{store_name}"
                        )
                    )
                )
            else:
                resolved_cmd.append(tok)
        blobstores[store_name] = {"command": resolved_cmd, "cwd": root}
    return {
        "name": name.strip() or (expected_name or "unknown"),
        "boundary": boundary.strip(),
        "status": "loaded",
        "loaded": True,
        "root": root,
        "manifest": manifest_file,
        "profiles_dir": profiles_dir,
        "authorized_workers": [w.strip() for w in workers],
        "blobstores": blobstores,
    }


def _load_providers(cfg: dict[str, Any], allow_byted: bool) -> list[dict[str, Any]]:
    """Load configured providers without ever opening/stat'ing restricted ones."""
    results: list[dict[str, Any]] = []
    for entry in cfg.get("providers") or []:
        if not isinstance(entry, dict):
            continue
        pname = str(entry.get("name") or "unknown")
        pboundary = str(entry.get("boundary") or "byted")
        pmanifest = entry.get("provider_manifest")
        if not pmanifest:
            continue
        if pboundary == "byted" and not allow_byted:
            results.append(
                {
                    "name": pname,
                    "boundary": pboundary,
                    "status": "delegated",
                    "loaded": False,
                }
            )
            continue
        results.append(
            _load_provider_manifest(Path(str(pmanifest)), expected_name=pname)
        )
    return results


def _load_manifest(
    cfg: dict[str, Any], allow_byted: bool
) -> tuple[Path, list[dict[str, Any]]]:
    data = _read_manifest_file(cfg["oss_manifest"])
    repos_root = Path(data.get("repos_root") or str(cfg["repos_root"]))
    if cfg.get("repos_root") and not data.get("_explicit_root"):
        repos_root = cfg["repos_root"]
    if str(cfg["oss_manifest"]) != str(DEFAULT_OSS_MANIFEST) and data.get("repos_root"):
        repos_root = Path(data["repos_root"])
    repos: list[dict[str, Any]] = list(data.get("repos", []))
    if allow_byted:
        by_name = {r["name"]: r for r in repos}
        loaded_from_provider = False
        for prov in _load_providers(cfg, True):
            if prov.get("boundary") == "byted" and prov.get("manifest"):
                mpath: Path = prov["manifest"]
                if mpath.is_file():
                    pdata = _read_manifest_file(mpath)
                    for entry in pdata.get("repos", []):
                        by_name[entry["name"]] = entry
                    loaded_from_provider = True
        if not loaded_from_provider:
            byted_path_obj: Path | None = None
            if data.get("byted_manifest"):
                byted_path_obj = Path(data["byted_manifest"])
            elif cfg.get("byted_manifest"):
                byted_path_obj = cfg["byted_manifest"]
            if byted_path_obj and byted_path_obj.is_file():
                byted_data = _read_manifest_file(byted_path_obj)
                for entry in byted_data.get("repos", []):
                    by_name[entry["name"]] = entry
        repos = list(by_name.values())
    return repos_root, repos


def _load_known_boundaries(cfg: dict[str, Any]) -> dict[str, str]:
    """Return {name: boundary} without exposing URLs."""
    data = _read_manifest_file(cfg["oss_manifest"])
    known = {r["name"]: r.get("boundary", "oss") for r in data.get("repos", [])}
    byted_path_obj: Path | None = None
    if data.get("byted_manifest"):
        byted_path_obj = Path(data["byted_manifest"])
    elif cfg.get("byted_manifest"):
        byted_path_obj = cfg["byted_manifest"]
    if byted_path_obj and byted_path_obj.is_file():
        try:
            byted_data = _read_manifest_file(byted_path_obj)
            for r in byted_data.get("repos", []):
                known[r["name"]] = r.get("boundary", "byted")
        except (OSError, ValueError):
            pass
    return known


def _deny_byted(msg: str) -> int:
    print(
        json.dumps(
            {
                "schema": "automata.error/v1",
                "error": "boundary_denied",
                "message": msg,
            }
        ),
        file=sys.stderr,
    )
    return 2


def _check_boundary_guard(boundary: str, allow_byted: bool) -> int | None:
    if boundary in ("byted", "all") and not allow_byted:
        return _deny_byted(
            "boundary='byted' or 'all' requires --allow-byted, AUTOMATA_ALLOW_BYTED=1, "
            "or --via <authorized-worker> (paimodex, inkodex, dsrv, qwendo, mustang)."
        )
    return None


def _select_repos(
    cfg: dict[str, Any],
    boundary: str,
    allow_byted: bool,
    group: str | None = None,
    names: list[str] | None = None,
) -> tuple[Path | None, list[dict[str, Any]], int | None]:
    err = _check_boundary_guard(boundary, allow_byted)
    if err is not None:
        return None, [], err

    if names and not allow_byted:
        known = _load_known_boundaries(cfg)
        for n in names:
            if known.get(n) == "byted":
                return (
                    None,
                    [],
                    _deny_byted(
                        f"repo '{n}' is boundary='byted'; requires --allow-byted or --via <authorized-worker>."
                    ),
                )

    repos_root, all_repos = _load_manifest(cfg, allow_byted)
    selected = (
        all_repos
        if boundary == "all"
        else [r for r in all_repos if r.get("boundary") == boundary]
    )
    if group:
        selected = [r for r in selected if r.get("group") == group]
    if names:
        wanted = set(names)
        found = {r["name"] for r in selected}
        missing = [n for n in names if n not in found]
        if missing:
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "unknown_repos",
                        "missing": missing,
                    }
                ),
                file=sys.stderr,
            )
            return None, [], 1
        selected = [r for r in selected if r["name"] in wanted]
    return repos_root, selected, None


def _transport_info(url: str) -> tuple[str, str]:
    if "://" in url:
        parsed = urlsplit(url)
        return (parsed.scheme or "unknown"), (parsed.hostname or "unknown")
    if "@" in url and ":" in url:
        host = url.split("@", 1)[1].split(":", 1)[0]
        return "ssh", host
    return "unknown", "unknown"


def _sanitize_text(text: str) -> tuple[str, list[str]]:
    flags: list[str] = []
    out = text
    for name, rx, repl in _REDACTION_PATTERNS:
        if rx.search(out):
            flags.append(name)
            out = rx.sub(repl, out)
    return out, flags


def _sanitize_error(text: str, url: str = "") -> str:
    out = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]
    err_lines = [
        ln for ln in out if ln.lower().startswith(("error:", "fatal:", "warning:"))
    ]
    msg = (err_lines[-1] if err_lines else (out[-1] if out else "unknown error"))[:200]
    if url:
        scheme, host = _transport_info(url)
        msg = msg.replace(url, f"{scheme}://{host}/[redacted]")
    msg, _ = _sanitize_text(msg)
    return msg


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
        if val and "\n" not in val:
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
        "bookmark_tracked": False,
        "bookmark_state": "missing",
        "origin_scheme": "missing",
        "origin_host": "missing",
        "ssh_ok_for_byted": boundary != "byted",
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

    rem = _run_jj(["git", "remote", "list"], repo=repo_dir, timeout=30)
    if rem.returncode == 0:
        for line in rem.stdout.splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0] == "origin":
                scheme, host = _transport_info(parts[1].strip())
                checks["origin_scheme"] = scheme
                checks["origin_host"] = host
                if boundary == "byted":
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
    if boundary == "byted" and scheme != "ssh":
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
            gc = subprocess.run(
                [
                    "git",
                    "clone",
                    "--single-branch",
                    "--branch",
                    default_bm,
                    url,
                    str(repo_dir),
                ],
                cwd=str(repos_root),
                env=_base_env(),
                capture_output=True,
                text=True,
                timeout=600,
            )
            if gc.returncode != 0:
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "clone_failed",
                    "ok": False,
                    "error": _sanitize_error(gc.stderr, url),
                }
            ji = _run_jj(["git", "init", "--colocate"], cwd=repo_dir, timeout=120)
            if ji.returncode != 0:
                return {
                    "name": name,
                    "group": group,
                    "boundary": boundary,
                    "action": "jj_init_failed",
                    "ok": False,
                    "error": _sanitize_error(ji.stderr, url),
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
        fetch = _run_jj(
            ["git", "fetch", "--remote", "origin"], repo=repo_dir, timeout=300
        )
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
            and _is_ancestor(repo_dir, parent_id, remote_id)
        ):
            adv = _run_jj(["new", f"{default_bm}@origin"], repo=repo_dir, timeout=60)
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
        "head": audit["checks"]["head"],
        "bookmark_state": audit["checks"]["bookmark_state"],
        "errors": audit["errors"],
    }


# ---------------------------------------------------------------------------
# Supervised Delegation & Observation Layer
# ---------------------------------------------------------------------------


def _discover_workers() -> list[dict[str, Any]]:
    workers: list[dict[str, Any]] = []
    pmx = shutil.which("paimodex")
    workers.append(
        {
            "worker": "paimodex",
            "transport": "paimodex",
            "model": "default",
            "status": "live" if pmx else "missing",
            "path": pmx or "",
        }
    )
    pdx = shutil.which("pdx")
    pdx_rows: dict[str, dict[str, str]] = {}
    if pdx:
        proc = subprocess.run(
            [pdx, "status"], capture_output=True, text=True, timeout=20
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[1] in AUTHORIZED_WORKERS:
                    pdx_rows[parts[1]] = {
                        "model": parts[0],
                        "status": parts[-1],
                    }
    for name in ("inkodex", "dsrv", "qwendo", "mustang"):
        info = pdx_rows.get(name)
        if info:
            workers.append(
                {
                    "worker": name,
                    "transport": "pdx",
                    "model": info["model"],
                    "status": info["status"],
                    "path": pdx or "",
                }
            )
        else:
            workers.append(
                {
                    "worker": name,
                    "transport": "pdx",
                    "model": "-",
                    "status": "unavailable" if pdx else "missing_pdx",
                    "path": pdx or "",
                }
            )
    return workers


def _append_ledger(runs_dir: Path, event: dict[str, Any]) -> None:
    runs_dir.mkdir(parents=True, exist_ok=True)
    ledger = runs_dir / "ledger.jsonl"
    line = json.dumps(event, sort_keys=True) + "\n"
    fd = os.open(str(ledger), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()


def _extract_final_output(stdout_text: str) -> str:
    """Extract the final worker message from codex exec output when markers exist."""
    text = stdout_text.strip()
    if not text:
        return ""
    marker = re.findall(r"(?:^|\n)codex\n", text)
    if marker:
        idx = text.rfind("\ncodex\n")
        body = text[idx + len("\ncodex\n") :] if idx != -1 else text[len("codex\n") :]
        body = re.sub(r"\ntokens used\n[0-9,]+\s*$", "", body).strip()
        return body
    return text


def _build_worker_cmd(
    worker: str, prompt: str, model: str | None = None
) -> tuple[list[str] | None, str | None, str | None]:
    if worker not in AUTHORIZED_WORKERS:
        return (
            None,
            None,
            f"unauthorized worker '{worker}' (allowed: {', '.join(AUTHORIZED_WORKERS)})",
        )
    if worker == "paimodex":
        exe = shutil.which("paimodex")
        if not exe:
            return None, None, "paimodex not found on PATH"
        cmd = [
            exe,
            "codex",
            "exec",
            "--dangerously-bypass-approvals-and-sandbox",
            "--dangerously-bypass-hook-trust",
            "--ephemeral",
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.append(prompt)
        return cmd, model or "default", None

    # pdx-backed authorized workers: inkodex, dsrv, qwendo, mustang
    pdx = shutil.which("pdx")
    if not pdx:
        return None, None, "pdx not found on PATH"
    resolved_model = model
    if not resolved_model:
        for info in _discover_workers():
            if info["worker"] == worker and info["status"] == "live":
                resolved_model = info["model"]
                break
    if not resolved_model:
        return None, None, f"worker '{worker}' is not live in pdx status"
    cmd = [
        pdx,
        "exec",
        "-m",
        resolved_model,
        "--dangerously-bypass-approvals-and-sandbox",
        "--dangerously-bypass-hook-trust",
        "--ephemeral",
        prompt,
    ]
    return cmd, resolved_model, None


def _write_receipt_artifacts(run_dir: Path, receipt: dict[str, Any]) -> None:
    _atomic_write(run_dir / "receipt.json", json.dumps(receipt, indent=2) + "\n")
    _atomic_write(
        run_dir / "summary.md",
        f"# Run {receipt['run_id']}\n\n"
        f"- **Worker:** `{receipt['worker']}` (`{receipt.get('model')}`)\n"
        f"- **Scope:** `{receipt['scope']}`\n"
        f"- **Verdict:** `{receipt['verdict']}` (exit `{receipt['exit_code']}`, `{receipt['duration_s']}s`)\n"
        f"- **Leak flags:** `{', '.join(receipt['leak_flags']) or 'none'}`\n\n"
        f"{receipt['sanitized_summary']}\n",
    )


def _run_supervised_delegation(
    cfg: dict[str, Any],
    worker: str,
    prompt: str,
    scope: str,
    timeout: int = 300,
    model: str | None = None,
    verify_cmd: str | None = None,
    prompt_builder: Callable[[Path], str] | None = None,
) -> dict[str, Any]:
    runs_dir: Path = cfg["runs_dir"]
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{worker}-{uuid.uuid4().hex[:6]}"
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    effective_prompt = prompt_builder(run_dir) if prompt_builder is not None else prompt
    cmd, resolved_model, err = _build_worker_cmd(worker, effective_prompt, model=model)
    if err is not None or cmd is None:
        shutil.rmtree(run_dir, ignore_errors=True)
        return {
            "schema": "automata.delegation/v1",
            "ok": False,
            "verdict": "refused",
            "worker": worker,
            "scope": scope,
            "error": err or "worker command unavailable",
        }

    started_at = _utc_now()
    prompt_sanitized, prompt_flags = _sanitize_text(effective_prompt)
    run_meta = {
        "schema": "automata.run/v1",
        "run_id": run_id,
        "worker": worker,
        "model": resolved_model,
        "scope": scope,
        "status": "running",
        "started_at": started_at,
        "timeout_s": timeout,
        "prompt_leak_flags": prompt_flags,
        "prompt_preview": prompt_sanitized[:240],
    }
    _atomic_write(run_dir / "run.json", json.dumps(run_meta, indent=2) + "\n")
    _append_ledger(
        runs_dir,
        {
            "event": "started",
            "run_id": run_id,
            "worker": worker,
            "model": resolved_model,
            "scope": scope,
            "at": started_at,
        },
    )

    t0 = time.monotonic()
    timed_out = False
    raw_out = ""
    raw_err = ""
    exit_code = -1
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=_base_env(),
        start_new_session=True,
    )
    try:
        raw_out, raw_err = proc.communicate(timeout=timeout)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except OSError:
            pass
        try:
            raw_out, raw_err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                pass
            raw_out, raw_err = proc.communicate()
        exit_code = 124

    duration_s = round(time.monotonic() - t0, 2)
    _atomic_write(run_dir / "raw.out", raw_out, mode=0o600)
    _atomic_write(run_dir / "raw.err", raw_err, mode=0o600)

    final_raw = _extract_final_output(raw_out)
    sanitized_summary, leak_flags = _sanitize_text(final_raw)

    verify_exit: int | None = None
    verify_output = ""
    if verify_cmd and not timed_out and exit_code == 0:
        vp = subprocess.run(
            verify_cmd,
            shell=True,
            capture_output=True,
            text=True,
            timeout=120,
            env=_base_env(),
        )
        verify_exit = vp.returncode
        verify_output, vflags = _sanitize_text(
            (vp.stdout + "\n" + vp.stderr).strip()[:1000]
        )
        leak_flags.extend(f for f in vflags if f not in leak_flags)

    if timed_out:
        verdict = "timeout"
    elif exit_code != 0:
        verdict = "failed"
    elif verify_exit is not None and verify_exit != 0:
        verdict = "verify_failed"
    else:
        verdict = "ok"

    finished_at = _utc_now()
    receipt: dict[str, Any] = {
        "schema": "automata.delegation/v1",
        "run_id": run_id,
        "worker": worker,
        "model": resolved_model,
        "scope": scope,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_s": duration_s,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "verify_exit": verify_exit,
        "verify_output": verify_output,
        "verdict": verdict,
        "ok": verdict == "ok",
        "leak_flags": sorted(set(leak_flags)),
        "run_dir": str(run_dir),
        "sanitized_summary": sanitized_summary,
    }
    _write_receipt_artifacts(run_dir, receipt)
    run_meta["status"] = verdict
    run_meta["finished_at"] = finished_at
    _atomic_write(run_dir / "run.json", json.dumps(run_meta, indent=2) + "\n")
    _append_ledger(
        runs_dir,
        {
            "event": "finished",
            "run_id": run_id,
            "worker": worker,
            "model": resolved_model,
            "scope": scope,
            "verdict": verdict,
            "exit_code": exit_code,
            "duration_s": duration_s,
            "leak_flags": receipt["leak_flags"],
            "at": finished_at,
        },
    )
    return receipt


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Parse a JSON object directly or from inside a markdown code fence."""
    stripped = text.strip()
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, flags=re.DOTALL)
    for block in reversed(fenced):
        try:
            obj = json.loads(block)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(stripped[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            return None
    return None


def _delegate_byted_subcommand(
    cfg: dict[str, Any],
    worker: str,
    subcmd: str,
    group: str | None,
    names: list[str] | None,
    jobs: int,
    extra_args: list[str] | None = None,
    timeout: int = 600,
    include_boundary: bool = True,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cli_path = str(Path(__file__).resolve())
    cmd_parts = [
        cli_path,
        "--config",
        str(cfg["config_path"]),
        subcmd,
    ]
    if include_boundary:
        cmd_parts.extend(["--boundary", "byted"])
    cmd_parts.extend(["--allow-byted", "--json"])
    if subcmd in ("status", "audit", "sync", "update", "exec"):
        cmd_parts.extend(["-j", str(jobs)])
    if group:
        cmd_parts.extend(["--group", group])
    if names:
        cmd_parts.extend(names)
    if extra_args:
        cmd_parts.extend(extra_args)
    shell_cmd = " ".join(sh_quote(p) for p in cmd_parts)

    def _build_prompt(run_dir: Path) -> str:
        result_path = run_dir / "delegated_result.json"
        wrapped = (
            f"{shell_cmd} > {sh_quote(str(result_path))}; "
            'rc=$?; printf \'{"exit_code":%d}\\n\' "$rc"'
        )
        return (
            f"Run ONLY this exact shell command and return ONLY its tiny "
            f'{{"exit_code": ...}} line (never print the file contents, '
            f"no extra commentary, no private URLs, no secrets):\n\n{wrapped}\n"
        )

    receipt = _run_supervised_delegation(
        cfg=cfg,
        worker=worker,
        prompt="",
        scope=f"automata:{subcmd}:byted",
        timeout=timeout,
        prompt_builder=_build_prompt,
    )
    if not receipt.get("ok"):
        return None, receipt
    run_dir_str = receipt.get("run_dir")
    if run_dir_str:
        run_dir = Path(run_dir_str)
        result_path = run_dir / "delegated_result.json"
        if result_path.is_file():
            raw_text = result_path.read_text(encoding="utf-8")
            sanitized_text, file_flags = _sanitize_text(raw_text)
            if file_flags:
                merged_flags = sorted(
                    set(receipt.get("leak_flags") or []).union(file_flags)
                )
                receipt["leak_flags"] = merged_flags
                _atomic_write(result_path, sanitized_text, mode=0o600)
                _write_receipt_artifacts(run_dir, receipt)
            else:
                os.chmod(result_path, 0o600)
            try:
                obj = json.loads(sanitized_text)
            except ValueError:
                return None, receipt
            if isinstance(obj, dict):
                return obj, receipt
            return None, receipt
    parsed = _extract_json_object(receipt.get("sanitized_summary", ""))
    return parsed, receipt


def sh_quote(arg: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_./:=+-]+", arg):
        return arg
    return "'" + arg.replace("'", "'\"'\"'") + "'"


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
                c["bookmark_state"],
                "clean" if c["jj_clean"] else "DIRTY",
                "OK" if r["ok"] else "FAIL",
            ]
        )
    _print_table(
        ["REPO", "GROUP", "BOUNDARY", "COLOC", "HEAD", "BOOKMARK", "WC", "STATE"],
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
                r.get("bookmark_state") or "-",
                "OK"
                if r["ok"]
                else f"FAIL ({'; '.join(r.get('errors') or [r.get('error', '')])})",
            ]
        )
    _print_table(
        ["REPO", "GROUP", "BOUNDARY", "ACTION", "HEAD", "BOOKMARK", "RESULT"],
        rows,
    )
    passed = sum(1 for r in results if r["ok"])
    print(f"\n{passed}/{len(results)} ok")


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


def cmd_list(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    repos_root, selected, err = _select_repos(
        cfg, args.boundary, _allow_byted(args), args.group, args.repos
    )
    if err is not None:
        return err
    assert repos_root is not None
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
    cfg: dict[str, Any],
    subcmd: str,
    schema: str,
    local_results: list[dict[str, Any]],
    extra_args: list[str] | None = None,
) -> tuple[list[dict[str, Any]], str | None, int | None]:
    via = getattr(args, "via", None)
    if not via:
        return local_results, None, None
    byted_data, receipt = _delegate_byted_subcommand(
        cfg=cfg,
        worker=via,
        subcmd=subcmd,
        group=getattr(args, "group", None),
        names=getattr(args, "repos", None),
        jobs=getattr(args, "jobs", 6),
        extra_args=extra_args,
    )
    run_id = receipt.get("run_id")
    if byted_data is None or (
        subcmd in ("status", "audit", "sync", "update", "exec")
        and byted_data.get("count", 0) == 0
    ):
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "delegation_failed",
                    "worker": via,
                    "supervision_run_id": run_id,
                    "verdict": receipt.get("verdict"),
                    "detail": (
                        "delegated worker returned 0 byted repos"
                        if byted_data is not None
                        else receipt.get("error")
                        or receipt.get("sanitized_summary", "")[:240]
                    ),
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return local_results, run_id, 1
    byted_results = list(byted_data.get("results", []))
    return local_results + byted_results, run_id, None


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    via = getattr(args, "via", None)
    allow = _allow_byted(args)
    if via and args.boundary in ("byted", "all") and not allow:
        local_results: list[dict[str, Any]] = []
        repos_root = cfg["repos_root"]
        if args.boundary == "all":
            repos_root, oss_sel, err = _select_repos(
                cfg, "oss", False, args.group, args.repos
            )
            if err is not None:
                return err
            assert repos_root is not None
            oss_root = repos_root
            local_results = _parallel_map(
                lambda e: _audit_one(e, oss_root), oss_sel, args.jobs
            )
        results, run_id, derr = _handle_delegated_collection(
            args, cfg, "status", "automata.status/v1", local_results
        )
        if derr is not None:
            return derr
        ok = len(results) > 0 and all(r["ok"] for r in results)
        if args.json:
            print(
                json.dumps(
                    {
                        "schema": "automata.status/v1",
                        "boundary": args.boundary,
                        "repos_root": str(repos_root),
                        "supervision_run_id": run_id,
                        "delegated_via": via,
                        "ok": ok,
                        "count": len(results),
                        "results": results,
                    },
                    indent=2,
                )
            )
        else:
            _print_status_table(results)
            print(f"supervised via {via} (run {run_id})")
        return 0 if ok else 1

    repos_root, selected, err = _select_repos(
        cfg, args.boundary, allow, args.group, args.repos
    )
    if err is not None:
        return err
    assert repos_root is not None
    results = _parallel_map(lambda e: _audit_one(e, repos_root), selected, args.jobs)
    ok = len(results) > 0 and all(r["ok"] for r in results)
    if args.json:
        print(
            json.dumps(
                {
                    "schema": "automata.status/v1",
                    "boundary": args.boundary,
                    "repos_root": str(repos_root),
                    "ok": ok,
                    "count": len(results),
                    "results": results,
                },
                indent=2,
            )
        )
    else:
        _print_status_table(results)
    return 0 if ok else 1


def cmd_audit(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    via = getattr(args, "via", None)
    allow = _allow_byted(args)
    if via and args.boundary in ("byted", "all") and not allow:
        local_results: list[dict[str, Any]] = []
        repos_root = cfg["repos_root"]
        if args.boundary == "all":
            repos_root, oss_sel, err = _select_repos(
                cfg, "oss", False, args.group, args.repos
            )
            if err is not None:
                return err
            assert repos_root is not None
            oss_root = repos_root
            local_results = _parallel_map(
                lambda e: _audit_one(e, oss_root), oss_sel, args.jobs
            )
        results, run_id, derr = _handle_delegated_collection(
            args, cfg, "audit", "automata.audit/v1", local_results
        )
        if derr is not None:
            return derr
        ok = len(results) > 0 and all(r["ok"] for r in results)
        print(
            json.dumps(
                {
                    "schema": "automata.audit/v1",
                    "boundary": args.boundary,
                    "repos_root": str(repos_root),
                    "supervision_run_id": run_id,
                    "delegated_via": via,
                    "ok": ok,
                    "count": len(results),
                    "results": results,
                },
                indent=2,
            )
        )
        return 0 if ok else 1

    repos_root, selected, err = _select_repos(
        cfg, args.boundary, allow, args.group, args.repos
    )
    if err is not None:
        return err
    assert repos_root is not None
    results = _parallel_map(lambda e: _audit_one(e, repos_root), selected, args.jobs)
    ok = len(results) > 0 and all(r["ok"] for r in results)
    print(
        json.dumps(
            {
                "schema": "automata.audit/v1",
                "boundary": args.boundary,
                "repos_root": str(repos_root),
                "ok": ok,
                "count": len(results),
                "results": results,
            },
            indent=2,
        )
    )
    return 0 if ok else 1


def _cmd_sync_or_update(args: argparse.Namespace, advance: bool) -> int:
    cfg = _load_runtime_config(args)
    via = getattr(args, "via", None)
    allow = _allow_byted(args)
    subcmd = "update" if advance else "sync"
    schema = "automata.update/v1" if advance else "automata.sync/v1"

    if via and args.boundary in ("byted", "all") and not allow:
        local_results: list[dict[str, Any]] = []
        repos_root = cfg["repos_root"]
        if args.boundary == "all":
            repos_root, oss_sel, err = _select_repos(
                cfg, "oss", False, args.group, args.repos
            )
            if err is not None:
                return err
            assert repos_root is not None
            oss_root = repos_root
            oss_root.mkdir(parents=True, exist_ok=True)
            local_results = _parallel_map(
                lambda e: _sync_one(e, oss_root, advance=advance), oss_sel, args.jobs
            )
        results, run_id, derr = _handle_delegated_collection(
            args, cfg, subcmd, schema, local_results
        )
        if derr is not None:
            return derr
        ok = all(r["ok"] for r in results)
        if args.json:
            print(
                json.dumps(
                    {
                        "schema": schema,
                        "boundary": args.boundary,
                        "repos_root": str(repos_root),
                        "supervision_run_id": run_id,
                        "delegated_via": via,
                        "ok": ok,
                        "count": len(results),
                        "results": results,
                    },
                    indent=2,
                )
            )
        else:
            _print_sync_table(results)
            print(f"supervised via {via} (run {run_id})")
        return 0 if ok else 1

    repos_root, selected, err = _select_repos(
        cfg, args.boundary, allow, args.group, args.repos
    )
    if err is not None:
        return err
    assert repos_root is not None
    repos_root.mkdir(parents=True, exist_ok=True)
    results = _parallel_map(
        lambda e: _sync_one(e, repos_root, advance=advance), selected, args.jobs
    )
    ok = all(r["ok"] for r in results)
    if args.json:
        print(
            json.dumps(
                {
                    "schema": schema,
                    "boundary": args.boundary,
                    "repos_root": str(repos_root),
                    "ok": ok,
                    "count": len(results),
                    "results": results,
                },
                indent=2,
            )
        )
    else:
        _print_sync_table(results)
    return 0 if ok else 1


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
    allow_byted = _allow_byted(args)
    via = getattr(args, "via", None)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    try:
        jj = _jj_exe()
        v = subprocess.run(
            [jj, "--version"], capture_output=True, text=True, timeout=15
        )
        add("jj_binary", v.returncode == 0, v.stdout.strip() or v.stderr.strip())
    except Exception as exc:
        add("jj_binary", False, str(exc))

    if HOST_JJ_CONFIG.is_file():
        parsed = _parse_simple_toml_values(HOST_JJ_CONFIG)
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
        add("jj_host_config", False, f"missing {HOST_JJ_CONFIG}")

    if PAIMODEX_JJ_CONFIG.exists():
        target = (
            os.readlink(PAIMODEX_JJ_CONFIG)
            if PAIMODEX_JJ_CONFIG.is_symlink()
            else str(PAIMODEX_JJ_CONFIG)
        )
        add("paimodex_jj_config", True, f"present -> {target}")
    else:
        add("paimodex_jj_config", False, f"missing {PAIMODEX_JJ_CONFIG}")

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

    if allow_byted or args.boundary in ("byted", "all"):
        if via and not allow_byted:
            byted_doc, receipt = _delegate_byted_subcommand(
                cfg=cfg,
                worker=via,
                subcmd="doctor",
                group=None,
                names=None,
                jobs=1,
            )
            add(
                "byted_doctor_delegated",
                bool(byted_doc and byted_doc.get("ok")),
                f"via={via} run={receipt.get('run_id')}",
            )
        else:
            kl = subprocess.run(
                ["/usr/bin/klist", "-s"], capture_output=True, text=True, timeout=10
            )
            add(
                "kerberos_tgt",
                kl.returncode == 0,
                "valid" if kl.returncode == 0 else "missing or expired",
            )

    configured = [
        f"{p.get('name', 'unknown')}({p.get('boundary', 'unknown')})"
        for p in (cfg.get("providers") or [])
        if isinstance(p, dict)
    ]
    add(
        "providers_configured",
        True,
        ", ".join(configured)
        if configured
        else "none (OSS-only; native automata_ops active)",
    )

    du = shutil.disk_usage(
        cfg["repos_root"] if cfg["repos_root"].exists() else Path.home()
    )
    free_gib = du.free / (1024**3)
    add("disk_free_gib", free_gib >= 5.0, f"{free_gib:.1f} GiB free")

    ok = all(c["ok"] for c in checks)
    if args.json:
        print(
            json.dumps(
                {"schema": "automata.doctor/v1", "ok": ok, "checks": checks}, indent=2
            )
        )
    else:
        _print_table(
            ["CHECK", "STATUS", "DETAIL"],
            [[c["check"], "OK" if c["ok"] else "FAIL", c["detail"]] for c in checks],
        )
    return 0 if ok else 1


def _resolve_profile(
    profile_name: str, cfg: dict[str, Any], root: Path, allow_byted: bool
) -> tuple[dict[str, Any] | None, int | None]:
    json_path = cfg["profiles_dir"] / f"{profile_name}.json"
    if not json_path.is_file():
        for prov in _load_providers(cfg, allow_byted):
            pdir = prov.get("profiles_dir")
            if pdir is not None:
                cand = pdir / f"{profile_name}.json"
                if cand.is_file():
                    json_path = cand
                    break
    if not json_path.is_file():
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "profile_not_found",
                    "profile": profile_name,
                }
            ),
            file=sys.stderr,
        )
        return None, 1

    data = json.loads(json_path.read_text(encoding="utf-8"))
    if "repositories" in data:
        known = _load_known_boundaries(cfg)
        repos_out = []
        for repo in data["repositories"]:
            name = Path(repo["path"]).name
            if known.get(name) == "byted" and not allow_byted:
                continue
            repos_out.append({**repo, "path": str(root / name)})
        data["repositories"] = repos_out
        return data, None

    _, all_repos = _load_manifest(cfg, allow_byted)
    by_name = {r["name"]: r for r in all_repos}
    repositories = []
    for name in data.get("repos", []):
        entry = by_name.get(name)
        if entry is None:
            continue
        if entry.get("boundary") == "byted" and not allow_byted:
            continue
        repositories.append(
            {
                "path": str(root / name),
                "label": name,
                "branch": entry.get("default_bookmark", "main"),
            }
        )
    return {
        "name": data.get("name", profile_name),
        "title": data.get("title", profile_name),
        "repositories": repositories,
    }, None


def cmd_hydrate_profile(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    root = Path(args.root) if args.root else cfg["repos_root"]
    data, err = _resolve_profile(args.profile, cfg, root, _allow_byted(args))
    if err is not None:
        return err
    assert data is not None
    rendered = json.dumps(data, indent=2) + "\n"
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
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
    root = Path(store_dir).resolve()
    if not key_prefix:
        return root
    prefix = Path(key_prefix)
    if prefix.is_absolute() or ".." in prefix.parts or "\\" in key_prefix:
        raise ValueError("invalid --key-prefix")
    return root / prefix


def cmd_assemble(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    allow_byted = _allow_byted(args)
    root = Path(args.root) if args.root else cfg["repos_root"]
    profile, err = _resolve_profile(args.profile, cfg, root, allow_byted)
    if err is not None:
        return err
    assert profile is not None
    dest = (
        Path(args.dest)
        if args.dest
        else cfg["repos_root"].parent / "sandbox" / f"assemble-{args.profile}"
    )
    dest.mkdir(parents=True, exist_ok=True)

    if args.mode == "hydrate":
        ws_dir = dest / "workspace"
        if ws_dir.is_symlink():
            ws_dir.unlink()
        elif ws_dir.exists():
            shutil.rmtree(ws_dir)
        profile_file = dest / "profile.json"
        profile_file.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
        try:
            workspace_file = workspace.hydrate(
                root.resolve(),
                ws_dir,
                profile=profile,
            )
            ok = True
            exit_code = 0
            err_msg = ""
            out_msg = str(workspace_file)
        except Exception as exc:
            ok = False
            exit_code = 1
            err_msg = str(exc)
            out_msg = ""
        payload: dict[str, Any] = {
            "schema": "automata.assemble/v1",
            "mode": "hydrate",
            "engine": "automata_ops.workspace",
            "profile": args.profile,
            "repo_count": len(profile["repositories"]),
            "dest": str(dest),
            "ok": ok,
            "exit_code": exit_code,
            "stdout": out_msg[:1000],
            "stderr": err_msg[:1000],
        }
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            tag = "OK" if payload["ok"] else "FAIL"
            print(
                f"{tag} hydrate {args.profile} ({payload['repo_count']} repos) -> {ws_dir}"
            )
            if not payload["ok"] and payload["stderr"]:
                print(payload["stderr"], file=sys.stderr)
        return 0 if payload["ok"] else 1

    estate_src = dest / "estate-src"
    repo_stage = estate_src / "repo"
    archive_dir = dest / "archive"
    if estate_src.exists():
        shutil.rmtree(estate_src)
    if archive_dir.exists():
        shutil.rmtree(archive_dir)
    repo_stage.mkdir(parents=True, exist_ok=True)
    archive_dir.mkdir(parents=True, exist_ok=True)

    staged = []
    for item in profile["repositories"]:
        src = Path(item["path"])
        if not src.is_dir():
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "repo_missing",
                        "repo": src.name,
                    }
                ),
                file=sys.stderr,
            )
            return 1
        shutil.copytree(src, repo_stage / src.name, symlinks=True)
        staged.append(src.name)

    try:
        key = estate.snapshot(
            estate_src,
            archive_dir,
            [f"repo/{name}" for name in staged],
        )
        ok = True
        exit_code = 0
        err_msg = ""
    except Exception as exc:
        key = ""
        ok = False
        exit_code = 1
        err_msg = str(exc)
    payload = {
        "schema": "automata.assemble/v1",
        "mode": "estate",
        "engine": "automata_ops.estate",
        "profile": args.profile,
        "repos": staged,
        "repo_count": len(staged),
        "key": key,
        "dest": str(dest),
        "ok": ok,
        "exit_code": exit_code,
        "stdout": key,
        "stderr": err_msg[:1000],
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        tag = "OK" if payload["ok"] else "FAIL"
        print(
            f"{tag} estate snapshot {args.profile} ({len(staged)} repos) -> {archive_dir} key={key}"
        )
        if not payload["ok"] and payload["stderr"]:
            print(payload["stderr"], file=sys.stderr)
    return 0 if payload["ok"] else 1


def _resolve_blobstore(
    cfg: dict[str, Any],
    store_name: str,
    allow_byted: bool,
    extra_args: list[str],
) -> tuple[SubprocessBlobStore | None, int | None]:
    providers = _load_providers(cfg, allow_byted)
    for prov in providers:
        if not prov.get("loaded"):
            continue
        spec = (prov.get("blobstores") or {}).get(store_name)
        if spec is not None:
            return (
                SubprocessBlobStore(
                    spec["command"],
                    extra_args=extra_args,
                    cwd=spec["cwd"],
                ),
                None,
            )
    if not allow_byted and any(
        p.get("boundary") == "byted" and not p.get("loaded") for p in providers
    ):
        return (
            None,
            _deny_byted(
                f"blobstore '{store_name}' may belong to a restricted provider; "
                "requires --allow-byted or AUTOMATA_ALLOW_BYTED=1."
            ),
        )
    print(
        json.dumps(
            {
                "schema": "automata.error/v1",
                "error": "blobstore_not_found",
                "blobstore": store_name,
            }
        ),
        file=sys.stderr,
    )
    return None, 1


def _summarize_provider(prov: dict[str, Any]) -> dict[str, Any]:
    if not prov.get("loaded"):
        return {
            "name": prov["name"],
            "boundary": prov["boundary"],
            "status": prov["status"],
        }
    manifest_count = 0
    mpath: Path | None = prov.get("manifest")
    if mpath is not None and mpath.is_file():
        try:
            manifest_count = len(_read_manifest_file(mpath).get("repos", []))
        except (OSError, ValueError):
            manifest_count = 0
    profiles: list[str] = []
    pdir: Path | None = prov.get("profiles_dir")
    if pdir is not None and pdir.is_dir():
        profiles = sorted(p.stem for p in pdir.glob("*.json") if p.is_file())
    return {
        "name": prov["name"],
        "boundary": prov["boundary"],
        "status": prov["status"],
        "manifest_count": manifest_count,
        "profiles": profiles,
        "blobstores": sorted((prov.get("blobstores") or {}).keys()),
        "authorized_workers": list(prov.get("authorized_workers") or []),
    }


def cmd_providers(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    allow = _allow_byted(args)
    via = getattr(args, "via", None)
    if via and not allow:
        data, receipt = _delegate_byted_subcommand(
            cfg=cfg,
            worker=via,
            subcmd="providers",
            group=None,
            names=None,
            jobs=1,
            include_boundary=False,
        )
        run_id = receipt.get("run_id")
        if data is None:
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "delegation_failed",
                        "worker": via,
                        "supervision_run_id": run_id,
                        "verdict": receipt.get("verdict"),
                        "detail": receipt.get("error")
                        or receipt.get("sanitized_summary", "")[:240],
                    },
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 1
        out_payload = {
            "schema": "automata.providers/v1",
            "supervision_run_id": run_id,
            "delegated_via": via,
            "providers": data.get("providers", []),
        }
        if args.json:
            print(json.dumps(out_payload, indent=2))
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
                    for p in out_payload["providers"]
                ],
            )
            print(f"supervised via {via} (run {run_id})")
        return 0

    try:
        items = [_summarize_provider(p) for p in _load_providers(cfg, allow)]
    except Exception as exc:
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "invalid_provider",
                    "message": str(exc),
                }
            ),
            file=sys.stderr,
        )
        return 1
    out_payload = {"schema": "automata.providers/v1", "providers": items}
    if args.json:
        print(json.dumps(out_payload, indent=2))
    else:
        if not items:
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
                    for p in items
                ],
            )
    return 0


def cmd_hydrate(args: argparse.Namespace) -> int:
    try:
        workspace_file = workspace.hydrate(
            Path(args.checkout_root),
            Path(args.output),
            profile=Path(args.profile),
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
            "error": str(exc),
        }
        code = 1
    if args.json:
        print(json.dumps(payload, indent=2))
    elif code == 0:
        print(payload["workspace_file"])
    else:
        print(f"FAIL hydrate: {payload['error']}", file=sys.stderr)
    return code


def cmd_estate(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    allow = _allow_byted(args)
    action = args.estate_action
    archive_dir = Path(args.archive_dir)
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
        elif action == "resume":
            key = _resolve_estate_key(archive_dir, args.key)
            estate.resume(archive_dir, key, Path(args.dest_root))
            payload = {
                "schema": "automata.estate/v1",
                "action": "resume",
                "archive_dir": str(archive_dir),
                "key": key,
                "dest_root": str(args.dest_root),
                "ok": True,
            }
        elif action == "fork":
            key = _resolve_estate_key(archive_dir, args.key)
            estate.fork(archive_dir, key, Path(args.dest_root))
            payload = {
                "schema": "automata.estate/v1",
                "action": "fork",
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
                raise ValueError("estate pull requires --key <sha256>")
            if args.blobstore:
                remote, berr = _resolve_blobstore(
                    cfg, args.blobstore, allow, list(args.blobstore_arg or [])
                )
                if berr is not None or remote is None:
                    return berr if berr is not None else 1
                store_obj: Any = remote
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
    except Exception as exc:
        err_payload = {
            "schema": "automata.estate/v1",
            "action": action,
            "ok": False,
            "error": str(exc),
        }
        if args.json:
            print(json.dumps(err_payload, indent=2))
        else:
            print(f"FAIL estate {action}: {exc}", file=sys.stderr)
        return 1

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
        err_msg = str(exc)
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
                f"OK mainline {action} branch={args.branch} status={result.get('status', '-')}"
            )
        else:
            print(f"FAIL mainline {action}: {err_msg}", file=sys.stderr)
    return 0 if ok else 1


def cmd_path(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    allow_byted = _allow_byted(args)
    known = _load_known_boundaries(cfg)
    if known.get(args.repo) == "byted" and not allow_byted:
        return _deny_byted(
            f"repo '{args.repo}' is boundary='byted'; requires --allow-byted or --via <authorized-worker>."
        )
    repos_root, _ = _load_manifest(cfg, allow_byted)
    target = repos_root / args.repo
    if not target.is_dir():
        print(f"repo not cloned: {target}", file=sys.stderr)
        return 1
    print(target)
    return 0


def cmd_exec(args: argparse.Namespace) -> int:
    command = list(args.cmd)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("missing command after --", file=sys.stderr)
        return 2
    cfg = _load_runtime_config(args)
    via = getattr(args, "via", None)
    allow = _allow_byted(args)

    if via and args.boundary in ("byted", "all") and not allow:
        local_results: list[dict[str, Any]] = []
        if args.boundary == "all":
            repos_root, oss_sel, err = _select_repos(
                cfg, "oss", False, args.group, args.repos
            )
            if err is not None:
                return err
            assert repos_root is not None
            oss_root = repos_root
            local_results = _parallel_map(
                lambda e: _exec_one(e, oss_root, command), oss_sel, args.jobs
            )
        results, run_id, derr = _handle_delegated_collection(
            args,
            cfg,
            "exec",
            "automata.exec/v1",
            local_results,
            extra_args=["--", *command],
        )
        if derr is not None:
            return derr
        ok = all(r["ok"] for r in results)
        if args.json:
            print(
                json.dumps(
                    {
                        "schema": "automata.exec/v1",
                        "supervision_run_id": run_id,
                        "delegated_via": via,
                        "ok": ok,
                        "count": len(results),
                        "results": results,
                    },
                    indent=2,
                )
            )
        else:
            for r in results:
                tag = "OK" if r["ok"] else f"EXIT {r['exit_code']}"
                print(f"=== {r['name']} [{tag}] ===")
                if r["stdout"]:
                    print(r["stdout"])
                if r["stderr"]:
                    print(r["stderr"], file=sys.stderr)
            print(f"supervised via {via} (run {run_id})")
        return 0 if ok else 1

    repos_root, selected, err = _select_repos(
        cfg, args.boundary, allow, args.group, args.repos
    )
    if err is not None:
        return err
    assert repos_root is not None
    results = _parallel_map(
        lambda e: _exec_one(e, repos_root, command), selected, args.jobs
    )
    ok = all(r["ok"] for r in results)
    if args.json:
        print(
            json.dumps(
                {
                    "schema": "automata.exec/v1",
                    "ok": ok,
                    "count": len(results),
                    "results": results,
                },
                indent=2,
            )
        )
    else:
        for r in results:
            tag = "OK" if r["ok"] else f"EXIT {r['exit_code']}"
            print(f"=== {r['name']} [{tag}] ===")
            if r["stdout"]:
                print(r["stdout"])
            if r["stderr"]:
                print(r["stderr"], file=sys.stderr)
    return 0 if ok else 1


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


def cmd_workers(args: argparse.Namespace) -> int:
    workers = _discover_workers()
    if args.json:
        print(
            json.dumps({"schema": "automata.workers/v1", "workers": workers}, indent=2)
        )
    else:
        _print_table(
            ["WORKER", "TRANSPORT", "MODEL", "STATUS"],
            [[w["worker"], w["transport"], w["model"], w["status"]] for w in workers],
        )
    return 0


def cmd_delegate(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    prompt = " ".join(args.prompt).strip()
    if not prompt:
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "empty_prompt",
                    "message": "provide a task prompt after --",
                }
            ),
            file=sys.stderr,
        )
        return 2
    receipt = _run_supervised_delegation(
        cfg=cfg,
        worker=args.worker,
        prompt=prompt,
        scope=args.scope,
        timeout=args.timeout,
        model=args.model,
        verify_cmd=args.verify_cmd,
    )
    if args.json:
        print(json.dumps(receipt, indent=2))
    else:
        if receipt.get("verdict") == "refused":
            print(f"REFUSED: {receipt.get('error')}", file=sys.stderr)
            return 2
        print(
            f"{receipt['verdict'].upper()} run={receipt['run_id']} "
            f"worker={receipt['worker']} ({receipt.get('model')}) "
            f"duration={receipt['duration_s']}s "
            f"leaks={','.join(receipt['leak_flags']) or 'none'}"
        )
        if receipt.get("sanitized_summary"):
            print(receipt["sanitized_summary"])
    if receipt.get("verdict") == "refused":
        return 2
    return 0 if receipt.get("ok") else 1


def cmd_runs(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    ledger = cfg["runs_dir"] / "ledger.jsonl"
    if not ledger.is_file():
        if args.json:
            print(json.dumps({"schema": "automata.runs/v1", "runs": []}, indent=2))
        else:
            print("no supervised runs recorded yet")
        return 0
    finished: list[dict[str, Any]] = []
    for line in ledger.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("event") == "finished":
            finished.append(ev)
    items = finished[-args.last :] if args.last > 0 else finished
    if args.json:
        print(json.dumps({"schema": "automata.runs/v1", "runs": items}, indent=2))
    else:
        _print_table(
            ["RUN_ID", "WORKER", "SCOPE", "VERDICT", "DURATION", "LEAKS"],
            [
                [
                    r["run_id"],
                    r["worker"],
                    r.get("scope", "-"),
                    r.get("verdict", "-"),
                    f"{r.get('duration_s', '-')}s",
                    ",".join(r.get("leak_flags") or []) or "none",
                ]
                for r in items
            ],
        )
    return 0


def cmd_inspect(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    receipt_path = cfg["runs_dir"] / args.run_id / "receipt.json"
    if not receipt_path.is_file():
        print(
            json.dumps(
                {
                    "schema": "automata.error/v1",
                    "error": "run_not_found",
                    "run_id": args.run_id,
                }
            ),
            file=sys.stderr,
        )
        return 1
    data = json.loads(receipt_path.read_text(encoding="utf-8"))
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(f"run_id:     {data['run_id']}")
        print(f"worker:     {data['worker']} ({data.get('model')})")
        print(f"scope:      {data.get('scope')}")
        print(f"verdict:    {data.get('verdict')} (exit {data.get('exit_code')})")
        print(f"duration_s: {data.get('duration_s')}")
        print(f"leak_flags: {', '.join(data.get('leak_flags') or []) or 'none'}")
        print(f"run_dir:    {data.get('run_dir')}")
        if data.get("sanitized_summary"):
            print("\n--- sanitized summary ---")
            print(data["sanitized_summary"])
    return 0


def _add_common_selection(p: argparse.ArgumentParser, with_via: bool = False) -> None:
    p.add_argument("repos", nargs="*", help="Optional explicit repo names")
    p.add_argument(
        "--group",
        help="Filter by semantic group (spec/substrate/training/serving/research/reference)",
    )
    p.add_argument("--boundary", choices=("oss", "byted", "all"), default="oss")
    p.add_argument(
        "--allow-byted", action="store_true", help="Authorized ByteDance agents only"
    )
    if with_via:
        p.add_argument(
            "--via",
            choices=AUTHORIZED_WORKERS,
            help="Delegate the code.byted.org slice to an authorized worker under supervision",
        )
    p.add_argument("--json", action="store_true", help="Emit JSON output")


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
        description="phi9t_stack cohort CLI with supervised ByteDance worker delegation",
    )
    parser.add_argument("--config", help="Optional path to automata config.json")
    parser.add_argument("--manifest", help="Optional override path to oss.json")
    parser.add_argument(
        "--provider", help="Optional extra automata.provider/v1 manifest path"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="List manifest repos")
    _add_common_selection(p_list)
    p_list.set_defaults(func=cmd_list)

    p_status = sub.add_parser("status", help="Parallel colocated-jj status table")
    _add_common_selection(p_status, with_via=True)
    p_status.add_argument("-j", "--jobs", type=int, default=6, help="Parallel workers")
    p_status.set_defaults(func=cmd_status)

    p_audit = sub.add_parser("audit", help="Read-only offline compliance audit (JSON)")
    _add_common_selection(p_audit, with_via=True)
    p_audit.add_argument("-j", "--jobs", type=int, default=6, help="Parallel workers")
    p_audit.set_defaults(func=cmd_audit)

    p_sync = sub.add_parser(
        "sync", help="Clone missing + fetch clean + track default bookmarks"
    )
    _add_common_selection(p_sync, with_via=True)
    p_sync.add_argument("-j", "--jobs", type=int, default=6, help="Parallel workers")
    p_sync.set_defaults(func=lambda a: _cmd_sync_or_update(a, advance=False))

    p_upd = sub.add_parser(
        "update", help="Sync + advance empty clean @ to <default>@origin"
    )
    _add_common_selection(p_upd, with_via=True)
    p_upd.add_argument("-j", "--jobs", type=int, default=6, help="Parallel workers")
    p_upd.set_defaults(func=lambda a: _cmd_sync_or_update(a, advance=True))

    p_doc = sub.add_parser(
        "doctor", help="Check jj, config, paimodex symlink, gh, Kerberos, devx, disk"
    )
    p_doc.add_argument("--boundary", choices=("oss", "byted", "all"), default="oss")
    p_doc.add_argument("--allow-byted", action="store_true")
    p_doc.add_argument("--via", choices=AUTHORIZED_WORKERS)
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_hp = sub.add_parser(
        "hydrate-profile", help="Emit a devx workspace hydrate-compatible JSON profile"
    )
    p_hp.add_argument("profile", help="Profile name in cohort/profiles/")
    p_hp.add_argument("--root", help="Checkout root directory")
    p_hp.add_argument("--allow-byted", action="store_true")
    p_hp.add_argument("--out", help="Write profile JSON to file")
    p_hp.set_defaults(func=cmd_hydrate_profile)

    p_asm = sub.add_parser(
        "assemble",
        help="Assemble a workspace (hydrate or estate snapshot) natively via automata_ops",
    )
    p_asm.add_argument("profile", help="Profile name in cohort/profiles/")
    p_asm.add_argument("--mode", choices=("hydrate", "estate"), default="hydrate")
    p_asm.add_argument("--root", help="Checkout root directory")
    p_asm.add_argument("--dest", help="Output directory")
    p_asm.add_argument(
        "--devx-worktree", help="Deprecated/unused (native automata_ops is default)"
    )
    p_asm.add_argument("--allow-byted", action="store_true")
    p_asm.add_argument("--json", action="store_true")
    p_asm.set_defaults(func=cmd_assemble)

    p_est = sub.add_parser(
        "estate",
        help="Native content-addressed estate snapshot/resume/fork/push/pull",
    )
    est_sub = p_est.add_subparsers(dest="estate_action", required=True)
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
        p_est_rf.add_argument("--json", action="store_true")
        p_est_rf.set_defaults(func=cmd_estate)

    p_hyd = sub.add_parser(
        "hydrate", help="Hydrate a workspace directory from an explicit profile JSON"
    )
    p_hyd.add_argument("--profile", required=True, help="Path to profile JSON")
    p_hyd.add_argument("--checkout-root", required=True, help="Checkout root directory")
    p_hyd.add_argument("--output", required=True, help="Fresh output directory")
    p_hyd.add_argument("--examples-dir", default=None, help="Optional examples source")
    p_hyd.add_argument(
        "--output-name", default=None, help="Optional workspace filename"
    )
    p_hyd.add_argument("--json", action="store_true")
    p_hyd.set_defaults(func=cmd_hydrate)

    p_prov = sub.add_parser(
        "providers", help="Inspect configured Automata providers (boundary-safe)"
    )
    p_prov.add_argument("--provider", default=argparse.SUPPRESS)
    p_prov.add_argument("--allow-byted", action="store_true")
    p_prov.add_argument("--via", choices=AUTHORIZED_WORKERS)
    p_prov.add_argument("--json", action="store_true")
    p_prov.set_defaults(func=cmd_providers)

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
        p_est_pp.add_argument("--provider", default=argparse.SUPPRESS)
        p_est_pp.add_argument("--allow-byted", action="store_true")
        p_est_pp.add_argument("--key", help="64-hex snapshot manifest digest")
        p_est_pp.add_argument("--json", action="store_true")
        p_est_pp.set_defaults(func=cmd_estate)

    p_ml = sub.add_parser(
        "mainline",
        help="Audit or apply guarded Git fast-forward reconciliation",
    )
    ml_sub = p_ml.add_subparsers(dest="mainline_action", required=True)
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

    p_path = sub.add_parser("path", help="Print absolute path to a repo checkout")
    p_path.add_argument("repo")
    p_path.add_argument("--allow-byted", action="store_true")
    p_path.set_defaults(func=cmd_path)

    p_exec = sub.add_parser("exec", help="Run a command across matching repos")
    _add_common_selection(p_exec, with_via=True)
    p_exec.add_argument("-j", "--jobs", type=int, default=6, help="Parallel workers")
    p_exec.set_defaults(func=cmd_exec)

    p_wrk = sub.add_parser(
        "workers", help="List authorized ByteDance workers and live status"
    )
    p_wrk.add_argument("--json", action="store_true")
    p_wrk.set_defaults(func=cmd_workers)

    p_del = sub.add_parser(
        "delegate",
        help="Dispatch a supervised, sanitized task to an authorized ByteDance worker",
    )
    p_del.add_argument("--worker", required=True, help="Authorized worker name")
    p_del.add_argument("--model", help="Optional model override")
    p_del.add_argument("--scope", default="ad-hoc", help="Short task scope label")
    p_del.add_argument("--timeout", type=int, default=300, help="Timeout in seconds")
    p_del.add_argument(
        "--verify-cmd", help="Optional independent verifier shell command"
    )
    p_del.add_argument("--json", action="store_true")
    p_del.set_defaults(func=cmd_delegate)

    p_runs = sub.add_parser("runs", help="Show supervised delegation run ledger")
    p_runs.add_argument("--last", type=int, default=20, help="Max recent runs to show")
    p_runs.add_argument("--json", action="store_true")
    p_runs.set_defaults(func=cmd_runs)

    p_ins = sub.add_parser("inspect", help="Inspect a supervised run receipt")
    p_ins.add_argument("run_id")
    p_ins.add_argument("--json", action="store_true")
    p_ins.set_defaults(func=cmd_inspect)

    args = parser.parse_args(raw_argv)
    if args.command == "exec":
        args.cmd = trailing
    if args.command == "delegate":
        args.prompt = trailing
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
