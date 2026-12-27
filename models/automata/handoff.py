"""Receipt decision for a completed cohort worker with an intact Estate."""

from vignette.language import Entity, cover, invariant, require, terminal, transition


class CohortHandoff(Entity):
    outer_ok: bool = False
    inner_ok: bool = False
    valid: bool = False
    verdict: str = "unknown"

    @transition
    def observe(self, outer_ok: bool, inner_ok: bool, valid: bool):
        require(self.verdict == "unknown")
        self.outer_ok = outer_ok
        self.inner_ok = inner_ok
        self.valid = valid
        if outer_ok and inner_ok and valid:
            self.verdict = "ok"
        else:
            self.verdict = "failed"

    @invariant
    def success_requires_complete_evidence(self):
        if self.verdict == "ok":
            assert self.outer_ok and self.inner_ok and self.valid

    @cover
    def malformed_output(self):
        return (
            self.outer_ok
            and self.inner_ok
            and not self.valid
            and self.verdict == "failed"
        )

    @cover
    def failed_command(self):
        return (
            self.outer_ok
            and not self.inner_ok
            and self.valid
            and self.verdict == "failed"
        )

    @terminal
    def done(self):
        return self.verdict != "unknown"
