#!/usr/bin/env python3
"""Boundary-enforcing colocated-jj cohort CLI with supervised worker delegation."""

from __future__ import annotations

import argparse
import concurrent.futures
import errno
import fcntl
import hashlib
import io
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import ExitStack, redirect_stdout
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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
from automata_ops.blobstore import (
    _absolute_root,
    _key_parts,
    _publish_directory,
    _store_directory,
)

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "automata" / "config.json"
DEFAULT_OSS_MANIFEST = REPO_ROOT / "cohort" / "oss.json"
DEFAULT_JJ_BIN = Path.home() / ".local" / "bin" / "jj"
HOST_JJ_CONFIG = Path.home() / ".config" / "jj" / "config.toml"

LEGACY_BOUNDARY = "byted"

_REDACTION_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "private_key",
        re.compile(
            r"-----BEGIN (?:[A-Z0-9-]+ )*PRIVATE KEY-----.*?"
            r"(?:-----END (?:[A-Z0-9-]+ )*PRIVATE KEY-----|\Z)",
            re.DOTALL,
        ),
        "[redacted:private_key]",
    ),
    (
        "github_token",
        re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
        "[redacted:token]",
    ),
    ("api_key", re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "[redacted:api_key]"),
    (
        "url_credentials",
        re.compile(r"((?:https?|ssh)://)[^/\s@]+@([^/\s\"'<>]+)(?:/[^\s\"'<>]*)?"),
        r"\1\2/[redacted]",
    ),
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
        re.compile(
            r"(?<![A-Za-z0-9._%+-])" r"[A-Za-z0-9._%+-]+@bytedance\.com", re.IGNORECASE
        ),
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


def _check_root(root: Path, field: str) -> None:
    if ".." in root.parts or root.resolve() != _absolute_root(root):
        raise protocol.ContainmentError(field, "root contains a redirect")


def _checked_child(root: Path, name: str, field: str) -> Path:
    protocol.validate_identifier(name, field)
    _check_root(root, field)
    if (root / name).is_symlink():
        raise protocol.ContainmentError(field, "unexpected symlink")
    return protocol.resolve_contained_path(root, name, field)


def _base_profiles(root: Path) -> dict[str, protocol.Profile]:
    profiles = {}
    _check_root(root, "profiles_dir")
    if not root.exists():
        return profiles
    for path in sorted(root.iterdir()):
        if path.suffix == ".json":
            name = protocol.validate_identifier(path.stem, "profile.name")
            source = _checked_child(root, path.name, "profile")
            profiles[name] = protocol.validate_profile(
                protocol._read_json(source, "profile"), default_name=name
            )
    return profiles


@dataclass(frozen=True)
class Runtime:
    config: protocol.Config
    config_path: Path | None
    allowed: frozenset[str]
    override: protocol.ProviderRef | None
    manifest_override: str | None
    worker: str | None

    @property
    def refs(self) -> tuple[protocol.ProviderRef, ...]:
        return self.config.providers + ((self.override,) if self.override else ())

    @cached_property
    def bindings(self) -> protocol.SourceBindings:
        bindings = protocol.SourceBindings(
            self.refs, self.legacy, self.config.oss_manifest
        )
        if self.override:
            bindings.check(self.override.provider_manifest, self.override.boundary)
        if self.manifest_override:
            bindings.check(self.config.oss_manifest, "oss")
        for ref in self.refs:
            bindings.bind_provider(ref, self.allowed, override=ref is self.override)
        return bindings

    @property
    def legacy(self) -> dict[str, Path]:
        if self.config.legacy_boundary and self.config.legacy_manifest:
            return {self.config.legacy_boundary: self.config.legacy_manifest}
        return {}

    @cached_property
    def providers(self) -> list[protocol.ProviderResult]:
        # A CLI display name is provisional. Configured identities are always binding.
        if self.refs:
            _ = self.inventory  # Check source bindings before the first provider probe.
        sources: list[protocol.ProviderResult] = []
        for ref in self.refs:
            provider = protocol.load_provider(
                ref,
                self.allowed,
                provisional_name=ref is self.override,
                bindings=self.bindings,
            )
            if provider not in sources:
                sources.append(provider)
        return sources

    @cached_property
    def inventory(self) -> tuple[protocol.Manifest, dict[str, Path]]:
        legacy = self.legacy
        path = self.bindings.resolve(
            self.config.oss_manifest,
            "oss",
            self.allowed,
            override=bool(self.manifest_override),
        )
        self.bindings.reserve(path, "oss")
        raw = protocol._read_json(path, "oss_manifest")
        base = protocol.validate_manifest(raw, boundary="oss")
        root = self.config.repos_root
        if (
            self.config.oss_manifest != DEFAULT_OSS_MANIFEST
            and base.repos_root
            and not os.environ.get("AUTOMATA_REPOS_ROOT")
        ):
            root = base.repos_root
        # Older inventories carried the fallback instead of the host descriptor.
        assert isinstance(raw, dict)
        embedded = protocol.validate_config(
            {
                k: v
                for k, v in raw.items()
                if k.endswith("_manifest") and k != "oss_manifest"
            }
        )
        if embedded.legacy_boundary and embedded.legacy_manifest:
            legacy[embedded.legacy_boundary] = embedded.legacy_manifest
            self.bindings.reserve(embedded.legacy_manifest, embedded.legacy_boundary)
        return replace(base, repos_root=root), legacy

    @property
    def hidden(self) -> set[str]:
        boundaries = {r.boundary for r in self.refs} | set(self.inventory[1])
        return {b for b in boundaries if not protocol.boundary_allowed(b, self.allowed)}

    @cached_property
    def catalog(self) -> protocol.Catalog:
        base, legacy = self.inventory
        for boundary, path in legacy.items():
            if not protocol.boundary_allowed(boundary, self.allowed) or any(
                isinstance(p, protocol.Provider)
                and p.boundary == boundary
                and p.spec.manifest
                for p in self.providers
            ):
                continue
            source = self.bindings.resolve(
                path, boundary, self.allowed, override=bool(self.manifest_override)
            )
            extra = protocol.validate_manifest(
                protocol._read_json(source, "legacy_manifest"), boundary=boundary
            )
            if {r.name for r in base.repos}.intersection(r.name for r in extra.repos):
                raise protocol.CollisionError("repo.name", "duplicate repository name")
            base = replace(base, repos=base.repos + extra.repos)
        return protocol.build_catalog(
            base, _base_profiles(self.config.profiles_dir), self.providers
        )

    @cached_property
    def agent_profiles(self) -> dict[str, agents.AgentProfile]:
        return agents.load_profiles(
            self.config.agents_dir, phi9t_skills_root=REPO_ROOT / "skills"
        )

    @property
    def known_workers(self) -> tuple[str, ...]:
        return tuple(sorted(self.agent_profiles))

    def require_worker(self, worker: str, *, grants: set[str] | None = None) -> None:
        try:
            protocol.validate_identifier(worker, "worker")
        except protocol.SchemaError:
            raise protocol.BoundaryDenied("worker", "unauthorized worker") from None
        if worker not in self.agent_profiles:
            raise protocol.BoundaryDenied("worker", "unauthorized worker")
        profile = self.agent_profiles[worker]
        requested = grants if grants is not None else self.allowed
        denied_boundaries = {b for b in requested if b and b not in profile.boundaries}
        if denied_boundaries:
            raise protocol.BoundaryDenied(
                "worker",
                f"worker profile denies boundary: {', '.join(sorted(denied_boundaries))}",
            )
        if profile.transport == agents.NATIVE_CODEX:
            agents.check_native_profile(profile)
            # A direct OSS launch has no provider handoff. Never authorize this
            # path for --via, a supervised provider child or a manifest override.
            if (
                grants is not None
                or self.worker
                or self.override
                or self.manifest_override
            ):
                raise protocol.BoundaryDenied("worker", "native worker is OSS-only")
            return
        for ref in self.refs:
            if ref.authorized_workers is not None:
                if (
                    worker in ref.authorized_workers
                    or profile.status_key in ref.authorized_workers
                    or profile.backend_name in ref.authorized_workers
                ):
                    continue
                raise protocol.BoundaryDenied("worker", "worker denied by descriptor")
            if (
                not grants
                or ref.boundary not in grants
                or protocol.boundary_allowed(ref.boundary, self.allowed)
            ):
                continue
            # A repeated CLI path cannot add to the trusted descriptor's grants.
            if ref is self.override and any(
                r.boundary == ref.boundary
                and _absolute_root(r.provider_manifest)
                == _absolute_root(ref.provider_manifest)
                for r in self.config.providers
            ):
                continue
            raise protocol.BoundaryDenied(
                "worker", "descriptor worker authorization required"
            )
        for provider in self.providers:
            if isinstance(provider, protocol.Provider):
                workers = provider.spec.authorized_workers
                if (
                    workers is not None
                    and worker not in workers
                    and profile.status_key not in workers
                    and profile.backend_name not in workers
                ):
                    raise protocol.BoundaryDenied("worker", "worker denied by provider")


