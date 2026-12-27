"""Two attempts in one or two threads. Observe the first thread's ledger."""

from vignette.language import Entity, cover, invariant, require, terminal, transition


class ThreadView(Entity):
    bound: bool = False
    shared: bool = False
    a: int = 0
    b: int = 0
    latest: str = "none"
    outstanding: int = 0
    completed: int = 0

    @transition
    def bind(self, shared: bool):
        require(not self.bound)
        self.bound = True
        self.shared = shared

    @transition
    def start_a(self):
        require(self.bound and self.a == 0)
        self.a = 1
        self.latest = "a"
        self.outstanding += 1

    @transition
    def start_b(self):
        require(self.bound and self.b == 0)
        self.b = 1
        if self.shared:
            self.latest = "b"
            self.outstanding += 1

    @transition
    def finish_a(self):
        require(self.a == 1)
        self.a = 2
        self.latest = "a"
        self.outstanding -= 1
        self.completed += 1

    @transition
    def finish_b(self):
        require(self.b == 1)
        self.b = 2
        if self.shared:
            self.latest = "b"
            self.outstanding -= 1
            self.completed += 1

    @invariant
    def visible_attempts(self):
        if self.shared:
            assert self.outstanding + 2 * self.completed == self.a + self.b
        else:
            assert self.outstanding + 2 * self.completed == self.a
            assert self.latest != "b"
        assert self.outstanding >= 0

    @invariant
    def unrelated_events_are_invisible(self, before):
        if self.b != before.b and not self.shared:
            assert self.latest == before.latest
            assert self.outstanding == before.outstanding
            assert self.completed == before.completed

    @cover
    def overlap(self):
        return self.outstanding == 2

    @cover
    def reverse_completion(self):
        return self.shared and self.a == 2 and self.b == 2 and self.latest == "a"

    @terminal
    def done(self):
        return self.a == 2 and self.b == 2
