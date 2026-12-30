"""Compatibility facade re-exporting workspace assembly from automata_ops.estate."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import estate
from .blobstore import _publish_directory
from .estate import (
    _NAME,
    _fsync_dir,
    _jj_binary,
    _on_branch,
    _probe,
    checkout_folders,
    read_profile,
    verify_examples,
)


def hydrate(
    checkout_root: Path,
    output: Path,
    *,
    profile: dict[str, Any] | Path,
    example_source: Path | None = None,
    output_name: str | None = None,
) -> Path:
    return estate.hydrate(
        checkout_root,
        output,
        profile=profile,
        example_source=example_source,
        output_name=output_name,
        publish_fn=_publish_directory,
    )


__all__ = [
    "_NAME",
    "_fsync_dir",
    "_jj_binary",
    "_on_branch",
    "_probe",
    "_publish_directory",
    "checkout_folders",
    "hydrate",
    "read_profile",
    "verify_examples",
]
