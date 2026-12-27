import json
import subprocess
import sys
from pathlib import Path


def run(*args, data=None):
    return json.loads(subprocess.check_output(args, input=json.dumps(data), text=True))


def check():
    plan = run(
        sys.executable,
        Path(__file__).with_name("ledger.py"),
        "plan",
        "1" * 40,
        "2" * 40,
    )
    first, second = plan["tasks"]
    pair = first["checks"][0]["argv"]
    join = second["checks"][0]["argv"]
    score = second["evaluators"][0]["argv"]
    runs = {
        "a": ["T", "K", "ok"],
        "b": ["T", "K", "unknown"],
        "c": ["T", "K", "estate_invalid"],
        "d": ["U", "K", "ok"],
        "e": ["T", None, "unknown"],
        "f": ["T", "K", "ok"],
    }
    a = {"task": "recover", "inputs": {}, "artifact": {"runs": runs}}
    assert run(*pair, data=a)["pass"] is True
    for key in ("b", "c"):
        altered = dict(runs, **{key: ["T", "K", "ok"]})
        assert run(*pair, data=dict(a, artifact={"runs": altered}))["pass"] is False

    counts = {"ok": 2, "unknown": 1, "estate_invalid": 1}
    artifact = {"matched": ["a", "b", "c", "f"], "inspect": ["b"], "counts": counts}
    b = {
        "task": "attribute",
        "inputs": {"recover": a["artifact"]},
        "artifact": artifact,
    }
    assert run(*join, data=b)["pass"] is True
    assert run(*score, data=b)["score"] == 1.0
    assert run(*join, data=dict(b, inputs={}))["pass"] is False
    for patch in (
        {"matched": ["a", "b", "c", "d", "f"]},
        {"inspect": ["b", "e"]},
        {"counts": dict(counts, unknown=True)},
    ):
        assert run(*join, data=dict(b, artifact={**artifact, **patch}))["pass"] is False
    artifact["counts"]["ok"] = 3
    assert run(*join, data=b)["pass"] is True
    assert run(*score, data=b)["score"] == 2 / 3 < second["evaluators"][0]["minimum"]


if __name__ == "__main__":
    check()
    print("Example checks passed")
