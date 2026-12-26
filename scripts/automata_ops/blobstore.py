from __future__ import annotations

import ctypes
import errno
import os
import shutil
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