def _detect_instance_root(config_path: Path | None) -> Path | None:
    env_root = os.environ.get("AUTOMATA_INSTANCE_ROOT")
    if env_root:
        root = Path(env_root)
        _check_root(root, "instance_root")
        return root
    if config_path is not None and config_path.name == "automata.json":
        root = config_path.parent
        _check_root(root, "instance_root")
        return root
    if (
        config_path is None
        and not os.environ.get("AUTOMATA_RUNS_DIR")
        and REPO_ROOT.parent.name == "repos"
        and (REPO_ROOT.parent.parent / "automata.json").is_file()
    ):
        root = REPO_ROOT.parent.parent
        _check_root(root, "instance_root")
        return root
    return None


def _resolve_config_source(
    args: argparse.Namespace,
) -> tuple[Path | None, Path | None]:
    if args.config:
        path = Path(args.config)
        return path, _detect_instance_root(path)
    env_cfg = os.environ.get("AUTOMATA_CONFIG")
    if env_cfg:
        path = Path(env_cfg)
        return path, _detect_instance_root(path)
    instance_root = _detect_instance_root(None)
    if instance_root is not None:
        candidate = instance_root / "automata.json"
        if candidate.is_file():
            return candidate, instance_root
    legacy_default = Path.home() / ".config" / "automata" / "config.json"
    if legacy_default.is_file():
        return legacy_default, instance_root
    if DEFAULT_CONFIG_PATH.is_file():
        return DEFAULT_CONFIG_PATH, instance_root
    return None, instance_root


def _load_runtime_config(args: argparse.Namespace) -> Runtime:
    path, instance_root = _resolve_config_source(args)
    raw = protocol._read_json(path, "config") if path is not None else {}
    config = protocol.validate_config(raw, instance_root=instance_root)
    if os.environ.get("AUTOMATA_BYTED_MANIFEST"):
        config = replace(
            config,
            legacy_boundary=LEGACY_BOUNDARY,
            legacy_manifest=Path(os.environ["AUTOMATA_BYTED_MANIFEST"]),
        )
    config = replace(
        config,
        repos_root=Path(os.environ.get("AUTOMATA_REPOS_ROOT") or config.repos_root),
        runs_dir=Path(os.environ.get("AUTOMATA_RUNS_DIR") or config.runs_dir),
        oss_manifest=Path(args.manifest or config.oss_manifest),
        agents_dir=Path(os.environ["AUTOMATA_AGENTS_DIR"])
        if os.environ.get("AUTOMATA_AGENTS_DIR")
        else config.agents_dir,
    )
    grants = set(getattr(args, "global_grants", None) or [])
    grants.update(getattr(args, "allow_boundary", None) or [])
    grants.update(
        v.strip()
        for v in os.environ.get("AUTOMATA_ALLOW_BOUNDARIES", "").split(",")
        if v.strip()
    )
    if (
        getattr(args, "allow_byted", False)
        or os.environ.get("AUTOMATA_ALLOW_BYTED") == "1"
    ):
        grants.add(LEGACY_BOUNDARY)
    allowed = frozenset(
        protocol.validate_identifier(b, "boundary") for b in grants if b != "all"
    )
    override = None
    if getattr(args, "provider", None) is not None:
        if not args.provider:
            raise protocol.SchemaError("provider", "expected a provider path")
        source = Path(args.provider)
        label = source.parent.name
        try:
            protocol.validate_identifier(label, "provider.name")
        except protocol.SchemaError:
            label = "provider"
        boundary = getattr(args, "provider_boundary", None)
        override = protocol.ProviderRef(
            label,
            protocol.validate_identifier(
                LEGACY_BOUNDARY if boundary is None else boundary, "boundary"
            ),
            source,
        )
    elif getattr(args, "provider_boundary", None) is not None:
        raise protocol.SchemaError("provider", "provider boundary requires a provider")
    runtime = Runtime(
        config,
        path,
        allowed,
        override,
        args.manifest,
        getattr(args, "supervised_worker", None),
    )
    # Staging cannot become the source of truth through a config override.
    ephemeral_roots = [(Path.home() / "automata" / "work").resolve()]
    if runtime.config.work_dir is not None:
        ephemeral_roots.append(runtime.config.work_dir.resolve())
    for root in (
        runtime.config.repos_root,
        # The catalog retains the base root. Opening every provider here
        # would read restricted inputs before worker admission.
        replace(runtime, allowed=frozenset()).inventory[0].repos_root
        if args.command in {"delegate", "task"}
        else runtime.catalog.repos_root,
        runtime.config.runs_dir,
        runtime.config.oss_manifest,
        runtime.config.agents_dir,
    ):
        if root and any(
            root.resolve().is_relative_to(ephemeral) for ephemeral in ephemeral_roots
        ):
            raise protocol.ContainmentError("config", "ephemeral canonical path")
    if runtime.worker is not None:
        runtime.require_worker(runtime.worker)
    return runtime


def _jj_exe() -> str:
    found = shutil.which("jj")
    if found:
        return found
    home_jj = Path.home() / ".local" / "bin" / "jj"
    if home_jj.is_file():
        return str(home_jj)
    if DEFAULT_JJ_BIN.is_file():
        return str(DEFAULT_JJ_BIN)
    raise RuntimeError("jj binary not found")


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
        # Bind workspace-local configuration and temporary metadata to the target.
        # With -R alone, jj can still probe the invoking workspace for writes.
        if cwd is None:
            cwd = repo
            repo = repo.absolute()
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


def _load_known_boundaries(cfg: Runtime) -> dict[str, str]:
    return {name: repo.boundary for name, repo in cfg.catalog.repos.items()}


def _require_boundary(cfg: Runtime, boundary: str) -> None:
    protocol.validate_identifier(boundary, "boundary")
    if boundary == "all":
        if cfg.hidden or not (cfg.allowed - {"oss"}):
            raise protocol.BoundaryDenied(
                "boundary", "grant each restricted boundary explicitly"
            )
    elif not protocol.boundary_allowed(boundary, cfg.allowed):
        raise protocol.BoundaryDenied(
            "boundary", "an explicit boundary grant is required"
        )


