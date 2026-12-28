# RFC 001: Evidence-Driven Agent Engineering with Automata

**Status:** Proposed · **Date:** 2026-12-28

**Decision:** Shape our engineering work around the tools we already have. Do not redesign Automata, build a second scheduler or postpone real engineering until every platform feature is perfect. Instead, conduct serious repository work through Automata, use measured friction and failed cases to drive improvements, and hold the resulting features to a production-quality standard.

This RFC describes how we work, from a human-readable repository roadmap to an independently accepted and integrated engineering increment. It is not authorization to launch another campaign, change live workloads or retire existing files.

This is an operating-model RFC for current Automata work. Existing task-ledger designs remain technical references, not independent implementation mandates.

# 1. Motivation and goals

Our engineering organization has a clear technical direction: make Ciel, Insula and the training/serving stack reliable enough to use every day. The work is often carried out by coding agents. We need the same rigor a strong human engineering team expects: clear objectives, evidence-driven decisions, small changes, independent verification, and maintained mainline code.

Today, we have phi9t_stack methods, supervised custom agents, Automata workspaces and task ledgers, a landing mechanism, Vignette verification, Ciel compute and Pelagos durable execution experiments. The pieces are useful but not uniformly composed. A common operating model should make those pieces useful immediately while exposing genuine gaps.

The goal is **a continuous engineering process, not a predetermined waterfall**. A scout may discover a new blocker, a verifier may falsify a design, a review may demand another implementation pass. The supervisor preserves the overall goal and selects the next useful unit of work.

# 2. Distinguish features, tasks and attempts

| Concept | Definition and owner |
| --- | --- |
| **Feature** | A meaningful, long-lived capability that a repository must provide. Maintained in its TASK.org by the feature owner. |
| **Specification** | The design, assumptions, observable behavior, invariants and acceptance gates for the feature. Kept with the owning code; Vignette where useful. |
| **Task** | A small actionable objective with concrete inputs, output, scope, dependencies and acceptance evidence. Automata's engineering ledger records it. |
| **Claim** | Which authorized worker may execute a particular task within its scope. Assignment and completion are different decisions. |
| **Attempt** | A real execution of a task, with its own identity, exact input revision, environment and receipt. |
| **Evidence** | Immutable or reproducibly identified observations, tests, artifacts, review results, and integration/deployment receipts. |
| **Workspace** | The materialized editable files and execution environment associated with work. Temporary by design, not the source of truth. |

A feature can require many tasks, some sequential, others independent. A task can require several attempts; a new attempt never silently replaces an unresolved one. Completion of a task does not automatically establish completion of its parent feature. A failed task is useful when it correctly exposes a counterexample and preserves reproducible evidence.

The goal is one logical meaning for each record. Existing stores and interfaces can remain until a real mismatch warrants consolidation; we do not require a global database or migration as a prerequisite for using the process.

# 3. The repository-level bar

`TASK.org` is the **human-readable engineering roadmap**, not the queue of every agent action. It should contain a small number of substantial capabilities, understood by the engineer who owns the system.

Examples:

- **Fleet access:** robust managed multiroute access.

- **Metalite:** consistent, authorized direct Kubernetes access to existing allocations.

- **Insula:** gVisor as a first-class execution backend with demonstrated isolation and usable performance.

- **Ciel:** dependable Foundation deployment and a common work-unit lifecycle.

Each feature entry should explain:

1. Why the capability matters, the user-facing outcome and its boundaries.

2. The important technical decisions, contracts and invariants, including explicit non-goals.

3. The measurable acceptance gates, counterexamples and required production-like evidence.

4. Dependencies and open decisions that materially affect delivery.

5. A concise verdict and pointers to the accepted implementation and supporting observations.

A passing simulation, source build or local commit alone is not feature completion. Establish the applicable behavior in the actual supported environment, verify failures and negative controls, land the reviewed change at the accepted canonical repository, and qualify deployment independently. Report experimental, blocked, local-landed, upstream-landed and deployed outcomes distinctly. Preserve traceability to evidence, not an endless operational log embedded in the roadmap.

# 4. Small units of engineering work

A feature owner or supervisor can create different kinds of tasks, depending on what is known:

| Task type | Typical accepted deliverable |
| --- | --- |
| Scout | A focused observation, inventory, trace or carefully bounded experiment, with its scope and uncertainty. |
| Research / design | A decision, alternatives considered, supporting evidence, and an executable or measurable contract where appropriate. |
| Verifier | A reproducible oracle with a known-good control, adversarial wrong answers and a failure case. |
| Implementation / bug fix | A scoped change at the owning source revision plus independently tested behavior. |
| Review | Actionable findings or an explicitly scoped approval, grounded in the actual diff and evidence. |
| Integration | Reviewed changes in the canonical repository, matching receipts, and no unrelated modifications. |
| Deployment | A qualified release exercised in the intended environment with a verified result and clear rollback boundary. |
| Cleanup | An independently verified disposition showing no unique evidence or active dependency is lost. |

