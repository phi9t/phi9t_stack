"""Check locked bootstrap and root selection with owned negative controls."""

import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--uv", required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700)
    source = output / "source"
    shutil.copytree(
        args.source,
        source,
        ignore=shutil.ignore_patterns(
            ".git", ".venv", ".ruff_cache", "__pycache__", "docs/research", ".scratch"
        ),
    )
    # shutil patterns are names, so remove only the copied run-owned recipes.
    if (source / "docs/research").exists():
        shutil.rmtree(source / "docs/research")
    sentinel = source / "human.txt"
    sentinel.write_text("preserve bootstrap fixture\n")
    project = source / "pyproject.toml"
    original = project.read_bytes()
    lock = (source / "uv.lock").read_bytes()
    env = dict(os.environ)
    env.update(
        PATH="/opt/homebrew/bin:" + env.get("PATH", ""),
        UV_PROJECT_ENVIRONMENT=str(output / "venv"),
        UV_NATIVE_TLS="true",
        PYTHONDONTWRITEBYTECODE="1",
        RUFF_CACHE_DIR=str(output / "ruff-cache"),
    )
    commands = []

    def run(label, argv, expected):
        result = subprocess.run(
            argv, cwd=source, env=env, capture_output=True, text=True, timeout=90
        )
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
        assert result.returncode == expected, commands[-1]
        return result

    project.write_text(
        re.sub(
            r"dev = \[.*?\]", "dev = []", original.decode(), count=1, flags=re.DOTALL
        )
    )
    refused = run("stale lock refuses", [args.uv, "sync", "--locked", "--offline"], 2)
    assert "lockfile" in refused.stderr.lower() and "locked" in refused.stderr.lower()
    assert (
        source / "uv.lock"
    ).read_bytes() == lock and sentinel.read_text() == "preserve bootstrap fixture\n"
    project.write_bytes(original)
    run("fresh locked sync", [args.uv, "sync", "--locked", "--offline"], 0)
    run("repeated locked sync", [args.uv, "sync", "--locked", "--offline"], 0)
    fault = source / "scripts/intentional_style_fault.py"
    fault.write_text("x=  1\n")
    result = subprocess.run(
        ["/bin/bash", str(source / "scripts/verify.sh")],
        cwd=output,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    commands.append(
        {
            "label": "outside cwd style fault refuses",
            "exit": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }
    )
    assert (
        result.returncode != 0
        and "intentional_style_fault" in result.stdout + result.stderr
    )
    fault.unlink()
    (output / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
    # Positive outside-cwd execution gets its own full, unfiltered log.
    with (output / "outside-cwd-gate.log").open("w") as log:
        result = subprocess.run(
            ["/bin/bash", str(source / "scripts/verify.sh")],
            cwd=output,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=1800,
        )
    assert result.returncode == 0, "Outside-cwd full gate failed; inspect retained log"
    (output / "receipt.json").write_text(
        json.dumps(
            {
                "status": "verified",
                "stale_lock_preserved": hashlib.sha256(lock).hexdigest(),
                "unrelated_file_preserved": True,
                "fresh_sync_and_repeat": True,
                "outside_cwd_style_fault": "refused by actual verification entrypoint",
                "negative_control_removed": True,
                "outside_cwd_gate_exit": result.returncode,
            },
            indent=2,
        )
        + "\n"
    )
    print(
        json.dumps(
            {
                "status": "verified",
                "outside_cwd_gate_exit": result.returncode,
                "commands": len(commands),
            }
        )
    )


if __name__ == "__main__":
    main()
