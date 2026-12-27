from __future__ import annotations

import fcntl
import os
import re
import shutil
import subprocess
from pathlib import Path

_OID = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _jj(repo: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> str:
    exe = shutil.which("jj") or "jj"
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=8",
    )
    try:
        result = subprocess.run(
            [exe, "--no-pager", "-R", str(repo), *args],
            text=True,
            errors="replace",
            capture_output=True,
            timeout=30,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(f"jj {args[0]} could not complete") from None
    if result.returncode not in allowed:
        raise ValueError(f"jj {args[0]} failed (exit {result.returncode})")
    return result.stdout.strip()


def _is_colocated_jj(repo: Path) -> bool:
    return (repo / ".jj").is_dir() and not (repo / ".jj").is_symlink()


def _git(repo: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> str:
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("GIT_")
    }
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=8",
    )
    try:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-C", str(repo), *args],
            text=True,
            errors="replace",
            capture_output=True,
            timeout=30,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(f"git {args[0]} could not complete") from None
    if result.returncode not in allowed:
        raise ValueError(f"git {args[0]} failed (exit {result.returncode})")
    return result.stdout.strip()


def _tip(rows: str, ref: str) -> str:
    matches = [
        fields[0]
        for line in rows.splitlines()
        if len(fields := line.split()) == 2 and fields[1] == ref
    ]
    if len(matches) != 1 or not _OID.fullmatch(matches[0]):
        raise ValueError("Expected exactly one full commit ID for the canonical ref")
    return matches[0]


def _check_remote(repo: Path, expected_url: str) -> None:
    if _git(repo, "remote", "get-url", "--all", "origin") != expected_url:
        raise ValueError(
            "Origin does not match the explicitly configured canonical URL"
        )


def _authority(
    repo: Path, branch: str, bundle: Path | None, revision: str | None
) -> tuple[str, str]:
    ref = "refs/heads/" + branch
    if bundle is not None:
        tip = _tip(_git(repo, "bundle", "list-heads", str(bundle), ref), ref)
        if tip != revision:
            raise ValueError(
                "Bundle ref does not match the expected authority revision"
            )
        return tip, "provided-revision"
    return _tip(_git(repo, "ls-remote", "--refs", "origin", ref), ref), "live-remote"


def _observe(
    repo: Path, branch: str, tip: str, authority: str
) -> dict[str, str | int | None]:
    head = _git(repo, "rev-parse", "HEAD")
    actual = _git(repo, "symbolic-ref", "--quiet", "HEAD", allowed=(0, 1)).removeprefix(
        "refs/heads/"
    )
    colocated_jj = _is_colocated_jj(repo)
    if colocated_jj and not actual:
        bm_rev = _git(
            repo,
            "rev-parse",
            "--verify",
            "--quiet",
            "refs/heads/" + branch,
            allowed=(0, 1),
        )
        if bm_rev == head:
            actual = branch
    result = {
        "schema": 1,
        "checkout": str(repo),
        "branch": actual or None,
        "mainline": branch,
        "head": head,
        "tip": tip,
        "authority": authority,
    }
    if not (repo / ".git").is_dir() or (repo / ".git").is_symlink():
        return {**result, "state": "linked-worktree"}
    if actual != branch:
        return {**result, "state": "non-mainline"}
    git_dir = repo / ".git"
    if any(
        os.path.lexists(git_dir / marker)
        for marker in (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
            "BISECT_START",
        )
    ):
        return {**result, "state": "operation-in-progress"}
    if colocated_jj:
        jj_status = _jj(repo, "status")
        if "The working copy has no changes." not in jj_status:
            return {**result, "state": "dirty"}
        empty = _jj(
            repo, "log", "-r", "@", "--no-graph", "-T", 'if(empty, "EMPTY", "NONEMPTY")'
        )
        if empty != "EMPTY":
            return {**result, "state": "dirty"}
    elif _git(
        repo,
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        "--ignore-submodules=none",
    ):
        return {**result, "state": "dirty"}
    if head == tip:
        return {**result, "state": "current", "ahead": 0, "behind": 0}
    try:
        ahead, behind = map(
            int,
            _git(
                repo, "rev-list", "--left-right", "--count", f"{head}...{tip}"
            ).split(),
        )
    except ValueError:
        return {**result, "state": "unknown-ancestry"}
    state = "diverged" if ahead and behind else "ahead" if ahead else "behind"
    return {**result, "state": state, "ahead": ahead, "behind": behind}


