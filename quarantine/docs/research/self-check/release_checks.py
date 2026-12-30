"""Qualify frozen release bytes and a full-catalog upgrade in owned state."""

import argparse
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys


def snapshot(root):
    return {
        str(p.relative_to(root)): (
            hashlib.sha256(p.read_bytes()).hexdigest(),
            p.stat().st_mode & 0o777,
        )
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=pathlib.Path, required=True)
    parser.add_argument("--repo", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    output.mkdir(mode=0o700)
    commands = []
    cli = [sys.executable, str(source / "scripts/release.py")]

    def invoke(label, argv, code=0):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=180)
        commands.append(
            {
                "label": label,
                "argv": argv,
                "exit": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
            }
        )
        (output / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        assert result.returncode == code, commands[-1]
        return json.loads(result.stdout)

    tag = "v0.1.0-rc.7"
    payload_paths = [
        "skills",
        "scripts/stack.py",
        "scripts/install.sh",
        "scripts/release.py",
        "scripts/vendor.py",
        "VERSION",
        "vendor.json",
        "legacy.json",
        "docs/provenance.md",
        "docs/release-bundle.md",
        "releases/0.1.0-rc.7.md",
    ]
    delta = subprocess.check_output(
        [
            "git",
            "-C",
            str(args.repo),
            "diff",
            "--name-only",
            tag,
            "8e9b6e15ae5dcb0d085ac85dd54b0148828f0ddc",
            "--",
            *payload_paths,
        ],
        text=True,
    )
    assert not delta, delta
    refused = invoke(
        "tagged version refuses a different commit",
        [
            *cli,
            "build",
            "--repo",
            str(args.repo),
            "--mainline",
            "main",
            "--ref",
            "8e9b6e15ae5dcb0d085ac85dd54b0148828f0ddc",
            "--output",
            str(output / "wrong-version"),
        ],
        1,
    )
    assert refused["status"] == "refused" and not (output / "wrong-version").exists()
    builds = []
    for number in [1, 2]:
        builds.append(
            invoke(
                "frozen reproducible build " + str(number),
                [
                    *cli,
                    "build",
                    "--repo",
                    str(args.repo),
                    "--mainline",
                    "main",
                    "--ref",
                    tag,
                    "--output",
                    str(output / ("build-" + str(number))),
                ],
            )
        )
    first, second = [pathlib.Path(b["archive"]) for b in builds]
    assert first.read_bytes() == second.read_bytes()
    digest = hashlib.sha256(first.read_bytes()).hexdigest()
    assert digest == builds[0]["sha256"] == builds[1]["sha256"]
    invoke(
        "verify exact archive",
        [*cli, "verify", "--archive", str(first), "--sha256", digest],
    )
    invoke(
        "wrong expected digest refuses",
        [*cli, "verify", "--archive", str(first), "--sha256", "0" * 64],
        1,
    )
    invoke(
        "qualify actual archived installer",
        [
            *cli,
            "qualify",
            "--archive",
            str(first),
            "--sha256",
            digest,
            "--output",
            str(output / "qualified"),
        ],
    )
    packaged = output / "qualified/package"
    assert all(
        (packaged / "skills" / rel).read_bytes()
        == (source / "skills" / rel).read_bytes()
        for rel in snapshot(source / "skills")
    )
    truncated = output / "truncated.tar.gz"
    truncated.write_bytes(first.read_bytes()[: len(first.read_bytes()) // 2])
    for action in ["verify", "unpack", "qualify"]:
        destination = output / ("truncated-" + action)
        extra = [] if action == "verify" else ["--output", str(destination)]
        refused = invoke(
            "truncated " + action + " refuses",
            [*cli, action, "--archive", str(truncated), *extra],
            1,
        )
        assert refused["status"] == "refused" and not destination.exists()
    collision = output / "existing-output"
    collision.mkdir()
    (collision / "human.txt").write_text("preserve existing destination\n")
    before_collision = snapshot(collision)
    invoke(
        "unpack output collision refuses",
        [
            *cli,
            "unpack",
            "--archive",
            str(first),
            "--sha256",
            digest,
            "--output",
            str(collision),
        ],
        1,
    )
    assert snapshot(collision) == before_collision
    # A test-only successor keeps full product resources, with one controlled change.
    successor = output / "successor-source"
    shutil.copytree(packaged, successor)
    shutil.copy2(successor / "README.md", successor / "docs/release-bundle.md")
    version = "0.1.0-rc.7001"
    (successor / "VERSION").write_text(version + "\n")
    (successor / "releases" / (version + ".md")).write_text(
        "Unpublished upgrade fixture.\n"
    )
    distribution = successor / "skills/phi9t/references/distribution.json"
    distribution.unlink()
    with (successor / "skills/phi9t/references/workspaces.md").open("a") as stream:
        stream.write("\nControlled upgrade fixture.\n")
    for argv in [
        ["init", "-b", "main"],
        ["config", "user.name", "Release fixture"],
        ["config", "user.email", "test@example.invalid"],
        ["add", "."],
        [
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "-m",
            "Record full-catalog successor fixture",
        ],
    ]:
        subprocess.run(
            ["git", "-C", str(successor), *argv], capture_output=True, check=True
        )
    newer = invoke(
        "build unpublished full-catalog successor",
        [
            *cli,
            "build",
            "--repo",
            str(successor),
            "--mainline",
            "main",
            "--ref",
            "HEAD",
            "--output",
            str(output / "successor-build"),
        ],
    )
    invoke(
        "unpack successor",
        [
            *cli,
            "unpack",
            "--archive",
            newer["archive"],
            "--sha256",
            newer["sha256"],
            "--output",
            str(output / "successor-package"),
        ],
    )
    target = output / "upgrade-agent"
    target.mkdir()
    (target / "human.txt").write_text("preserve upgrade user fixture\n")
    stack = [sys.executable, str(packaged / "scripts/stack.py")]
    old_install = invoke(
        "install frozen release", [*stack, "install", "--target", str(target)]
    )
    old_tree = snapshot(target / "skills")
    old_manifest = (target / ".phi9t/manifest.json").read_bytes()
    new_stack = [sys.executable, str(output / "successor-package/scripts/stack.py")]
    upgrade = invoke(
        "upgrade complete catalog", [*new_stack, "install", "--target", str(target)]
    )
    invoke("verify upgraded catalog", [*new_stack, "verify", "--target", str(target)])
    assert (
        json.loads((target / "skills/phi9t/references/distribution.json").read_text())[
            "version"
        ]
        == version
    )
    invoke(
        "restore complete previous release",
        [*new_stack, "restore", "--target", str(target), "--backup", upgrade["backup"]],
    )
    assert (
        snapshot(target / "skills") == old_tree
        and (target / ".phi9t/manifest.json").read_bytes() == old_manifest
    )
    invoke("verify restored release", [*stack, "verify", "--target", str(target)])
    invoke(
        "restore first installation",
        [*stack, "restore", "--target", str(target), "--backup", old_install["backup"]],
    )
    assert not any(p.is_file() for p in (target / "skills").rglob("*"))
    assert (target / "human.txt").read_text() == "preserve upgrade user fixture\n"
    receipt = {
        "status": "verified",
        "audit_source": "8e9b6e15ae5dcb0d085ac85dd54b0148828f0ddc",
        "frozen_release_source": builds[0]["source_commit"],
        "release_inputs_identical": True,
        "archive_sha256": digest,
        "reproducible_builds": 2,
        "complete_catalog_upgrade_and_rollback": True,
        "test_only_successor_version": version,
        "commands": len(commands),
        "cleanup": "Upgrade agent restored; private archives, evidence and fixture repositories retained.",
    }
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
