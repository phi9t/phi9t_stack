"""Runtime configuration, boundary admission, jj execution, and redaction helpers."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from urllib.parse import urlsplit

from . import agents, protocol
from .blobstore import _absolute_root

SCRIPT_DIR = Path(__file__).resolve().parent.parent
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
        and not os.environ.get("AUTOMATA_AGENTS_DIR")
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


def _url_transport(url: str) -> tuple[str, str]:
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
    if url:
        scheme, host = _url_transport(url)
        text = text.replace(url, f"{scheme}://{host}/[redacted]")
    sanitized, _ = _sanitize_text(text)
    out = [ln.strip() for ln in sanitized.splitlines() if ln.strip()]
    err_lines = [
        ln for ln in out if ln.lower().startswith(("error:", "fatal:", "warning:"))
    ]
    return (err_lines or out or ["unknown error"])[-1][:200]
