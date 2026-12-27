"""Decision to release the dependents of one supervised Automata task."""

from vignette.language import Entity, cover, invariant, require, terminal, transition


class TaskAcceptance(Entity):
    state: str = "running"
    matched: bool = False
    frozen: bool = False
    hard: bool = False
    quality: bool = False

    @transition
    def observe(self, matched: bool, frozen: bool):
        require(self.state == "running")
        self.matched = matched
        self.frozen = frozen
        if not matched:
            self.state = "unknown"
        elif not frozen:
            self.state = "rejected"
        else:
            self.state = "verifying"

    @transition
    def judge(self, valid: bool, hard: bool, quality: bool):
        require(self.state == "verifying")
        self.hard = hard
        self.quality = quality
        if not valid:
            self.state = "check_error"
        elif hard and quality:
            self.state = "accepted"
        else:
            self.state = "rejected"

    @invariant
    def acceptance_requires_all_evidence(self):
        if self.state == "accepted":
            assert self.matched and self.frozen and self.hard and self.quality

    @cover
    def score_cannot_override_failure(self):
        return self.state == "rejected" and self.quality and not self.hard

    @cover
    def missing_receipt_holds_artifact(self):
        return self.state == "unknown" and self.frozen

    @terminal
    def decided(self):
        return self.state in ("unknown", "check_error", "rejected", "accepted")