def _require_known(cfg: Runtime, names: list[str]) -> None:
    for name in names:
        protocol.validate_identifier(name, "repo.name")
    known = _load_known_boundaries(cfg)
    if any(n not in known for n in names) and cfg.hidden:
        raise protocol.BoundaryDenied(
            "repos", "repository may belong to a restricted inventory"
        )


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
    if "://" in url:
        parsed = urlsplit(url)
        return (parsed.scheme or "unknown"), (parsed.hostname or "unknown")
    if "@" in url and ":" in url:
        host = url.split("@", 1)[1].split(":", 1)[0]
        return "ssh", host
    return "unknown", "unknown"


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


def _sanitize_text(text: str) -> tuple[str, list[str]]:
    flags: list[str] = []
    out = text
    for name, rx, repl in _REDACTION_PATTERNS:
        if rx.search(out):
            flags.append(name)
            out = rx.sub(repl, out)
    return out, flags


def _sanitize_error(text: str, url: str = "") -> str:
    if url:
        scheme, host = _transport_info(url)
        text = text.replace(url, f"{scheme}://{host}/[redacted]")
    sanitized, _ = _sanitize_text(text)
    out = [ln.strip() for ln in sanitized.splitlines() if ln.strip()]
    err_lines = [
        ln for ln in out if ln.lower().startswith(("error:", "fatal:", "warning:"))
    ]
    return (err_lines or out or ["unknown error"])[-1][:200]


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


# ---------------------------------------------------------------------------
# Supervised Delegation & Observation Layer
# ---------------------------------------------------------------------------


class UnsupportedWorkerLauncher(ValueError):
    """An env-based Python shim requires a declared managed runtime."""


def _worker_launcher(executable: str) -> list[str]:
    """Keep Python worker shims on the runtime that started Automata."""
    try:
        with open(executable, "rb") as stream:
            shebang = stream.readline(128).strip()
    except OSError:
        return [executable]
    parts = shebang[2:].split() if shebang.startswith(b"#!") else []
    if parts == [b"/usr/bin/env", b"python3"]:
        return [sys.executable, executable]
    if parts[:1] == [b"/usr/bin/env"] and any(
        re.fullmatch(rb"python(?:[0-9]+(?:\.[0-9]+)*)?", part) for part in parts[1:]
    ):
        raise UnsupportedWorkerLauncher(
            "unsupported Python worker launcher; install the managed env-python3 shim"
        )
    return [executable]


def _find_executable(executable: str) -> str | None:
    if Path(executable).is_absolute():
        return executable if os.access(executable, os.X_OK) else None
    return shutil.which(executable)


def _probe_status_command(
    exe: str, args: tuple[str, ...], known_workers: set[str]
) -> tuple[dict[str, tuple[str, str]], tuple[str, str]]:
    reported: dict[str, tuple[str, str]] = {}
    fallback = ("-", "unavailable")
    try:
        proc = subprocess.run(
            [*_worker_launcher(exe), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
        )
    except UnsupportedWorkerLauncher:
        return {}, ("-", "unsupported_launcher")
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return {}, fallback
    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1] in known_workers:
                reported[parts[1]] = (parts[0], parts[-1])
    return reported, fallback


def _discover_workers(
    profiles: Mapping[str, agents.AgentProfile],
) -> list[dict[str, Any]]:
    status_cache: dict[
        tuple[str, tuple[str, ...]], tuple[dict[str, tuple[str, str]], tuple[str, str]]
    ] = {}
    known_status_keys = {
        prof.status_key
        for prof in profiles.values()
        if prof.discovery.mode == "status_command"
    }
    workers: list[dict[str, Any]] = []
    for name in sorted(profiles):
        prof = profiles[name]
        exe = _find_executable(prof.executable)
        if prof.discovery.mode == "executable":
            if not exe:
                status = "missing"
            else:
                try:
                    _worker_launcher(exe)
                    status = "live"
                except UnsupportedWorkerLauncher:
                    status = "unsupported_launcher"
            workers.append(
                {
                    "worker": name,
                    "backend": prof.backend_name or prof.transport,
                    "transport": prof.transport,
                    "discovery_mode": prof.discovery.mode,
                    "model": prof.default_model,
                    "status": status,
                    "path": exe or "",
                }
            )
            continue

        if not exe:
            model, status = "-", f"missing_{prof.transport}"
        else:
            key = (exe, prof.discovery.args)
            if key not in status_cache:
                status_cache[key] = _probe_status_command(
                    exe, prof.discovery.args, known_status_keys
                )
            reported, fallback = status_cache[key]
            model, status = reported.get(prof.status_key, fallback)
        workers.append(
            {
                "worker": name,
                "backend": prof.backend_name or prof.transport,
                "transport": prof.transport,
                "discovery_mode": prof.discovery.mode,
                "model": model,
                "status": status,
                "path": exe or "",
            }
        )
    return workers


def _append_ledger(runs_dir: Path, event: dict[str, Any]) -> None:
    runs_dir.mkdir(parents=True, exist_ok=True)
    ledger = runs_dir / "ledger.jsonl"
    line = json.dumps(event, sort_keys=True) + "\n"
    fd = os.open(
        str(ledger), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600
    )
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


def _resolve_worker_executable(
    profile: agents.AgentProfile,
) -> tuple[list[str] | None, str | None]:
    exe = _find_executable(profile.executable)
    if not exe:
        return None, f"{profile.executable} not found on PATH"
    try:
        return _worker_launcher(exe), None
    except UnsupportedWorkerLauncher as exc:
        return None, str(exc)


