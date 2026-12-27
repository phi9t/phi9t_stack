"""Generate or verify an offline cross-repository audit of two pinned OSS trees.

Requires Python 3.11+ and jj. Paths are supplied by the operator, never a worker.
"""

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import tomllib


def jj(directory, program, *args):
    return subprocess.check_output(
        [program, "--ignore-working-copy", "--no-pager", *args], cwd=directory
    )


def tree(root, program):
    revision = jj(root, program, "log", "-r", "main", "--no-graph", "-T", "commit_id")
    if not re.fullmatch(rb"[0-9a-f]{40}", revision):
        raise ValueError("expected one main revision")
    return [str(root), revision.decode()]


def plan(stack, traj):
    program = shutil.which("jj")
    if not program or not Path(program).is_absolute():
        raise ValueError("jj must be on an absolute PATH")
    a, b = tree(stack, program), tree(traj, program)
    args = [sys.executable, "-I", str(Path(__file__).resolve()), program, *a, *b]

    def task(name, repo, pin, source, objective, criterion, deps):
        directory, revision = pin
        return dict(
            id=name,
            repo=repo,
            base=revision,
            worker="paimodex",
            objective=objective
            + " Include base (full commit) and sha256 (lowercase hex of the exact file bytes).",
            scope=(
                f"Read only inputs.json, applicable AGENTS.md and {source} from {directory}. "
                f"Use {program} --ignore-working-copy --no-pager file show -r {revision} "
                f"{source} from that directory. No edits outside this Estate, no network, builds, "
                "provider access or live sessions. No extra JSON fields."
            ),
            depends=deps,
            checks=[dict(id="source", criterion=criterion, argv=[*args, name])],
        )

    catalog = task(
        "catalog",
        "phi9t_stack",
        a,
        "cohort/oss.json",
        "Find traj in the OSS manifest. Return its name, boundary, group and default_bookmark as top-level fields.",
        "Exact OSS membership, revision, routing fields and manifest digest.",
        [],
    )
    package = task(
        "package",
        "traj",
        b,
        "Cargo.toml",
        "For the package named by inputs.catalog.name return name, group (copy inputs.catalog.group), "
        "binary (the bin path), publish (boolean), dependencies (sorted list of direct normal dependency names, "
        "exclude dev-dependencies) as top-level fields.",
        "Match the accepted catalog, package identity, source path, publish flag and Cargo.toml digest. "
        "Report sorted unique dependency names.",
        ["catalog"],
    )
    package["evaluators"] = [
        dict(
            id="dependencies",
            criterion="Jaccard similarity of direct dependency names to Cargo.toml.",
            minimum=1.0,
            argv=[*args, "dependencies"],
        )
    ]
    return {"schema": "automata.tasks/v1", "tasks": [catalog, package]}


def evaluate(program, stack, stack_pin, traj, traj_pin, mode, request):
    def read(root, pin, path):
        data = jj(root, program, "file", "show", "-r", pin, path)
        return data.decode(), dict(base=pin, sha256=hashlib.sha256(data).hexdigest())

    manifest, first = read(stack, stack_pin, "cohort/oss.json")
    (repo,) = [
        r
        for r in json.loads(manifest)["repos"]
        if r["name"] == "traj" and r["boundary"] == "oss"
    ]
    first.update(
        {k: repo[k] for k in ("name", "boundary", "group", "default_bookmark")}
    )
    if mode == "catalog":
        ok = request == {"task": "catalog", "artifact": first, "inputs": {}}
        return {
            "pass": ok,
            "evidence": "Verified pinned OSS entry"
            if ok
            else "Manifest entry or digest mismatch",
        }
    cargo, second = read(traj, traj_pin, "Cargo.toml")
    doc = tomllib.loads(cargo)
    (binary,) = [b for b in doc["bin"] if b["name"] == first["name"]]
    second.update(
        name=doc["package"]["name"],
        group=first["group"],
        binary=binary["path"],
        publish=doc["package"]["publish"],
    )
    result = dict(request["artifact"])
    deps = result.pop("dependencies", None)
    ok = (
        request["task"] == "package"
        and request["inputs"] == {"catalog": first}
        and second["name"] == first["name"]
        and result == second
        and result["publish"] is second["publish"]
        and isinstance(deps, list)
        and all(isinstance(k, str) for k in deps)
        and deps == sorted(set(deps))
    )
    if mode == "package":
        return {
            "pass": ok,
            "evidence": "Matched both pins and the binary"
            if ok
            else "Invalid input, identity or dependency shape",
        }
    if mode != "dependencies":
        raise ValueError("unknown audit")
    if not ok:
        return {"score": 0, "evidence": "Invalid package report"}
    declared, actual = set(doc["dependencies"]), set(deps)
    common, total = len(declared & actual), len(declared | actual)
    return {
        "score": common / total if total else 1,
        "evidence": f"{common}/{total} direct dependency names",
    }


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "plan":
        print(json.dumps(plan(*(Path(p).resolve(strict=True) for p in sys.argv[2:]))))
    elif len(sys.argv) == 7:
        print(json.dumps(evaluate(*sys.argv[1:], json.load(sys.stdin))))
    else:
        raise SystemExit("usage: audit.py plan STACK_CHECKOUT TRAJ_CHECKOUT")