These are common task shapes, not mandatory phases. They may overlap. An investigation may result in a decision not to implement anything. A verifier should often precede the proposed fix; a review can identify a missing verifier. Choose the smallest assignment whose result will change the next engineering decision.

**Example:** For robust Metalite access, a scout identifies the failing access boundary; a design task settles the provider-facing contract; a verifier distinguishes a replaced worker from the original; the implementation task fixes the owning provider; an independent review checks the change; and an isolated canary qualifies it. A healthy observation at one point cannot replace these separate checks.

# 5. A small task contract

Reuse Automata's existing `automata.tasks/v1` contract where it fits. It already carries task ID, repository and base revision, worker, objective, scope, dependencies, priority, hard checks, and optional evaluator thresholds. The proposed addition is conceptual traceability from an engineering task to its repository feature; it does not require changing the schema before we can begin.

A task specification should answer these questions:

```text
Feature:      owning repository / durable feature ID
Objective:    what observable result is needed?
Inputs:       exact revision, declared environment, prior evidence
Scope:        allowed paths, effects and resource use
Prerequisites: accepted results from other tasks
Deliverable:  expected result, artifact or candidate revision
Acceptance:   hard checks, independent oracle, scoring if meaningful
Worker:       authorized agent and assignment limits
```

Use the existing scope/objective fields and ledger evidence to record the feature link until a native field has a demonstrated benefit. Do not invent or require a new schema prematurely.

An accepted result must be durable, bound to its original inputs, and usable by a dependent task. A worker cannot waive a hard check with an evaluator score. A test must observe the claimed behavior independently, not merely accept the worker's own declaration. Distinguish check unavailability from a failed result.

Existing mission plans freeze their task graph. For now, use bounded reviewed missions with explicit handoffs between them when scouting changes the plan. Never mutate the task definition in place after dispatch. If this becomes a measured source of friction, evaluate a versioned addition mechanism rather than making the ledger infinitely mutable.

# 6. Execution and ownership

```mermaid
flowchart TD
  R[Repo TASK.org: feature objectives] --> S[Supervisor: decide next work]
  S --> A[Automata: task definitions and evidence]
  A --> E[Pelagos: durable execution where supported]
  E --> C[Ciel: qualified execution environment]
  C --> W[Authorized agent attempt]
  W --> O[Scoped workspace / artifact]
  O --> V[Independent verifier or reviewer]
  V --> A
  A --> L[Guarded landing and deployment]
  L --> R
  V --> S
```

The system boundaries matter:

- **phi9t_stack** supplies engineering methods, review and verification practices, workspace and landing tools. It guides what the agent does; it is not a separate scheduler.

- **Automata** owns the engineering task graph, claims, execution evidence, workspaces and acceptance state. Use its current supervised worker path and task ledger first.

- **Pelagos** provides durable execution of an individual assignment where qualified: persistent intent, progress, interruption handling, bounded retry, cancellation and reconciliation. It does not become a competing engineering task tracker. The current Automata ledger already has useful local durability; do not replace it solely to introduce Pelagos.

- **Ciel** supplies admitted compute and Foundation Insula without requiring an engineering task to understand provider internals.

- **Vignette** models the relevant contracts and checks bounded invariants, not the real-world effects themselves.

The diagram shows desired composition, not a claim that all integrations have already been implemented.

# 7. Supervision and acceptance

The supervisor is responsible for the feature's direction and the quality of accepted increments. Inkodex, Mustang and Qwendo are workers, not a mandatory fixed assignment by model. Assign them based on demonstrated capability and authorized access. Use different or independently scoped workers for consequential implementation and verification where possible. The supervisor checks the evidence rather than assuming that independent model identities imply independent verification.

A typical work sequence:

1. Read the owning repository's roadmap, instructions and current source; select a meaningful feature gap.

2. Reconcile existing tasks, candidates and live work so we don't duplicate owners or effects.

3. Formulate a task that could succeed or fail objectively. Give the worker bounded scope, pinned inputs and the expected deliverable.

4. Execute through the existing supervised path. Preserve the attempt identity, result and independent verifier evidence.

5. Accept, reject or mark uncertain with a concrete reason. Only accepted prerequisite results can unlock dependents.

