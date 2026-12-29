"""Codified Automata end-to-end engineering process gate."""

from typing import Literal

from vignette.language import (
    Entity,
    cover,
    invariant,
    require,
    response,
    terminal,
    transition,
)


class ProcessGate(Entity):
    """Only isolated, verified, replayed, commit-bound work may land and retire."""

    phase: Literal[
        "idle",
        "prepared",
        "executed",
        "verified",
        "replayed",
        "landed",
        "retired",
        "refused",
    ] = "idle"
    isolated_worktree: bool = False
    base_matches: bool = False
    agent_digest_ok: bool = False
    conflicts_free: bool = False
    verifier_passed: bool = False
    commit_matches: bool = False
    replay_passed: bool = False
    landed: bool = False
    force_discard: bool = False

    @transition
    def prepare(self, isolated: bool, clean_base: bool):
        require(self.phase == "idle")
        if isolated and clean_base:
            self.isolated_worktree = True
            self.base_matches = True
            self.phase = "prepared"
        else:
            self.phase = "refused"

    @transition
    def execute(self, valid_agent_digest: bool):
        require(self.phase == "prepared" and self.isolated_worktree)
        if valid_agent_digest:
            self.agent_digest_ok = True
            self.phase = "executed"
        else:
            self.phase = "refused"

    @transition
    def verify_step(self, passed: bool, conflicts_free: bool):
        require(self.phase == "executed" and self.agent_digest_ok)
        self.verifier_passed = passed
        self.conflicts_free = conflicts_free
        if passed and conflicts_free:
            self.commit_matches = True
            self.phase = "verified"
        else:
            self.phase = "refused"

    @transition
    def replay(self, passed: bool, commit_unchanged: bool):
        require(self.phase == "verified" and self.verifier_passed)
        self.replay_passed = passed
        self.commit_matches = commit_unchanged
        if passed and commit_unchanged:
            self.phase = "replayed"
        else:
            self.phase = "refused"

    @transition
    def land(self, base_still_matches: bool, commit_still_matches: bool):
        require(self.phase == "replayed" and self.replay_passed)
        if base_still_matches and commit_still_matches and self.conflicts_free:
            self.landed = True
            self.phase = "landed"
        else:
            self.phase = "refused"

    @transition
    def retire(self, force_discard: bool):
        require(self.phase in ("landed", "refused"))
        require(self.landed or force_discard)
        if not self.landed:
            self.force_discard = True
        self.phase = "retired"

    @invariant
    def no_unverified_landing(self):
        if self.phase in ("landed", "retired") and not self.force_discard:
            assert self.isolated_worktree
            assert self.base_matches
            assert self.agent_digest_ok
            assert self.verifier_passed
            assert self.conflicts_free
            assert self.commit_matches
            assert self.replay_passed
            assert self.landed

    @invariant
    def no_silent_discard(self):
        if self.phase == "retired" and not self.landed:
            assert self.force_discard

    @cover
    def clean_land_and_retire(self):
        return self.phase == "retired" and self.landed and not self.force_discard

    @cover
    def refused_on_conflicts(self):
        return (
            self.phase == "refused" and self.verifier_passed and not self.conflicts_free
        )

    @cover
    def refused_on_replay_drift(self):
        return (
            self.phase == "refused"
            and self.verifier_passed
            and self.conflicts_free
            and self.replay_passed
            and not self.commit_matches
        )

    @cover
    def explicit_force_discard(self):
        return self.phase == "retired" and self.force_discard and not self.landed

    @response
    def settles(self):
        return self.phase == "prepared", self.phase in ("retired", "refused")

    @terminal
    def closed(self):
        return self.phase == "retired"