def reconcile(
    checkout: Path,
    expected_url: str | None = None,
    *,
    branch: str,
    bundle: Path | None = None,
    revision: str | None = None,
    apply: bool = False,
) -> dict[str, str | int | None]:
    """Never reset, clean, switch branches, publish, or replace an installed runtime.

    Apply is only for an operator-confirmed idle source checkout. The cooperative
    landing lock serializes this operation with other cooperating maintainers.
    """
    repo = checkout.resolve(strict=True)
    if Path(_git(repo, "rev-parse", "--show-toplevel")).resolve() != repo:
        raise ValueError("Supply an exact repository root")
    if not branch or "\0" in branch:
        raise ValueError("An explicit mainline branch is required")
    _git(repo, "check-ref-format", "refs/heads/" + branch)
    if bundle is None:
        if (
            not expected_url
            or any(char in expected_url for char in "\r\n")
            or revision is not None
        ):
            raise ValueError(
                "Remote mode requires an explicit origin URL without a bundle revision"
            )
    elif revision is None or not _OID.fullmatch(revision):
        raise ValueError("Bundle mode requires an exact full revision")
    if expected_url is not None:
        _check_remote(repo, expected_url)
    bundle = bundle.resolve(strict=True) if bundle is not None else None
    tip, authority = _authority(repo, branch, bundle, revision)
    observed = _observe(repo, branch, tip, authority)
    if not apply or observed["state"] not in {"behind", "unknown-ancestry"}:
        return observed
    with os.fdopen(
        os.open(
            repo / ".git" / "phi9t-land.lock",
            os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW,
            0o600,
        ),
        "wb",
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Mainline reconciliation lock is held") from None
        if expected_url is not None:
            _check_remote(repo, expected_url)
        before = _observe(repo, branch, tip, authority)
        if before["state"] not in {"behind", "unknown-ancestry"}:
            return before
        ref = "refs/heads/" + branch
        if _is_colocated_jj(repo):
            if bundle is not None:
                raise ValueError(
                    "Bundle fast-forward is unsupported in colocated jj checkouts"
                )
            _jj(repo, "git", "fetch", "--remote", "origin", "--branch", branch)
            fetched_tip = _jj(
                repo, "log", "-r", f"{branch}@origin", "--no-graph", "-T", "commit_id"
            )
            if fetched_tip != tip:
                raise ValueError(
                    "Fetched tip differs from the observed canonical revision"
                )
            if expected_url is not None:
                _check_remote(repo, expected_url)
            if _authority(repo, branch, None, None)[0] != tip:
                raise ValueError("Canonical mainline moved during synchronization")
            current_parent = _jj(
                repo, "log", "-r", "@-", "--no-graph", "-T", "commit_id"
            )
            if current_parent != before["head"]:
                raise ValueError("Checkout moved during synchronization")
            if current_parent == fetched_tip:
                _jj(repo, "bookmark", "set", branch, "-r", f"{branch}@origin")
                return _observe(repo, branch, tip, authority)
            is_ff = bool(
                _jj(
                    repo,
                    "log",
                    "-r",
                    f"({current_parent}) & ::({fetched_tip})",
                    "--no-graph",
                    "-T",
                    "commit_id",
                )
            )
            if not is_ff:
                return _observe(repo, branch, tip, authority)
            _jj(repo, "bookmark", "set", branch, "-r", f"{branch}@origin")
            _jj(repo, "new", branch)
            return _observe(repo, branch, tip, authority)
        tracking = "refs/remotes/origin/" + branch
        previous_tracking = None
        if expected_url is not None:
            previous_tracking = _git(
                repo, "rev-parse", "--verify", "--quiet", tracking, allowed=(0, 1)
            )
        if bundle is not None:
            _git(repo, "bundle", "verify", str(bundle))
        _git(
            repo,
            "fetch",
            "--no-tags",
            "--no-recurse-submodules",
            "--no-auto-maintenance",
            "--refmap=",
            str(bundle) if bundle else "origin",
            ref,
        )
        if _git(repo, "rev-parse", "FETCH_HEAD") != tip:
            raise ValueError("Fetched tip differs from the observed canonical revision")
        if expected_url is not None:
            _check_remote(repo, expected_url)
        if bundle is None and _authority(repo, branch, None, None)[0] != tip:
            raise ValueError("Canonical mainline moved during synchronization")
        fetched = _observe(repo, branch, tip, authority)
        if fetched["head"] != before["head"]:
            raise ValueError("Checkout moved during synchronization")
        if fetched["state"] != "behind":
            return fetched
        _git(repo, "merge", "--ff-only", "--no-overwrite-ignore", tip)
        if previous_tracking is not None:
            _git(repo, "update-ref", tracking, tip, previous_tracking or "0" * len(tip))
        return _observe(repo, branch, tip, authority)
