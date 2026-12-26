from __future__ import annotations

import unittest

from scripts.automata_ops import formal_model as mc


class FormalModelCheckTests(unittest.TestCase):
    def test_bfs_models_match_tlc_distinct_state_counts(self):
        """Layer-2 BFS and Layer-1 TLA+ must describe the exact same state graph."""
        self.assertEqual(mc.model_workspace_hydration().states_explored, 27)

    def test_sm3_workspace_hydration_invariants_hold(self):
        res = mc.model_workspace_hydration()
        self.assertTrue(res.passed, f"{res.violated_invariant}: {res.counterexample}")
        self.assertGreater(res.states_explored, 10)

    def test_sm3_negative_control_catches_partial_publish_crash(self):
        res = mc.model_workspace_hydration(atomic_publish=False)
        self.assertFalse(res.passed)
        self.assertEqual(res.violated_invariant, "INV-S11_AtomicOutputAndNoClobber")
        self.assertGreater(len(res.counterexample), 1)
        self.assertEqual(
            [action for action, _ in res.counterexample],
            ["Init", "ValidateAndStage", "PublishPartialCrash"],
        )
        self.assertEqual(res.counterexample[-1][1].output_state, "partial_corrupt")

    def test_checker_finds_shortest_violation_in_cyclic_graph(self):
        edges = {
            0: [("long", 1), ("short", 2)],
            1: [("cycle", 0), ("extra", 3)],
            2: [("violate", 4)],
            3: [("violate", 4)],
            4: [],
        }
        result = mc.check_model(
            "cyclic", [0, 0], edges.__getitem__, {"safe": lambda s: s < 4}
        )
        self.assertEqual(
            result.counterexample, (("Init", 0), ("short", 2), ("violate", 4))
        )
