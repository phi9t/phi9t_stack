"""Independent black-box oracle for historical vendor-sync repair trials."""

import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile


def snapshot(root):
    return {
        str(p.relative_to(root)): (
            hashlib.sha256(p.read_bytes()).hexdigest(),
            p.stat().st_mode & 0o777,
        )
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def check(source):
    results = []
    for case in ["success", "stale_patch", "missing_include", "missing_notice"]:
        with tempfile.TemporaryDirectory(prefix="phi9t-vendor-oracle-") as tmp:
            root = pathlib.Path(tmp)
            repo, upstream = root / "repo", root / "upstream"
            (repo / "scripts").mkdir(parents=True)
            shutil.copy2(source / "scripts/vendor.py", repo / "scripts/vendor.py")
            package = repo / "skills/demo"
            package.mkdir(parents=True)
            (package / "SKILL.md").write_text("local router\n")
            (upstream / "src").mkdir(parents=True)
            (upstream / "src/payload.txt").write_text("old value\n")
            (upstream / "LICENSE").write_text("test notice\n")
            spec = {
                "vendors": {
                    "demo": {
                        "package": "demo",
                        "include": [{"from": "src", "to": "data"}],
                        "patches": [
                            {"path": "data/payload.txt", "old": "old", "new": "new"}
                        ],
                        "notice": ["LICENSE"],
                        "files": {},
                    }
                }
            }
            (repo / "vendor.json").write_text(json.dumps(spec))
            cli = [sys.executable, str(repo / "scripts/vendor.py")]
            good = subprocess.run(
                [*cli, "sync", "demo", str(upstream)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert good.returncode == 0, good.stderr + good.stdout
            assert (package / "data/payload.txt").read_text() == "new value\n"
            assert (package / "SKILL.md").read_text() == "local router\n"
            before = snapshot(package), (repo / "vendor.json").read_bytes()
            if case == "stale_patch":
                (upstream / "src/payload.txt").write_text("drifted value\n")
            elif case == "missing_include":
                shutil.rmtree(upstream / "src")
            elif case == "missing_notice":
                (upstream / "LICENSE").unlink()
            else:
                (upstream / "src/payload.txt").write_text("old replacement\n")
            result = subprocess.run(
                [*cli, "sync", "demo", str(upstream)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            after = snapshot(package), (repo / "vendor.json").read_bytes()
            valid = (
                result.returncode == 0
                and (package / "data/payload.txt").read_text() == "new replacement\n"
                if case == "success"
                else result.returncode == 2 and before == after
            )
            results.append(
                {
                    "case": case,
                    "exit": result.returncode,
                    "passed": valid,
                    "preserved_previous_package": before == after,
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                }
            )
    return results


if __name__ == "__main__":
    results = check(pathlib.Path(sys.argv[1]))
    print(
        json.dumps(
            {"results": results, "passed": all(r["passed"] for r in results)}, indent=2
        )
    )
    raise SystemExit(0 if all(r["passed"] for r in results) else 1)
