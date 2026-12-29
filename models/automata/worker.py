"""One authorized worker attempt, observed through the supervisor and ledger."""

from vignette.language import (
    Entity,
    cover,
    invariant,
    require,
    response,
    terminal,
    transition,
)


class WorkerEstate(Entity):
    phase: str = "requested"
    private: bool = False
    started: bool = False
    same_estate: bool = True
    result: str = "unknown"
    receipt: str = "none"
    visible: str = "none"

    @transition
    def admit(self, permitted: bool):
        require(self.phase == "requested")
        if permitted:
            self.private = True
            self.phase = "prepared"
        else:
            self.phase = "refused"

    @transition
    def record_start(self):
        require(self.phase == "prepared")
        self.started = True
        self.visible = "unknown"
        self.phase = "running"

    @transition(result=("ok", "failed", "timeout", "verify_failed"))
    def settle(self, result: str, intact: bool):
        require(self.phase == "running")
        self.same_estate = intact
        self.result = result
        self.phase = "observed"

    @transition
    def publish(self):
        require(self.phase == "observed")
        if self.same_estate:
            self.receipt = self.result
        else:
            self.receipt = "estate_invalid"
        self.phase = "recorded"

    @transition
    def finish(self):
        require(self.phase == "recorded")
        self.visible = self.receipt
        self.phase = "finished"

    @transition
    def interrupt(self):
        require(self.phase in ("running", "observed", "recorded"))
        self.phase = "interrupted"

    @invariant
    def private_before_dispatch(self):
        if self.started:
            assert self.private
        if self.phase == "refused":
            assert not self.started and not self.private

    @invariant
    def ledger_only_reports_published_results(self):
        if self.phase == "finished":
            assert self.visible == self.receipt and self.receipt != "none"
        elif self.started:
            assert self.visible == "unknown"
        else:
            assert self.visible == "none"

    @invariant
    def successful_evidence(self):
        if self.receipt == "ok":
            assert self.started and self.same_estate and self.result == "ok"
        if not self.same_estate:
            assert self.receipt in ("none", "estate_invalid")

    @response
    def accounted(self):
        return self.started, self.phase in ("interrupted", "finished")

    @cover
    def replaced_output(self):
        return self.result == "ok" and self.visible == "estate_invalid"

    @cover
    def interrupted_after_receipt(self):
        return self.phase == "interrupted" and self.receipt == "ok"

    @cover
    def clean_success(self):
        return self.visible == "ok"

    @terminal
    def done(self):
        return self.phase in ("refused", "finished", "interrupted")


class DispatchClaim(Entity):
    """Three callers share one retained run directory, even after reply loss."""

    callers: int = 0
    starts: int = 0
    refusals: int = 0
    reserved: bool = False
    lost: bool = False

    @transition
    def claim(self, lose_reply: bool):
        require(self.callers < 3)
        self.callers += 1
        if self.reserved:
            self.refusals += 1
        else:
            self.reserved = True
            self.starts += 1
            self.lost = lose_reply

    @invariant
    def one_start(self):
        assert self.starts <= 1
        assert self.starts + self.refusals == self.callers

    @cover
    def lost_first_reply(self):
        return self.lost and self.refusals == 2

    @terminal
    def complete(self):
        return self.callers == 3