def _live_status_model(profile: agents.AgentProfile) -> str | None:
    if not profile.requires_live_model:
        return None
    rows = _discover_workers({profile.worker: profile})
    return next(
        (
            w["model"]
            for w in rows
            if w["worker"] == profile.worker and w["status"] == "live"
        ),
        None,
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
    launcher, err = _resolve_worker_executable(profile)
    if err is not None or launcher is None:
        return None, None, err

    effective_launch = launch
    if effective_launch is None:
        live_model = _live_status_model(profile)
        effective_launch, err = agents.resolve_launch(
            agents.ExecutionRequest(
                worker=profile.worker,
                scope="ad-hoc",
                prompt=prompt,
                model=model,
            ),
            profile=profile,
            live_model=live_model,
            requested_boundaries=(),
        )
        if err is not None or effective_launch is None:
            return None, None, err or "worker launch refused"

    cmd = [
        *launcher,
        *effective_launch.exec_args,
        *agents.build_codex_exec_args(
            effective_launch,
            prompt=prompt,
            run_dir=run_dir,
            estate_root=estate_root,
            worker_env=worker_env,
            bundle=bundle,
        ),
    ]
    return cmd, effective_launch.model, None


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


_ESTATE_CHILDREN = ("tmp", "cache", "state", "artifacts")


def _pin_estate(root: Path, stack: ExitStack) -> dict[Path, int]:
    # Open handles keep deleted directory identities from being recycled.
    handles = {}
    for path in (root, *(root / name for name in _ESTATE_CHILDREN)):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stack.callback(os.close, fd)
        handles[path] = fd
    return handles


def _estate_intact(handles: dict[Path, int]) -> bool:
    try:
        for path, fd in handles.items():
            current = path.lstat()
            if (
                not os.path.samestat(current, os.fstat(fd))
                or stat.S_IMODE(current.st_mode) != 0o700
            ):
                return False
    except OSError:
        return False
    return True


def _worker_estate(
    run_dir: Path, *, env_grants: frozenset[str] = frozenset()
) -> tuple[Path, dict[str, str], dict[str, str]]:
    root = run_dir / "estate"
    root.mkdir(mode=0o700)
    for name in _ESTATE_CHILDREN:
        (root / name).mkdir(mode=0o700)
    # The authorized wrapper selects its own identity and credential home.
    keys = (
        "HOME",
        "PATH",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "SSH_AUTH_SOCK",
        "KRB5CCNAME",
        "JJ_CONFIG",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "AUTOMATA_INSTANCE_ROOT",
        "AUTOMATA_AGENTS_DIR",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
    )
    excluded = set(agents.excluded_env_keys(env_grants))
    env = {k: os.environ[k] for k in keys if k in os.environ and k not in excluded}
    env.update(
        AUTOMATA_RUN_ID=run_dir.name,
        AUTOMATA_ESTATE_ROOT=str(root),
        PWD=str(root),
        TMPDIR=str(root / "tmp"),
        TEMP=str(root / "tmp"),
        TMP=str(root / "tmp"),
        XDG_CACHE_HOME=str(root / "cache"),
        XDG_STATE_HOME=str(root / "state"),
        TZ=env.get("TZ", "UTC"),
        LC_ALL=env.get("LC_ALL", "C.UTF-8"),
        NO_COLOR="1",
        GIT_TERMINAL_PROMPT="0",
    )
    trace = {"estate": "estate"}
    for field, key in (
        ("thread", "CODEX_THREAD_ID"),
        ("call", "CODEX_TOOL_CALL_ID"),
        ("parent_run", "AUTOMATA_RUN_ID"),
    ):
        if value := os.environ.get(key):
            trace[field + "_sha256"] = hashlib.sha256(value.encode()).hexdigest()
    return root, env, trace


def _run_supervised_delegation(
    cfg: Runtime,
    worker: str,
    prompt: str,
    scope: str,
    timeout: int = 300,
    model: str | None = None,
    verify_cmd: str | None = None,
    prompt_builder: Callable[[Path], str] | None = None,
    accept_result: Callable[[Path, dict[str, Any]], None] | None = None,
    task: tasks.Attempt | None = None,
    grants: set[str] | None = None,
    caller_run_id: str | None = None,
    effort: str | None = None,
    sandbox: str | None = None,
    workdir: Path | None = None,
    add_dirs: tuple[Path, ...] = (),
    output_schema: Path | None = None,
    env_grants: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    scope, scope_flags = _sanitize_text(scope)

    def refusal(message: str) -> dict[str, Any]:
        return {
            "schema": "automata.delegation/v1",
            "ok": False,
            "verdict": "refused",
            "worker": _sanitize_text(worker)[0],
            "scope": scope,
            "error": message,
        }

    try:
        cfg.require_worker(worker, grants=grants)
        profile = cfg.agent_profiles[worker]
    except (protocol.ProtocolError, KeyError) as exc:
        msg = (
            exc.message
            if isinstance(exc, protocol.ProtocolError)
            else "unauthorized worker"
        )
        return refusal(msg)

    launcher, err = _resolve_worker_executable(profile)
    if err is not None or launcher is None:
        return refusal(err or "worker command unavailable")

    live_model = _live_status_model(profile)
    request = agents.ExecutionRequest(
        worker=worker,
        scope=scope,
        prompt=prompt,
        model=model,
        effort=effort,
        sandbox=sandbox,
        workdir=workdir,
        add_dirs=add_dirs,
        output_schema=output_schema,
        grants=env_grants,
        timeout=timeout,
        verify_cmd=verify_cmd,
    )
    oss_roots: tuple[Path, ...] = ()
    if profile.transport == agents.NATIVE_CODEX:
        try:
            oss_roots = agents.native_sources(
                profile,
                request,
                manifest=cfg.inventory[0],
                task_repo=task.task["repo"] if task else None,
                work=cfg.config.work_dir,
                jj=_jj_exe(),
            )
        except protocol.ProtocolError as exc:
            return refusal(exc.message)
    launch, err = agents.resolve_launch(
        request,
        profile=profile,
        live_model=live_model,
        requested_boundaries=grants if grants is not None else cfg.allowed,
        repos_root=cfg.config.repos_root,
    )
    if err is not None or launch is None:
        return refusal(err or "worker launch refused")
    launch = replace(launch, oss_roots=oss_roots)

    runs_dir = cfg.config.runs_dir
    if caller_run_id is not None and not re.fullmatch(
        r"dispatch-[0-9a-f]{32}", caller_run_id
    ):
        return refusal("expected dispatch- followed by 32 lowercase hexadecimal digits")
    run_id = (
        caller_run_id
        or f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{worker}-{uuid.uuid4().hex[:6]}"
    )
    run_dir = _checked_child(runs_dir, run_id, "run_id")
    effective_prompt = prompt_builder(run_dir) if prompt_builder is not None else prompt
    if launch.prompt_text:
        effective_prompt = f"{launch.prompt_text}\n\n{effective_prompt}"

    # The directory is the reservation. A dropped caller may inspect its own
    # key, but no caller may start another process under an existing identity.
    try:
        run_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
    except FileExistsError:
        if caller_run_id is None:
            raise
        return {
            **refusal("run already reserved; inspect the original attempt"),
            "run_id": run_id,
        }
    run_identity = run_dir.lstat()
    root, worker_env, trace = _worker_estate(run_dir, env_grants=launch.grants)
    bundle = agents.materialize_agent_bundle(launch, run_dir)
    if (
        bundle is not None
        and bundle.codex_home_dir is not None
        and launch.codex_home_env
    ):
        worker_env[launch.codex_home_env] = str(bundle.codex_home_dir)
    cmd, resolved_model, err = _build_worker_cmd(
        profile,
        effective_prompt,
        model=launch.model,
        launch=launch,
        run_dir=run_dir,
        estate_root=root,
        worker_env=worker_env,
        bundle=bundle,
    )
    if err is not None or cmd is None:
        return refusal(err or "worker command unavailable")
    if cmd[0] == sys.executable:
        trace["launcher_mode"] = "managed_python"
        trace["launcher_python_version"] = ".".join(map(str, sys.version_info[:3]))
    else:
        trace["launcher_mode"] = "executable"
    resolved_model, model_flags = _sanitize_text(resolved_model or "default")

    policy_meta: dict[str, Any] = {
        "agent": worker,
        "backend": launch.backend_name or launch.transport,
        "sandbox": launch.sandbox,
        "effort": launch.effort,
        "grants": sorted(launch.grants),
        "hermetic": launch.hermetic.as_dict(),
        "skills": [s.name for s in launch.skills],
        "context_files": [c.name for c in launch.context_files],
        "agent_digest": launch.agent_digest or launch.profile_sha256,
    }
    if launch.profile_sha256 is not None:
        policy_meta["profile_sha256"] = launch.profile_sha256

    started_at = _utc_now()
    prompt_sanitized, prompt_flags = _sanitize_text(effective_prompt)
    run_meta = {
        "schema": "automata.run/v1",
        "run_id": run_id,
        **trace,
        "worker": worker,
        "model": resolved_model,
        **policy_meta,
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
            **trace,
            "worker": worker,
            "model": resolved_model,
            "scope": scope,
            "at": started_at,
        },
    )

    with ExitStack() as stack:
        handles = _pin_estate(root, stack)
        if task is not None:
            inputs = {k: json.loads(data) for k, data in task.inputs.items()}
            _atomic_write(root / "artifacts/inputs.json", tasks.encode(inputs))
        t0 = time.monotonic()
        timed_out = False
        raw_out = ""
        raw_err = ""
        exit_code = -1
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                cwd=root,
                env=worker_env,
                umask=0o077,
                start_new_session=True,
            )
            try:
                raw_out, raw_err = proc.communicate(timeout=timeout)
                exit_code = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(proc.pid, sig)
                    except ProcessLookupError:
                        pass
                    try:
                        raw_out, raw_err = proc.communicate(timeout=5)
                        break
                    except subprocess.TimeoutExpired:
                        continue
                exit_code = 124
        except OSError:
            raw_err = "worker launch failed"

        duration_s = round(time.monotonic() - t0, 2)
        if not os.path.samestat(run_identity, run_dir.lstat()):
            raise protocol.ContainmentError("run_id", "run directory was replaced")
        _atomic_write(run_dir / "raw.out", raw_out, mode=0o600)
        _atomic_write(run_dir / "raw.err", raw_err, mode=0o600)

        sanitized, leak_flags = _sanitize_text(raw_out)
        last_message = agents.read_last_message(run_dir)
        if last_message is not None:
            sanitized_summary, msg_flags = _sanitize_text(last_message)
            leak_flags.extend(msg_flags)
        else:
            sanitized_summary = _extract_final_output(sanitized)
        leak_flags.extend(scope_flags + model_flags)
        verify_exit: int | None = None
        verify_output = ""
        session = agents.codex_session(raw_err)
        matched = agents.session_agrees(launch, session)
        if session is not None:
            policy_meta["native_session"] = {
                key: _sanitize_text(value)[0] for key, value in session.items()
            }
        if (
            verify_cmd
            and matched
            and not timed_out
            and exit_code == 0
            and _estate_intact(handles)
        ):
            try:
                vp = subprocess.run(
                    verify_cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=120,
                    env=_base_env(),
                )
                verify_exit = vp.returncode
                sanitized, vflags = _sanitize_text(
                    (vp.stdout + "\n" + vp.stderr).strip()
                )
                verify_output = sanitized[:1000]
                leak_flags.extend(vflags)
            except (subprocess.TimeoutExpired, OSError):
                verify_exit = 124
                verify_output = "verifier did not complete"

        intact = _estate_intact(handles)

    if not intact:
        verdict = "estate_invalid"
        sanitized_summary = "Worker Estate changed during execution"
    elif timed_out:
        verdict = "timeout"
    elif exit_code != 0:
        verdict = "failed"
    elif not matched:
        verdict = "verify_failed"
        sanitized_summary = "Missing or mismatched native CLI session configuration"
    elif verify_exit is not None and verify_exit != 0:
        verdict = "verify_failed"
    else:
        verdict = "ok"

    finished_at = _utc_now()
    receipt: dict[str, Any] = {
        "schema": "automata.delegation/v1",
        "run_id": run_id,
        **trace,
        "worker": worker,
        "model": resolved_model,
        **policy_meta,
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
    if accept_result is not None and intact:
        try:
            accept_result(run_dir, receipt)
        except (OSError, ValueError, RecursionError):
            receipt["error"] = "invalid delegated result"
            receipt["sanitized_summary"] = "Rejected worker response"
        if receipt.get("error"):
            # Do not retain an unverified handoff. Unlinking never follows a final symlink.
            try:
                (run_dir / "delegated_result.json").unlink(missing_ok=True)
            except OSError:
                pass
        if receipt.get("error") or receipt.get("inner_exit_code") != 0:
            if verdict == "ok":
                verdict = "failed"
            receipt.update(ok=False, verdict=verdict)
    if task is not None:
        task.capture(run_dir, receipt)
    _write_receipt_artifacts(run_dir, receipt)
    run_meta["status"] = verdict
    run_meta["finished_at"] = finished_at
    _atomic_write(run_dir / "run.json", json.dumps(run_meta, indent=2) + "\n")
    _append_ledger(
        runs_dir,
        {
            "event": "finished",
            "run_id": run_id,
            **trace,
            "worker": worker,
            "model": resolved_model,
            "scope": scope,
            "verdict": verdict,
            "exit_code": exit_code,
            "inner_exit_code": receipt.get("inner_exit_code"),
            "duration_s": duration_s,
            "leak_flags": receipt["leak_flags"],
            "at": finished_at,
        },
    )
    return receipt


_RESULT_LIMIT = 16 * 1024 * 1024
_PROVIDERS = "automata.providers/v1"
_VERIFICATION = "automata.provider-verification/v1"


def _require(condition: object) -> None:
    if not condition:
        raise ValueError("invalid worker response")


def _read_handoff(run_dir: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    path = run_dir / "delegated_result.json"
    fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= _RESULT_LIMIT)
        raw = stream.read(info.st_size + 1)
        _require(len(raw) == info.st_size == os.fstat(fd).st_size)
    flags = set(receipt["leak_flags"])

    def sanitize(value: Any) -> Any:
        if isinstance(value, dict):
            return {sanitize(k): sanitize(v) for k, v in value.items()}
        if isinstance(value, list):
            return [sanitize(item) for item in value]
        if isinstance(value, str):
            cleaned, found = _sanitize_text(value)
            flags.update(found)
            return cleaned
        return value

    data = sanitize(json.loads(raw.decode("utf-8")))
    receipt["leak_flags"] = sorted(flags)
    _require(isinstance(data, dict))
    return data


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(s, str) for s in value)


