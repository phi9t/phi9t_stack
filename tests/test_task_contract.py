"""Exercise plan admission and independent checkers as real subprocesses."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from scripts.automata_ops.task_contract import assess, unpack, validate


def rule(
    name="build", script='print(\'{"pass":true,"evidence":"compiled"}\')', **extra
):
    return {
        "id": name,
        "criterion": "Build completes",
        "argv": [sys.executable, "-c", script],
        **extra,
    }


def task(name="build", **extra):
    return {
        "id": name,
        "base": "ab" * 20,
        "repo": "phi9t_stack",
        "worker": "review",
        "objective": "Reproduce an offline build",
        "scope": "Read only the pinned checkout",
        "checks": [rule()],
        **extra,
    }


def plan(*tasks):
    return {"schema": "automata.tasks/v1", "tasks": list(tasks)}


class PlanTest(unittest.TestCase):
    def test_forward_dependencies_and_defaults(self):
        raw = task()
        tasks = validate(
            plan(task("report", depends=["build"], priority=0, base="a" * 64), raw),
            {"review"},
        )
        self.assertEqual(tasks[0]["priority"], 0)
        self.assertEqual(
            tasks[1], {**raw, "priority": 100, "depends": [], "evaluators": []}
        )
        self.assertNotIn("depends", raw)

    def test_reject_ambiguous_json_at_any_depth(self):
        for data in (
            b"[]",
            b'{"x":1}[]',
            b'{"v":{"x":1,"x":1}}',
            b'{"x":[NaN]}',
            b'{"x":Infinity}',
            b'{"x":1e400}',
            b'{"x":"\xff"}',
            b'{"x":"\\ud800"}',
            "{}".encode("utf-16"),
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                unpack(data)
        self.assertEqual(unpack(b'{"x":"\\u2603"}'), {"x": "☃"})

    def test_bad_plan_and_dependency_graph(self):
        for doc in (
            plan(),
            {**plan(task()), "schema": "v0"},
            {**plan(task()), "other": 0},
            plan(task(), task()),
            plan(task(depends=["missing"])),
            plan(task(depends=["build"])),
            plan(task("a", depends=["b"]), task("b", depends=["a"])),
            plan(task(), task("b", depends=["build", "build"])),
        ):
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                validate(doc, {"review"})

    def test_bad_task_contract(self):
        for patch in (
            {"unknown": 1},
            {"id": "../x"},
            {"repo": "a/b"},
            {"worker": "unknown"},
            {"objective": ""},
            {"scope": " "},
            {"depends": "build"},
            {"depends": [{}]},
            {"priority": True},
            {"priority": -1},
            {"priority": 1.5},
            {"base": "A" * 40},
            {"base": "main"},
            {"base": "a" * 41},
            {"checks": []},
            {"checks": [rule(), rule()]},
            {"checks": [rule(criterion=" ")]},
            {"checks": [rule(argv=[])]},
            {"checks": [rule(argv=["python"])]},
            {"checks": [rule(argv=["/bin/a", 1])]},
            {"checks": [rule(argv=["/bin/a\0"])]},
            {"checks": [rule(minimum=0.5)]},
            {"evaluators": [rule("quality")]},
            {"evaluators": [rule(minimum=1)]},
            {"evaluators": [rule("quality", minimum=True)]},
            {"evaluators": [rule("quality", minimum=1.01)]},
            {"evaluators": [rule("quality", minimum=float("nan"))]},
        ):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate(plan({**task(), **patch}), {"review"})


class AssessmentTest(unittest.TestCase):
    def evaluate(
        self, *, checks=None, evaluators=None, artifact=b"{}", inputs=None, timeout=5
    ):
        raw = task(
            depends=["src"],
            checks=checks if checks is not None else [rule()],
            evaluators=evaluators or [],
        )
        checked = validate(plan(raw, task("src")), {"review"})[0]
        if inputs is None:
            inputs = {"src": b'{"expected":42}'}
        return assess(checked, artifact, inputs, timeout)

    def test_private_disposable_cwd_and_exact_inputs(self):
        program = """
import json, os, sys
data = json.load(sys.stdin)
ok = (data == {"task":"build","artifact":{"result":42},"inputs":{"src":{"expected":42}}}
      and os.stat(".").st_mode & 0o777 == 0o700 and not os.listdir("."))
open("marker", "w").close()
print(json.dumps({"pass":ok, "evidence":os.getcwd()}))
"""
        result = self.evaluate(
            artifact=b'{"result":42}',
            checks=[rule("one", program), rule("two", program)],
        )
        self.assertEqual(result["state"], "accepted")
        paths = {Path(row["evidence"]) for row in result["checks"]}
        self.assertEqual(len(paths), 2)
        self.assertFalse(any(path.exists() for path in paths))

    def test_no_offsetting_a_failed_rule(self):
        program = 'print(\'{"score":0.75,"evidence":"three of four"}\')'
        exact = rule("exact", program, minimum=0.75)
        strict = rule("strict", program, minimum=0.8)
        self.assertEqual(self.evaluate(evaluators=[exact])["state"], "accepted")
        result = self.evaluate(evaluators=[exact, strict])
        self.assertEqual(result["state"], "rejected")
        self.assertEqual(
            result["checks"][-1],
            {
                "id": "strict",
                "state": "rejected",
                "score": 0.75,
                "minimum": 0.8,
                "evidence": "three of four",
            },
        )
        fail = rule(script='print(\'{"pass":false,"evidence":"build failed"}\')')
        self.assertEqual(
            self.evaluate(checks=[fail], evaluators=[exact])["state"], "rejected"
        )
        mixed = self.evaluate(checks=[fail, rule("broken", "pass")])
        self.assertEqual(mixed["state"], "check_error")

    def test_bad_artifact_or_dependencies_stop_checks(self):
        for artifact in (b"", b"null", b"bad", b'{"a":1,"a":2}'):
            self.assertEqual(
                self.evaluate(artifact=artifact), {"state": "rejected", "checks": []}
            )
        for inputs in ({}, {"src": b"bad"}, {"src": b"{}", "extra": b"{}"}):
            self.assertEqual(
                self.evaluate(inputs=inputs), {"state": "check_error", "checks": []}
            )

    def test_checker_errors_never_approve_or_leak_raw_output(self):
        for program in (
            "pass",
            'print("PRIVATE")',
            'print(\'{"pass":1,"evidence":"PRIVATE"}\')',
            'print(\'{"pass":true,"evidence":" "}\')',
            'print(\'{"pass":true,"evidence":"PRIVATE","extra":0}\')',
            'print(\'{"pass":false,"pass":true,"evidence":"PRIVATE"}\')',
            'print(\'{"pass":true,"evidence":"PRIVATE"}\'); raise SystemExit("PRIVATE")',
            'print(\'{"pass":true,"evidence":"PRIVATE"}\' + " " * 65536)',
        ):
            with self.subTest(program=program):
                result = self.evaluate(checks=[rule(script=program)])
                self.assertEqual(result["state"], "check_error")
                self.assertNotIn("PRIVATE", json.dumps(result))
        for score in ("true", "1.1", "NaN", '"0.9"'):
            program = f'print(\'{{"score":{score},"evidence":"ok"}}\')'
            result = self.evaluate(evaluators=[rule("q", program, minimum=0)])
            self.assertEqual(result["state"], "check_error")

    def test_unavailable_or_hung_checker(self):
        for check in (
            rule(argv=["/no/such/program"]),
            rule(script="import time; time.sleep(60)"),
        ):
            result = self.evaluate(checks=[check], timeout=1)
            self.assertEqual(result["state"], "check_error")
