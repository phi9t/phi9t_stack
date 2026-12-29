"""Declarative Automata backends, specialized agents, admission gate and bundle materialization."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import protocol

VALID_SANDBOXES = frozenset({"read-only", "workspace-write"})
VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})
VALID_WEB_SEARCH = frozenset({"disabled", "cached", "indexed", "live"})
VALID_GRANTS = frozenset({"ssh", "kerberos", "proxy"})
VALID_DISCOVERY_MODES = frozenset({"executable", "status_command"})

_PROMPT_LIMIT = 64 * 1024
_CONTEXT_FILE_LIMIT = 64 * 1024
_CONTEXT_TOTAL_LIMIT = 256 * 1024
_OUTPUT_SCHEMA_LIMIT = 256 * 1024
_LAST_MESSAGE_LIMIT = 1024 * 1024
_ENV_NAME_RE = re.compile(r"[A-Z_][A-Z0-9_]*")

_BACKEND_KEYS = frozenset(
    {
        "name",
        "executable",
        "exec_args",
        "transport",
        "discovery",
        "ignore_user_config",
        "max_boundaries",
        "codex_home_env",
    }
)
_DIR_AGENT_KEYS = frozenset(
    {
        "name",
        "focus",
        "capabilities",
        "repos",
        "backend",
        "provider_worker",
        "default_model",
        "allowed_models",
        "default_chain",
        "default_effort",
        "allowed_efforts",
        "default_sandbox",
        "allowed_sandboxes",
        "boundaries",
        "hermetic",
        "grants",
        "instructions",
        "context",
        "skills",
    }
)
_FLAT_PROFILE_KEYS = frozenset(
    {
        "worker",
        "executable",
        "exec_args",
        "transport",
        "discovery",
        "default_model",
        "allowed_models",
        "default_chain",
        "default_effort",
        "allowed_efforts",
        "default_sandbox",
        "allowed_sandboxes",
        "boundaries",
        "hermetic",
        "grants",
        "prompt_file",
    }
)
_DISCOVERY_KEYS = frozenset({"mode", "args"})
_HERMETIC_KEYS = frozenset(
    {
        "ignore_user_config",
        "strict_config",
        "ignore_rules",
        "read_memories",
        "subagents",
        "web_search",
        "disable_ambient_skills",
    }
)
_GRANT_KEYS = frozenset({"ssh", "kerberos", "network_proxy"})
_SKILLS_KEYS = frozenset({"phi9t", "shared", "local", "allow_repo_skills"})

_SSH_ENV_KEYS = ("SSH_AUTH_SOCK",)
_KERBEROS_ENV_KEYS = ("KRB5CCNAME",)
_PROXY_ENV_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


@dataclass(frozen=True)
class DiscoveryPolicy:
    mode: str = "executable"
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class BackendSpec:
    name: str
    executable: str
    exec_args: tuple[str, ...]
    transport: str
    discovery: DiscoveryPolicy
    ignore_user_config: bool
    max_boundaries: frozenset[str]
    codex_home_env: str | None
    sha256: str


@dataclass(frozen=True)
class HermeticPolicy:
    ignore_user_config: bool = False
    strict_config: bool = True
    ignore_rules: bool = True
    read_memories: bool = False
    subagents: bool = False
    web_search: str = "disabled"
    disable_ambient_skills: bool = True

    def as_dict(self) -> dict[str, object]:
        return {
            "ignore_user_config": self.ignore_user_config,
            "strict_config": self.strict_config,
            "ignore_rules": self.ignore_rules,
            "read_memories": self.read_memories,
            "subagents": self.subagents,
            "web_search": self.web_search,
            "disable_ambient_skills": self.disable_ambient_skills,
        }


@dataclass(frozen=True)
class GrantPolicy:
    ssh: bool = False
    kerberos: bool = False
    network_proxy: bool = False

    def allows(self, grant: str) -> bool:
        if grant == "ssh":
            return self.ssh
        if grant == "kerberos":
            return self.kerberos
        if grant == "proxy":
            return self.network_proxy
        return False


@dataclass(frozen=True)
class SkillSource:
    name: str
    description: str
    source_dir: Path
    origin: str
    sha256: str


@dataclass(frozen=True)
class ContextSource:
    name: str
    source_path: Path
    sha256: str


@dataclass(frozen=True)
class AgentProfile:
    worker: str
    executable: str
    exec_args: tuple[str, ...]
    transport: str
    discovery: DiscoveryPolicy
    default_model: str
    allowed_models: tuple[str, ...]
    default_chain: tuple[str, ...]
    default_effort: str | None
    allowed_efforts: tuple[str, ...]
    default_sandbox: str
    allowed_sandboxes: tuple[str, ...]
    boundaries: frozenset[str]
    hermetic: HermeticPolicy
    grants: GrantPolicy
    prompt_file: Path | None
    prompt_text: str | None
    profile_sha256: str
    backend_name: str = ""
    provider_worker: str = ""
    focus: str = ""
    capabilities: tuple[str, ...] = ()
    repos: tuple[str, ...] = ()
    codex_home_env: str | None = None
    instructions_text: str | None = None
    context_files: tuple[ContextSource, ...] = ()
    skills: tuple[SkillSource, ...] = ()
    allow_repo_skills: bool = True
    agent_digest: str = ""

    @property
    def status_key(self) -> str:
        return self.provider_worker or self.worker

    @property
    def requires_live_model(self) -> bool:
        return self.discovery.mode == "status_command"


@dataclass(frozen=True)
class ExecutionRequest:
    worker: str
    scope: str
    prompt: str
    model: str | None = None
    effort: str | None = None
    sandbox: str | None = None
    workdir: Path | None = None
    add_dirs: tuple[Path, ...] = ()
    output_schema: Path | None = None
    grants: frozenset[str] = frozenset()
    timeout: int = 300
    verify_cmd: str | None = None
    ephemeral: bool = True


@dataclass(frozen=True)
class MaterializedBundle:
    root: Path
    skills_dir: Path | None
    context_dir: Path | None
    codex_home_dir: Path | None
    developer_instructions: str | None


@dataclass(frozen=True)
class ResolvedLaunch:
    worker: str
    executable: str
    exec_args: tuple[str, ...]
    transport: str
    model: str
    effort: str | None
    sandbox: str
    workdir: Path | None
    add_dirs: tuple[Path, ...]
    output_schema: Path | None
    grants: frozenset[str]
    hermetic: HermeticPolicy
    ephemeral: bool
    profile_sha256: str
    prompt_text: str | None
    backend_name: str = ""
    provider_worker: str = ""
    codex_home_env: str | None = None
    instructions_text: str | None = None
    context_files: tuple[ContextSource, ...] = ()
    skills: tuple[SkillSource, ...] = ()
    agent_digest: str = ""
    oss_roots: tuple[Path, ...] = ()


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise protocol.SchemaError("agent_profile", "duplicate JSON key")
    return obj


def _read_regular_bytes(path: Path, field: str, limit: int) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise protocol.ConformanceError(field, "expected a regular file")
            if info.st_size > limit:
                raise protocol.ConformanceError(field, "referenced file exceeds limit")
            data = stream.read(limit + 1)
            if len(data) > limit or len(data) != info.st_size:
                raise protocol.ConformanceError(field, "file changed while reading")
            return data
    except protocol.ProtocolError:
        raise
    except OSError:
        raise protocol.ConformanceError(field, "cannot read referenced file") from None


def _parse_json_strict(raw: bytes, field: str) -> dict[str, object]:
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
    except protocol.ProtocolError:
        raise
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise protocol.SchemaError(field, "invalid JSON document") from None
    if not isinstance(doc, dict) or not all(isinstance(k, str) for k in doc):
        raise protocol.SchemaError(field, "expected an object")
    return doc


def _text_list(
    value: object, field: str, *, allow_empty: bool = False, unique: bool = True
) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise protocol.SchemaError(field, "expected a list")
    if not allow_empty and not value:
        raise protocol.SchemaError(field, "expected a nonempty list")
    items: list[str] = []
    seen: set[str] = set()
    for item in value:
        if (
            not isinstance(item, str)
            or not item.strip()
            or not item.isprintable()
            or "\0" in item
        ):
            raise protocol.SchemaError(field, "expected nonempty printable strings")
        if unique and item in seen:
            raise protocol.SchemaError(field, "duplicate entry")
        seen.add(item)
        items.append(item)
    return tuple(items)


def _bool_field(obj: Mapping[str, object], key: str, default: bool, field: str) -> bool:
    if key not in obj:
        return default
    value = obj[key]
    if not isinstance(value, bool):
        raise protocol.SchemaError(f"{field}.{key}", "expected a boolean")
    return value


def _validate_executable(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or not value.isprintable()
        or "\0" in value
        or "\\" in value
        or ".." in Path(value).parts
    ):
        raise protocol.SchemaError("executable", "invalid executable path or name")
    if "/" in value and not Path(value).is_absolute():
        raise protocol.SchemaError(
            "executable", "executable must be a command name or absolute path"
        )
    return value


def _parse_discovery(raw: object) -> DiscoveryPolicy:
    if raw is None:
        return DiscoveryPolicy()
    if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
        raise protocol.SchemaError("discovery", "expected an object")
    if set(raw.keys()) - _DISCOVERY_KEYS:
        raise protocol.SchemaError("discovery", "unexpected discovery field")
    mode = raw.get("mode", "executable")
    if not isinstance(mode, str) or mode not in VALID_DISCOVERY_MODES:
        raise protocol.SchemaError("discovery.mode", "unsupported discovery mode")
    if mode == "status_command":
        d_args = _text_list(
            raw.get("args", ["status"]),
            "discovery.args",
            allow_empty=False,
            unique=False,
        )
    else:
        if "args" in raw and raw["args"]:
            raise protocol.SchemaError(
                "discovery.args", "executable discovery does not take args"
            )
        d_args = ()
    return DiscoveryPolicy(mode=mode, args=d_args)


def _parse_hermetic(raw: object, *, default_ignore_user_config: bool) -> HermeticPolicy:
    if raw is None:
        return HermeticPolicy(ignore_user_config=default_ignore_user_config)
    if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
        raise protocol.SchemaError("hermetic", "expected an object")
    if set(raw.keys()) - _HERMETIC_KEYS:
        raise protocol.SchemaError("hermetic", "unexpected hermetic field")
    web_search = raw.get("web_search", "disabled")
    if not isinstance(web_search, str) or web_search not in VALID_WEB_SEARCH:
        raise protocol.SchemaError("hermetic.web_search", "unsupported web_search mode")
    return HermeticPolicy(
        ignore_user_config=_bool_field(
            raw, "ignore_user_config", default_ignore_user_config, "hermetic"
        ),
        strict_config=_bool_field(raw, "strict_config", True, "hermetic"),
        ignore_rules=_bool_field(raw, "ignore_rules", True, "hermetic"),
        read_memories=_bool_field(raw, "read_memories", False, "hermetic"),
        subagents=_bool_field(raw, "subagents", False, "hermetic"),
        web_search=web_search,
        disable_ambient_skills=_bool_field(
            raw, "disable_ambient_skills", True, "hermetic"
        ),
    )


def _parse_grants(raw: object) -> GrantPolicy:
    if raw is None:
        return GrantPolicy()
    if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
        raise protocol.SchemaError("grants", "expected an object")
    if set(raw.keys()) - _GRANT_KEYS:
        raise protocol.SchemaError("grants", "unexpected grants field")
    return GrantPolicy(
        ssh=_bool_field(raw, "ssh", False, "grants"),
        kerberos=_bool_field(raw, "kerberos", False, "grants"),
        network_proxy=_bool_field(raw, "network_proxy", False, "grants"),
    )


def _parse_models_and_policy(
    raw: Mapping[str, object],
) -> tuple[
    str,
    tuple[str, ...],
    tuple[str, ...],
    str | None,
    tuple[str, ...],
    str,
    tuple[str, ...],
    frozenset[str],
]:
    allowed_models = _text_list(raw.get("allowed_models"), "allowed_models")
    if "default" in allowed_models:
        raise protocol.SchemaError(
            "allowed_models", "'default' is not a concrete model"
        )

    default_model = raw.get("default_model")
    if (
        not isinstance(default_model, str)
        or not default_model.strip()
        or not default_model.isprintable()
        or default_model == "default"
    ):
        raise protocol.SchemaError("default_model", "expected a concrete default model")
    if default_model not in allowed_models:
        raise protocol.SchemaError(
            "default_model", "default_model must appear in allowed_models"
        )

    default_chain: tuple[str, ...] = ()
    if "default_chain" in raw and raw["default_chain"] is not None:
        default_chain = _text_list(raw["default_chain"], "default_chain")
        if any(model not in allowed_models for model in default_chain):
            raise protocol.SchemaError(
                "default_chain", "default_chain entries must appear in allowed_models"
            )
        if default_chain[0] != default_model:
            raise protocol.SchemaError(
                "default_chain", "default_chain must start with default_model"
            )

    default_effort_raw = raw.get("default_effort")
    default_effort: str | None = None
    if default_effort_raw is not None:
        if (
            not isinstance(default_effort_raw, str)
            or default_effort_raw not in VALID_EFFORTS
        ):
            raise protocol.SchemaError("default_effort", "unsupported reasoning effort")
        default_effort = default_effort_raw

    allowed_efforts: tuple[str, ...] = ()
    if "allowed_efforts" in raw and raw["allowed_efforts"] is not None:
        allowed_efforts = _text_list(raw["allowed_efforts"], "allowed_efforts")
        if any(effort not in VALID_EFFORTS for effort in allowed_efforts):
            raise protocol.SchemaError(
                "allowed_efforts", "unsupported reasoning effort"
            )
    elif default_effort is not None:
        allowed_efforts = (default_effort,)
    if default_effort is not None and default_effort not in allowed_efforts:
        raise protocol.SchemaError(
            "default_effort", "default_effort must appear in allowed_efforts"
        )

    allowed_sandboxes = _text_list(raw.get("allowed_sandboxes"), "allowed_sandboxes")
    if any(mode_name not in VALID_SANDBOXES for mode_name in allowed_sandboxes):
        raise protocol.SchemaError("allowed_sandboxes", "unsupported sandbox mode")

    default_sandbox = raw.get("default_sandbox")
    if not isinstance(default_sandbox, str) or default_sandbox not in allowed_sandboxes:
        raise protocol.SchemaError(
            "default_sandbox", "default_sandbox must appear in allowed_sandboxes"
        )

    boundaries = frozenset(
        protocol.validate_identifier(b, "boundaries")
        for b in _text_list(raw.get("boundaries"), "boundaries")
    )
    return (
        default_model,
        allowed_models,
        default_chain,
        default_effort,
        allowed_efforts,
        default_sandbox,
        allowed_sandboxes,
        boundaries,
    )


def _hash_directory(root: Path, field: str) -> str:
    if root.is_symlink() or not root.is_dir():
        raise protocol.ContainmentError(
            field, "skill source must be a regular directory"
        )
    canonical = root.resolve()
    digest = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(canonical, followlinks=False):
        dirnames.sort()
        filenames.sort()
        current = Path(dirpath)
        for dname in dirnames:
            child = current / dname
            if child.is_symlink():
                raise protocol.ContainmentError(field, "symlink inside skill directory")
        for fname in filenames:
            child = current / fname
            if child.is_symlink():
                raise protocol.ContainmentError(field, "symlink inside skill directory")
            rel = child.relative_to(canonical).as_posix()
            data = _read_regular_bytes(child, field, _CONTEXT_TOTAL_LIMIT)
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(data).digest())
            digest.update(b"\n")
    return digest.hexdigest()


def _parse_skill_frontmatter(skill_md: Path, fallback_name: str) -> tuple[str, str]:
    raw = _read_regular_bytes(skill_md, "skills", _PROMPT_LIMIT)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise protocol.SchemaError("skills", "SKILL.md must be UTF-8") from None
    name = fallback_name
    description = ""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            if line.startswith("name:"):
                val = line.split(":", 1)[1].strip().strip('"').strip("'")
                if val:
                    name = val
            elif line.startswith("description:"):
                val = line.split(":", 1)[1].strip()
                if val.startswith('"') and val.endswith('"'):
                    try:
                        val = json.loads(val)
                    except ValueError:
                        val = val.strip('"')
                description = val
    return name, description


def _load_skill_source(
    skill_dir: Path, *, expected_name: str, origin: str
) -> SkillSource:
    if skill_dir.is_symlink() or not skill_dir.is_dir():
        raise protocol.ConformanceError(
            "skills", f"missing skill directory '{expected_name}'"
        )
    skill_md = skill_dir / "SKILL.md"
    if skill_md.is_symlink() or not skill_md.is_file():
        raise protocol.ConformanceError(
            "skills", f"missing SKILL.md for '{expected_name}'"
        )
    parsed_name, description = _parse_skill_frontmatter(skill_md, expected_name)
    protocol.validate_identifier(parsed_name, "skills")
    tree_hash = _hash_directory(skill_dir, "skills")
    return SkillSource(
        name=expected_name,
        description=description,
        source_dir=skill_dir.resolve(),
        origin=origin,
        sha256=tree_hash,
    )


def validate_backend(
    raw: Mapping[str, object], *, expected_name: str, sha256: str
) -> BackendSpec:
    if set(raw.keys()) - _BACKEND_KEYS:
        raise protocol.SchemaError("backend", "unexpected backend field")
    name = protocol.validate_identifier(raw.get("name"), "backend.name")
    if name != expected_name:
        raise protocol.SchemaError("backend.name", "backend name must match filename")
    executable = _validate_executable(raw.get("executable"))
    exec_args = (
        _text_list(raw["exec_args"], "exec_args", allow_empty=True, unique=False)
        if "exec_args" in raw and raw["exec_args"] is not None
        else ("exec",)
    )
    transport_raw = raw.get("transport")
    transport = (
        name
        if transport_raw is None
        else protocol.validate_identifier(transport_raw, "transport")
    )
    discovery = _parse_discovery(raw.get("discovery"))
    ignore_user_config = _bool_field(raw, "ignore_user_config", False, "backend")
    max_boundaries = frozenset(
        protocol.validate_identifier(b, "max_boundaries")
        for b in _text_list(raw.get("max_boundaries"), "max_boundaries")
    )
    codex_home_env_raw = raw.get("codex_home_env")
    codex_home_env: str | None = None
    if codex_home_env_raw is not None:
        if not isinstance(codex_home_env_raw, str) or not _ENV_NAME_RE.fullmatch(
            codex_home_env_raw
        ):
            raise protocol.SchemaError(
                "codex_home_env", "invalid environment variable name"
            )
        codex_home_env = codex_home_env_raw
    return BackendSpec(
        name=name,
        executable=executable,
        exec_args=exec_args,
        transport=transport,
        discovery=discovery,
        ignore_user_config=ignore_user_config,
        max_boundaries=max_boundaries,
        codex_home_env=codex_home_env,
        sha256=sha256,
    )


def load_backends(agents_dir: Path) -> dict[str, BackendSpec]:
    backends_dir = agents_dir / "backends"
    if not backends_dir.exists():
        return {}
    if backends_dir.is_symlink() or not backends_dir.is_dir():
        raise protocol.ContainmentError("backends", "invalid backends directory")
    backends: dict[str, BackendSpec] = {}
    for path in sorted(backends_dir.iterdir()):
        if path.suffix != ".json":
            continue
        name = protocol.validate_identifier(path.stem, "backend.name")
        checked = protocol.resolve_instance_path(backends_dir, path.name, "backend")
        raw_bytes = _read_regular_bytes(checked, "backend", _PROMPT_LIMIT)
        doc = _parse_json_strict(raw_bytes, "backend")
        backends[name] = validate_backend(
            doc,
            expected_name=name,
            sha256=hashlib.sha256(raw_bytes).hexdigest(),
        )
    return backends


def _validate_flat_profile(
    raw: Mapping[str, object],
    *,
    expected_worker: str,
    agents_dir: Path,
    profile_sha256: str,
) -> AgentProfile:
    if set(raw.keys()) - _FLAT_PROFILE_KEYS:
        raise protocol.SchemaError("agent_profile", "unexpected profile field")
    worker = protocol.validate_identifier(raw.get("worker"), "worker")
    if worker != expected_worker:
        raise protocol.SchemaError("worker", "worker name must match filename")
    executable = _validate_executable(raw.get("executable"))
    exec_args = (
        _text_list(raw["exec_args"], "exec_args", allow_empty=True, unique=False)
        if "exec_args" in raw and raw["exec_args"] is not None
        else ("exec",)
    )
    transport_raw = raw.get("transport")
    transport = (
        Path(executable).name
        if transport_raw is None
        else protocol.validate_identifier(transport_raw, "transport")
    )
    discovery = _parse_discovery(raw.get("discovery"))
    (
        default_model,
        allowed_models,
        default_chain,
        default_effort,
        allowed_efforts,
        default_sandbox,
        allowed_sandboxes,
        boundaries,
    ) = _parse_models_and_policy(raw)
    hermetic = _parse_hermetic(raw.get("hermetic"), default_ignore_user_config=False)
    grants = _parse_grants(raw.get("grants"))

    prompt_file: Path | None = None
    prompt_text: str | None = None
    if "prompt_file" in raw and raw["prompt_file"] is not None:
        prompts_root = agents_dir / "prompts"
        if prompts_root.is_symlink():
            raise protocol.ContainmentError(
                "prompt_file", "prompts directory is a symlink"
            )
        resolved = protocol.resolve_instance_path(
            agents_dir, raw["prompt_file"], "prompt_file"
        )
        if not resolved.is_relative_to(prompts_root.resolve()):
            raise protocol.ContainmentError(
                "prompt_file", "prompt_file must reside under prompts/"
            )
        prompt_bytes = _read_regular_bytes(resolved, "prompt_file", _PROMPT_LIMIT)
        try:
            prompt_text = prompt_bytes.decode("utf-8").strip() or None
        except UnicodeDecodeError:
            raise protocol.SchemaError(
                "prompt_file", "prompt_file must be UTF-8"
            ) from None
        prompt_file = resolved

    return AgentProfile(
        worker=worker,
        executable=executable,
        exec_args=exec_args,
        transport=transport,
        discovery=discovery,
        default_model=default_model,
        allowed_models=allowed_models,
        default_chain=default_chain,
        default_effort=default_effort,
        allowed_efforts=allowed_efforts,
        default_sandbox=default_sandbox,
        allowed_sandboxes=allowed_sandboxes,
        boundaries=boundaries,
        hermetic=hermetic,
        grants=grants,
        prompt_file=prompt_file,
        prompt_text=prompt_text,
        profile_sha256=profile_sha256,
        backend_name=transport,
        provider_worker=worker,
        agent_digest=profile_sha256,
    )


def _validate_directory_agent(
    raw: Mapping[str, object],
    *,
    expected_name: str,
    agent_dir: Path,
    agents_dir: Path,
    backends: Mapping[str, BackendSpec],
    phi9t_skills_root: Path | None,
    profile_sha256: str,
) -> AgentProfile:
    if set(raw.keys()) - _DIR_AGENT_KEYS:
        raise protocol.SchemaError("agent_profile", "unexpected agent field")

    name = protocol.validate_identifier(raw.get("name"), "agent.name")
    if name != expected_name:
        raise protocol.SchemaError("agent.name", "agent name must match directory name")

    focus_raw = raw.get("focus", "")
    if not isinstance(focus_raw, str) or not focus_raw.strip():
        raise protocol.SchemaError("focus", "expected a nonempty focus description")
    focus = focus_raw.strip()

    capabilities = (
        tuple(
            protocol.validate_identifier(c, "capabilities")
            for c in _text_list(raw["capabilities"], "capabilities", allow_empty=True)
        )
        if "capabilities" in raw and raw["capabilities"] is not None
        else ()
    )
    repos: tuple[str, ...] = ()
    if "repos" in raw and raw["repos"] is not None:
        raw_repos = _text_list(raw["repos"], "repos", allow_empty=True)
        for repo in raw_repos:
            if repo != "*":
                protocol.validate_identifier(repo, "repos")
        repos = raw_repos

    backend_name = protocol.validate_identifier(raw.get("backend"), "backend")
    if backend_name not in backends:
        raise protocol.ConformanceError(
            "backend", f"unknown backend '{backend_name}' in agents/backends/"
        )
    backend = backends[backend_name]

    provider_worker_raw = raw.get("provider_worker")
    provider_worker = (
        name
        if provider_worker_raw is None
        else protocol.validate_identifier(provider_worker_raw, "provider_worker")
    )

    (
        default_model,
        allowed_models,
        default_chain,
        default_effort,
        allowed_efforts,
        default_sandbox,
        allowed_sandboxes,
        boundaries,
    ) = _parse_models_and_policy(raw)

    widened = boundaries - backend.max_boundaries
    if widened:
        raise protocol.BoundaryDenied(
            "boundaries",
            f"agent boundaries exceed backend max_boundaries: {', '.join(sorted(widened))}",
        )

    hermetic = _parse_hermetic(
        raw.get("hermetic"), default_ignore_user_config=backend.ignore_user_config
    )
    grants = _parse_grants(raw.get("grants"))

    instructions_text: str | None = None
    instructions_sha: str | None = None
    inst_rel = raw.get("instructions")
    if inst_rel is not None:
        inst_path = protocol.resolve_instance_path(agent_dir, inst_rel, "instructions")
        inst_bytes = _read_regular_bytes(inst_path, "instructions", _PROMPT_LIMIT)
        try:
            instructions_text = inst_bytes.decode("utf-8").strip() or None
        except UnicodeDecodeError:
            raise protocol.SchemaError(
                "instructions", "instructions must be UTF-8"
            ) from None
        instructions_sha = hashlib.sha256(inst_bytes).hexdigest()
    elif (agent_dir / "instructions.md").exists():
        inst_path = protocol.resolve_instance_path(
            agent_dir, "instructions.md", "instructions"
        )
        inst_bytes = _read_regular_bytes(inst_path, "instructions", _PROMPT_LIMIT)
        try:
            instructions_text = inst_bytes.decode("utf-8").strip() or None
        except UnicodeDecodeError:
            raise protocol.SchemaError(
                "instructions", "instructions must be UTF-8"
            ) from None
        instructions_sha = hashlib.sha256(inst_bytes).hexdigest()

    context_sources: list[ContextSource] = []
    seen_context_names: set[str] = set()
    total_context_bytes = 0
    if "context" in raw and raw["context"] is not None:
        for rel in _text_list(raw["context"], "context", allow_empty=True):
            if rel.startswith("shared/"):
                ctx_path = protocol.resolve_instance_path(agents_dir, rel, "context")
            else:
                ctx_path = protocol.resolve_instance_path(agent_dir, rel, "context")
            ctx_bytes = _read_regular_bytes(ctx_path, "context", _CONTEXT_FILE_LIMIT)
            total_context_bytes += len(ctx_bytes)
            if total_context_bytes > _CONTEXT_TOTAL_LIMIT:
                raise protocol.ConformanceError(
                    "context", "total context exceeds limit"
                )
            ctx_name = ctx_path.name
            if ctx_name in seen_context_names:
                raise protocol.CollisionError(
                    "context", f"duplicate context filename '{ctx_name}'"
                )
            seen_context_names.add(ctx_name)
            context_sources.append(
                ContextSource(
                    name=ctx_name,
                    source_path=ctx_path.resolve(),
                    sha256=hashlib.sha256(ctx_bytes).hexdigest(),
                )
            )

    skills_cfg = raw.get("skills", {})
    if skills_cfg is None:
        skills_cfg = {}
    if not isinstance(skills_cfg, dict) or not all(
        isinstance(k, str) for k in skills_cfg
    ):
        raise protocol.SchemaError("skills", "expected an object")
    if set(skills_cfg.keys()) - _SKILLS_KEYS:
        raise protocol.SchemaError("skills", "unexpected skills field")

    allow_repo_skills = _bool_field(skills_cfg, "allow_repo_skills", True, "skills")
    include_local = _bool_field(
        skills_cfg, "local", (agent_dir / "skills").is_dir(), "skills"
    )
    skill_map: dict[str, SkillSource] = {}

    if "phi9t" in skills_cfg and skills_cfg["phi9t"] is not None:
        phi9t_names = _text_list(skills_cfg["phi9t"], "skills.phi9t", allow_empty=True)
        if phi9t_names and (
            phi9t_skills_root is None or not phi9t_skills_root.is_dir()
        ):
            raise protocol.ConformanceError(
                "skills.phi9t", "phi9t skills root unavailable"
            )
        assert phi9t_skills_root is not None
        for sname in phi9t_names:
            protocol.validate_identifier(sname, "skills.phi9t")
            sdir = protocol.resolve_instance_path(
                phi9t_skills_root, sname, "skills.phi9t"
            )
            skill_map[sname] = _load_skill_source(
                sdir, expected_name=sname, origin="phi9t"
            )

    if "shared" in skills_cfg and skills_cfg["shared"] is not None:
        shared_root = agents_dir / "shared" / "skills"
        for sname in _text_list(
            skills_cfg["shared"], "skills.shared", allow_empty=True
        ):
            protocol.validate_identifier(sname, "skills.shared")
            if sname in skill_map:
                raise protocol.CollisionError("skills", f"duplicate skill '{sname}'")
            sdir = protocol.resolve_instance_path(shared_root, sname, "skills.shared")
            skill_map[sname] = _load_skill_source(
                sdir, expected_name=sname, origin="shared"
            )

    if include_local:
        local_root = agent_dir / "skills"
        if local_root.is_symlink():
            raise protocol.ContainmentError(
                "skills.local", "local skills dir is a symlink"
            )
        if local_root.is_dir():
            for child in sorted(local_root.iterdir()):
                if child.name.startswith("."):
                    continue
                sname = protocol.validate_identifier(child.name, "skills.local")
                if sname in skill_map:
                    raise protocol.CollisionError(
                        "skills", f"duplicate skill '{sname}'"
                    )
                skill_map[sname] = _load_skill_source(
                    child, expected_name=sname, origin="local"
                )

    ordered_skills = tuple(skill_map[k] for k in sorted(skill_map))
    digest_payload = {
        "profile_sha256": profile_sha256,
        "backend_sha256": backend.sha256,
        "instructions_sha256": instructions_sha,
        "context": [{"name": c.name, "sha256": c.sha256} for c in context_sources],
        "skills": [
            {"name": s.name, "origin": s.origin, "sha256": s.sha256}
            for s in ordered_skills
        ],
    }
    agent_digest = hashlib.sha256(
        json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()

    return AgentProfile(
        worker=name,
        executable=backend.executable,
        exec_args=backend.exec_args,
        transport=backend.transport,
        discovery=backend.discovery,
        default_model=default_model,
        allowed_models=allowed_models,
        default_chain=default_chain,
        default_effort=default_effort,
        allowed_efforts=allowed_efforts,
        default_sandbox=default_sandbox,
        allowed_sandboxes=allowed_sandboxes,
        boundaries=boundaries,
        hermetic=hermetic,
        grants=grants,
        prompt_file=None,
        prompt_text=None,
        profile_sha256=profile_sha256,
        backend_name=backend.name,
        provider_worker=provider_worker,
        focus=focus,
        capabilities=capabilities,
        repos=repos,
        codex_home_env=backend.codex_home_env,
        instructions_text=instructions_text,
        context_files=tuple(context_sources),
        skills=ordered_skills,
        allow_repo_skills=allow_repo_skills,
        agent_digest=agent_digest,
    )


def load_profiles(
    agents_dir: Path | None, *, phi9t_skills_root: Path | None = None
) -> dict[str, AgentProfile]:
    if agents_dir is None or not agents_dir.exists():
        return {}
    if agents_dir.is_symlink() or not agents_dir.is_dir():
        raise protocol.ContainmentError("agents_dir", "invalid agents directory")

    backends = load_backends(agents_dir)
    profiles: dict[str, AgentProfile] = {}

    for entry in sorted(agents_dir.iterdir()):
        if entry.name.startswith(".") or entry.name in {
            "backends",
            "shared",
            "prompts",
        }:
            continue
        if entry.is_symlink():
            raise protocol.ContainmentError(
                "agents_dir", "unexpected symlink in agents_dir"
            )
        if entry.is_dir():
            agent_json = entry / "agent.json"
            if not agent_json.exists():
                continue
            name = protocol.validate_identifier(entry.name, "agent.name")
            if name in profiles:
                raise protocol.CollisionError("agent.name", f"duplicate agent '{name}'")
            checked = protocol.resolve_instance_path(
                entry, "agent.json", "agent_profile"
            )
            raw_bytes = _read_regular_bytes(checked, "agent_profile", _PROMPT_LIMIT)
            doc = _parse_json_strict(raw_bytes, "agent_profile")
            profiles[name] = _validate_directory_agent(
                doc,
                expected_name=name,
                agent_dir=entry,
                agents_dir=agents_dir,
                backends=backends,
                phi9t_skills_root=phi9t_skills_root,
                profile_sha256=hashlib.sha256(raw_bytes).hexdigest(),
            )
        elif entry.suffix == ".json":
            name = protocol.validate_identifier(entry.stem, "worker")
            if name in profiles:
                raise protocol.CollisionError("worker", f"duplicate agent '{name}'")
            checked = protocol.resolve_instance_path(
                agents_dir, entry.name, "agent_profile"
            )
            raw_bytes = _read_regular_bytes(checked, "agent_profile", _PROMPT_LIMIT)
            doc = _parse_json_strict(raw_bytes, "agent_profile")
            profiles[name] = _validate_flat_profile(
                doc,
                expected_worker=name,
                agents_dir=agents_dir,
                profile_sha256=hashlib.sha256(raw_bytes).hexdigest(),
            )
    return profiles


def _copy_readonly_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=False, mode=0o700)
    dirs_to_lock: list[Path] = [dst]
    for dirpath, dirnames, filenames in os.walk(src, followlinks=False):
        dirnames.sort()
        filenames.sort()
        rel_dir = Path(dirpath).relative_to(src)
        target_dir = dst / rel_dir
        if target_dir != dst:
            target_dir.mkdir(mode=0o700)
            dirs_to_lock.append(target_dir)
        for fname in filenames:
            src_file = Path(dirpath) / fname
            dst_file = target_dir / fname
            shutil.copyfile(src_file, dst_file)
            os.chmod(dst_file, 0o400)
    for d in reversed(dirs_to_lock):
        os.chmod(d, 0o500)


def materialize_agent_bundle(
    launch: ResolvedLaunch, run_dir: Path
) -> MaterializedBundle | None:
    if not (
        launch.instructions_text
        or launch.context_files
        or launch.skills
        or launch.codex_home_env
    ):
        return None

    bundle_root = run_dir / "agent"
    bundle_root.mkdir(mode=0o700)

    context_dir: Path | None = None
    context_lines: list[str] = []
    if launch.context_files:
        context_dir = bundle_root / "context"
        context_dir.mkdir(mode=0o700)
        for ctx in launch.context_files:
            dst = context_dir / ctx.name
            shutil.copyfile(ctx.source_path, dst)
            os.chmod(dst, 0o400)
            context_lines.append(f"- `{ctx.name}`: `{dst}`")
        os.chmod(context_dir, 0o500)

    skills_dir: Path | None = None
    skill_lines: list[str] = []
    if launch.skills:
        skills_dir = bundle_root / "skills"
        skills_dir.mkdir(mode=0o700)
        for skill in launch.skills:
            dst_skill = skills_dir / skill.name
            _copy_readonly_tree(skill.source_dir, dst_skill)
            desc = f": {skill.description}" if skill.description else ""
            skill_lines.append(f"- `{skill.name}` (`{dst_skill / 'SKILL.md'}`){desc}")
        os.chmod(skills_dir, 0o500)

    codex_home_dir: Path | None = None
    if launch.codex_home_env:
        codex_home_dir = run_dir / "codex-home"
        codex_home_dir.mkdir(mode=0o700)
        if launch.skills:
            ch_skills = codex_home_dir / "skills"
            ch_skills.mkdir(mode=0o700)
            for skill in launch.skills:
                _copy_readonly_tree(skill.source_dir, ch_skills / skill.name)
            os.chmod(ch_skills, 0o500)

    sections: list[str] = []
    if launch.instructions_text:
        sections.append(launch.instructions_text)
    if skill_lines:
        sections.append(
            "## Authorized Agent Skills\n"
            "Use ONLY the curated skills listed below for this agent (ambient host skills are disabled). "
            "Read a skill's `SKILL.md` when relevant to the task:\n"
            + "\n".join(skill_lines)
        )
    if context_lines:
        sections.append(
            "## Agent Context Documents\n"
            "Read-only reference documents staged for this agent:\n"
            + "\n".join(context_lines)
        )

    developer_instructions = "\n\n".join(sections).strip() or None
    if developer_instructions:
        inst_file = bundle_root / "instructions.md"
        inst_file.write_text(developer_instructions + "\n", encoding="utf-8")
        os.chmod(inst_file, 0o400)

    os.chmod(bundle_root, 0o500)
    return MaterializedBundle(
        root=bundle_root,
        skills_dir=skills_dir,
        context_dir=context_dir,
        codex_home_dir=codex_home_dir,
        developer_instructions=developer_instructions,
    )


def _validate_dir_arg(
    path: Path, field: str, *, sandbox: str, repos_root: Path | None
) -> tuple[Path | None, str | None]:
    if not path.is_absolute():
        return None, f"{field} must be an absolute path"
    if path.is_symlink():
        return None, f"{field} must not be a symlink"
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return None, f"{field} does not exist"
    if not resolved.is_dir():
        return None, f"{field} must be an existing directory"
    if sandbox == "workspace-write" and repos_root is not None:
        try:
            canonical_repos = repos_root.resolve()
        except OSError:
            canonical_repos = repos_root
        if resolved.is_relative_to(canonical_repos):
            return (
                None,
                f"{field} must not target canonical repos/ under workspace-write",
            )
    return resolved, None


def _validate_output_schema(path: Path) -> tuple[Path | None, str | None]:
    if not path.is_absolute():
        return None, "output_schema must be an absolute path"
    if path.is_symlink():
        return None, "output_schema must not be a symlink"
    try:
        resolved = path.resolve(strict=True)
        raw = _read_regular_bytes(resolved, "output_schema", _OUTPUT_SCHEMA_LIMIT)
        _parse_json_strict(raw, "output_schema")
    except (OSError, protocol.ProtocolError):
        return None, "output_schema must be a readable JSON object file (<= 256 KiB)"
    return resolved, None


def resolve_launch(
    request: ExecutionRequest,
    *,
    profile: AgentProfile,
    live_model: str | None,
    requested_boundaries: Collection[str],
    repos_root: Path | None = None,
) -> tuple[ResolvedLaunch | None, str | None]:
    if request.worker != profile.worker:
        return (
            None,
            f"worker '{request.worker}' does not match profile '{profile.worker}'",
        )
    if request.sandbox is not None and request.sandbox not in VALID_SANDBOXES:
        return None, f"unsupported sandbox '{request.sandbox}'"
    if request.effort is not None and request.effort not in VALID_EFFORTS:
        return None, f"unsupported effort '{request.effort}'"
    bad_grants = set(request.grants) - VALID_GRANTS
    if bad_grants:
        return None, f"unsupported grant(s): {', '.join(sorted(bad_grants))}"

    denied_boundaries = {
        b for b in requested_boundaries if b and b not in profile.boundaries
    }
    if denied_boundaries:
        return (
            None,
            f"worker profile denies boundary: {', '.join(sorted(denied_boundaries))}",
        )

    sandbox = request.sandbox or profile.default_sandbox
    if sandbox not in profile.allowed_sandboxes:
        return None, f"sandbox '{sandbox}' denied by {profile.worker} profile"

    model = request.model or profile.default_model
    if model not in profile.allowed_models:
        return None, f"model '{model}' denied by {profile.worker} profile"

    if profile.requires_live_model:
        if not live_model or model != live_model:
            return None, "requested worker and model are not live together"

    effort = request.effort if request.effort is not None else profile.default_effort
    if (
        effort is not None
        and profile.allowed_efforts
        and effort not in profile.allowed_efforts
    ):
        return None, f"effort '{effort}' denied by {profile.worker} profile"

    for grant in sorted(request.grants):
        if not profile.grants.allows(grant):
            return None, f"grant '{grant}' denied by {profile.worker} profile"

    workdir: Path | None = None
    if request.workdir is not None:
        workdir, err = _validate_dir_arg(
            request.workdir, "workdir", sandbox=sandbox, repos_root=repos_root
        )
        if err is not None:
            return None, err

    add_dirs: list[Path] = []
    for extra in request.add_dirs:
        resolved_extra, err = _validate_dir_arg(
            extra, "add_dir", sandbox=sandbox, repos_root=repos_root
        )
        if err is not None or resolved_extra is None:
            return None, err or "invalid add_dir"
        if resolved_extra not in add_dirs:
            add_dirs.append(resolved_extra)

    output_schema: Path | None = None
    if request.output_schema is not None:
        output_schema, err = _validate_output_schema(request.output_schema)
        if err is not None:
            return None, err

    return (
        ResolvedLaunch(
            worker=profile.worker,
            executable=profile.executable,
            exec_args=profile.exec_args,
            transport=profile.transport,
            model=model,
            effort=effort,
            sandbox=sandbox,
            workdir=workdir,
            add_dirs=tuple(add_dirs),
            output_schema=output_schema,
            grants=request.grants,
            hermetic=profile.hermetic,
            ephemeral=request.ephemeral,
            profile_sha256=profile.profile_sha256,
            prompt_text=profile.prompt_text,
            backend_name=profile.backend_name,
            provider_worker=profile.provider_worker,
            codex_home_env=profile.codex_home_env,
            instructions_text=profile.instructions_text,
            context_files=profile.context_files,
            skills=profile.skills,
            agent_digest=profile.agent_digest,
        ),
        None,
    )


def excluded_env_keys(grants: Collection[str]) -> tuple[str, ...]:
    excluded: list[str] = []
    if "ssh" not in grants:
        excluded.extend(_SSH_ENV_KEYS)
    if "kerberos" not in grants:
        excluded.extend(_KERBEROS_ENV_KEYS)
    if "proxy" not in grants:
        excluded.extend(_PROXY_ENV_KEYS)
    return tuple(excluded)


# This transport uses the native CLI's configuration and startup report. The
# executable, provider, model and effort belong to the instance, not the Stack.
NATIVE_CODEX = "codex-native"


def native_provider(args: tuple[str, ...]) -> str | None:
    if len(args) == 3 and args[:2] == ("exec", "-c"):
        match = re.fullmatch(r'model_provider="([A-Za-z0-9_.-]+)"', args[2])
        if match:
            return match[1]
    return None


def check_native_profile(profile: AgentProfile) -> None:
    if (
        profile.boundaries != {"oss"}
        or profile.grants != GrantPolicy()
        or profile.codex_home_env
        or profile.discovery.mode != "executable"
        or not Path(profile.executable).is_absolute()
        or not native_provider(profile.exec_args)
        or profile.default_effort is None
        or not profile.repos
        or profile.hermetic
        != HermeticPolicy(ignore_user_config=True, ignore_rules=False)
    ):
        raise protocol.BoundaryDenied("worker", "invalid native OSS execution policy")


def native_sources(
    profile: AgentProfile,
    request: ExecutionRequest,
    *,
    manifest: protocol.Manifest,
    task_repo: str | None,
    work: Path | None,
    jj: str,
) -> tuple[Path, ...]:
    """Admit only named public sources, never a path guessed from a prompt."""
    repos = manifest.repos_root
    names = {
        r.name
        for r in manifest.repos
        if r.boundary == "oss" and ("*" in profile.repos or r.name in profile.repos)
    }
    if not repos or (task_repo is not None and task_repo not in names):
        raise protocol.BoundaryDenied(
            "repo", "task repository is outside the OSS catalog"
        )
    if request.add_dirs or request.grants:
        raise protocol.BoundaryDenied(
            "worker", "native OSS worker denies extra directories and grants"
        )
    roots = tuple(
        repos / name
        for name in sorted(names)
        if (task_repo is None or name == task_repo)
        and not (repos / name).is_symlink()
        and (repos / name).is_dir()
    )
    cwd = request.workdir
    if cwd is not None:
        if cwd in roots:
            if (request.sandbox or profile.default_sandbox) != "read-only":
                raise protocol.BoundaryDenied(
                    "workdir", "canonical OSS sources are read-only"
                )
            roots = (cwd,)
        elif (
            work and cwd.is_relative_to(work) and cwd != work and ".." not in cwd.parts
        ):
            # Query only the approved repositories. Never inspect an unknown
            # checkout to infer its origin or trust a folder name.
            for repo in roots:
                if not (repo / ".jj").is_dir():
                    continue
                try:
                    listing = subprocess.run(
                        [
                            jj,
                            "--ignore-working-copy",
                            "--no-pager",
                            "-R",
                            str(repo),
                            "workspace",
                            "list",
                            "-T",
                            'root ++ "\n"',
                        ],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=True,
                    )
                except (OSError, subprocess.SubprocessError, UnicodeError):
                    continue
                if str(cwd) in listing.stdout.splitlines() and cwd.resolve() == cwd:
                    roots = (repo,)
                    break
            else:
                raise protocol.BoundaryDenied("workdir", "no registered OSS workspace")
        else:
            raise protocol.BoundaryDenied(
                "workdir", "expected an assigned OSS workspace"
            )
    schema = request.output_schema
    if schema is not None and not any(
        schema.is_relative_to(root) and schema.resolve() == schema
        for root in (*roots, cwd)
        if root is not None
    ):
        raise protocol.BoundaryDenied(
            "output_schema", "schema outside assigned OSS sources"
        )
    return roots


def _native_permissions(
    launch: ResolvedLaunch, bundle: MaterializedBundle | None
) -> list[str]:
    # The stock read-only and workspace-write modes allow reading the whole
    # host. Use their respective write policy with a limited read set instead.
    filesystem = {
        ":minimal": "read",
        ":workspace_roots": "write" if launch.sandbox == "workspace-write" else "read",
    }
    for root in launch.oss_roots:
        filesystem[str(root)] = "read"
    if bundle is not None:
        filesystem[str(bundle.root)] = "read"
    entries = ", ".join(
        f'{json.dumps(k, ensure_ascii=False)} = "{v}"' for k, v in filesystem.items()
    )
    return [
        "-c",
        'default_permissions="automata"',
        "-c",
        "permissions.automata.filesystem={" + entries + "}",
        "-c",
        'approval_policy="on-request"',
    ]


def codex_session(stderr: str) -> dict[str, str] | None:
    """Project only the CLI configuration preamble, never prompt or response text."""
    prefix = ("\n" + stderr[:8192]).partition("\nuser\n")[0].partition("\ncodex\n")[0]
    start = re.search(r"(?m)^OpenAI Codex v([0-9][\w.+-]*)\n--------\n", prefix)
    if not start:
        return None
    body, end, _ = prefix[start.end() :].partition("\n--------")
    if not end:
        return None
    fields: dict[str, str] = {}
    for line in body.splitlines():
        key, sep, value = line.partition(": ")
        if not sep or key in fields:
            return None
        fields[key] = value
    result = {"cli_version": start[1]}
    for key in ("model", "provider", "approval", "reasoning effort"):
        value = fields.get(key, "")
        if not re.fullmatch(r"[a-zA-Z0-9_./:-]{1,128}", value):
            return None
        result["effort" if key == "reasoning effort" else key] = value
    sandbox = fields.get("sandbox", "")
    if not re.fullmatch(r"(read-only|workspace-write)(?: \[[^\n]*\])?", sandbox):
        return None
    result["sandbox"] = sandbox.split()[0]
    identity = fields.get("session id", "")
    if not re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", identity):
        return None
    result["session_id"] = identity
    return result


def session_agrees(launch: ResolvedLaunch, session: Mapping[str, str] | None) -> bool:
    if launch.transport != NATIVE_CODEX:
        return True
    return session is not None and all(
        session.get(key) == value
        for key, value in {
            "provider": native_provider(launch.exec_args),
            "model": launch.model,
            "effort": launch.effort,
            "sandbox": launch.sandbox,
            "approval": "on-request",
        }.items()
    )


def build_codex_exec_args(
    launch: ResolvedLaunch,
    *,
    prompt: str,
    run_dir: Path | None = None,
    estate_root: Path | None = None,
    worker_env: Mapping[str, str] | None = None,
    bundle: MaterializedBundle | None = None,
) -> list[str]:
    args = (
        _native_permissions(launch, bundle)
        if launch.transport == NATIVE_CODEX
        else ["--sandbox", launch.sandbox]
    )
    if launch.ephemeral:
        args.append("--ephemeral")
    args.extend(["--color", "never", "--skip-git-repo-check"])

    if launch.hermetic.ignore_user_config:
        args.append("--ignore-user-config")
    if launch.hermetic.strict_config:
        args.append("--strict-config")
    if launch.hermetic.ignore_rules:
        args.append("--ignore-rules")
    if not launch.hermetic.read_memories:
        args.append("--no-read-memories")
    if not launch.hermetic.subagents:
        args.append("--no-subagents")
    args.extend(["--web-search", launch.hermetic.web_search])

    if launch.hermetic.disable_ambient_skills:
        args.extend(["-c", "skills.include_instructions=false"])
        args.extend(["-c", "skills.bundled.enabled=false"])

    if bundle is not None and bundle.developer_instructions:
        args.extend(
            [
                "-c",
                "developer_instructions="
                + json.dumps(bundle.developer_instructions, ensure_ascii=False),
            ]
        )

    if launch.model and launch.model != "default":
        args.extend(["--model", launch.model])
    if launch.effort:
        args.extend(["--effort", launch.effort])

    if launch.workdir is not None:
        args.extend(["-C", str(launch.workdir)])
        if estate_root is not None:
            args.extend(["--add-dir", str(estate_root)])
    for extra in launch.add_dirs:
        args.extend(["--add-dir", str(extra)])

    if run_dir is not None:
        args.extend(["-o", str(run_dir / "last_message.md")])
    if launch.output_schema is not None:
        args.extend(["--output-schema", str(launch.output_schema)])

    if worker_env is not None:
        for key in (
            "XDG_CACHE_HOME",
            "XDG_STATE_HOME",
            "TMPDIR",
            "TZ",
            "LC_ALL",
            "NO_COLOR",
            "GIT_TERMINAL_PROMPT",
        ):
            if key in worker_env:
                args.extend(
                    [
                        "-c",
                        f"shell_environment_policy.set.{key}="
                        f"{json.dumps(worker_env[key], ensure_ascii=False)}",
                    ]
                )
        excluded = excluded_env_keys(launch.grants)
        if excluded:
            args.extend(
                [
                    "-c",
                    f"shell_environment_policy.exclude={json.dumps(list(excluded))}",
                ]
            )

    if launch.transport == NATIVE_CODEX:
        args.append("--")
    args.append(prompt)
    return args


def read_last_message(run_dir: Path) -> str | None:
    path = run_dir / "last_message.md"
    try:
        raw = _read_regular_bytes(path, "last_message", _LAST_MESSAGE_LIMIT)
    except protocol.ProtocolError:
        return None
    text = raw.decode("utf-8", errors="replace").strip()
    return text or None
