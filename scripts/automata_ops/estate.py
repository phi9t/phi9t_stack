from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any

from .blobstore import BlobStore, _absolute_root, _key_parts, _publish_directory

LAYOUT = ("repo", "build", "artifact", "state", "cache", "run", ".estate")

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")

# Optional archive member; the v1 manifest and its content-addressed entries are unchanged.
_RECOLOCATE = Path(".jj/estate-colocate")
_MARKER = b"v1\n"

_HEADROOM_LOCKS_GUARD = threading.Lock()
_HEADROOM_LOCKS: dict[str, threading.Lock] = {}


def read_profile(profile: dict[str, Any] | Path) -> dict[str, Any]:
    spec = (
        json.loads(profile.read_text(encoding="utf-8"))
        if isinstance(profile, Path)
        else profile
    )
    if (
        not isinstance(spec, dict)
        or set(spec) - {"schema", "name", "title", "repositories"}
        or ("schema" in spec and spec["schema"] != "automata.profile/v1")
    ):
        raise ValueError("invalid workspace profile")
    name = spec.get("name")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("invalid workspace name")
    repos = spec.get("repositories")
    if (
        not isinstance(repos, list)
        or not repos
        or not isinstance(spec.get("title", name), str)
    ):
        raise ValueError("expected named workspace with repositories")
    seen: set[str] = set()
    for row in repos:
        if not isinstance(row, dict) or set(row) - {"path", "label", "branch"}:
            raise ValueError("invalid repository entry")
        directory = row.get("path")
        if not isinstance(directory, str) or not all(
            isinstance(value, str) and value.strip() for value in row.values()
        ):
            raise ValueError("invalid repository entry")
        path = Path(directory)
        basename = path.name if path.is_absolute() else directory
        if (
            not _NAME.fullmatch(basename)
            or ".." in path.parts
            or "\\" in directory
            or "\0" in directory
            or directory in seen
        ):
            raise ValueError("expected a unique checkout name or absolute path")
        seen.add(directory)
    return spec


def _jj_binary() -> str:
    return shutil.which("jj") or str(Path.home() / ".local" / "bin" / "jj")


