---
name: phi9t-verify
description: "Verify research claims and inference derivations, exercise task results and instruction handoffs through their real entrypoints, or maintain a project behavior map. Use for independent evidence checks and before declaring a result complete."
---

# Verify the result

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people.

Resolve the exact artifact and claims under review. State full coverage or the
specific claims/journeys selected; list everything left unchecked. Use evidence
independent of the producer's summary. A separate agent can perform this method
when delegation is authorized, but another agent's agreement is not proof.

Distinguish independent execution of a check, independent assessment of its
assumptions, and independent authority over acceptance. Another model does not
automatically provide any of these. State which the available workflow supplies;
a cooperative pinned check is not a separate approval or security authority.

Check the oracle as well as the candidate: does the test observe the claimed
user operation, use the owning program's actual contract and reveal relevant
failure effects? Investigate an oracle mismatch before changing product behavior
to satisfy it. A passing check or accurate report can still miss the user's
purpose; establish whether the substantive result answers the original request.

For scout/research reports or conclusions drawn from a prototype, read
[claim verification](references/claims.md). For executable behavior, follow the
runtime path below. Use both when a conclusion depends on measured behavior.
Verification is read-only apart from evidence and owned test state unless fixes
are separately in scope. Report defects without silently changing the candidate.

## Verify an instruction or skill handoff

Give a fresh reader a representative task through the entrypoint people use.
Decide beforehand what the reader should produce and how to check it. Supply
the normal inputs and permissions. Keep the expected answer and downstream
method names out of the prompt when testing route selection.

Inspect the paths the reader actually opened and the work they returned.
Replay the decisive step. For a direct skill invocation, check that its
references resolve from the installed package. To test a revision, repeat the
same task and inputs on both versions. Record navigation failures even when
the reader eventually finds the answer. Report which path and task the trial
establishes.

For a routing change include explicit use, a natural request and a near
miss where the method should stay idle. Separate discovery, navigation and
result quality. Check the visible names in the target runtime. A description
may be absent. Keep the old version as a control and include an unaided
baseline when testing whether a method adds value. Count missing answers.
For a disputed change repeat paired trials on a held-out task before claiming
a general improvement. See the [comparison playbook](../phi9t-pstack/poteto-mode/playbooks/eval.md).

## Verify executable behavior

Use a verification ladder. Cheap checks such as static analysis, builds, unit
tests, component tests and source review give early signals and help find faults
quickly. Run the useful ones before expensive checks; choose them by the claim
and risk rather than requiring every layer for every task.

**For coding and executable system behavior, real end-to-end verification is
the final acceptance mechanism.** Drive the actual user entrypoint through the relevant
components and integrations to the observable result and side effects. Confirm
the candidate, environment and dependencies match the claim. Cheaper passes do
not replace this proof. A simulated external dependency proves a narrower
boundary, not the real integration. When the real path cannot run, report the
early signals and the missing end-to-end proof; keep acceptance unverified.

An end-to-end pass establishes the exercised behavior under the observed
conditions. It does not prove all inputs, environments or future runs. Keep the
acceptance claim within that scope. When a deliverable supports distinct
packaging/input paths or runtime backends, a pass on one path qualifies only
that path; exercise each supported path end-to-end or explicitly record
unexercised paths as coverage gaps.

Choose the qualified execution path using the shared
[execution defaults](../phi9t/references/architecture.md#2-insula-execution).

Define the claim and the observation that could disprove it. Resolve the exact
candidate, input and runtime. Read the target's actual check entrypoints and
prerequisites. Run the relevant checks, inspect full results and conditional skips,
and exercise the changed behavior through its public interface.

Check the important refusal or failure path, including forbidden side effects.
Use fakes at owned external boundaries when needed and state what they exclude.
A source-string assertion, metadata check, build or an agent's self-report cannot
substitute for the behavior it does not exercise.

Retain commands, source/runtime identity, inputs, exits, observed outputs and
coverage gaps in the target's existing evidence location. Keep evidence after
cleanup. Before creating remote test artifacts, check both free bytes and free
inodes on target scratch mounts and bound remote probes with explicit timeouts.
Confirm run-owned processes, accelerator memory and fixtures are accounted for,
unsealing read-only artifacts before teardown. Report verified, failed, blocked
or inconclusive as appropriate; a partial pass stays partial. Historical
evidence identifies an earlier result. Reassess its applicability when relevant
code, dependencies, configuration or assumptions change; an unrelated edit need
not invalidate every previous observation.

For maintaining an existing packet, read [maintenance](references/maintenance.md).
For a repository without a usable path, use [bootstrap](../phi9t-bootstrap/SKILL.md).
