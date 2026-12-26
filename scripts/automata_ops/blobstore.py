from __future__ import annotations

import ctypes
import errno
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import BinaryIO, Protocol


class BlobStore(Protocol):
    def put(self, key: str, local_path: Path) -> None: ...

    def get(self, key: str, local_path: Path) -> None: ...


def _absolute_root(root: Path) -> Path:
    """Expand the fixed macOS temporary-directory aliases without resolving user paths."""
    root = root.absolute()
    if sys.platform == "darwin" and root.parts[1:2] in (("var",), ("tmp",)):
        return Path("/private").joinpath(*root.parts[1:])
    return root


@contextmanager
def _store_directory(path: Path, *, create: bool) -> Generator[int, None, None]:
    """Pin each directory, including any configured prefix, without following links."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError("unsafe blob directory") from None
                raise
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _open_blob(directory: int, name: str) -> int:
    try:
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError("blob key traverses a symlink") from None
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("expected a regular blob")
    return fd


def _publish_blob(directory: int, staged: str, name: str, stream: BinaryIO) -> None:
    try:
        os.link(
            staged,
            name,
            src_dir_fd=directory,
            dst_dir_fd=directory,
            follow_symlinks=False,
        )
        return
    except FileExistsError:
        pass
    stream.seek(0)
    with os.fdopen(_open_blob(directory, name), "rb") as saved:
        while True:
            block = stream.read(1 << 20)
            if block != saved.read(1 << 20):
                raise ValueError("conflicting bytes for immutable key")
            if not block:
                return


class LocalFilesystemBlobStore:
    """Publish immutable files under a caller-controlled filesystem root."""

    def __init__(self, root: Path) -> None:
        self._root = _absolute_root(root)
        if ".." in self._root.parts:
            raise ValueError("unsafe blob root")

    def put(self, key: str, local_path: Path) -> None:
        path = self._root.joinpath(*_key_parts(key))
        with (
            local_path.open("rb") as source,
            _store_directory(path.parent, create=True) as directory,
        ):
            name = ".put-" + secrets.token_hex(16)
            fd = os.open(
                name, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory
            )
            try:
                with os.fdopen(fd, "w+b") as staged:
                    shutil.copyfileobj(source, staged)
                    staged.flush()
                    os.fsync(staged.fileno())
                    _publish_blob(directory, name, path.name, staged)
            finally:
                os.unlink(name, dir_fd=directory)

    def get(self, key: str, local_path: Path) -> None:
        path = self._root.joinpath(*_key_parts(key))
        with (
            _store_directory(path.parent, create=False) as directory,
            os.fdopen(_open_blob(directory, path.name), "rb") as source,
            _download_target(local_path) as staged,
            staged.open("xb") as outgoing,
        ):
            shutil.copyfileobj(source, outgoing)


class AdapterError(subprocess.CalledProcessError):
    """A transport failure with no child arguments or output attached."""

    def __init__(self, operation: str, category: str, returncode: int) -> None:
        super().__init__(returncode, operation)
        self.operation = operation
        self.category = category

    def __str__(self) -> str:
        return (
            f"{self.operation} failed ({self.category}, returncode={self.returncode})"
        )


@contextmanager
def _download_target(destination: Path) -> Generator[Path, None, None]:
    if destination.is_symlink():
        raise ValueError("symlink download destination")
    destination.parent.mkdir(parents=True, exist_ok=True)
    parent = destination.parent.resolve(strict=True)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        staged = Path(tmp) / "blob"
        yield staged
        try:
            info = staged.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise AdapterError("get", "output", 0)
            fd = os.open(staged, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                if not os.path.samestat(info, os.fstat(fd)):
                    raise AdapterError("get", "output", 0)
                os.fsync(fd)
                if not os.path.samestat(info, staged.lstat()):
                    raise AdapterError("get", "output", 0)
            finally:
                os.close(fd)
        except OSError:
            raise AdapterError("get", "output", 0) from None
        target = parent / destination.name
        if target.is_symlink():
            raise ValueError("symlink download destination")
        os.replace(staged, target)


class SubprocessBlobStore:
    """Delegate single-file put/get operations to an automata.blobstore/v1 CLI."""

    def __init__(
        self,
        command: list[str] | tuple[str, ...],
        *,
        extra_args: list[str] | tuple[str, ...] = (),
        cwd: Path | None = None,
        timeout: float = 300,
    ) -> None:
        if (
            not isinstance(command, (list, tuple))
            or not command
            or not all(
                isinstance(part, str) and part and "\0" not in part for part in command
            )
        ):
            raise ValueError("blobstore command must be a non-empty list of strings")
        self._command = tuple(command)
        self._extra_args = tuple(extra_args)
        self._cwd = cwd
        self._timeout = timeout

    def _invoke(self, operation: str, key: str, path: Path) -> None:
        try:
            subprocess.run(
                [*self._command, operation, key, str(path), *self._extra_args],
                cwd=str(self._cwd) if self._cwd is not None else None,
                timeout=self._timeout,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                check=True,
            )
        except subprocess.CalledProcessError as error:
            failure = AdapterError(operation, "exit", error.returncode)
        except subprocess.TimeoutExpired:
            failure = AdapterError(operation, "timeout", -1)
        except (OSError, ValueError):
            failure = AdapterError(operation, "launch", -1)
        else:
            return
        raise failure

    def put(self, key: str, local_path: Path) -> None:
        _subprocess_key_parts(key)
        try:
            source = local_path.resolve(strict=True)
        except (OSError, RuntimeError):
            raise FileNotFoundError("expected a regular upload source") from None
        if not source.is_file():
            raise FileNotFoundError("expected a regular upload source")
        self._invoke("put", key, source)

    def get(self, key: str, local_path: Path) -> None:
        _subprocess_key_parts(key)
        with _download_target(local_path) as staged:
            self._invoke("get", key, staged)


def _subprocess_key_parts(key: str) -> list[str]:
    parts = _key_parts(key)
    if any(part.startswith("-") for part in parts):
        raise ValueError("option-like blob key")
    return parts


def _key_parts(key: str) -> list[str]:
    parts = key.split("/")
    if (
        "\\" in key
        or "\0" in key
        or PureWindowsPath(key).drive
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError("expected a strict relative key")
    return parts


def _publish_directory(staged: Path, dest: Path) -> None:
    """Atomically publish a complete directory without replacing even an empty one."""
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(staged), os.fsencode(dest)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(src, dst, ctypes.c_uint(0x4))  # RENAME_EXCL
    elif sys.platform == "linux" and hasattr(libc, "renameat2"):
        at_fdcwd = -100
        result = libc.renameat2(
            at_fdcwd, src, at_fdcwd, dst, ctypes.c_uint(1)
        )  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "exclusive directory publication is unavailable")
    if result != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), dest)