6. Select the next task using the evidence. Teach recurring mistakes explicitly, then encode stable lessons in a verifier or existing tool where warranted.

7. Integrate and qualify a feature only when its actual gates pass.

A worker exit code is not acceptance. A supervisor's summary is not a receipt. An unrelated successful test does not qualify the candidate. A feature is done only when the actual user-facing capability, including its failure behavior, is established.

# 8. Lifecycle and invariants

```mermaid
stateDiagram-v2
    [*] --> Blocked
    Blocked --> Ready: prerequisites accepted
    Ready --> Claimed
    Claimed --> Executing
    Executing --> Verifying
    Executing --> Uncertain
    Verifying --> Accepted
    Verifying --> Rejected
    Verifying --> Uncertain
    Uncertain --> Verifying: matching result and receipt
    Uncertain --> Retired: effects reconciled
    Rejected --> Ready: approved correction
    Retired --> Ready: approved new attempt
```

This is an illustrative logical state machine; existing CLI state names need not be replaced. Some tasks are initially ready. Acceptance and resource cleanup can require separate evidence and need not occur in the same transaction.

Hard invariants:

- A task's definition and accepted inputs remain attributable to the revision that was actually executed.

- A claim has one authorized owner at a time. Overlapping writable scopes are forbidden or must be deliberately serialized.

- A controller, worker or connection disappearing is not proof that its external work stopped.

- A lost acknowledgment does not authorize a duplicate effect. Reconcile the original attempt using its stable identity before a new one is admitted.

- Only immutable accepted outputs can serve as dependent inputs. Later changes to a worker's workspace must not change the accepted result.

- A failed check is not waived by success elsewhere. A verifier error is not a feature failure or a pass.

- Integration, upstream publication, deployment, application correctness, and resource cleanup are distinct milestones.

- An existing training or serving allocation is not released merely because an engineering attempt ends.

- Policy and repository authority remain intact. Use jj-only repository operations, including test fixtures; do not bypass access or review gates.

# 9. Workspace convention

The user's latest decision is important: **canonical repositories reside in `repos/`; `work/` is ephemeral**. A local integration checkout under work is not the final landing destination. A verified local landing in the canonical repository is distinct from protected upstream publication.

- `repos/`: canonical repositories and their accepted history.

- `work/`: task-owned scratch checkouts, materialized builds and transient execution artifacts; disposable only when verified safe.

- `state/`: durable operational state and references that must survive replacement.

- Existing dispatch and run records may remain where current tools expect them while their ownership and retention semantics are clarified.

Do not assume "clean source checkout" means "safe to delete." A tree can contain a unique ignored receipt, a launcher, a checkpoint or an operator handoff still referenced by a running or unknown consumer. Preserve evidence and necessary artifacts in their appropriate durable homes, verify canonical inclusion and independently reopen the replacement, then retire only the exact owned path under normal policy.

The aim is for `work/` to be genuinely disposable, not for every item currently in it to be arbitrarily removed. No broad cleanup should proceed solely because this RFC describes the desired layout.

# 10. Current implementation: what we can use now

| Capability | Evidence and limits |
| --- | --- |
| Engineering methods | phi9t_stack source provides scout, research, design, codify, debug, verify, review, bootstrap and land methods. |
| Task graph and acceptance | Automata task CLI imports a frozen plan, schedules ready tasks in priority order, stores result snapshots, evaluates hard rules and optional scores, and blocks dependents without acceptance. |
| Local concurrency | SQLite transaction and per-task ownership lock; documented competing-scheduler fixtures. |
| Interruption handling | Local task-ledger fixture tests retained the original result after lost receipt or interrupted verification. Explicit retry is separate from reconciliation. |
| Live supervised task chain | A local trial exercised two dependent supervised worker tasks, independent acceptance checks and resume without duplicate dispatch. Treat historical trial evidence as scoped, not full release qualification. |
| Temporal path | Earlier Mac pilot ran real Codex tasks with a separate Temporal server and verified lost-reply behavior. The native in-process Pelagos engine integrated with the present Automata task CLI and cross-host Linux qualification remain unverified. |
| Full development release | Remaining raw-Git fixture incompatibilities and Linux/portable qualification prevent declaring the full stack shipped. |

See [task contract](../automata-tasks.md), [task-ledger evidence](../evidence/2026-12-26-automata-tasks.md) and [local Temporal pilot evidence](../evidence/2026-12-02-local-temporal-executor.md). Direct inspection of the Pelagos implementation was outside this review. No evidence from an unrelated implementation is imported as proof of composed behavior.

Existing local integration receipts do not prove upstream inclusion or live hardware qualification. Check the exact candidate revision and relevant environment independently.

