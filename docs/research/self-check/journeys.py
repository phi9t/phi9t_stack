"""Run full-catalog installer journeys in an explicitly owned scratch root."""

import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import subprocess
import sys


def tree(root):
    return {
        str(p.relative_to(root)): {
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "mode": p.stat().st_mode & 0o777,
        }
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    output.mkdir(mode=0o700)
    target = output / "agent"
    target.mkdir()
    sentinel = target / "human.txt"
    sentinel.write_bytes(b"preserve user fixture\n")
    sentinel.chmod(0o640)
    commands, observations = [], []
    cli = [sys.executable, str(source / "scripts/stack.py")]

    def invoke(label, argv, code=0):
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60)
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
        return json.loads(result.stdout) if code == 0 else {"diagnostic": result.stderr}

    invoke("source check", [*cli, "check"])
    installed = invoke(
        "full catalog install", [*cli, "install", "--target", str(target)]
    )
    verified = invoke("verify full catalog", [*cli, "verify", "--target", str(target)])
    assert tree(source / "skills") == tree(target / "skills")
    initial_backups = sorted((target / ".phi9t/backups").iterdir())
    repeated = invoke("repeat install", [*cli, "install", "--target", str(target)])
    assert (
        repeated["outcome"] == "unchanged"
        and sorted((target / ".phi9t/backups").iterdir()) == initial_backups
    )
    observations.append(
        {
            "journey": "install and repeat",
            "files": verified["files"],
            "bytes_and_modes_equal": True,
            "extra_repeat_backups": 0,
        }
    )
    reference = target / "skills/phi9t/references/workspaces.md"
    original = reference.read_bytes()
    custom = original + b"\nOwned customization fixture.\n"
    reference.write_bytes(custom)
    invoke("drift verify refusal", [*cli, "verify", "--target", str(target)], 1)
    invoke(
        "drift ordinary install refusal", [*cli, "install", "--target", str(target)], 1
    )
    assert reference.read_bytes() == custom
    replacement = invoke(
        "explicit scratch replacement",
        [*cli, "install", "--target", str(target), "--replace-modified"],
    )
    invoke("verify replacement", [*cli, "verify", "--target", str(target)])
    invoke(
        "restore customized state",
        [*cli, "restore", "--target", str(target), "--backup", replacement["backup"]],
    )
    assert reference.read_bytes() == custom
    invoke(
        "later edit refuses initial restore",
        [*cli, "restore", "--target", str(target), "--backup", installed["backup"]],
        1,
    )
    assert reference.read_bytes() == custom
    reference.write_bytes(original)
    driver = target / "skills/phi9t-land/scripts/land.py"
    mode = driver.stat().st_mode & 0o777
    assert mode & 0o111
    driver.chmod(mode & ~0o111)
    invoke("mode drift refusal", [*cli, "verify", "--target", str(target)], 1)
    invoke("mode update refusal", [*cli, "install", "--target", str(target)], 1)
    driver.chmod(mode)
    invoke("verify restored fixture mode", [*cli, "verify", "--target", str(target)])
    with (target / ".phi9t/lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        invoke("writer lock refusal", [*cli, "install", "--target", str(target)], 1)
    invoke(
        "restore initial installation",
        [*cli, "restore", "--target", str(target), "--backup", installed["backup"]],
    )
    assert not any(p.is_file() for p in (target / "skills").rglob("*"))
    assert (
        sentinel.read_bytes() == b"preserve user fixture\n"
        and sentinel.stat().st_mode & 0o777 == 0o640
    )
    observations.append(
        {
            "journey": "drift, replacement, mode, lock and restore",
            "passed": True,
            "unrelated_bytes_and_mode_preserved": True,
        }
    )
    collision = output / "collision/skills/phi9t/SKILL.md"
    collision.parent.mkdir(parents=True)
    collision.write_bytes(b"unmanaged owner content\n")
    invoke(
        "unmanaged collision refuses",
        [*cli, "install", "--target", str(output / "collision")],
        1,
    )
    assert collision.read_bytes() == b"unmanaged owner content\n"
    wrapper_target = output / "wrapper-agent"
    env = dict(os.environ)
    env["PATH"] = (
        str(pathlib.Path(sys.executable).parent)
        + ":/opt/homebrew/bin:"
        + env.get("PATH", "")
    )
    result = subprocess.run(
        [
            "/bin/bash",
            str(source / "scripts/install.sh"),
            "--target",
            str(wrapper_target),
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )
    commands.append(
        {
            "label": "actual shell wrapper",
            "argv": ["bash", "scripts/install.sh", "--target", "wrapper-agent"],
            "exit": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    )
    assert result.returncode == 0, result.stderr
    wrapper = json.loads(result.stdout)
    invoke(
        "verify wrapper installation", [*cli, "verify", "--target", str(wrapper_target)]
    )
    invoke(
        "restore wrapper installation",
        [
            *cli,
            "restore",
            "--target",
            str(wrapper_target),
            "--backup",
            wrapper["backup"],
        ],
    )
    assert not any(p.is_file() for p in (wrapper_target / "skills").rglob("*"))
    observations.append(
        {"journey": "unmanaged collision and shell wrapper", "passed": True}
    )
    (output / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
    receipt = {
        "status": "verified",
        "source": str(source),
        "observations": observations,
        "commands": len(commands),
        "cleanup": "Installed package files restored; logs and fixture metadata retained in owned output.",
    }
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt))


if __name__ == "__main__":
    main()
