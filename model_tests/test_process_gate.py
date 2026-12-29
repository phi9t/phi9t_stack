from unittest import TestCase

from vignette.execution import verify, walk
from vignette.language import compile_entity, event

from models.automata.process_gate import ProcessGate


class ProcessGateTests(TestCase):
    def test_clean_lifecycle_and_refusals(self):
        ir = compile_entity(ProcessGate)
        clean = walk(
            ir,
            [
                event(ProcessGate.prepare, isolated=True, clean_base=True),
                event(ProcessGate.execute, valid_agent_digest=True),
                event(ProcessGate.verify_step, passed=True, conflicts_free=True),
                event(ProcessGate.replay, passed=True, commit_unchanged=True),
                event(
                    ProcessGate.land,
                    base_still_matches=True,
                    commit_still_matches=True,
                ),
                event(ProcessGate.retire, force_discard=False),
            ],
        )
        self.assertTrue(clean["terminal"])
        self.assertEqual(clean["states"][-1]["phase"], "retired")
        self.assertTrue(clean["states"][-1]["landed"])

        conflict_refused = walk(
            ir,
            [
                event(ProcessGate.prepare, isolated=True, clean_base=True),
                event(ProcessGate.execute, valid_agent_digest=True),
                event(ProcessGate.verify_step, passed=True, conflicts_free=False),
            ],
        )
        self.assertEqual(conflict_refused["states"][-1]["phase"], "refused")
        self.assertTrue(
            any(k.startswith("land(") for k in conflict_refused["blocked"]),
            conflict_refused["blocked"],
        )
        # Unlanded refused work cannot silently retire without force_discard.
        self.assertIn(
            event(ProcessGate.retire, force_discard=False),
            conflict_refused["blocked"],
        )

        tampered = walk(
            ir,
            [
                event(ProcessGate.prepare, isolated=True, clean_base=True),
                event(ProcessGate.execute, valid_agent_digest=True),
                event(ProcessGate.verify_step, passed=True, conflicts_free=True),
                event(ProcessGate.replay, passed=True, commit_unchanged=False),
            ],
        )
        self.assertEqual(tampered["states"][-1]["phase"], "refused")

        result = verify(ir, termination=True, within={"settles": 5})
        self.assertTrue(result["all_paths_terminate"])
        for name in (
            "clean_land_and_retire",
            "refused_on_conflicts",
            "refused_on_replay_drift",
            "explicit_force_discard",
        ):
            self.assertIn(name, result["covers"])
