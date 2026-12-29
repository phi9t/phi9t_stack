from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from .blobstore import BlobStore, _key_parts, _publish_directory
from .workspace import _jj_binary

LAYOUT = ("repo", "build", "artifact", "state", "cache", "run", ".estate")


# Optional archive member; the v1 manifest and its content-addressed entries are unchanged.
_RECOLOCATE = Path(".jj/estate-colocate")
_MARKER = b"v1\n"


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
    if disk_budget_bytes is not None:
        peak, reserve = disk_budget_bytes
        if peak < 0 or reserve < 0:
            raise ValueError("disk budget peak and reserve bytes must be nonnegative")
        # Both staging and the published destination occupy this filesystem.
        # Point-in-time admission only: this is not a reservation or a quota.
        required = peak + reserve
        available = shutil.disk_usage(dest.parent).free
        if available < required:
            raise OSError(
                f"insufficient output-volume bytes: required={required} available={available}"
            )
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        root = Path(tmp) / "workspace"
        for name in LAYOUT:
            (root / name).mkdir(parents=True)
        links = []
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
                    else:
                        raise ValueError("unsupported archive member")
            if not (root / name).exists():
                raise ValueError("missing selection")
        # Install links last so extraction never traverses an archive link.
        for target, link in links:
            target.symlink_to(link)
        for checkout in (root / "repo").iterdir():
            if checkout.is_symlink():
                if private and (checkout / ".jj").exists():
                    raise ValueError("fork requires a standalone Jujutsu repository")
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
                    raise ValueError("fork requires a standalone Jujutsu repository")
                # Keep any unsnapshotted edits on the child, not in its captured parent.
                args = (
                    [_jj_binary(), "--ignore-working-copy", "new"]
                    if colocated
                    else [_jj_binary(), "new"]
                )
                subprocess.run(args, cwd=checkout, check=True)
        _publish_directory(root, dest)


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
