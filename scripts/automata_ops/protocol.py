"""Versioned Automata inputs, authorized discovery and conformance checks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import sys
import tempfile
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import Literal, Optional, Union
from urllib.parse import urlsplit

from .blobstore import AdapterError, SubprocessBlobStore, _absolute_root

OptionalPath = Optional[Path]
OptionalText = Optional[str]
WorkerSet = Optional[frozenset[str]]


class ProtocolError(ValueError):
    """Only constant messages and schema field names belong in public errors."""

    code = "protocol_error"

    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(message)


class SchemaError(ProtocolError):
    code = "invalid_schema"


class BoundaryDenied(ProtocolError):
    code = "boundary_denied"


class ContainmentError(ProtocolError):
    code = "path_not_contained"


class CollisionError(ProtocolError):
    code = "collision"


class ConformanceError(ProtocolError):
    code = "nonconforming"


@dataclass(frozen=True)
class ProviderRef:
    name: str
    boundary: str
    provider_manifest: Path
    authorized_workers: WorkerSet = None


@dataclass(frozen=True)
class Config:
    repos_root: Path
    runs_dir: Path
    oss_manifest: Path
    profiles_dir: Path
    providers: tuple[ProviderRef, ...]
    legacy_manifest: OptionalPath = None
    legacy_boundary: OptionalText = None
    instance_root: OptionalPath = None
    work_dir: OptionalPath = None
    agents_dir: OptionalPath = None
    notes_dir: OptionalPath = None
    cache_dir: OptionalPath = None


@dataclass(frozen=True)
class Delegated:
    name: str
    boundary: str
    status: Literal["delegated"] = "delegated"


@dataclass(frozen=True)
class BlobStoreSpec:
    command: tuple[str, ...]
    cwd: Path
    local_files: tuple[Path, ...] = ()


@dataclass(frozen=True)
class ProviderSpec:
    name: str
    boundary: str
    manifest: OptionalPath
    profiles_dir: OptionalPath
    authorized_workers: WorkerSet
    blobstores: Mapping[str, BlobStoreSpec]


@dataclass(frozen=True)
class Provider:
    spec: ProviderSpec
    root: Path
    provider_manifest: Path

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def boundary(self) -> str:
        return self.spec.boundary


ProviderResult = Union[Provider, Delegated]


@dataclass(frozen=True)
class Repo:
    name: str
    boundary: str
    group: str
    default_bookmark: str
    transport: str
    url: str
    single_branch: bool


@dataclass(frozen=True)
class Manifest:
    repos: tuple[Repo, ...]
    repos_root: OptionalPath = None


@dataclass(frozen=True)
class Checkout:
    path: str
    label: str
    branch: OptionalText = None


@dataclass(frozen=True)
class Profile:
    name: str
    title: str
    repos: tuple[str, ...] = ()
    repositories: tuple[Checkout, ...] = ()


@dataclass(frozen=True)
class WorkspaceSpec:
    name: str
    title: str
    repositories: tuple[dict[str, str], ...]

    def as_dict(self) -> dict[str, object]:
        """Project to the untagged workspace engine input."""
        return {
            "name": self.name,
            "title": self.title,
            "repositories": [dict(row) for row in self.repositories],
        }


@dataclass(frozen=True)
class Catalog:
    providers: Mapping[str, Provider]
    repos: Mapping[str, Repo]
    profiles: Mapping[str, Profile]
    blobstores: Mapping[str, BlobStoreSpec]
    owners: Mapping[tuple[str, str], str]
    repos_root: OptionalPath


@dataclass(frozen=True)
class VerificationCheck:
    name: str
    status: Literal["pass", "fail", "skipped"]
    code: OptionalText = None
    detail: OptionalText = None


@dataclass(frozen=True)
class Verification:
    ok: bool
    checks: tuple[VerificationCheck, ...]


def _object(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(k, str) for k in value):
        raise SchemaError(field, "expected an object")
    return value


def _document(raw: object, schema: str, *, required: bool = False) -> dict[str, object]:
    data = _object(raw, "document")
    if (required or "schema" in data) and data.get("schema") != schema:
        raise SchemaError("schema", "missing or unsupported schema")
    return data


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise SchemaError(field, "expected a nonempty printable string")
    return value


def validate_identifier(value: object, label: str = "name") -> str:
    """Validate one CLI-safe name before using it as a path component."""
    name = _text(value, label)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
        raise SchemaError(label, "invalid identifier")
    return name


def _canonical(path: Path, field: str) -> Path:
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        raise ContainmentError(field, "cannot resolve path") from None


def resolve_contained_path(root: Path, rel: object, label: str) -> Path:
    if (
        not isinstance(rel, str)
        or not rel.strip()
        or "\\" in rel
        or "\0" in rel
        or ".." in rel.split("/")
        or Path(rel).is_absolute()
        or PureWindowsPath(rel).drive
    ):
        raise ContainmentError(label, "expected a contained relative path")
    base = _canonical(root, label)
    path = _canonical(base / rel, label)
    if not path.is_relative_to(base):
        raise ContainmentError(label, "path escapes its root")
    return path


def resolve_instance_path(root: Path, rel: object, label: str) -> Path:
    """Resolve a relative path inside an instance root, rejecting symlink escapes."""
    if (
        not isinstance(rel, str)
        or not rel.strip()
        or "\\" in rel
        or "\0" in rel
        or ".." in rel.split("/")
        or Path(rel).is_absolute()
        or PureWindowsPath(rel).drive
    ):
        raise ContainmentError(label, "expected a contained relative path")
    base = _canonical(root, label)
    current = base
    for part in Path(rel).parts:
        if part in ("", "."):
            continue
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise ContainmentError(label, "cannot inspect path") from None
        if stat.S_ISLNK(info.st_mode):
            raise ContainmentError(label, "unexpected symlink")
    resolved = _canonical(base / rel, label)
    if not resolved.is_relative_to(base):
        raise ContainmentError(label, "path escapes its root")
    return resolved


def boundary_allowed(boundary: str, allowed: Collection[str]) -> bool:
    return boundary == "oss" or (
        bool(boundary)
        and boundary != "all"
        and not isinstance(allowed, str)
        and boundary in allowed
    )


def _source_identity(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    if path.anchor == "//":
        path = Path("/", *path.parts[1:])
    path = _absolute_root(path)
    if sys.platform == "darwin":
        return Path(unicodedata.normalize("NFD", str(path)).casefold())
    return path


class SourceBindings:
    """Reserve host paths lexically before following any authorized aliases."""

    def __init__(
        self, refs: Sequence[ProviderRef], legacy: Mapping[str, Path], oss: Path
    ):
        self._files: dict[Path, str] = {}
        self._roots: set[tuple[Path, str]] = set()
        self.providers: dict[ProviderRef, Path] = {}
        for ref in refs:
            self.reserve(ref.provider_manifest, ref.boundary, provider=True)
        for boundary, path in legacy.items():
            self.reserve(path, boundary)
        self.reserve(oss, "oss")

    def reserve(self, path: Path, boundary: str, *, provider: bool = False) -> None:
        key = _source_identity(path)
        if self._files.setdefault(key, boundary) != boundary:
            raise BoundaryDenied("boundary", "conflicting source boundaries")
        if provider and boundary != "oss":
            self._roots.add((key.parent, boundary))

    def check(self, path: Path, boundary: str, *, shared: OptionalPath = None) -> None:
        key = _source_identity(path)
        if self._files.get(key, boundary) != boundary or any(
            owner != boundary and root != shared and key.is_relative_to(root)
            for root, owner in self._roots
        ):
            raise BoundaryDenied("boundary", "conflicting source boundaries")

    def bind_provider(
        self, ref: ProviderRef, allowed: Collection[str], *, override: bool
    ) -> None:
        if boundary_allowed(ref.boundary, allowed):
            path = self.resolve(
                ref.provider_manifest, ref.boundary, allowed, override=override
            )
            self.reserve(path, ref.boundary, provider=True)
            self.providers[ref] = path

    def resolve(
        self,
        path: Path,
        boundary: str,
        allowed: Collection[str],
        *,
        override: bool = False,
    ) -> Path:
        """Check each link target before even an lstat on the next component."""
        if not boundary_allowed(boundary, allowed):
            raise BoundaryDenied("boundary", "source requires authorization")
        # The host can bind adjacent files explicitly. Overrides and link
        # targets never inherit that exception.
        shared = None if override else _source_identity(path).parent
        self.check(path, boundary, shared=shared)
        current = _absolute_root(path)
        pending = list(reversed(current.parts[1:]))
        current = Path(current.anchor)
        links = 0
        while pending:
            part = pending.pop()
            if part == "..":
                current = current.parent
                continue
            current /= part
            self.check(current, boundary, shared=shared)
            try:
                info = current.lstat()
            except FileNotFoundError:
                raise ConformanceError(
                    "manifest", "cannot read referenced file"
                ) from None
            if stat.S_ISLNK(info.st_mode):
                links += 1
                if links > 40:
                    raise ContainmentError("manifest", "too many source redirects")
                shared = None
                target = current.readlink()
                if target.is_absolute():
                    current = Path(target.anchor)
                    pending.extend(reversed(target.parts[1:]))
                else:
                    current = current.parent
                    pending.extend(reversed(target.parts))
            elif (
                not pending
                and (override or links)
                and info.st_nlink > 1
                and stat.S_ISREG(info.st_mode)
            ):
                # There is no safe way to discover the other names of a hard link.
                raise BoundaryDenied("boundary", "ambiguous source identity")
        return current


def _workers(data: Mapping[str, object]) -> WorkerSet:
    if "authorized_workers" not in data:
        return None
    workers = data["authorized_workers"]
    if not isinstance(workers, list):
        raise SchemaError("authorized_workers", "expected a worker list")
    return frozenset(validate_identifier(w, "authorized_workers") for w in workers)


def _config_path(value: object, field: str, instance_root: OptionalPath) -> Path:
    text = _text(value, field)
    candidate = Path(text)
    if candidate.is_absolute() or instance_root is None:
        return candidate
    return resolve_instance_path(instance_root, text, field)


def validate_config(raw: object, *, instance_root: OptionalPath = None) -> Config:
    data = _document(raw, "automata.config/v1")
    if "instance_id" in data and data["instance_id"] is not None:
        validate_identifier(data["instance_id"], "instance_id")
    refs = data.get("providers", [])
    if not isinstance(refs, list):
        raise SchemaError("providers", "expected a list of provider descriptors")
    providers = []
    for item in refs:
        ref = _object(item, "providers")
        providers.append(
            ProviderRef(
                validate_identifier(ref.get("name"), "provider.name"),
                validate_identifier(ref.get("boundary"), "boundary"),
                _config_path(
                    ref.get("provider_manifest"), "provider_manifest", instance_root
                ),
                _workers(ref),
            )
        )

    # Older hosts stored one restricted inventory under <boundary>_manifest.
    legacy = [
        key
        for key in data
        if key.endswith("_manifest") and key != "oss_manifest" and data[key] is not None
    ]
    if len(legacy) > 1:
        raise SchemaError("legacy_manifest", "ambiguous legacy manifest")
    home = instance_root if instance_root is not None else (Path.home() / "automata")
    cohort = Path(__file__).absolute().parents[2] / "cohort"

    def location(key: str, default: Path) -> Path:
        return _config_path(data[key], key, instance_root) if key in data else default

    def optional_location(key: str, default: OptionalPath) -> OptionalPath:
        return (
            _config_path(data[key], key, instance_root)
            if key in data and data[key] is not None
            else default
        )

    return Config(
        location("repos_root", home / "repos"),
        location("runs_dir", home / "runs"),
        location("oss_manifest", cohort / "oss.json"),
        location("profiles_dir", cohort / "profiles"),
        tuple(providers),
        _config_path(data[legacy[0]], "legacy_manifest", instance_root)
        if legacy
        else None,
        validate_identifier(legacy[0].removesuffix("_manifest"), "boundary")
        if legacy
        else None,
        instance_root=instance_root,
        work_dir=location("work_dir", home / "work"),
        agents_dir=optional_location(
            "agents_dir", home / "agents" if instance_root is not None else None
        ),
        notes_dir=optional_location(
            "notes_dir", home / "notes" if instance_root is not None else None
        ),
        cache_dir=optional_location(
            "cache_dir", home / "cache" if instance_root is not None else None
        ),
    )


def _blobstore(raw: object, root: Path) -> BlobStoreSpec:
    spec = _document(raw, "automata.blobstore/v1")
    command = spec.get("command")
    if not isinstance(command, list) or not command:
        raise SchemaError("command", "expected a nonempty argument list")
    tokens = []
    local_files = []
    for arg in command:
        token = _text(arg, "command")
        if token.startswith("./"):
            path = resolve_contained_path(root, token[2:], "command")
            local_files.append(path)
            token = str(path)
        elif ".." in token.split("/") or "\\" in token:
            raise ContainmentError("command", "unsafe command path")
        tokens.append(token)
    return BlobStoreSpec(tuple(tokens), root, tuple(local_files))


def validate_provider(
    raw: object, *, ref: ProviderRef, provisional_name: bool = False
) -> ProviderSpec:
    data = _document(raw, "automata.provider/v1", required=True)
    name = validate_identifier(data.get("name"), "provider.name")
    boundary = validate_identifier(data.get("boundary"), "boundary")
    if boundary != ref.boundary:
        raise BoundaryDenied("boundary", "provider boundary differs from descriptor")
    if not provisional_name and name != ref.name:
        raise SchemaError("provider.name", "provider name differs from descriptor")
    root = _canonical(ref.provider_manifest, "provider_manifest").parent

    def resource(field: str) -> OptionalPath:
        if field not in data:
            return None
        return resolve_contained_path(root, data[field], field)

    stores = _object(data.get("blobstores", {}), "blobstores")
    return ProviderSpec(
        name,
        boundary,
        resource("manifest"),
        resource("profiles_dir"),
        _workers(data),
        MappingProxyType(
            {
                validate_identifier(key, "blobstore.name"): _blobstore(value, root)
                for key, value in stores.items()
            }
        ),
    )


def _read_json(path: Path, field: str) -> object:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ConformanceError(field, "expected a regular file")
            return json.load(stream)
    except ProtocolError:
        raise
    except OSError:
        raise ConformanceError(field, "cannot read referenced file") from None
    except (ValueError, RecursionError):
        raise SchemaError(field, "invalid JSON document") from None


def load_provider(
    ref: ProviderRef,
    allowed: Collection[str],
    *,
    provisional_name: bool = False,
    bindings: SourceBindings | None = None,
) -> ProviderResult:
    if not boundary_allowed(ref.boundary, allowed):
        return Delegated(ref.name, ref.boundary)
    path = (
        bindings.providers[ref]
        if bindings is not None
        else _canonical(ref.provider_manifest, "provider_manifest")
    )
    spec = validate_provider(
        _read_json(path, "provider_manifest"),
        ref=ProviderRef(ref.name, ref.boundary, path),
        provisional_name=provisional_name,
    )
    return Provider(spec, path.parent, path)


def _bookmark(raw: object, field: str) -> str:
    value = _text(raw, field)
    if (
        value.startswith("-")
        or value.endswith(".")
        or ".." in value
        or "@{" in value
        or any(c in value for c in " ~^:?*[\\")
        or any(
            not p or p.startswith(".") or p.endswith(".lock") for p in value.split("/")
        )
    ):
        raise SchemaError(field, "invalid bookmark")
    return value


def _validate_transport(transport: str, url: str) -> None:
    if transport not in ("file", "ssh", "https"):
        raise SchemaError("transport", "unsupported transport")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        _ = parsed.port
    except ValueError:
        raise SchemaError("url", "invalid repository URL") from None

    if transport == "file":
        valid = (
            (
                parsed.scheme == "file"
                or (not parsed.scheme and ":" not in url.split("/", 1)[0])
            )
            and bool(parsed.path)
            and parsed.netloc in ("", "localhost")
        )
    elif transport == "ssh" and "://" not in url:
        valid = bool(re.fullmatch(r"(?:[^@/:\s]+@)?[^@/:\s]+:[^\s]+", url))
    else:
        valid = (
            parsed.scheme == transport and bool(host and parsed.path) and " " not in url
        )
    if not valid or url.startswith("-") or url != url.strip():
        raise SchemaError("url", "repository URL does not match transport")


def validate_manifest(raw: object, *, boundary: str) -> Manifest:
    data = _document(raw, "automata.manifest/v1")
    validate_identifier(boundary, "boundary")
    rows = data.get("repos")
    if not isinstance(rows, list):
        raise SchemaError("repos", "expected a repository list")
    repos: dict[str, Repo] = {}
    for item in rows:
        row = _object(item, "repos")
        name = validate_identifier(row.get("name"), "repo.name")
        if name in repos:
            raise CollisionError("repo.name", "duplicate repository name")
        if validate_identifier(row.get("boundary"), "boundary") != boundary:
            raise BoundaryDenied("boundary", "repository boundary differs from owner")
        transport = _text(row.get("transport"), "transport")
        url = _text(row.get("url"), "url")
        _validate_transport(transport, url)
        single = row.get("single_branch", False)
        if not isinstance(single, bool):
            raise SchemaError("single_branch", "expected a boolean")
        repos[name] = Repo(
            name,
            boundary,
            _text(row["group"], "group") if "group" in row else "",
            _bookmark(row.get("default_bookmark", "main"), "default_bookmark"),
            transport,
            url,
            single,
        )
    root = (
        Path(_text(data["repos_root"], "repos_root")) if "repos_root" in data else None
    )
    return Manifest(tuple(repos.values()), root)


def _checkout_name(value: str) -> str:
    path = Path(value)
    if ".." in path.parts or "\\" in value:
        raise ContainmentError("path", "invalid checkout path")
    return validate_identifier(path.name if path.is_absolute() else value, "path")


def _checkout(item: object) -> Checkout:
    row = _object(item, "repositories")
    if row.keys() - {"path", "label", "branch"}:
        raise SchemaError("repositories", "unexpected checkout field")
    value = _text(row.get("path"), "path")
    name = _checkout_name(value)
    return Checkout(
        value,
        _text(row.get("label", name), "label"),
        _bookmark(row["branch"], "branch") if "branch" in row else None,
    )


def validate_profile(raw: object, *, default_name: OptionalText = None) -> Profile:
    data = _document(raw, "automata.profile/v1")
    if data.keys() - {"schema", "name", "title", "repos", "repositories"}:
        raise SchemaError("profile", "unexpected profile field")
    if ("repos" in data) == ("repositories" in data):
        raise SchemaError("profile", "expected exactly one repository form")
    name = validate_identifier(data.get("name", default_name), "profile.name")
    title = _text(data.get("title", name), "title")
    entries = data.get("repos", data.get("repositories"))
    if not isinstance(entries, list) or not entries:
        raise SchemaError("profile", "expected a nonempty repository list")
    if "repos" in data:
        return Profile(
            name, title, repos=tuple(validate_identifier(v, "repos") for v in entries)
        )
    return Profile(name, title, repositories=tuple(_checkout(v) for v in entries))


def resolve_profile(
    profile: Profile, *, root: Path, repos: Mapping[str, Repo]
) -> WorkspaceSpec:
    entries = profile.repositories or tuple(
        Checkout(name, name) for name in profile.repos
    )
    selected: dict[str, Checkout] = {}
    for entry in entries:
        name = _checkout_name(entry.path)
        if name not in repos or repos[name].name != name:
            raise BoundaryDenied(
                "repos", "checkout is absent from the authorized inventory"
            )
        if name in selected:
            raise CollisionError("repositories", "duplicate checkout alias")
        if entry.branch is not None and entry.branch != repos[name].default_bookmark:
            raise ConformanceError(
                "branch", "checkout does not match the pinned bookmark"
            )
        selected[name] = entry

    base = _absolute_root(root)
    if _canonical(root, "repos_root") != base:
        raise ContainmentError("repos_root", "checkout root contains a redirect")
    resolved = []
    for name, entry in selected.items():
        path = Path(entry.path)
        if path.is_absolute() and path.parent not in (root.absolute(), base):
            raise ContainmentError("path", "expected a direct checkout under the root")
        target = base / name
        if target.is_symlink() or _canonical(target, "path") != target:
            raise ContainmentError("path", "checkout redirects to another path")
        resolved.append(
            {
                "path": str(target),
                "label": entry.label,
                "branch": repos[name].default_bookmark,
            }
        )
    return WorkspaceSpec(profile.name, profile.title, tuple(resolved))


def _resource(provider: Provider, path: Path, field: str) -> Path:
    if not path.is_relative_to(provider.root) or _canonical(path, field) != path:
        raise ContainmentError(field, "provider resource moved outside its binding")
    return path


def _inventory(provider: Provider) -> Manifest:
    path = provider.spec.manifest
    if path is None:
        return Manifest(())
    document = _read_json(_resource(provider, path, "manifest"), "manifest")
    return validate_manifest(document, boundary=provider.boundary)


def _profiles(provider: Provider) -> dict[str, Profile]:
    directory = provider.spec.profiles_dir
    if directory is None:
        return {}
    _resource(provider, directory, "profiles_dir")
    try:
        paths = sorted(directory.iterdir())
    except OSError:
        raise ConformanceError("profiles_dir", "cannot enumerate profiles") from None
    result = {}
    for path in paths:
        if path.suffix != ".json":
            continue
        name = validate_identifier(path.stem, "profile.name")
        _resource(provider, path, "profile")
        profile = validate_profile(_read_json(path, "profile"), default_name=name)
        if profile.name != name:
            raise SchemaError("profile.name", "profile differs from its lookup name")
        result[name] = profile
    return result


def _unique_providers(providers: Sequence[ProviderResult]) -> dict[str, Provider]:
    active = (p for p in providers if isinstance(p, Provider))
    result: dict[str, Provider] = {}
    paths: dict[Path, Provider] = {}
    for provider in sorted(active, key=lambda p: (p.name, str(p.provider_manifest))):
        previous = result.get(provider.name) or paths.get(provider.provider_manifest)
        if previous is not None and previous != provider:
            raise CollisionError("provider.name", "conflicting provider bindings")
        result[provider.name] = provider
        paths[provider.provider_manifest] = provider
    return result


def _claim(
    owners: dict[tuple[str, str], str], kind: str, names: Collection[str], owner: str
) -> None:
    for name in sorted(names):
        key = (kind, name)
        if key in owners:
            raise CollisionError(kind, "multiple active owners for the same name")
        owners[key] = owner


def _claim_provider(
    owners: dict[tuple[str, str], str],
    provider: Provider,
    repos: Mapping[str, Repo],
    profiles: Mapping[str, Profile],
) -> None:
    _claim(owners, "repo", repos, provider.name)
    _claim(owners, "profile", profiles, provider.name)
    _claim(owners, "blobstore", provider.spec.blobstores, provider.name)


def build_catalog(
    base: Manifest, profiles: Mapping[str, Profile], providers: Sequence[ProviderResult]
) -> Catalog:
    active = _unique_providers(providers)
    owners: dict[tuple[str, str], str] = {}
    repos = {repo.name: repo for repo in base.repos}
    selected = dict(profiles)
    stores: dict[str, BlobStoreSpec] = {}
    for key, profile in selected.items():
        if validate_identifier(key, "profile.name") != profile.name:
            raise SchemaError("profile.name", "profile differs from its lookup name")
    _claim(owners, "repo", repos, "")
    _claim(owners, "profile", selected, "")
    for provider in active.values():
        inventory = _inventory(provider)
        additions = {repo.name: repo for repo in inventory.repos}
        new_profiles = _profiles(provider)
        _claim_provider(owners, provider, additions, new_profiles)
        repos.update(additions)
        selected.update(new_profiles)
        stores.update(provider.spec.blobstores)
    return Catalog(
        MappingProxyType(active),
        MappingProxyType(repos),
        MappingProxyType(selected),
        MappingProxyType(stores),
        MappingProxyType(owners),
        base.repos_root,
    )


def _adapter_available(store: BlobStoreSpec) -> bool:
    if not store.command or not store.cwd.is_dir():
        return False
    for path in store.local_files:
        if (
            not path.is_relative_to(store.cwd)
            or _canonical(path, "command") != path
            or not path.is_file()
        ):
            return False
    for token in store.command:
        if (
            token.startswith("./")
            and not resolve_contained_path(store.cwd, token[2:], "command").is_file()
        ):
            return False
    exe = store.command[0]
    if not exe or "\0" in exe:
        return False
    if os.path.dirname(exe):
        program = store.cwd / exe
        if not program.is_file() or not os.access(program, os.X_OK):
            return False
    elif shutil.which(exe) is None:
        return False
    return True


def _probe_blobstore(store: BlobStoreSpec, extra_args: Sequence[str]) -> None:
    remote = SubprocessBlobStore(
        store.command, cwd=store.cwd, extra_args=tuple(extra_args)
    )
    prefix = secrets.token_hex(32)
    payload = secrets.token_bytes(64)
    key = f"{prefix}/{hashlib.sha256(payload).hexdigest()}"
    with tempfile.TemporaryDirectory() as tmp:
        source, dest = Path(tmp) / "source", Path(tmp) / "download"

        def readback() -> None:
            remote.get(key, dest)
            with dest.open("rb") as stream:
                if stream.read(len(payload) + 1) != payload:
                    raise ConformanceError("get", "incorrect readback")

        for _ in range(2):
            source.write_bytes(payload)
            remote.put(key, source)
            readback()

        source.write_bytes(b"conflict")
        try:
            remote.put(key, source)
        except AdapterError as error:
            if error.category != "exit" or error.returncode <= 0:
                raise
        else:
            raise ConformanceError("put", "accepted conflicting bytes")
        readback()
        try:
            remote.get(f"{prefix}/{secrets.token_hex(32)}", dest)
        except AdapterError as error:
            if error.category != "exit" or error.returncode <= 0:
                raise
        else:
            raise ConformanceError("get", "accepted a missing key")


def verify_blobstore(
    store: BlobStoreSpec, *, probe: bool = False, extra_args: Sequence[str] = ()
) -> Verification:
    try:
        available = _adapter_available(store)
    except (OSError, ValueError):
        available = False
    adapter = (
        VerificationCheck("adapter", "pass")
        if available
        else VerificationCheck("adapter", "fail", "adapter_unavailable")
    )
    result = VerificationCheck("blobstore_probe", "skipped")
    if probe and available:
        try:
            _probe_blobstore(store, extra_args)
        except ConformanceError as exc:
            result = VerificationCheck("blobstore_probe", "fail", exc.code, exc.message)
        except (AdapterError, OSError, ValueError):
            result = VerificationCheck("blobstore_probe", "fail", "transfer_failed")
        else:
            result = VerificationCheck("blobstore_probe", "pass")
    return Verification(available and result.status != "fail", (adapter, result))


def verify_provider(
    provider: ProviderResult,
    *,
    catalog: Catalog,
    host_workers: Collection[str] = (),
    worker: OptionalText = None,
) -> Verification:
    """Recheck authorized resources and candidate ownership without running adapters."""
    if isinstance(provider, Delegated):
        return Verification(
            False, (VerificationCheck("provider", "fail", BoundaryDenied.code),)
        )
    checks: list[VerificationCheck] = []
    spec = provider.spec
    stage = "provider"
    try:
        path = _resource(provider, provider.provider_manifest, "provider_manifest")
        ref = ProviderRef(provider.name, provider.boundary, path)
        if validate_provider(_read_json(path, "provider_manifest"), ref=ref) != spec:
            raise ConformanceError("provider", "provider changed after loading")
        checks.append(VerificationCheck(stage, "pass"))
        stage = "manifest"
        inventory = _inventory(provider)
        checks.append(VerificationCheck(stage, "pass" if spec.manifest else "skipped"))
        stage = "profiles"
        profiles = _profiles(provider)
        additions = {r.name: r for r in inventory.repos}
        stage = "collisions"
        _unique_providers([*catalog.providers.values(), provider])
        owners = {k: v for k, v in catalog.owners.items() if v != provider.name}
        _claim_provider(owners, provider, additions, profiles)
        checks.append(VerificationCheck(stage, "pass"))
        stage = "profiles"
        repos = {
            k: v
            for k, v in catalog.repos.items()
            if catalog.owners["repo", k] != provider.name
        }
        repos.update(additions)
        root = catalog.repos_root or provider.root
        for profile in profiles.values():
            resolve_profile(profile, root=root, repos=repos)
        checks.append(
            VerificationCheck(stage, "pass" if spec.profiles_dir else "skipped")
        )
    except ProtocolError as exc:
        checks.append(VerificationCheck(stage, "fail", exc.code, exc.message))
    except OSError:
        checks.append(VerificationCheck(stage, "fail", "resource_unavailable"))

    eligible = frozenset(host_workers)
    if spec.authorized_workers is not None:
        eligible = eligible.intersection(spec.authorized_workers)
    if worker is None and not host_workers:
        checks.append(VerificationCheck("worker", "skipped"))
    elif (worker is None and eligible) or worker in eligible:
        checks.append(VerificationCheck("worker", "pass"))
    else:
        checks.append(VerificationCheck("worker", "fail", "worker_denied"))
    if not spec.blobstores or any(
        c.status == "fail" for c in checks if c.name == "provider"
    ):
        checks.append(VerificationCheck("adapter", "skipped"))
    else:
        for name, store in sorted(spec.blobstores.items()):
            adapter, _ = verify_blobstore(store).checks
            checks.append(
                VerificationCheck(f"adapter.{name}", adapter.status, adapter.code)
            )
    checks.append(VerificationCheck("blobstore_probe", "skipped"))
    return Verification(all(c.status != "fail" for c in checks), tuple(checks))
