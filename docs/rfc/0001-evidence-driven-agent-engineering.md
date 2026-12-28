# RFC 001: Evidence-driven agent engineering with Automata

**Status:** Proposed · **Date:** 2026-12-28

**Decision:** Use the Automata machinery we have to ship real features. Keep three distinct records: repository feature roadmaps and RFCs, engineering tasks, and free-form discussions. Improve tools only when real work exposes friction.

**One task ledger.** Use direct work or `automata delegate` for small assignments and `automata task` for coordinated work. Retire legacy Joint Dispatch only after reconciling existing consumers.

## 1. Repository: TASK.org and RFCs

| Record | Purpose |
| --- | --- |
| Feature | User-facing capability and measurable done criteria in `TASK.org`. |
| Specification | Design, assumptions, observable behavior and acceptance gates in an owning repo RFC; Vignette where useful. |
| Task | Bounded engineering action tracked by Automata when coordination is needed. |

Use the same high-level Org structure across repositories. Keep only feature outcomes, states, acceptance, design links, blockers and qualifying evidence. Do not create per-feature `.scratch/<feature>/plan.org` files; no attempt history, worker claims or transient logs in `TASK.org`.

```text
#+TITLE: <repo> feature roadmap
#+TODO: TODO ACTIVE BLOCKED | DONE CANCELED

* Purpose and boundaries
<What this repo owns; link to design.>

* Features
** TODO INS-001 First-class gVisor backend
- Outcome: Run supported Insula workloads via gVisor.
- Acceptance: Isolation, runtime parity, latency/throughput gates.
- RFC/design: <link>
- Dependencies/blockers: <if any>
- Evidence: <accepted revision and qualification>
```

The stable feature ID links the roadmap to Automata tasks and discussion topics. `DONE` means the feature's actual acceptance criteria passed, not merely a worker finished.

## 2. Agent execution tasks

Choose the smallest next work unit: scout, design, verifier, implementation, review, integration, deployment or cleanup. These are examples, not stages. The caller chooses an objective and checks the result; Automata enforces worker/model policy before launch and records receipts in `~/automata/runs/`.

```text
Feature:    repo / feature ID
Objective:  observable deliverable
Inputs:     exact source and relevant evidence
Scope:      allowed paths and effects
Acceptance: checks appropriate to risk
Depends:    accepted prerequisites, if any
Worker:     authorized agent
```

Use the existing [`automata.tasks/v1` contract](../automata-tasks.md) for coordinated work. Independent verification establishes acceptance; a worker's summary or successful exit alone is insufficient. Reconcile uncertain attempts before retrying. Keep task/attempt records and receipts in Automata, not the repository roadmap.

## 3. Automata verbs

| Intent | Existing command |
| --- | --- |
| Discover and inspect repos | `list`, `path`, `status`, `audit`, `doctor` |
| Prepare or update sources/workspaces | `sync`, `update`, `hydrate-profile`, `assemble`, `hydrate`, `estate` |
| Run repository commands | `exec` |
| Delegate and inspect workers | `workers`, `delegate`, `runs`, `inspect` |
| Coordinate tasks | `task init`, `board`, `run`, `show`, `resume`, `retry`, `retire` |
| Integrate verified work | `land`, `mainline` |
| Discover providers | `providers` |

**phi9t_stack** supplies the methods and CLI implementation; use a relevant skill, not a mandatory sequence.

**Automata** owns the execution-facing workspace and task records. `task run` claims a ready task in the existing per-mission ledger; `resume` reconciles without relaunching. Use task machinery only where its cost is justified.

**Pelagos** provides native Insula lifecycle and optional embedded durable execution; Ciel supplies compute, and Vignette supports formal specification. None is a mandatory engineering layer.

## 4. Notes and discussions

Use the top-level `~/automata/notes/` directory for free-form human/agent collaboration, technical questions, research notes and draft RFCs. Group by repo (`notes/<repo>/<topic>.md`) or dated topic (`notes/YYYY-MM-DD-<topic>.md`); retain author, time, reply-to and optional task/run references. Do not force prose, code, equations, diagrams or attachments into a rigid schema.

Workers contribute scoped findings, reviews and draft changes independently. One RFC owner gathers contributions, updates the draft and records decisions. Promote actionable assignments into Automata and accepted RFCs into the owning repo. Notes are durable, not disposable scratch.

## 5. Verify and land

`repos/` is canonical; `work/` is ephemeral; `state/` holds durable operational records. Follow the workspace's `AGENTS.md` and [repository instructions](../../AGENTS.md). Land verified changes into canonical repositories; check for unique evidence, unlanded changes and active consumers before retiring workspaces. Local landing, upstream publication and deployment remain distinct.

**Dogfood:** Ship two or three real features cleanly using these practices. Fix only concrete bottlenecks. No new scheduler, state machine or platform rebuild is a prerequisite.
