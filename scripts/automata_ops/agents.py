"""Agent profile loading, supervisor policy admission and hermetic codex exec argv."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from . import protocol

VALID_TRANSPORTS = frozenset({"paimodex", "pdx"})
VALID_SANDBOXES = frozenset({"read-only", "workspace-write"})
VALID_EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max"})
VALID_WEB_SEARCH = frozenset({"disabled", "cached", "indexed", "live"})
VALID_GRANTS = frozenset({"ssh", "kerberos", "proxy"})

_PROMPT_LIMIT = 64 * 1024
_OUTPUT_SCHEMA_LIMIT = 256 * 1024
_LAST_MESSAGE_LIMIT = 1024 * 1024

_PROFILE_KEYS = frozenset(
    {
        "worker",
        "transport",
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
_HERMETIC_KEYS = frozenset(
    {
        "ignore_user_config",
        "strict_config",
        "ignore_rules",
        "read_memories",
        "subagents",
        "web_search",
    }
)
_GRANT_KEYS = frozenset({"ssh", "kerberos", "network_proxy"})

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
class HermeticPolicy:
    ignore_user_config: bool
    strict_config: bool = True
    ignore_rules: bool = True
    read_memories: bool = False
    subagents: bool = False
    web_search: str = "disabled"

    def as_dict(self) -> dict[str, object]:
        return {
            "ignore_user_config": self.ignore_user_config,
            "strict_config": self.strict_config,
            "ignore_rules": self.ignore_rules,
            "read_memories": self.read_memories,
            "subagents": self.subagents,
            "web_search": self.web_search,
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
class AgentProfile:
    worker: str
    transport: str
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
class ResolvedLaunch:
    worker: str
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
    profile_sha256: str | None
    prompt_text: str | None


def default_hermetic(transport: str) -> HermeticPolicy:
    return HermeticPolicy(
        ignore_user_config=(transport == "paimodex"),
        strict_config=True,
        ignore_rules=True,
        read_memories=False,
        subagents=False,
        web_search="disabled",
    )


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
    value: object, field: str, *, allow_empty: bool = False
) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise protocol.SchemaError(field, "expected a list")
    if not allow_empty and not value:
        raise protocol.SchemaError(field, "expected a nonempty list")
    items: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or not item.strip() or not item.isprintable():
            raise protocol.SchemaError(field, "expected nonempty printable strings")
        if item in seen:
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


def validate_profile(
    raw: Mapping[str, object],
    *,
    expected_worker: str,
    agents_dir: Path,
    profile_sha256: str,
) -> AgentProfile:
    unknown = set(raw.keys()) - _PROFILE_KEYS
    if unknown:
        raise protocol.SchemaError("agent_profile", "unexpected profile field")

    worker = protocol.validate_identifier(raw.get("worker"), "worker")
    if worker != expected_worker:
        raise protocol.SchemaError("worker", "worker name must match filename")

    transport = raw.get("transport")
    if not isinstance(transport, str) or transport not in VALID_TRANSPORTS:
        raise protocol.SchemaError("transport", "unsupported worker transport")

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
    if any(mode not in VALID_SANDBOXES for mode in allowed_sandboxes):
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

    hermetic_raw = raw.get("hermetic", {})
    if not isinstance(hermetic_raw, dict) or not all(
        isinstance(k, str) for k in hermetic_raw
    ):
        raise protocol.SchemaError("hermetic", "expected an object")
    if set(hermetic_raw.keys()) - _HERMETIC_KEYS:
        raise protocol.SchemaError("hermetic", "unexpected hermetic field")
    defaults = default_hermetic(transport)
    ignore_user_config = _bool_field(
        hermetic_raw, "ignore_user_config", defaults.ignore_user_config, "hermetic"
    )
    if transport == "pdx" and ignore_user_config:
        raise protocol.SchemaError(
            "hermetic.ignore_user_config",
            "pdx transport requires ignore_user_config=false",
        )
    web_search = hermetic_raw.get("web_search", defaults.web_search)
    if not isinstance(web_search, str) or web_search not in VALID_WEB_SEARCH:
        raise protocol.SchemaError("hermetic.web_search", "unsupported web_search mode")
    hermetic = HermeticPolicy(
        ignore_user_config=ignore_user_config,
        strict_config=_bool_field(
            hermetic_raw, "strict_config", defaults.strict_config, "hermetic"
        ),
        ignore_rules=_bool_field(
            hermetic_raw, "ignore_rules", defaults.ignore_rules, "hermetic"
        ),
        read_memories=_bool_field(
            hermetic_raw, "read_memories", defaults.read_memories, "hermetic"
        ),
        subagents=_bool_field(
            hermetic_raw, "subagents", defaults.subagents, "hermetic"
        ),
        web_search=web_search,
    )

    grants_raw = raw.get("grants", {})
    if not isinstance(grants_raw, dict) or not all(
        isinstance(k, str) for k in grants_raw
    ):
        raise protocol.SchemaError("grants", "expected an object")
    if set(grants_raw.keys()) - _GRANT_KEYS:
        raise protocol.SchemaError("grants", "unexpected grants field")
    grants = GrantPolicy(
        ssh=_bool_field(grants_raw, "ssh", False, "grants"),
        kerberos=_bool_field(grants_raw, "kerberos", False, "grants"),
        network_proxy=_bool_field(grants_raw, "network_proxy", False, "grants"),
    )

    prompt_file: Path | None = None
    prompt_text: str | None = None
    if "prompt_file" in raw and raw["prompt_file"] is not None:
        prompts_root = agents_dir / "prompts"
        if prompts_root.is_symlink():
            raise protocol.ContainmentError(
                "prompt_file", "prompts directory is a symlink"
            )
        rel = raw["prompt_file"]
        resolved = protocol.resolve_instance_path(agents_dir, rel, "prompt_file")
        prompts_canonical = prompts_root.resolve()
        if not resolved.is_relative_to(prompts_canonical):
            raise protocol.ContainmentError(
                "prompt_file", "prompt_file must reside under prompts/"
            )
        prompt_bytes = _read_regular_bytes(resolved, "prompt_file", _PROMPT_LIMIT)
        try:
            prompt_text = prompt_bytes.decode("utf-8").strip()
        except UnicodeDecodeError:
            raise protocol.SchemaError(
                "prompt_file", "prompt_file must be UTF-8"
            ) from None
        prompt_file = resolved

    return AgentProfile(
        worker=worker,
        transport=transport,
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
        prompt_text=prompt_text or None,
        profile_sha256=profile_sha256,
    )


def has_profiles(agents_dir: Path | None) -> bool:
    if agents_dir is None or not agents_dir.exists():
        return False
    if agents_dir.is_symlink() or not agents_dir.is_dir():
        raise protocol.ContainmentError("agents_dir", "invalid agents directory")
    return any(path.suffix == ".json" for path in agents_dir.iterdir())


def load_profiles(agents_dir: Path) -> dict[str, AgentProfile]:
    if agents_dir.is_symlink() or not agents_dir.is_dir():
        raise protocol.ContainmentError("agents_dir", "invalid agents directory")
    profiles: dict[str, AgentProfile] = {}
    for path in sorted(agents_dir.iterdir()):
        if path.suffix != ".json":
            continue
        name = protocol.validate_identifier(path.stem, "worker")
        checked = protocol.resolve_instance_path(agents_dir, path.name, "agent_profile")
        raw_bytes = _read_regular_bytes(checked, "agent_profile", _PROMPT_LIMIT)
        doc = _parse_json_strict(raw_bytes, "agent_profile")
        profiles[name] = validate_profile(
            doc,
            expected_worker=name,
            agents_dir=agents_dir,
            profile_sha256=hashlib.sha256(raw_bytes).hexdigest(),
        )
    return profiles


def load_profile(agents_dir: Path | None, worker: str) -> AgentProfile | None:
    if not has_profiles(agents_dir):
        return None
    assert agents_dir is not None
    name = protocol.validate_identifier(worker, "worker")
    path = protocol.resolve_instance_path(agents_dir, f"{name}.json", "agent_profile")
    if not path.exists():
        raise protocol.ConformanceError(
            "agent_profile", f"missing agent profile for worker '{name}'"
        )
    raw_bytes = _read_regular_bytes(path, "agent_profile", _PROMPT_LIMIT)
    doc = _parse_json_strict(raw_bytes, "agent_profile")
    return validate_profile(
        doc,
        expected_worker=name,
        agents_dir=agents_dir,
        profile_sha256=hashlib.sha256(raw_bytes).hexdigest(),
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
    profile: AgentProfile | None,
    live_model: str | None,
    requested_boundaries: Collection[str],
    repos_root: Path | None = None,
) -> tuple[ResolvedLaunch | None, str | None]:
    transport = "paimodex" if request.worker == "paimodex" else "pdx"
    if profile is not None and profile.transport != transport:
        return (
            None,
            f"profile transport '{profile.transport}' does not match '{transport}'",
        )

    if request.sandbox is not None and request.sandbox not in VALID_SANDBOXES:
        return None, f"unsupported sandbox '{request.sandbox}'"
    if request.effort is not None and request.effort not in VALID_EFFORTS:
        return None, f"unsupported effort '{request.effort}'"
    bad_grants = set(request.grants) - VALID_GRANTS
    if bad_grants:
        return None, f"unsupported grant(s): {', '.join(sorted(bad_grants))}"

    if profile is not None:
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

        if transport == "pdx":
            if not live_model or model != live_model:
                return None, "requested worker and model are not live together"

        effort = (
            request.effort if request.effort is not None else profile.default_effort
        )
        if (
            effort is not None
            and profile.allowed_efforts
            and effort not in profile.allowed_efforts
        ):
            return None, f"effort '{effort}' denied by {profile.worker} profile"

        for grant in sorted(request.grants):
            if not profile.grants.allows(grant):
                return None, f"grant '{grant}' denied by {profile.worker} profile"

        hermetic = profile.hermetic
        profile_sha256: str | None = profile.profile_sha256
        prompt_text = profile.prompt_text
    else:
        sandbox = request.sandbox or "workspace-write"
        effort = request.effort
        if transport == "pdx":
            if not live_model or (request.model and request.model != live_model):
                return None, "requested worker and model are not live together"
            model = live_model
        else:
            model = request.model or "default"
        hermetic = default_hermetic(transport)
        profile_sha256 = None
        prompt_text = None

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
            worker=request.worker,
            transport=transport,
            model=model,
            effort=effort,
            sandbox=sandbox,
            workdir=workdir,
            add_dirs=tuple(add_dirs),
            output_schema=output_schema,
            grants=request.grants,
            hermetic=hermetic,
            ephemeral=request.ephemeral,
            profile_sha256=profile_sha256,
            prompt_text=prompt_text,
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


def build_codex_exec_args(
    launch: ResolvedLaunch,
    *,
    prompt: str,
    run_dir: Path | None = None,
    estate_root: Path | None = None,
    worker_env: Mapping[str, str] | None = None,
) -> list[str]:
    args: list[str] = [
        "--sandbox",
        launch.sandbox,
    ]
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
