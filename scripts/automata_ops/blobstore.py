from __future__ import annotations

import ctypes
import errno
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Protocol


class BlobStore(Protocol):
    def put(self, key: str, local_path: Path) -> None: ...

    def get(self, key: str, local_path: Path) -> None: ...


class LocalFilesystemBlobStore:
    """Atomic file copies under a caller-controlled filesystem root."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def _path(self, key: str) -> Path:
        path = self._root.joinpath(*_key_parts(key))
        if path.resolve() != path or any(
            part.is_symlink() for part in (path, *path.parents) if part != self._root
        ):
            raise ValueError("blob key traverses a symlink")
        return path

    def put(self, key: str, local_path: Path) -> None:
        _atomic_copy(local_path, self._path(key))

    def get(self, key: str, local_path: Path) -> None:
        _atomic_copy(self._path(key), local_path)


class SubprocessBlobStore:
    """Delegate single-file put/get operations to an automata.blobstore/v1 CLI."""

    def __init__(
        self,
        command: list[str] | tuple[str, ...],
        *,
        extra_args: list[str] | tuple[str, ...] = (),
        cwd: Path | None = None,
        timeout: int = 300,
    ) -> None:
        if not command or not all(isinstance(part, str) and part for part in command):
            raise ValueError("blobstore command must be a non-empty list of strings")
        self._command = tuple(command)
        self._extra_args = tuple(extra_args)
        self._cwd = cwd
        self._timeout = timeout

    def put(self, key: str, local_path: Path) -> None:
        _key_parts(key)
        if not local_path.is_file():
            raise FileNotFoundError(local_path)
        subprocess.run(
            [*self._command, "put", key, str(local_path), *self._extra_args],
            cwd=str(self._cwd) if self._cwd is not None else None,
            check=True,
            timeout=self._timeout,
        )

    def get(self, key: str, local_path: Path) -> None:
        _key_parts(key)
        local_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [*self._command, "get", key, str(local_path), *self._extra_args],
            cwd=str(self._cwd) if self._cwd is not None else None,
            check=True,
            timeout=self._timeout,
        )
        if not local_path.is_file():
            raise FileNotFoundError(local_path)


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


def _atomic_copy(source: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / "blob"
        with source.open("rb") as incoming, staged.open("wb") as outgoing:
            shutil.copyfileobj(incoming, outgoing)
            outgoing.flush()
            os.fsync(outgoing.fileno())
        os.replace(staged, dest)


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
