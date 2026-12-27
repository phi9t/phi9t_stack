# Sources for the engineering task ledger report

[Return to the report](task-ledgers.md)

Reviewed 26 December 2026. These notes summarize 18 first-party sources
from OpenAI and Anthropic. The claim identifiers link the report's
recommendations to the observations behind them. Product documentation
describes interfaces. Engineering accounts describe particular projects.
The Symphony specification link follows the main branch. No deployment
or implementation revision of either vendor was audited.

## Planning and claims

**Fact F1.** OpenAI describes keeping plans and decision histories in the
repository. Its Codex cookbook gives an example where another session can
continue from the plan alone. Its long-horizon example separates requirements,
milestones, operating instructions and current status.
[Harness engineering, repository knowledge](https://openai.com/index/harness-engineering/) ·
[ExecPlans, living plans and design decisions](https://developers.openai.com/cookbook/articles/codex_exec_plans) ·
[Run long horizon tasks with Codex, durable project memory](https://developers.openai.com/blog/run-long-horizon-tasks-with-codex)

**Fact F2.** Anthropic's earlier coding harness used a structured list
of user-visible behaviors, a progress file and an end-to-end check.
It observed premature completion even when narrower checks passed.
Its research system also found that delegated work needed clear objectives,
boundaries, sources and a specified output.
[Effective harnesses, feature list and testing](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents) ·
[Multi-agent research system, delegation](https://www.anthropic.com/research/multi-agent-research-system)

**Fact F3.** OpenAI's Symphony team used tracker state to organize agent
work around deliverables. The specification distinguishes an issue, its
workspace, a worker attempt and the session. Sections 7.4 and 14.3 put
claim decisions under one authority and reconcile before dispatch. Restart
can recover useful work from the tracker and workspace while losing
in-memory retry timers. A normal worker exit can lead to continuation.
[Symphony engineering account](https://openai.com/index/open-source-codex-orchestration-symphony/) ·
[Symphony specification, §§4, 7 and 14](https://github.com/openai/symphony/blob/main/SPEC.md)

**Fact F4.** Anthropic's compiler project used shared claim files.
Agents still converged on the same underlying bug when given one large
failing build. A known-good compiler helped isolate smaller failures.
Claude Code's team documentation separately describes dependencies,
assignment and claiming.
[Parallel compiler project, making parallelism easy](https://www.anthropic.com/research/building-c-compiler) ·
[Claude Code agent teams, assign and claim tasks](https://code.claude.com/docs/en/agent-teams)

## Recovery and review

**Fact F5.** Anthropic describes keeping the session history outside the
execution environment. Its stream recovery procedure opens a new stream,
reads history and discards duplicate events by ID. Its docs also warn
that a previously approved call can still appear to request confirmation.
[Managed Agents architecture, recovering from failure](https://www.anthropic.com/research/managed-agents) ·
[Session event stream, reconnect without missing events](https://platform.claude.com/docs/en/managed-agents/events-and-streaming)

**Fact F6.** OpenAI's Agents SDK guidance describes persisting an interrupted
run's state and resuming it after a decision. Claude Code documents a
completion hook that can keep a task open and return feedback.
[OpenAI guardrails and human review](https://developers.openai.com/api/docs/guides/agents/guardrails-approvals) ·
[Claude Code TaskCompleted](https://code.claude.com/docs/en/hooks#taskcompleted)

**Fact F7.** OpenAI's Symphony account cautions against overly prescriptive
agent roles. Anthropic's application experiments initially used negotiated
criteria and evaluation after each sprint. With a later model the author
removed sprints and evaluated at the end. The value of the evaluator varied
by task. These are experience reports under different conditions.
[Symphony, lessons from scaling](https://openai.com/index/open-source-codex-orchestration-symphony/) ·
[Harness design, removing the sprint construct](https://www.anthropic.com/research/harness-design-long-running-apps)

## Evaluating the evaluator

**Fact F8.** Anthropic distinguishes the resulting environment from the
agent's account. It recommends positive and negative examples, and separates
success at least once in multiple trials from success on every trial.
OpenAI's skills evaluation guide combines deterministic checks with rubric
judgments.
[Demystifying evals, outcomes and balanced problem sets](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) ·
[Testing agent skills systematically](https://developers.openai.com/blog/eval-skills)

**Fact F9.** OpenAI found coding benchmark tests that rejected valid
alternatives or introduced requirements missing from the task. Its
SWE-bench Verified audit concentrated on frequently failed items. Its
later SWE-Bench Pro investigation used separate investigator and human
reviews. Neither audit estimates the error rate of this ledger.
[Verified audit, narrow and wide tests](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/) ·
[Pro audit, evaluation quality](https://openai.com/index/separating-signal-from-noise-coding-evaluations/)

## Case record

These are summarized observations from a local planning exercise on
26 December 2026. The private ledger, worker records and offline verifier
fixtures are outside the skill package. Readers can use the cases to
construct their own tests. They cannot independently audit the original
runs from this package alone.

| Claim | Recorded observation | Limit |
|---|---|---|
| L2 | Six investigations led to five ready tasks, one waiting task and one deferred task. Three worker runs shared one call and thread. The plan checker assigned task types and sources by position and compared task text to a baseline. | A matching snapshot establishes no execution history. The sample shows that a one-to-one join can lose information. |
| L3 | With a complete start and a saved receipt, listing showed an unknown outcome. Appending a partial finish made listing exit 1. Exact receipt lookup exited 0 in both cases. | The fixture simulates file contents. It does not estimate how often writes are interrupted. |
| L4 | The qualification task requested equal geometry and recorded versions. The checker enforced equal agent versions and bundle digests. The offline challenge suite accepted 10 controls and rejected 40 mutations. | The suite checks supplied records. It cannot authenticate a reviewer or establish that a workload ran. |

The report's L1 describes the packaged controller. See the
[controller guide](../../phi9t-execute/references/controller.md) for its
scope and the [executor source](../../phi9t-execute/scripts/executor.py)
for the claim transaction and attempt state checks.

The record preserves the original findings without assuming that the
published projects share a storage engine, a review cadence or a guarantee
of exactly-once execution.