def _project(row: dict[str, Any], *fields: str) -> dict[str, Any]:
    return {key: row[key] for key in fields if key in row}


def _repo_result(row: dict[str, Any], subcmd: str) -> dict[str, Any]:
    common = ("name", "boundary", "group", "ok")
    _require(type(row.get("ok")) is bool)
    _require("group" not in row or isinstance(row["group"], str))
    if subcmd == "exec":
        _require(
            type(row.get("exit_code")) is int and row["ok"] == (row["exit_code"] == 0)
        )
        _require(
            isinstance(row.get("stdout"), str) and isinstance(row.get("stderr"), str)
        )
        return _project(row, *common, "exit_code", "stdout", "stderr")
    _require(isinstance(row.get("group"), str) and _strings(row.get("errors", [])))
    if subcmd in ("audit", "status"):
        checks = row.get("checks")
        if not isinstance(checks, dict):
            raise ValueError("missing checks")
        _require(
            type(checks.get("colocated")) is bool
            and type(checks.get("jj_clean")) is bool
            and isinstance(checks.get("bookmark_state"), str)
            and "head" in checks
            and (checks["head"] is None or isinstance(checks["head"], str))
        )
        _require(isinstance(row.get("default_bookmark", ""), str))
        result = _project(row, *common, "default_bookmark", "errors")
        flags = (
            "exists",
            "jj_dir",
            "git_dir",
            "git_is_file",
            "colocated",
            "jj_clean",
            "local_ok",
            "bookmark_tracked",
            f"ssh_ok_for_{LEGACY_BOUNDARY}",
        )
        text_fields = ("bookmark_state", "origin_scheme", "origin_host")
        _require(all(type(checks[key]) is bool for key in flags if key in checks))
        _require(
            all(isinstance(checks[key], str) for key in text_fields if key in checks)
        )
        _require(type(checks.get("linked_worktrees", 0)) is int)
        _require(
            checks.get("remote_head") is None or isinstance(checks["remote_head"], str)
        )
        result["checks"] = _project(
            checks, *flags, *text_fields, "linked_worktrees", "head", "remote_head"
        )
        return result
    _require(
        isinstance(row.get("action"), str) and isinstance(row.get("error", ""), str)
    )
    _require("local_ok" not in row or type(row["local_ok"]) is bool)
    details = ("head", "remote_head", "bookmark_state", "origin_scheme", "origin_host")
    for key in details:
        _require(row.get(key) is None or isinstance(row[key], str))
    return _project(row, *common, "action", "error", "errors", "local_ok", *details)


