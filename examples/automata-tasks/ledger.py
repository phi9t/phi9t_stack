"""Pinned example plan and trusted checks for a synthetic worker ledger."""

import argparse
import json
import re
import sys
from pathlib import Path

SCOPE = (
    "Synthetic data only. Read only this prompt and the assigned Estate's "
    "artifacts/inputs.json. Write only $AUTOMATA_ESTATE_ROOT/artifacts/result.json "
    "as one JSON object. No repository access, live logs, network or delegation."
)
RECOVER = (
    'For every started run produce exactly {"runs":{"ID":["thread","call","verdict"]}} '
    "with the synthetic IDs and values below. Match finishes by run, thread AND call. "
    "Copy the finish verdict even on exit 0. Without a match use unknown. "
    "Rows are [event,run,thread,call,verdict,exit], with short digest labels. "
    "Preserve null. "
    '[["started","a","T","K",null,null],["started","b","T","K",null,null],'
    '["finished","b","T","X","ok",0],["started","c","T","K",null,null],'
    '["finished","a","T","K","ok",0],["started","d","U","K",null,null],'
    '["finished","c","T","K","estate_invalid",0],["started","e","T",null,null,null],'
    '["finished","d","U","K","ok",0],["started","f","T","K",null,null],'
    '["finished","f","T","K","ok",0]]'
)
ATTRIBUTE = (
    "Read inputs.json key recover.runs (nested keys recover then runs). "
    "Each ID maps to [thread,call,verdict]. Return exactly three keys. "
    "matched lists IDs for thread T AND call K. Missing values never match. "
    "inspect lists only unknowns among matched. Sort both lists by ID. "
    "counts maps each of ok, unknown, estate_invalid to its integer frequency "
    "among matched (including zero). Do not inspect or retry any real run."
)

# A hand-checked oracle, independent of the worker and the production reader.
RUNS = {
    "a": ["T", "K", "ok"],
    "b": ["T", "K", "unknown"],
    "c": ["T", "K", "estate_invalid"],
    "d": ["U", "K", "ok"],
    "e": ["T", None, "unknown"],
    "f": ["T", "K", "ok"],
}
COUNTS = {"ok": 2, "unknown": 1, "estate_invalid": 1}


def plan(stack: str, traj: str) -> dict:
    if not all(re.fullmatch("[a-f0-9]{40}", pin) for pin in (stack, traj)):
        raise SystemExit("Supply full lowercase 40-hex commit IDs")
    argv = [sys.executable, "-I", str(Path(__file__).resolve())]
    common = {"scope": SCOPE, "worker": "paimodex"}
    recover = dict(
        common,
        id="recover",
        repo="phi9t_stack",
        base=stack,
        objective=RECOVER,
        priority=20,
        depends=[],
        checks=[
            dict(
                id="pair",
                criterion="Exactly the started runs and their matched verdicts.",
                argv=[*argv, "pair"],
            )
        ],
    )
    attribute = dict(
        common,
        id="attribute",
        repo="traj",
        base=traj,
        objective=ATTRIBUTE,
        priority=10,
        depends=["recover"],
        checks=[
            dict(
                id="join",
                criterion="Only T/K runs, exactly their unresolved IDs for inspection and three integer counts.",
                argv=[*argv, "join"],
            )
        ],
        evaluators=[
            dict(
                id="coverage",
                criterion="Fraction of verdict bins with the correct matched count.",
                minimum=1.0,
                argv=[*argv, "coverage"],
            )
        ],
    )
    return {"schema": "automata.tasks/v1", "tasks": [recover, attribute]}


def evaluate(mode: str, request: dict) -> dict:
    artifact = request["artifact"]
    if mode == "pair":
        valid = (
            request["task"] == "recover"
            and request["inputs"] == {}
            and artifact == {"runs": RUNS}
        )
        return {
            "pass": valid,
            "evidence": "All six starts reconciled"
            if valid
            else "Start identities or verdicts differ",
        }
    counts = artifact.get("counts", {})
    valid = (
        request["task"] == "attribute"
        and request["inputs"] == {"recover": {"runs": RUNS}}
        and set(artifact) == {"matched", "inspect", "counts"}
        and artifact["matched"] == ["a", "b", "c", "f"]
        and artifact["inspect"] == ["b"]
        and isinstance(counts, dict)
        and counts.keys() == COUNTS.keys()
        and all(type(n) is int and n >= 0 for n in counts.values())
    )
    if mode == "join":
        return {
            "pass": valid,
            "evidence": "Four matches, one unresolved"
            if valid
            else "Check accepted input, T/K membership, inspection list and count types",
        }
    hits = sum(counts[k] == n for k, n in COUNTS.items()) if valid else 0
    return {
        "score": hits / len(COUNTS),
        "evidence": f"{hits}/{len(COUNTS)} exact verdict counts",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    generate = commands.add_parser("plan")
    generate.add_argument("stack")
    generate.add_argument("traj")
    for name in ("pair", "join", "coverage"):
        commands.add_parser(name)
    args = parser.parse_args()
    print(
        json.dumps(
            plan(args.stack, args.traj)
            if args.mode == "plan"
            else evaluate(args.mode, json.load(sys.stdin))
        )
    )
