---
name: phi9t-explain
description: "Understand a repository's core algorithms, system behavior, invariants, boundaries and engineering conventions. Use for technical deep dives and code walkthroughs."
---

# Explain

Follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution)
for engineering commands. Keep a read-only request read-only.

## Lead with why

Before describing the architecture, explain what problem the subject solves,
who needs it, and why its approach matters. State this in a few sentences,
using evidence rather than marketing claims. Apply the same principle to each
major subsystem or package; do not repeat the repository-level motivation.

## Decompose before explaining

Be patient. For a repository deep dive, first survey its tree, README,
instructions, manifests and build entrypoints. Use the
[architectural defaults](../phi9t/references/architecture.md) to identify
technical areas, not a generic research taxonomy:

- Core algorithms: inputs, outputs, essential computation, data structures
  and complexity where relevant.
- Core system behavior: programs, services, data/control flow, state machines,
  transitions, invariants, failure semantics and system boundaries.
- Subsystems, packages, modules and submodules: responsibilities and dependencies.
- Supporting engineering: conventions, toolchains, build and dependency
  management, tests and CI.

Distinguish essential behavior from boilerplate, adapters and supporting
infrastructure by tracing what owns an observable effect or invariant, not
by filename or size. Infrastructure that determines semantics is core.

1. List the actual areas and their dependencies before deep investigation.
   Mark core versus supporting areas; prioritize the core. Share the map
   with the reader and adapt it to the repository and question.
2. Delegate each nontrivial technical area to a focused, read-only subagent.
   Give it the same repository revision, its bounded question, only necessary
   context, evidence requirements and remaining budget. Ask for mechanisms,
   source references, uncertainties and smaller technical areas.
3. Recurse within large subsystems. Stop when a constituent mechanism can be
   explained in terms the reader understands, with no consequential unexplained
   dependency.
   Default to at most two delegation levels below the root and six subagents
   total across the tree. Allocate disjoint budgets before dispatch; stop at the
   limit or when evidence runs out. Respect session concurrency and authority.
4. Wait for the reports, check conflicting claims against evidence and
   synthesize in dependency order. Name unresolved areas rather than guessing.

A simple or already established fact is a leaf: answer it directly. If
subagents are unavailable, disclose that and investigate the areas in turn.

## Establish the facts

- Trace a representative input from the actual entrypoint to its observable
  output. Extract the essential algorithm as equations or pseudocode when
  helpful. Omit glue that does not change the computation.
- For stateful behavior, derive states, events, guarded transitions, effects
  and invariants from implementation and tests. Identify who owns each
  invariant, where it is enforced, and failure paths that could violate it.
- At each system boundary, identify the owner, interface, data contract and
  assumptions. Inspect callers to distinguish contract from incidental
  implementation. Test the model with a safe observation when useful.
- For design rationale, inspect history, tests and maintained decisions.
  Consult the issue, document or conversation the question references.
  Separate recorded rationale from inference. For an existing finding or
  draft, preserve its evidence and meaning.

## Default voice

Use [ASD-STE100](https://www.asd-ste100.org/about.html)-inspired precision
and a light Hemingway rhythm. Follow the reader's requested voice and format.

- Lead with why, then the point. Name the actor and use concrete verbs and consistent
  terms. Prefer short sentences with one main idea; vary their length.
- Explain cause and effect in prose, procedures in steps and comparisons
  in tables. Define unfamiliar terms and keep conditions next to actions.
- Preserve exact commands, identifiers, error text, units, formulas,
  quotations, requirements, uncertainty and exceptions.

## Answer

Lead with why, then explain the essential algorithms and system behavior,
not an infrastructure tour. Synthesize the subagent findings; do not concatenate
their reports. Prioritize the few mechanisms that explain the system. Use one
concrete traced example when useful, naming what changes, what the reader can
observe and the condition that changes the result. Summarize supporting
infrastructure only when it matters. Link evidence beside claims and flag
material uncertainties. A list of filenames is not a runtime explanation.

Aim for 600–1,000 words for a broad repository overview and less for a focused
question; go deeper when the reader asks or precision requires it. This is a
budget, not a minimum. Avoid repeated summaries and decorative diagrams.
Read once for accuracy and once for clarity. Remove words that add no meaning.
