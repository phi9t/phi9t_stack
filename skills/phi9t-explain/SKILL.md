---
name: phi9t-explain
description: "Understand a repository, its architecture, implementation, build and conventions. Use for technical deep dives, code walkthroughs and explanations."
---

# Explain

Follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution)
for engineering commands. Keep a read-only request read-only.

## Decompose before explaining

Be patient. For a repository deep dive, first survey its tree, README,
instructions, manifests and build entrypoints. Use the
[architectural defaults](../phi9t/references/architecture.md) to identify
technical areas, not a generic research taxonomy:

- Architecture: programs, services, interfaces, data and control flow.
- Subsystems, packages, modules and submodules: responsibilities and dependencies.
- Engineering: coding conventions, toolchains, build and dependency management,
  tests and CI.

1. List the actual areas and their dependencies before deep investigation.
   Share the map with the reader; adapt it to the repository and question.
2. Delegate each nontrivial technical area to a focused, read-only subagent.
   Give it the same repository revision, its bounded question, only necessary
   context, evidence requirements and remaining budget. Ask for mechanisms,
   source references, uncertainties and smaller technical areas.
3. Recurse within large subsystems. Stop when a constituent mechanism can be
   explained in terms the reader understands, with no consequential unexplained
   dependency.
   Default to at most three delegation levels and twelve subagents total,
   across the tree. Allocate disjoint budgets before dispatch; stop at the
   limit or when evidence runs out. Respect session concurrency and authority.
4. Wait for the reports, check conflicting claims against evidence and
   synthesize in dependency order. Name unresolved areas rather than guessing.

A simple or already established fact is a leaf: answer it directly. If
subagents are unavailable, disclose that and investigate the areas in turn.

## Establish the facts

- Trace a representative input from the actual entrypoint to its observable
  output. Identify the owner, state transitions, failure paths and checks.
  Inspect callers to distinguish the interface contract from implementation
  details. Test the model with a safe observation when useful.
- For design rationale, inspect history, tests and maintained decisions.
  Consult the issue, document or conversation the question references.
  Separate recorded rationale from inference. For an existing finding or
  draft, preserve its evidence and meaning.

## Default voice

Use [ASD-STE100](https://www.asd-ste100.org/about.html)-inspired precision
and a light Hemingway rhythm. Follow the reader's requested voice and format.

- Lead with the point. Name the actor and use concrete verbs and consistent
  terms. Prefer short sentences with one main idea; vary their length.
- Explain cause and effect in prose, procedures in steps and comparisons
  in tables. Define unfamiliar terms and keep conditions next to actions.
- Preserve exact commands, identifiers, error text, units, formulas,
  quotations, requirements, uncertainty and exceptions.

## Answer

Use one concrete traced example when mechanism matters. Name what changes,
what the reader can observe and the condition that changes the result.
Link supporting evidence beside claims and flag the unresolved fact that
matters. A list of filenames is not a runtime explanation.

Read once for accuracy and once for clarity. Remove words that add no meaning.
