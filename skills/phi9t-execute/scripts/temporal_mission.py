"""The replayable part of a phi9t mission."""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError


@workflow.defn(name="phi9t-mission-v1")
class Mission:
    def __init__(self) -> None:
        self.resume_count = 0
        self.task = None
        self.blocked = None

    @workflow.signal
    def resume(self) -> None:
        self.resume_count += 1

    @workflow.query
    def progress(self) -> dict[str, str | None]:
        return {"task": self.task, "blocked": self.blocked}

    @workflow.run
    async def run(self, tasks: list[str], timeout: float) -> None:
        for task in tasks:
            self.task = task
            while True:
                previous = self.resume_count
                self.blocked = None
                try:
                    state = await workflow.execute_activity(
                        "phi9t-advance-v1",
                        args=[task, timeout],
                        result_type=str,
                        start_to_close_timeout=timedelta(seconds=5 * timeout + 10),
                        retry_policy=RetryPolicy(maximum_attempts=3),
                    )
                except ActivityError:
                    state = "activity_failed"
                if state == "accepted":
                    break
                self.blocked = state
                await workflow.wait_condition(lambda: self.resume_count != previous)
        self.task = None
