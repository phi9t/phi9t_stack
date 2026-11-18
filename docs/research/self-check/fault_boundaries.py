"""Exercise real vendor replacement and manifest write faults in owned files."""

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile


def tree(root):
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
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    results = []
    for case in ["readonly_package_parent", "immutable_manifest"]:
        with tempfile.TemporaryDirectory(prefix="phi9t-real-vendor-fault-") as tmp:
            root = pathlib.Path(tmp)
            (root / "repo/scripts").mkdir(parents=True)
            shutil.copy2(
                args.source / "scripts/vendor.py", root / "repo/scripts/vendor.py"
            )
            package = root / "repo/skills/demo"
            package.mkdir(parents=True)
            (package / "SKILL.md").write_text("local router\n")
            upstream = root / "upstream"
            (upstream / "src").mkdir(parents=True)
            (upstream / "src/data").write_text("first\n")
            (upstream / "LICENSE").write_text("fixture notice\n")
            manifest = root / "repo/vendor.json"
            manifest.write_text(
                json.dumps(
                    {
                        "vendors": {
                            "demo": {
                                "package": "demo",
                                "include": [{"from": "src", "to": "data"}],
                                "notice": ["LICENSE"],
                                "files": {},
                            }
                        }
                    }
                )
            )
            cli = [
                sys.executable,
                str(root / "repo/scripts/vendor.py"),
                "sync",
                "demo",
                str(upstream),
            ]
            subprocess.run(cli, capture_output=True, check=True)
            before = (
                tree(package),
                manifest.read_bytes(),
                manifest.stat().st_mode & 0o777,
            )
            (upstream / "src/data").write_text("second\n")
            parent_mode = package.parent.stat().st_mode & 0o777
            try:
                if case == "readonly_package_parent":
                    package.parent.chmod(0o555)
                else:
                    if not hasattr(os, "chflags") or not hasattr(stat, "UF_IMMUTABLE"):
                        results.append(
                            {
                                "case": case,
                                "status": "blocked",
                                "reason": "host lacks immutable-file flags",
                            }
                        )
                        continue
                    os.chflags(manifest, stat.UF_IMMUTABLE)
                result = subprocess.run(cli, capture_output=True, text=True, timeout=30)
                after = (
                    tree(package),
                    manifest.read_bytes(),
                    manifest.stat().st_mode & 0o777,
                )
                results.append(
                    {
                        "case": case,
                        "exit": result.returncode,
                        "status": "verified"
                        if result.returncode == 2 and before == after
                        else "failed",
                        "old_state_preserved": before == after,
                        "stdout": result.stdout,
                        "stderr": result.stderr,
                    }
                )
            except PermissionError as error:
                results.append(
                    {
                        "case": case,
                        "status": "blocked",
                        "reason": "host denied installing the owned fault",
                        "errno": error.errno,
                    }
                )
            finally:
                package.parent.chmod(parent_mode)
                if hasattr(os, "chflags") and manifest.exists():
                    os.chflags(manifest, 0)
    args.output.write_text(json.dumps({"results": results}, indent=2) + "\n")
    print(json.dumps({"results": results}))
    raise SystemExit(1 if any(r["status"] == "failed" for r in results) else 0)


if __name__ == "__main__":
    main()