# 11. Dogfood before rebuilding

The immediate strategy is to apply this model to the engineering work already underway. Do not create a new tool project just because an ideal architecture can be drawn.

A concrete first feature is the already assigned **canonical-repository landing and ephemeral-workspace enforcement**. The existing owner should divide the work into:

- Read-only inventory of actual trees, pending revisions, durable evidence, references and current consumers.

- A verifier for safe disposition, including a clean eligible tree and an equally clean tree with unique evidence or an active consumer that must not be retired.

- Implementation at existing landing and workspace-retirement entrypoints, not a parallel tool.

- Independent review, exact normal landing and targeted cleanup only after acceptance.

Published operator and release handoffs, prior active training launcher references, and unlanded tasks must remain usable or be explicitly superseded. The owner's task is already assigned; this RFC creates no duplicate dispatch.

The next representative feature can be **Ciel access reliability**: trace an existing provider operation, model the identity and uncertain-effect contract, implement its check, repair a bounded failure, independently review it and qualify an isolated real canary. Preserve active allocations. This tests the full engineering process without spending GPU time on an unqualified launch path.

Apply the same process to training, serving, compiler/runtime or agentic-sandbox features. Record friction as evidence: time spent preparing a task, resolving its workspace, accessing inputs, worker attempts, verifier runtime, wait time, integration time, and where the process required human intervention. Improve the bottleneck at its owning boundary; don't invent another layer.

# 12. Acceptance of the engineering workflow itself

The RFC's operating model should pass these tests before being declared mature:

| Check | Required observation |
| --- | --- |
| Feature traceability | Every accepted small task points to its parent roadmap feature and exact input/result evidence. |
| Adaptive planning | A scout discovers a new requirement; a reviewed follow-on mission incorporates it without rewriting accepted history. |
| Independent quality | A plausible but wrong artifact fails the verifier; the correct artifact passes; a broken checker cannot accept work. |
| Concurrency | Independent workers proceed without interfering with each other's owned checkouts or claims. |
| Durable execution | Interrupt a disposable task after effect but before acknowledgment; observe the same logical effect once, with a reconciled result or uncertainty held. |
| Portability | A representative workflow runs on authorized Linux compute using the exact qualified environment, without implicit local-path or laptop dependencies. |
| Landing and cleanup | Review establishes the correct canonical revision; unique evidence and active consumers are protected before workspace retirement. |
| Feature completion | The actual user-facing behavior passes in a real supported environment, with measured results and adversarial controls. |

Start with the existing CLI and local ledger. Expand orchestration only as necessary to meet these checks; if repeated interruptions or cross-host placement make the present mechanism insufficient, qualify the Pelagos adapter against the same task/attempt contract. Use Vignette to model the relevant boundaries and independent executable tests to verify actual behavior.

The best signal is not the number of agents or task records created, but independently accepted engineering outcomes, useful progress per unit of time, and the reduction of duplicated work, uncertain effects, and manual intervention.

# 13. Decisions and non-goals

**Proposed decisions**

- High-level feature goals and quality gates belong in repository TASK.org files.

- Decompose work into small, independently checkable tasks as evidence dictates.

- Use the current Automata shape and phi9t_stack methods. Start with available worker and ledger capabilities; incrementally improve real bottlenecks.

- Keep Pelagos as a durable execution substrate, Ciel as compute substrate, and Vignette as executable specification/verification language.

- Treat canonical landing, release and deployment as distinct verified milestones.

**Non-goals**

- No new engineering scheduler, monolithic control plane or universal workflow DSL.

- No forced migration of every ledger or workspace before beginning real work.

- No premature implementation of native Pelagos integration merely to satisfy the diagram.

- No mandatory waterfall, agent quotas or arbitrary parallelism.

- No blanket retirement of workspaces, no policy bypass, and no claim of production readiness without evidence.

**Open questions to resolve by dogfooding:** Which task categories need stronger reusable verification? Which current task-ledger limitations actually prevent progress? When does dynamic mission creation become costly? Can the exact same accepted execution contract be driven by the existing embedded Pelagos interface on Linux? Decisions about consolidation should follow measured outcomes.

# References

- [Automata protocol](../automata-protocol.md)
- [Automata tasks](../automata-tasks.md)
- [Task ledger evidence](../evidence/2026-12-26-automata-tasks.md)
- [Local Temporal executor evidence](../evidence/2026-12-02-local-temporal-executor.md)
- [Landing lane](../design/2026-10-29-landing-lane.md)
- [Dogfooding](../dogfooding.md)

**Conclusion:** We should change how we conduct real engineering before changing the machinery. The process earns its architecture through use.
