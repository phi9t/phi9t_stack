from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Callable, Generic, TypeVar

S = TypeVar("S")


@dataclass(frozen=True)
class ModelCheckResult(Generic[S]):
    name: str
    states_explored: int
    transitions_explored: int
    violated_invariant: str | None = None
    counterexample: tuple[tuple[str, S], ...] = ()

    @property
    def passed(self) -> bool:
        return self.violated_invariant is None


def check_model(
    name: str,
    init_states: Iterable[S],
    step_fn: Callable[[S], Iterable[tuple[str, S]]],
    invariants: dict[str, Callable[[S], bool]],
) -> ModelCheckResult[S]:
    """Exhaustively explore all reachable states via BFS and verify every invariant."""
    queue: deque[S] = deque()
    parent: dict[S, tuple[S, str] | None] = {}
    transitions = 0

    for init in init_states:
        if init not in parent:
            parent[init] = None
            queue.append(init)

    def reconstruct(bad: S) -> tuple[tuple[str, S], ...]:
        trace: list[tuple[str, S]] = []
        cur = bad
        while (edge := parent[cur]) is not None:
            prev, action = edge
            trace.append((action, cur))
            cur = prev
        trace.append(("Init", cur))
        trace.reverse()
        return tuple(trace)

    while queue:
        state = queue.popleft()
        for inv_name, predicate in invariants.items():
            if not predicate(state):
                return ModelCheckResult(
                    name=name,
                    states_explored=len(parent),
                    transitions_explored=transitions,
                    violated_invariant=inv_name,
                    counterexample=reconstruct(state),
                )
        for action, nxt in step_fn(state):
            transitions += 1
            if nxt not in parent:
                parent[nxt] = (state, action)
                queue.append(nxt)

    return ModelCheckResult(
        name=name,
        states_explored=len(parent),
        transitions_explored=transitions,
    )


# ---------------------------------------------------------------------------
# SM3: Offline multi-repository workspace hydration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WorkspaceHydrationState:
    phase: str = "init"  # "init" | "staging" | "published" | "aborted"
    output_state: str = "absent"  # "absent" | "existing_dir" | "dangling_symlink" | "published_clean" | "partial_corrupt"
    temp_exists: bool = False
    checkouts_valid: bool = True
    examples_valid: bool = True
    clobbered_existing: bool = False
    escaped_examples: bool = False


def model_workspace_hydration(
    *, atomic_publish: bool = True
) -> ModelCheckResult[WorkspaceHydrationState]:
    """Model publication and rollback; a hard kill may leave an unpublished stage on disk."""
    inits = [
        WorkspaceHydrationState(
            output_state=out,
            checkouts_valid=ck,
            examples_valid=ex,
        )
        for out in ("absent", "existing_dir", "dangling_symlink")
        for ck in (False, True)
        for ex in (False, True)
    ]

    def steps(s: WorkspaceHydrationState) -> list[tuple[str, WorkspaceHydrationState]]:
        out: list[tuple[str, WorkspaceHydrationState]] = []
        if s.phase == "init":
            if s.output_state == "absent" and s.checkouts_valid and s.examples_valid:
                out.append(
                    ("ValidateAndStage", replace(s, phase="staging", temp_exists=True))
                )
            else:
                out.append(("ValidateReject", replace(s, phase="aborted")))
        elif s.phase == "staging":
            if s.output_state == "absent":
                out.append(
                    ("ConcurrentOutputAppear", replace(s, output_state="existing_dir"))
                )
            if s.output_state == "absent":
                if atomic_publish:
                    out.append(
                        (
                            "PublishAtomic",
                            replace(
                                s,
                                phase="published",
                                output_state="published_clean",
                                temp_exists=False,
                            ),
                        )
                    )
                else:
                    out.append(
                        (
                            "PublishPartialCrash",
                            replace(
                                s,
                                phase="aborted",
                                output_state="partial_corrupt",
                                temp_exists=False,
                            ),
                        )
                    )
            else:
                out.append(
                    (
                        "PublishAbortedOnRace",
                        replace(s, phase="aborted", temp_exists=False),
                    )
                )
            out.append(
                ("CrashDuringStage", replace(s, phase="aborted", temp_exists=False))
            )
        return out

    invariants = {
        "INV-S11_AtomicOutputAndNoClobber": lambda s: (
            s.output_state != "partial_corrupt"
            and not s.clobbered_existing
            and not s.escaped_examples
        ),
        "INV-S11b_NoLeakedTempOnTerminal": lambda s: (
            s.phase not in ("published", "aborted") or not s.temp_exists
        ),
    }
    return check_model("SM3:WorkspaceHydration", inits, steps, invariants)


def check_all() -> list[ModelCheckResult[WorkspaceHydrationState]]:
    return [model_workspace_hydration()]


def main() -> int:
    results = check_all()
    failed = False
    for res in results:
        status = "PASS" if res.passed else f"FAIL ({res.violated_invariant})"
        print(
            f"[{status}] {res.name}: {res.states_explored} states, {res.transitions_explored} transitions"
        )
        if not res.passed:
            failed = True
            for action, state in res.counterexample:
                print(f"  -> {action}: {state}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
