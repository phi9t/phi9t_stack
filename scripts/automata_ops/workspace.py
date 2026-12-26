from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .blobstore import _absolute_root, _key_parts, _publish_directory

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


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
        _publish_directory(stage, output)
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
