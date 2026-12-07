#!/usr/bin/env python3
"""Import, refresh and verify pinned third-party skill trees vendored into skills/."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "vendor.json"


class Refusal(Exception):
    """The vendored tree cannot be imported or does not match its pin."""


def load() -> dict:
    return json.loads(MANIFEST.read_text())


def tree_files(base: Path) -> dict[str, str]:
    """Relative path -> sha256 for regular files under base, excluding routers."""
    return {
        item.relative_to(base).as_posix(): hashlib.sha256(item.read_bytes()).hexdigest()
        for item in sorted(base.rglob("*"))
        if item.is_file() and item.relative_to(base).as_posix() != "SKILL.md"
    }


def sources(spec: dict, checkout: Path) -> list[tuple[Path, str, tuple[str, ...]]]:
    """Upstream directory -> destination relative to the package and excluded paths."""
    found = []
    for entry in spec["include"]:
        origin = checkout / entry["from"]
        if not origin.is_dir() and not origin.is_file():
            raise Refusal("Missing upstream path: " + str(origin))
        excludes = tuple(entry.get("exclude", ()))
        found.append((origin, entry["to"], excludes))
    return found


def build(spec: dict, checkout: Path, router: Path, staged: Path) -> None:
    """Assemble the complete package in staged; raise before touching the tree."""
    staged.mkdir()
    if router.exists():
        shutil.copy2(router, staged / "SKILL.md")
    for origin, relative, excludes in sources(spec, checkout):
        destination = staged / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if origin.is_dir():
            excluded_paths = {origin / item for item in excludes}

            def ignore_excluded(directory: str, names: list[str]) -> set[str]:
                base = Path(directory)
                return {name for name in names if (base / name) in excluded_paths}

            shutil.copytree(
                origin,
                destination,
                symlinks=False,
                ignore=ignore_excluded if excluded_paths else None,
            )
        else:
            shutil.copy2(origin, destination)
    for patch in spec.get("patches", []):
        target = staged / patch["path"]
        text = target.read_text()
        if text.count(patch["old"]) != 1:
            raise Refusal("Patch no longer applies: " + patch["path"])
        target.write_text(text.replace(patch["old"], patch["new"]))
    for notice in spec["notice"]:
        shutil.copy2(checkout / notice, staged / "LICENSE")


def write_manifest(manifest: dict, work: Path) -> None:
    pending = work / "vendor.json"
    pending.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    os.replace(pending, MANIFEST)


def detect_git_commit(checkout: Path) -> Optional[str]:
    result = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    commit = result.stdout.strip()
    return commit or None


def detect_upstream_version(checkout: Path) -> Optional[str]:
    for candidate in (
        checkout / ".cursor-plugin" / "plugin.json",
        checkout / "package.json",
    ):
        if not candidate.is_file():
            continue
        try:
            payload = json.loads(candidate.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        version = payload.get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return None


def unvendored_upstream_skills(spec: dict, checkout: Path) -> list[str]:
    """Return upstream skill directories under checkout/skills not listed in include."""
    skills_dir = checkout / "skills"
    if not skills_dir.is_dir():
        return []
    included = {entry["from"] for entry in spec["include"]}
    discovered = []
    for skill_md in sorted(skills_dir.rglob("SKILL.md")):
        relative = skill_md.parent.relative_to(checkout).as_posix()
        if relative not in included:
            discovered.append(relative)
    return discovered


def sync(name: str, checkout: Path) -> dict:
    """Replace one vendored package and its pins, or change nothing.

    The new package is built beside the tree and swapped in by rename only
    after every include, patch and notice succeeded, so a refused or failed
    sync leaves the vendored package and vendor.json exactly as they were.
    """
    manifest = load()
    spec = manifest["vendors"][name]
    package = ROOT / "skills" / spec["package"]
    work = Path(tempfile.mkdtemp(prefix=".vendor-sync-", dir=ROOT))
    try:
        staged, previous = work / "package", work / "previous"
        build(spec, checkout, package / "SKILL.md", staged)
        spec["files"] = tree_files(staged)
        commit = detect_git_commit(checkout)
        if commit is not None and "commit" in spec:
            spec["commit"] = commit
        version = detect_upstream_version(checkout)
        if version is not None and "version" in spec:
            spec["version"] = version
        unvendored = unvendored_upstream_skills(spec, checkout)
        if package.exists():
            package.rename(previous)
        swapped = False
        try:
            staged.rename(package)
            swapped = True
            write_manifest(manifest, work)
        except BaseException:
            if swapped:
                package.rename(staged)
            if previous.exists():
                previous.rename(package)
            raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {
        "vendor": name,
        "commit": spec.get("commit"),
        "version": spec.get("version"),
        "files": len(spec["files"]),
        "unvendored_upstream_skills": unvendored,
    }


def upstream_check(vendor_name: Optional[str] = None) -> list[dict]:
    """Query each pinned upstream repository HEAD via git ls-remote."""
    manifest = load()
    vendors = manifest["vendors"]
    names = [vendor_name] if vendor_name is not None else sorted(vendors)
    report = []
    for name in names:
        spec = vendors[name]
        repo = spec.get("repository")
        if not isinstance(repo, str) or not repo:
            raise Refusal("Missing repository URL for vendor: " + name)
        result = subprocess.run(
            ["git", "ls-remote", repo, "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0 or not result.stdout.strip():
            raise Refusal(
                "Unable to query upstream HEAD for "
                + name
                + ": "
                + result.stderr.strip()
            )
        upstream_commit = result.stdout.strip().split()[0]
        pinned_commit = spec.get("commit")
        report.append(
            {
                "vendor": name,
                "repository": repo,
                "pinned_version": spec.get("version"),
                "pinned_commit": pinned_commit,
                "upstream_commit": upstream_commit,
                "up_to_date": pinned_commit == upstream_commit,
            }
        )
    return report


def refresh(name: str) -> dict:
    """Shallow-clone upstream repository into a temp dir and sync atomically."""
    spec = load()["vendors"][name]
    repo = spec.get("repository")
    if not isinstance(repo, str) or not repo:
        raise Refusal("Missing repository URL for vendor: " + name)
    subpath = spec.get("path", ".")
    with tempfile.TemporaryDirectory(prefix=f"phi9t-vendor-refresh-{name}-") as tmp:
        clone_dir = Path(tmp) / "repo"
        clone_cmd = [
            "git",
            "clone",
            "--depth",
            "1",
            "--filter=blob:none",
        ]
        if subpath != ".":
            clone_cmd.append("--sparse")
        clone_cmd.extend([repo, str(clone_dir)])
        result = subprocess.run(
            clone_cmd,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise Refusal("Failed to clone upstream " + name + ": " + result.stderr)
        if subpath != ".":
            sparse = subprocess.run(
                ["git", "-C", str(clone_dir), "sparse-checkout", "set", subpath],
                capture_output=True,
                text=True,
                check=False,
            )
            if sparse.returncode != 0:
                raise Refusal(
                    "Failed sparse-checkout for " + name + ": " + sparse.stderr
                )
        checkout = clone_dir if subpath == "." else clone_dir / subpath
        return sync(name, checkout.resolve())


def check() -> list[str]:
    problems = []
    for name, spec in load()["vendors"].items():
        package = ROOT / "skills" / spec["package"]
        if not (package / "SKILL.md").is_file():
            problems.append(name + ": missing router SKILL.md")
            continue
        actual = tree_files(package)
        for relative in sorted(spec["files"].keys() | actual.keys()):
            if spec["files"].get(relative) != actual.get(relative):
                problems.append(name + ": changed " + relative)
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    run = sub.add_parser("sync")
    run.add_argument("vendor")
    run.add_argument("checkout", type=Path)
    up = sub.add_parser("upstream-check")
    up.add_argument("vendor", nargs="?")
    ref = sub.add_parser("refresh")
    ref.add_argument("vendor")
    args = parser.parse_args()
    try:
        if args.command == "sync":
            summary = sync(args.vendor, args.checkout.resolve())
            print(json.dumps(summary, indent=2, sort_keys=True))
            return 0
        if args.command == "upstream-check":
            print(json.dumps(upstream_check(args.vendor), indent=2, sort_keys=True))
            return 0
        if args.command == "refresh":
            summary = refresh(args.vendor)
            print(json.dumps(summary, indent=2, sort_keys=True))
            return 0
        problems = check()
    except (Refusal, KeyError, OSError, json.JSONDecodeError) as error:
        print("Refused: " + str(error), file=sys.stderr)
        return 2
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