def _validate_provider_rows(
    rows: list[dict[str, Any]],
    cfg: Runtime,
    worker: str,
    verify: bool,
    name: str | None,
    probe: str | None,
) -> bool:
    expected = {
        (r.name, r.boundary) for r in cfg.config.providers if not name or r.name == name
    }
    actual = {(row["name"], row.get("boundary")) for row in rows}
    _require(expected <= actual)
    if name:
        _require(len(rows) == 1 and rows[0]["name"] == name)
    if actual != expected:
        if cfg.override is None or len(actual - expected) != 1:
            raise ValueError("unexpected provider")
        _require(next(iter(actual - expected))[1] == cfg.override.boundary)
    elif cfg.override and not name:
        _require(any(b == cfg.override.boundary for _, b in actual))
    passed = True
    probed = 0
    for index, row in enumerate(rows):
        _require(row.get("boundary") != "all")
        loaded = None
        if protocol.boundary_allowed(row["boundary"], cfg.allowed):
            loaded = cfg.catalog.providers.get(row["name"])
            _require(loaded is not None and loaded.boundary == row["boundary"])
        if not verify:
            _require(row.get("status") == "loaded")
            _require(
                type(row.get("manifest_count")) is int and row["manifest_count"] >= 0
            )
            for key in ("profiles", "blobstores", "authorized_workers"):
                _require(_strings(row.get(key)))
                for identifier in row[key]:
                    protocol.validate_identifier(identifier)
            _require(
                not row["authorized_workers"] or worker in row["authorized_workers"]
            )
            rows[index] = _project(
                row,
                "name",
                "boundary",
                "status",
                "manifest_count",
                "profiles",
                "blobstores",
                "authorized_workers",
            )
            continue
        checks = row.get("checks")
        if not isinstance(checks, list) or not checks:
            raise ValueError("missing checks")
        statuses = {}
        for check in checks:
            _require(isinstance(check, dict) and isinstance(check.get("name"), str))
            _require(check["name"] and check["name"] not in statuses)
            for key in ("code", "detail"):
                _require(key not in check or isinstance(check[key], str))
            _require(check.get("status") in ("pass", "fail", "skipped"))
            statuses[check["name"]] = check["status"]
        required = {"provider", "manifest", "collisions", "profiles", "worker"}
        _require(required <= statuses.keys())
        adapters = {key for key in statuses if key.startswith("adapter.")}
        for adapter in adapters:
            protocol.validate_identifier(
                adapter.removeprefix("adapter."), "blobstore.name"
            )
        _require(adapters or "adapter" in statuses)
        if loaded is not None:
            _require(adapters == {f"adapter.{key}" for key in loaded.spec.blobstores})
        success = "fail" not in statuses.values()
        _require(row.get("status") == ("verified" if success else "failed"))
        if success:
            _require(
                all(
                    statuses[k] == "pass"
                    for k in ("provider", "collisions", "worker", *adapters)
                )
            )
        if statuses.get("blobstore_probe") == "pass":
            _require(probe is not None and statuses.get(f"adapter.{probe}") == "pass")
            probed += 1
        rows[index] = _project(row, "name", "boundary", "status")
        rows[index]["checks"] = [
            _project(check, "name", "status", "code", "detail") for check in checks
        ]
        passed &= success
    if verify and passed:
        _require(probed == int(probe is not None))
    return passed


def _validate_response(
    data: dict[str, Any],
    *,
    cfg: Runtime,
    worker: str,
    subcmd: str,
    schema: str,
    boundary: str,
    group: str | None,
    names: list[str] | None,
    provider_name: str | None,
    probe: str | None,
    inner: int,
) -> None:
    _require(data.get("schema") == schema)
    _require(data.get("worker") == worker)
    _require("delegated_via" not in data or data["delegated_via"] == worker)
    providers = subcmd == "providers"
    field = {"providers": "providers", "doctor": "checks"}.get(subcmd, "results")
    rows = data.get(field)
    if not isinstance(rows, list) or not rows:
        raise ValueError("missing rows")
    _require(type(data.get("count")) is int and data["count"] == len(rows))
    if subcmd == "doctor":
        _require(data.get("boundary") == boundary)
        for index, row in enumerate(rows):
            _require(
                isinstance(row, dict)
                and isinstance(row.get("check"), str)
                and type(row.get("ok")) is bool
                and isinstance(row.get("detail"), str)
            )
            rows[index] = _project(row, "check", "ok", "detail")
        passed = all(row["ok"] for row in rows)
    else:
        seen = set()
        for index, row in enumerate(rows):
            _require(isinstance(row, dict))
            _require("worker" not in row or row["worker"] == worker)
            name = protocol.validate_identifier(row.get("name"))
            _require(name not in seen)
            seen.add(name)
            protocol.validate_identifier(row.get("boundary"), "boundary")
            if not providers:
                if boundary == "all":
                    _require(row["boundary"] in _restricted_boundaries(cfg) | {"oss"})
                else:
                    _require(row["boundary"] == boundary)
                known = cfg.catalog.repos.get(name)
                if known:
                    _require(known.boundary == row["boundary"])
                    _require(not group or known.group == group)
                elif protocol.boundary_allowed(row["boundary"], cfg.allowed):
                    raise ValueError("worker returned an unknown repository")
                _require(not group or row.get("group") == group)
                rows[index] = _repo_result(row, subcmd)
        if providers:
            if "boundary" in data:
                _require(all(r["boundary"] == data["boundary"] for r in rows))
            passed = _validate_provider_rows(
                rows, cfg, worker, schema == _VERIFICATION, provider_name, probe
            )
        else:
            _require(data.get("boundary") == boundary)
            if names:
                _require(seen == set(names))
            else:
                expected = {
                    r.name
                    for r in cfg.catalog.repos.values()
                    if boundary in ("all", r.boundary)
                    and (not group or r.group == group)
                }
                _require(expected <= seen)
            passed = all(row["ok"] for row in rows)
    if schema != _PROVIDERS or "ok" in data:
        _require(data.get("ok") is passed)
    _require(inner == (0 if passed else 1))