def _probe(repo: Path, *args: str) -> str | None:
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    proc = subprocess.run(
        args, cwd=repo, text=True, capture_output=True, env=env, timeout=30
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def checkout_folders(
    checkouts: list[tuple[str, Path]], *, relative_to: Path | None = None
) -> list[dict[str, str]]:
    """Resolve exact Git roots and reject duplicate aliases."""
    seen: set[Path] = set()
    folders = []
    for name, path in checkouts:
        checkout = path.resolve(strict=True)
        top = _probe(checkout, "git", "rev-parse", "--show-toplevel")
        if not top or Path(top).resolve() != checkout:
            raise ValueError("workspace folders must be exact Git checkout roots")
        if checkout in seen:
            raise ValueError("checkout used by more than one workspace folder")
        seen.add(checkout)
        value = (
            os.path.relpath(checkout, relative_to)
            if relative_to is not None
            else str(checkout)
        )
        folders.append({"name": name, "path": value})
    return folders


def _on_branch(repo: Path, branch: str) -> bool:
    if (repo / ".jj").is_dir():
        bookmark = f"bookmarks(exact:{json.dumps(branch, ensure_ascii=False)})"
        return (
            _probe(
                repo,
                _jj_binary(),
                "--ignore-working-copy",
                "log",
                "--no-graph",
                "-r",
                bookmark,
                "-T",
                r'if(self.contained_in("@ | parents(@)"), "yes", "no") ++ "\n"',
            )
            == "yes"
        )
    return (
        _probe(repo, "git", "symbolic-ref", "--quiet", "HEAD") == f"refs/heads/{branch}"
    )


def _fsync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def hydrate(
    checkout_root: Path,
    output: Path,
    *,
    profile: dict[str, Any] | Path,
    example_source: Path | None = None,
    output_name: str | None = None,
    publish_fn: Callable[[Path, Path], None] = _publish_directory,
) -> Path:
    """Publish a new directory; the explicit profile name supplies the filename if omitted."""
    for parent in reversed(_absolute_root(output).parents):
        if parent.is_symlink():
            raise ValueError("workspace output traverses a symlink")
        if parent.name == ".." and not parent.exists():
            raise ValueError("workspace output backtracks through a missing directory")
    if output.is_symlink() or output.exists():
        raise FileExistsError(output)
    spec = read_profile(profile)
    name = (
        spec["name"]
        if output_name is None
        else output_name.removesuffix(".code-workspace")
    )
    if not _NAME.fullmatch(name):
        raise ValueError("invalid output name")
    base = checkout_root.resolve(strict=True)
    checkouts = []
    for row in spec["repositories"]:
        repo = (base / row["path"]).resolve(strict=True)
        if repo.parent != base:
            raise ValueError("checkout outside profile root")
        checkouts.append((row.get("label", repo.name), repo))
    folders = checkout_folders(checkouts)
    for row, (_, repo) in zip(spec["repositories"], checkouts):
        if "branch" in row and not _on_branch(repo, row["branch"]):
            raise ValueError(
                "checkout must already be on branch or local bookmark requested by profile"
            )
    if example_source is not None:
        example_source = example_source.resolve(strict=True)
        if output.parent.resolve().is_relative_to(example_source):
            raise ValueError("output must not be staged inside example source")
        verify_examples(example_source)
    excludes = {
        "**/.worktrees/**": True,
        "**/bazel-*/**": True,
        "**/__pycache__/**": True,
    }
    document = {
        "folders": folders,
        "settings": {
            "window.title": spec.get("title", spec["name"])
            + " · ${activeEditorShort}${separator}${appName}",
            "search.exclude": excludes,
            "files.watcherExclude": excludes,
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".workspace-hydrate-", dir=output.parent
    ) as temporary:
        stage = Path(temporary) / "publish"
        stage.mkdir()
        workspace_file = stage / f"{name}.code-workspace"
        with workspace_file.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps(document, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if example_source is not None:
            examples = stage / "examples"
            shutil.copytree(example_source, examples, symlinks=True)
            verify_examples(examples)
        _fsync_dir(stage)
        publish_fn(stage, output)
        _fsync_dir(output.parent)
    return output / workspace_file.name


def verify_examples(examples: Path) -> None:
    if not examples.is_dir():
        raise ValueError("missing examples directory")
    for path in examples.rglob("*"):
        mode = path.lstat().st_mode
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            raise ValueError("examples must contain only regular files and directories")
    catalog = json.loads((examples / "catalog.json").read_text(encoding="utf-8"))
    if not isinstance(catalog, dict) or not isinstance(catalog.get("examples"), list):
        raise ValueError("invalid examples catalog schema")
    seen: set[str] = set()
    for entry in catalog["examples"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise ValueError("invalid example catalog entry")
        identifier, digest = entry["id"], entry.get("task_sha256")
        if (
            identifier in seen
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
        ):
            raise ValueError("invalid example catalog entry")
        seen.add(identifier)
        task = examples.joinpath(*_key_parts(identifier), "task.yaml")
        if not task.resolve().is_relative_to(examples.resolve()):
            raise ValueError("example escapes example source")
        if hashlib.sha256(task.read_bytes()).hexdigest() != digest.lower():
            raise ValueError("example differs from reviewed source")


def _thread_lock_for(lock_path: Path) -> threading.Lock:
    key = str(lock_path.resolve())
    with _HEADROOM_LOCKS_GUARD:
        lock = _HEADROOM_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _HEADROOM_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def _headroom_lock(lock_path: Path) -> Generator[None, None, None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    thread_lock = _thread_lock_for(lock_path)
    with thread_lock:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_headroom_ledger(ledger_path: Path) -> list[dict[str, Any]]:
    try:
        raw = ledger_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"corrupt headroom ledger {ledger_path}") from exc
    if not isinstance(data, list):
        raise ValueError(f"corrupt headroom ledger {ledger_path}")
    for entry in data:
        if not isinstance(entry, dict):
            raise ValueError(f"corrupt headroom ledger {ledger_path}")
        peak = entry.get("peak")
        written = entry.get("written", 0)
        if (
            not isinstance(entry.get("id"), str)
            or isinstance(peak, bool)
            or not isinstance(peak, int)
            or peak < 0
            or isinstance(written, bool)
            or not isinstance(written, int)
            or written < 0
        ):
            raise ValueError(f"corrupt headroom ledger {ledger_path}")
    return data


def _write_headroom_ledger(
    ledger_path: Path, entries: list[dict[str, Any]], *, fsync_dir: bool = True
) -> None:
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(entries, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{ledger_path.name}.", dir=ledger_path.parent
    )
    tmp_path = Path(tmp_name)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, ledger_path)
        replaced = True
        if fsync_dir:
            _fsync_dir(ledger_path.parent)
    except BaseException:
        if not replaced:
            tmp_path.unlink(missing_ok=True)
        raise


def _validate_disk_budget(disk_budget_bytes: tuple[int, int]) -> tuple[int, int]:
    peak, reserve = disk_budget_bytes
    if (
        isinstance(peak, bool)
        or isinstance(reserve, bool)
        or not isinstance(peak, int)
        or not isinstance(reserve, int)
        or peak < 0
        or reserve < 0
    ):
        raise ValueError("disk budget peak and reserve bytes must be nonnegative ints")
    return peak, reserve


def _reserve_headroom(
    store: Path, output_parent: Path, disk_budget_bytes: tuple[int, int]
) -> tuple[Path, Path, str]:
    peak, reserve = _validate_disk_budget(disk_budget_bytes)
    dev = os.stat(output_parent).st_dev
    store.mkdir(parents=True, exist_ok=True)
    lock_path = store / f".headroom-dev-{dev}.lock"
    ledger_path = store / f".headroom-dev-{dev}.json"
    with _headroom_lock(lock_path):
        active = _read_headroom_ledger(ledger_path)
        unspent = sum(max(0, r["peak"] - r.get("written", 0)) for r in active)
        available = shutil.disk_usage(output_parent).free
        required = peak + reserve
        if available - unspent < required:
            if unspent == 0:
                raise OSError(
                    f"insufficient output-volume bytes: required={required} available={available}"
                )
            raise OSError(
                f"insufficient output-volume bytes: required={required} unspent={unspent} available={available}"
            )
        prior = list(active)
        res_id = uuid.uuid4().hex
        active.append(
            {
                "id": res_id,
                "peak": peak,
                "written": 0,
                "created_at": time.time(),
            }
        )
        _write_headroom_ledger(ledger_path, active, fsync_dir=False)
        try:
            _fsync_dir(ledger_path.parent)
        except BaseException:
            try:
                _write_headroom_ledger(ledger_path, prior, fsync_dir=False)
                _fsync_dir(ledger_path.parent)
            except BaseException:
                pass
            raise
    return lock_path, ledger_path, res_id


def _advance_headroom_written(
    lock_path: Path, ledger_path: Path, res_id: str, written_bytes: int
) -> None:
    if written_bytes <= 0:
        return
    with _headroom_lock(lock_path):
        active = _read_headroom_ledger(ledger_path)
        updated = False
        for entry in active:
            if entry.get("id") == res_id:
                new_written = min(
                    entry["peak"], max(entry.get("written", 0), written_bytes)
                )
                if new_written != entry.get("written", 0):
                    entry["written"] = new_written
                    updated = True
                break
        if updated:
            _write_headroom_ledger(ledger_path, active)


def _release_headroom(lock_path: Path, ledger_path: Path, res_id: str) -> None:
    with _headroom_lock(lock_path):
        active = _read_headroom_ledger(ledger_path)
        remaining = [entry for entry in active if entry.get("id") != res_id]
        if len(remaining) != len(active):
            _write_headroom_ledger(ledger_path, remaining)


def _raw_git(path: Path) -> bool:
    return any(part.casefold() == ".git" for part in path.parts)


def _checked(name: str) -> Path:
    path = Path(*_key_parts(name))
    if (
        str(path) != name
        or _raw_git(path)
        or len(path.parts) < 2
        or path.parts[0] not in ("repo", "artifact", "state", ".estate")
    ):
        raise ValueError(f"invalid estate selection {name}")
    return path


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _verify(path: Path, key: str) -> None:
    if _sha(path) != key:
        raise ValueError(f"digest mismatch for {path.name}")


def _digest(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("expected SHA-256")
    return value


def read_index(store: Path, key: str) -> dict[str, str]:
    file = store / _digest(key)
    _verify(file, key)
    data = json.loads(file.read_bytes())
    if not isinstance(data, dict) or data.get("schema") != "estate/v1":
        raise ValueError("invalid estate manifest")
    entries = data.get("entries")
    if not isinstance(entries, dict) or not entries:
        raise ValueError("invalid estate manifest entries")
    for name, obj in entries.items():
        path = _checked(name)
        if any(parent.as_posix() in entries for parent in path.parents):
            raise ValueError("overlapping selections")
        _digest(obj)
    return entries


def _install(file: Path, directory: Path) -> str:
    key = _sha(file)
    try:
        os.link(file, directory / key)
    except FileExistsError:
        _verify(directory / key, key)
    return key


def _validate_link(selection: Path, path: Path, link: str) -> None:
    if (
        selection.parts[0] != "repo"
        or not link
        or "\\" in link
        or Path(link).is_absolute()
        or _raw_git(Path(link))
    ):
        raise ValueError("only relative source links are supported")
    current = path.parent
    for component in Path(link).parts:
        current = current.parent if component == ".." else current / component
        if not current.is_relative_to(selection):
            raise ValueError("link escapes repository")


def _standalone_jj(checkout: Path) -> bool:
    metadata = checkout / ".jj"
    return (
        not checkout.is_symlink()
        and metadata.is_dir()
        and not metadata.is_symlink()
        and (metadata / "repo").is_dir()
        and not (metadata / "repo").is_symlink()
    )


def _portable_source(source: Path, selection: Path, copy: Path) -> Path:
    git = source / ".git"
    if not git.exists() and not git.is_symlink():
        if (
            selection.parts[0] == "repo"
            and len(selection.parts) == 2
            and not (source / ".jj").is_symlink()
            and os.path.lexists(source / _RECOLOCATE)
        ):
            raise ValueError("reserved estate colocation marker in source")
        return source
    if (
        selection.parts[0] != "repo"
        or len(selection.parts) != 2
        or not git.is_dir()
        or git.is_symlink()
        or not _standalone_jj(source)
    ):
        raise ValueError("use a standalone Jujutsu checkout, not linked Git metadata")
    worktrees = git / "worktrees"
    if worktrees.is_symlink() or (
        worktrees.exists() and (not worktrees.is_dir() or any(worktrees.iterdir()))
    ):
        raise ValueError(
            "use a standalone Jujutsu checkout without linked Git worktrees"
        )
    target = source / ".jj/repo/store/git_target"
    if (
        any(
            path.is_symlink()
            for meta in (git, source / ".jj")
            for path in meta.rglob("*")
        )
        or any(
            os.path.lexists(git / p)
            for p in ("commondir", "gitdir", "objects/info/alternates")
        )
        or not target.is_file()
        or target.read_bytes() != b"../../../.git"
        or os.path.lexists(source / _RECOLOCATE)
    ):
        raise ValueError("use a standalone Jujutsu checkout with local Git metadata")
    shutil.copytree(source, copy, symlinks=True)
    subprocess.run(
        [_jj_binary(), "--ignore-working-copy", "git", "colocation", "disable"],
        cwd=copy,
        check=True,
        stdout=subprocess.DEVNULL,
    )
    (copy / _RECOLOCATE).write_bytes(_MARKER)
    return copy


def snapshot(root: Path, store: Path, paths: list[str]) -> str:
    """Capture explicit selections from a quiescent, trusted estate."""
    root = root.resolve(strict=True)
    if not paths or len(set(paths)) != len(paths):
        raise ValueError("unique explicit selections required")
    store = store.resolve()
    for name in paths:
        selection = _checked(name)
        source = root / selection
        if source.resolve(strict=True) != source or store.is_relative_to(source):
            raise ValueError("unsafe snapshot source")
    objects = store / "objects"
    objects.mkdir(parents=True, exist_ok=True)
    entries = {}
    with tempfile.TemporaryDirectory(dir=store) as stage:
        blob = Path(stage) / "part"
        for name in sorted(paths):
            selection = _checked(name)
            source = root / selection
            if any(parent.as_posix() in entries for parent in Path(name).parents):
                raise ValueError("overlapping selections")
            payload = _portable_source(source, selection, Path(stage) / "checkout")
            with tarfile.open(blob, "w", dereference=False) as archive:
                for path in [payload, *sorted(payload.rglob("*"))]:
                    member = selection / path.relative_to(payload)
                    if _raw_git(member):
                        raise ValueError(
                            "use a standalone Jujutsu checkout without raw .git"
                        )
                    if path.is_symlink():
                        _validate_link(selection, member, os.readlink(path))
                    elif not (path.is_file() or path.is_dir()):
                        raise ValueError(f"unsupported file type: {path}")
                    info = archive.gettarinfo(str(path), str(member))
                    if not (info.isfile() or info.isdir() or info.issym()):
                        raise ValueError("hard links are unsupported")
                    info.uid = info.gid = info.mtime = 0
                    info.mode &= 0o777
                    info.uname = info.gname = ""
                    if info.isfile():
                        with path.open("rb") as stream:
                            archive.addfile(info, stream)
                    else:
                        archive.addfile(info)
            if payload != source:
                shutil.rmtree(payload)
            entries[name] = _install(blob, objects)
            blob.unlink()
        blob.write_text(
            json.dumps({"schema": "estate/v1", "entries": entries}, sort_keys=True)
        )
        return _install(blob, store)


def fork(
    store: Path,
    key: str,
    dest: Path,
    *,
    disk_budget_bytes: tuple[int, int] | None = None,
) -> None:
    """Materialize private source trees from a trusted snapshot, without its state or artifacts."""
    entries = {k: v for k, v in read_index(store, key).items() if k.startswith("repo/")}
    if not entries:
        raise ValueError("snapshot contains no repositories")
    _restore(store, entries, dest, private=True, disk_budget_bytes=disk_budget_bytes)


def resume(
    store: Path,
    key: str,
    dest: Path,
    *,
    disk_budget_bytes: tuple[int, int] | None = None,
) -> None:
    """Restore all selections from a trusted snapshot without advancing revisions."""
    _restore(store, read_index(store, key), dest, disk_budget_bytes=disk_budget_bytes)


def _restore(
    store: Path,
    entries: dict[str, str],
    dest: Path,
    *,
    private: bool = False,
    disk_budget_bytes: tuple[int, int] | None = None,
) -> None:
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(dest)
    reservation: tuple[Path, Path, str] | None = None
    if disk_budget_bytes is not None:
        reservation = _reserve_headroom(store, dest.parent, disk_budget_bytes)
    try:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            root = Path(tmp) / "workspace"
            for name in LAYOUT:
                (root / name).mkdir(parents=True)
            links = []
            extracted_bytes = 0
            for name, obj in entries.items():
                blob = store / "objects" / obj
                _verify(blob, obj)
                with tarfile.open(blob, "r:") as archive:
                    for info in archive:
                        path = _checked(info.name)
                        if not path.is_relative_to(name):
                            raise ValueError("member outside selection")
                        target = root / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        if info.issym():
                            _validate_link(Path(name), path, info.linkname)
                            links.append((target, info.linkname))
                        elif info.isdir():
                            target.mkdir()
                        elif info.isfile():
                            stream = archive.extractfile(info)
                            if stream is None:
                                raise ValueError("missing archive payload")
                            with stream, target.open("xb") as output:
                                shutil.copyfileobj(stream, output)
                            target.chmod(info.mode & 0o777)
                            extracted_bytes += info.size
                        else:
                            raise ValueError("unsupported archive member")
                if not (root / name).exists():
                    raise ValueError("missing selection")
                if reservation is not None and extracted_bytes > 0:
                    _advance_headroom_written(*reservation, extracted_bytes)
            # Install links last so extraction never traverses an archive link.
            for target, link in links:
                target.symlink_to(link)
            for checkout in (root / "repo").iterdir():
                if checkout.is_symlink():
                    if private and (checkout / ".jj").exists():
                        raise ValueError(
                            "fork requires a standalone Jujutsu repository"
                        )
                    continue
                metadata = checkout / ".jj"
                # Archive symlinks must not redirect marker lookup or JJ metadata.
                marker = checkout / _RECOLOCATE
                colocated = not metadata.is_symlink() and os.path.lexists(marker)
                if colocated:
                    if (
                        not _standalone_jj(checkout)
                        or marker.is_symlink()
                        or not marker.is_file()
                        or marker.read_bytes() != _MARKER
                        or any(p.is_symlink() for p in metadata.rglob("*"))
                    ):
                        raise ValueError(
                            "invalid estate colocation marker or Jujutsu metadata"
                        )
                    store_dir = metadata / "repo/store"
                    target = store_dir / "git_target"
                    if (
                        not target.is_file()
                        or target.read_bytes() != b"git"
                        or not (store_dir / "git").is_dir()
                    ):
                        raise ValueError("colocation requires an embedded Git store")
                    subprocess.run(
                        [
                            _jj_binary(),
                            "--ignore-working-copy",
                            "git",
                            "colocation",
                            "enable",
                        ],
                        cwd=checkout,
                        check=True,
                    )
                    marker.unlink()
                if private and (metadata.exists() or metadata.is_symlink()):
                    if not _standalone_jj(checkout):
                        raise ValueError(
                            "fork requires a standalone Jujutsu repository"
                        )
                    # Keep any unsnapshotted edits on the child, not in its captured parent.
                    args = (
                        [_jj_binary(), "--ignore-working-copy", "new"]
                        if colocated
                        else [_jj_binary(), "new"]
                    )
                    subprocess.run(args, cwd=checkout, check=True)
            _publish_directory(root, dest)
    finally:
        if reservation is not None:
            _release_headroom(*reservation)


def _put_verified(remote: BlobStore, key: str, source: Path, digest: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        readback = Path(tmp) / source.name
        remote.put(key, source)
        remote.get(key, readback)
        _verify(readback, digest)


def push(store: Path, key: str, remote: BlobStore) -> None:
    """Read back each upload and publish the manifest only after all objects verify."""
    objects = sorted(set(read_index(store, key).values()))
    for obj in objects:
        _verify(store / "objects" / obj, obj)
    for obj in objects:
        _put_verified(remote, f"{key}/{obj}", store / "objects" / obj, obj)
    _put_verified(remote, f"{key}/manifest", store / key, key)


def pull(store: Path, key: str, remote: BlobStore) -> None:
    """Verify a pinned generation in staging and publish it to a fresh local store."""
    _digest(key)
    if store.exists() or store.is_symlink():
        raise FileExistsError(store)
    store.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=store.parent) as tmp:
        stage = Path(tmp) / "download"
        (stage / "objects").mkdir(parents=True)
        remote.get(f"{key}/manifest", stage / key)
        for obj in sorted(set(read_index(stage, key).values())):
            blob = stage / "objects" / obj
            remote.get(f"{key}/{obj}", blob)
            _verify(blob, obj)
        _publish_directory(stage, store)
