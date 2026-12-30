"""Time two probe CLIs reading the same first page. Usage is in README.md."""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path


def read_page(program: Path, log: Path, expected: dict) -> dict:
    started = time.perf_counter_ns()
    run = subprocess.run(
        [sys.executable, str(program), "read", str(log), "--lines", "1:20"],
        capture_output=True,
    )
    elapsed = time.perf_counter_ns() - started
    try:
        correct = json.loads(run.stdout) == expected
    except (ValueError, UnicodeError):
        correct = False
    return {"elapsed_ns": elapsed, "exit": run.returncode, "correct": correct}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    programs = {"baseline": args.baseline, "candidate": args.candidate}
    out = args.output.resolve()
    out.mkdir()
    # One 64 KiB slab contains 1,024 distinct 64-byte lines.
    lines = [f"{i:08d} {'x' * 54}\n" for i in range(1024)]
    slab = "".join(lines).encode("ascii")
    expected = {}
    for slabs in (1, 384):
        log = out / f"{slabs * 64}KiB.log"
        log.write_bytes(slab * slabs)
        expected[log] = {
            "path": str(log),
            "state": "file",
            "start": 1,
            "end": 20,
            "text": "".join(lines[:20]),
            "next_line": 21,
        }

    runs = []
    for block in range(7):
        # Block zero primes both paths. Reverse size order and first position.
        for size_id, log in sorted(enumerate(expected), reverse=bool(block % 2)):
            order = list(programs)
            if (block + size_id) % 2:
                order.reverse()
            runs.append(
                {
                    "block": block,
                    "bytes": log.stat().st_size,
                    "order": order,
                    "timings": {
                        version: read_page(programs[version], log, expected[log])
                        for version in order
                    },
                }
            )
    receipt = {
        "decision": "At least 20% lower median matched whole-process time at each size",
        "warmup_block": 0,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
        "program_sha256": {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in programs.items()
        },
        "runs": runs,
    }
    (out / "results.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return int(
        any(
            timing["exit"] != 0 or not timing["correct"]
            for run in runs
            for timing in run["timings"].values()
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