def _delegate_byted_subcommand(
    cfg: Runtime,
    worker: str,
    subcmd: str,
    schema: str,
    boundary: str,
    group: str | None = None,
    names: list[str] | None = None,
    jobs: int = 6,
    extra_args: list[str] | None = None,
    provider_name: str | None = None,
    probe: str | None = None,
    timeout: int = 600,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    cmd_parts = [sys.executable, str(Path(__file__).resolve())]
    if cfg.config_path is not None:
        cmd_parts.extend(["--config", str(cfg.config_path.absolute())])
    cmd_parts.extend(["--supervised-worker", worker])
    if cfg.manifest_override:
        cmd_parts.extend(["--manifest", str(Path(cfg.manifest_override).absolute())])
    if cfg.override:
        cmd_parts.extend(
            [
                "--provider",
                str(cfg.override.provider_manifest.absolute()),
                "--provider-boundary",
                cfg.override.boundary,
            ]
        )
    cmd_parts.extend([subcmd, "--json"])
    grants = set(cfg.allowed)
    if subcmd == "providers":
        grants.update(
            ref.boundary
            for ref in cfg.refs
            if not provider_name or ref.name == provider_name or ref is cfg.override
        )
        if schema == _VERIFICATION:
            cmd_parts.append("--verify")
        if provider_name:
            cmd_parts.extend(["--name", provider_name])
        if probe:
            cmd_parts.extend(["--probe-blobstore", probe])
    else:
        cmd_parts.extend(["--boundary", boundary])
        if boundary == "all":
            grants.update(_restricted_boundaries(cfg) or {LEGACY_BOUNDARY})
        else:
            grants.add(boundary)
    for grant in sorted(grants - {"oss", "all"}):
        cmd_parts.extend(["--allow-boundary", grant])
    if subcmd not in ("providers", "doctor"):
        cmd_parts.extend(["-j", str(jobs)])
    if group:
        cmd_parts.append(f"--group={group}")
    for name in names or ():
        cmd_parts.append(protocol.validate_identifier(name, "repo.name"))
    cmd_parts.extend(extra_args or [])
    shell_cmd = " ".join(sh_quote(p) for p in cmd_parts)

    def build_prompt(run_dir: Path) -> str:
        result_path = run_dir / "delegated_result.json"
        wrapped = (
            f"{shell_cmd} > {sh_quote(str(result_path))}; "
            'rc=$?; printf \'{"exit_code":%d}\\n\' "$rc"'
        )
        return (
            f"Supervised `--via {worker}` delegation. "
            f"Verify your own runtime identity via your shell environment "
            f"(for example `$HOME`) if needed, then execute this exact shell command "
            f"and return ONLY its final "
            f'{{"exit_code": ...}} JSON line (never print the file contents, '
            f"no extra commentary, no private URLs, no secrets):\n\n{wrapped}\n"
        )

    accepted = None

    def accept(run_dir: Path, receipt: dict[str, Any]) -> None:
        nonlocal accepted
        summary = json.loads(receipt["sanitized_summary"])
        _require(isinstance(summary, dict) and set(summary) == {"exit_code"})
        inner = summary["exit_code"]
        _require(type(inner) is int)
        receipt["inner_exit_code"] = inner
        if not receipt["ok"] or inner not in (0, 1):
            receipt["error"] = (
                "worker process failed" if not receipt["ok"] else "inner command failed"
            )
            return
        data = _read_handoff(run_dir, receipt)
        _validate_response(
            data,
            cfg=cfg,
            worker=worker,
            subcmd=subcmd,
            schema=schema,
            boundary=boundary,
            group=group,
            names=names,
            provider_name=provider_name,
            probe=probe,
            inner=inner,
        )
        _atomic_write(
            run_dir / "delegated_result.json", json.dumps(data, allow_nan=False) + "\n"
        )
        accepted = data

    receipt = _run_supervised_delegation(
        cfg=cfg,
        worker=worker,
        prompt="",
        scope=f"automata:{subcmd}:{boundary}",
        timeout=timeout,
        prompt_builder=build_prompt,
        accept_result=accept,
        grants=grants,
    )
    return accepted, receipt


def _delegation_error(receipt: dict[str, Any]) -> int:
    print(
        json.dumps(
            {
                "schema": "automata.error/v1",
                "error": "delegation_failed",
                "worker": receipt["worker"],
                "supervision_run_id": receipt.get("run_id"),
                "verdict": receipt["verdict"],
                "detail": receipt.get("error", "worker failed"),
            },
            indent=2,
        ),
        file=sys.stderr,
    )
    if receipt["verdict"] == "refused":
        return 2
    if receipt.get("exit_code") != 0 or receipt.get("timed_out"):
        return 1
    return 2 if receipt.get("inner_exit_code") == 2 else 1


def sh_quote(arg: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_./:=+-]+", arg):
        return arg
    return "'" + arg.replace("'", "'\"'\"'") + "'"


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


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------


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
) -> tuple[list[dict[str, Any]], str | None, int | None]:
    data, receipt = _delegate_byted_subcommand(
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
        return [], None, _delegation_error(receipt)
    return data["results"], receipt["run_id"], None


def _restricted_boundaries(cfg: Runtime) -> set[str]:
    return ({r.boundary for r in cfg.refs} | set(cfg.inventory[1])) - {"oss"}


def _cmd_collection(args: argparse.Namespace) -> int:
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
            args, cfg, schema, remote, names, command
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


def cmd_providers(args: argparse.Namespace) -> int:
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
        data, receipt = _delegate_byted_subcommand(
            cfg,
            args.via,
            "providers",
            schema,
            "all",
            provider_name=args.name,
            probe=args.probe_blobstore,
        )
        if data is None:
            code = _delegation_error(receipt)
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


def cmd_agents(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    profiles = cfg.agent_profiles
    live_rows = {row["worker"]: row for row in _discover_workers(profiles)}

    def project(prof: agents.AgentProfile) -> dict[str, Any]:
        live = live_rows.get(prof.worker, {})
        return {
            "name": prof.worker,
            "focus": prof.focus,
            "backend": prof.backend_name or prof.transport,
            "provider_worker": prof.status_key,
            "default_model": prof.default_model,
            "allowed_models": list(prof.allowed_models),
            "default_effort": prof.default_effort,
            "default_sandbox": prof.default_sandbox,
            "allowed_sandboxes": list(prof.allowed_sandboxes),
            "boundaries": sorted(prof.boundaries),
            "capabilities": list(prof.capabilities),
            "repos": list(prof.repos),
            "skills": [
                {"name": s.name, "origin": s.origin, "sha256": s.sha256}
                for s in prof.skills
            ],
            "context_files": [
                {"name": c.name, "sha256": c.sha256} for c in prof.context_files
            ],
            "status": live.get("status", "unknown"),
            "live_model": live.get("model", prof.default_model),
            "agent_digest": prof.agent_digest or prof.profile_sha256,
        }

    if (
        getattr(args, "agents_action", None) == "show"
        or getattr(args, "agent_action", None) == "show"
    ):
        name = protocol.validate_identifier(args.name, "agent.name")
        if name not in profiles:
            print(
                json.dumps(
                    {
                        "schema": "automata.error/v1",
                        "error": "unknown_agent",
                        "message": f"unknown agent '{name}'",
                    }
                ),
                file=sys.stderr,
            )
            return 2
        item = project(profiles[name])
        if args.json:
            print(json.dumps({"schema": "automata.agent/v1", "agent": item}, indent=2))
        else:
            print(f"{item['name']} ({item['backend']}, status={item['status']})")
            if item["focus"]:
                print(f"  focus: {item['focus']}")
            print(
                f"  model: {item['default_model']}  sandbox: {item['default_sandbox']}"
            )
            print(f"  boundaries: {', '.join(item['boundaries'])}")
            print(f"  skills: {', '.join(s['name'] for s in item['skills']) or 'none'}")
            print(f"  digest: {item['agent_digest']}")
        return 0

    selected = []
    for name in sorted(profiles):
        prof = profiles[name]
        if args.boundary and args.boundary not in prof.boundaries:
            continue
        if (
            args.repo
            and prof.repos
            and "*" not in prof.repos
            and args.repo not in prof.repos
        ):
            continue
        if args.capability and args.capability not in prof.capabilities:
            continue
        selected.append(project(prof))

    if args.json:
        print(
            json.dumps({"schema": "automata.agents/v1", "agents": selected}, indent=2)
        )
    else:
        _print_table(
            ["AGENT", "BACKEND", "MODEL", "SANDBOX", "STATUS", "SKILLS", "FOCUS"],
            [
                [
                    a["name"],
                    a["backend"],
                    a["default_model"],
                    a["default_sandbox"],
                    a["status"],
                    ",".join(s["name"] for s in a["skills"]) or "-",
                    a["focus"][:60] or "-",
                ]
                for a in selected
            ],
        )
    return 0


def cmd_workers(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    workers = _discover_workers(cfg.agent_profiles)
    if args.json:
        public = [
            {k: v for k, v in row.items() if k != "discovery_mode"} for row in workers
        ]
        print(
            json.dumps({"schema": "automata.workers/v1", "workers": public}, indent=2)
        )
    else:
        # workers/v1 uses "live" for an executable PATH match. No health probe ran.
        rows = []
        for row in workers:
            display_status = (
                "installed"
                if row.get("discovery_mode") == "executable" and row["status"] == "live"
                else row["status"]
            )
            rows.append([row["worker"], row["transport"], row["model"], display_status])
        _print_table(["WORKER", "TRANSPORT", "MODEL", "STATUS"], rows)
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
        caller_run_id=args.run_id,
        timeout=args.timeout,
        model=args.model,
        verify_cmd=args.verify_cmd,
        effort=args.effort,
        sandbox=args.sandbox,
        workdir=Path(args.workdir) if args.workdir else None,
        add_dirs=tuple(Path(p) for p in (args.add_dir or ())),
        output_schema=Path(args.output_schema) if args.output_schema else None,
        env_grants=frozenset(args.grant or ()),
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


def _read_runs(
    ledger: Path, thread: str | None, include_incomplete: bool
) -> tuple[list[dict[str, Any]], str | None]:
    rows: dict[tuple[str, str | None, str | None], dict[str, Any]] = {}
    diagnostic = None
    with ledger.open("rb") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                ev = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                if line.endswith(b"\n"):
                    raise
                diagnostic = "incomplete_tail"
                break
            if not isinstance(ev, dict) or not isinstance(ev.get("run_id"), str):
                raise ValueError("invalid ledger event")
            if thread is not None and ev.get("thread_sha256") != thread:
                continue
            key = (ev["run_id"], ev.get("thread_sha256"), ev.get("call_sha256"))
            if ev.get("event") == "finished":
                # Move this entry to its completion position in the ledger.
                rows.pop(key, None)
                rows[key] = ev
            elif include_incomplete and ev.get("event") == "started":
                rows.setdefault(key, dict(ev, verdict="unknown"))
    return list(rows.values()), diagnostic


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


def cmd_runs(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    thread = None
    if args.current_thread:
        identifier = os.environ.get("CODEX_THREAD_ID")
        if not identifier:
            print("--current-thread requires CODEX_THREAD_ID", file=sys.stderr)
            return 2
        thread = hashlib.sha256(identifier.encode()).hexdigest()
    ledger = _checked_child(cfg.config.runs_dir, "ledger.jsonl", "ledger")
    if not ledger.is_file():
        if args.json:
            print(json.dumps({"schema": "automata.runs/v1", "runs": []}, indent=2))
        else:
            print("no supervised runs recorded yet")
        return 0
    items, diagnostic = _read_runs(ledger, thread, args.include_incomplete)
    if args.worker:
        # Match final ledger labels, including workers no longer configured.
        items = [row for row in items if row.get("worker") in args.worker]
    if args.last > 0:
        items = items[-args.last :]
    if args.json:
        result: dict[str, Any] = {"schema": "automata.runs/v1", "runs": items}
        if diagnostic:
            result["diagnostic"] = diagnostic
        print(json.dumps(result, indent=2))
    else:
        if diagnostic:
            print(
                f"{diagnostic}: showing complete ledger records only", file=sys.stderr
            )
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


def _read_inspect_record(directory: int, name: str, field: str) -> object:
    try:
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise protocol.ConformanceError(field, "expected a regular file")
            return json.load(stream)
    except (FileNotFoundError, protocol.ProtocolError):
        raise
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise protocol.ContainmentError(field, "unexpected symlink") from None
        raise protocol.ConformanceError(field, "cannot read run record") from None
    except (ValueError, RecursionError):
        raise protocol.SchemaError(field, "invalid JSON document") from None


def _inspect_without_receipt(run_id: str, *, pending: bool = False) -> int:
    error = {"schema": "automata.error/v1", "error": "run_not_found", "run_id": run_id}
    if pending:
        error.update(error="receipt_pending", state="unknown")
    print(json.dumps(error), file=sys.stderr)
    return 1


def _read_inspect_observation(directory: int, run_id: str) -> tuple[str, object]:
    try:
        return "receipt", _read_inspect_record(directory, "receipt.json", "receipt")
    except FileNotFoundError:
        pass
    try:
        metadata = _read_inspect_record(directory, "run.json", "run.json")
    except FileNotFoundError:
        return "missing", None
    if (
        not isinstance(metadata, dict)
        or metadata.get("schema") != "automata.run/v1"
        or metadata.get("run_id") != run_id
    ):
        raise protocol.SchemaError("run.json", "invalid running start record")
    status = metadata.get("status")
    if status == "running":
        protocol.validate_identifier(metadata.get("worker"), "worker")
        return "pending", None
    if status in ("ok", "failed", "timeout", "verify_failed", "estate_invalid"):
        # Terminal metadata is written after the receipt, which may have just appeared.
        try:
            return "receipt", _read_inspect_record(directory, "receipt.json", "receipt")
        except FileNotFoundError:
            pass
    raise protocol.SchemaError("run.json", "invalid running start record")


def cmd_inspect(args: argparse.Namespace) -> int:
    cfg = _load_runtime_config(args)
    run_id = protocol.validate_identifier(args.run_id, "run_id")
    root = _absolute_root(cfg.config.runs_dir)
    if ".." in root.parts:
        raise protocol.ContainmentError("run_id", "root contains a redirect")
    with ExitStack() as stack:
        try:
            directory = stack.enter_context(
                _store_directory(root / run_id, create=False)
            )
        except FileNotFoundError:
            return _inspect_without_receipt(run_id)
        except ValueError:
            raise protocol.ContainmentError("run_id", "unsafe run directory") from None
        observation, data = _read_inspect_observation(directory, run_id)
    if observation != "receipt":
        return _inspect_without_receipt(run_id, pending=observation == "pending")
    if (
        not isinstance(data, dict)
        or data.get("run_id") != run_id
        or not all(key in data for key in ("worker", "verdict"))
    ):
        raise protocol.SchemaError("run_id", "receipt identity mismatch")
    if args.json:
        print(json.dumps(data, indent=2))
    else:
        print(f"run_id:     {data['run_id']}")
        print(f"worker:     {data['worker']} ({data.get('model')})")
        print(f"scope:      {data.get('scope')}")
        print(f"verdict:    {data.get('verdict')} (exit {data.get('exit_code')})")
        if "inner_exit_code" in data:
            print(f"inner_exit: {data['inner_exit_code']}")
        print(f"duration_s: {data.get('duration_s')}")
        print(f"leak_flags: {', '.join(data.get('leak_flags') or []) or 'none'}")
        print(f"run_dir:    {data.get('run_dir')}")
        if data.get("sanitized_summary"):
            print("\n--- sanitized summary ---")
            print(data["sanitized_summary"])
    return 0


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
