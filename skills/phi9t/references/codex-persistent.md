# What persists in Codex?

Reviewed 26 December 2026 · [Engineering guide](long-horizon.md) · [Ledger report](task-ledgers.md)

A migration is halfway through. You ask why one test failed. Codex answers
and keeps working. Later the terminal disappears while a worker writes
its result. Should the next session start the worker again?

**Inference C1.** Use Persistent mode for sustained attention and iteration.
Recover the worker by its original identity before considering another start.

**Derivation.** C2–C6 describe conversation behavior, timing and history.
C7 requires the caller to reconcile its own effects. C8–C9 show what the
stack can actually resolve. A missing reply is compatible with a successful
write. More time to reason cannot distinguish those histories.

## Identify the surface first

**Fact C2.** The [long-running work guide](https://developers.openai.com/codex/long-running-work)
describes the following controls. The [CLI changelog](https://learn.chatgpt.com/docs/changelog)
adds a version-specific qualification on 15 December 2026 in 0.178.0.
The local CLI reported 0.180.0. The following source links pin its public
release tag to commit cc8ab2ea5654. The installed binary was not rebuilt
or compared byte for byte. Model access and live behavior were not tested.

| Surface | How to recognize it | What to expect |
|---|---|---|
| Supported desktop chat | Enable Persistent mode in General settings, select GPT-6.3 Astra and the infinity control | Fixed effort while enabled. The supported desktop commands can enable it without creating a separate goal. Steering can leave the original work active in the same turn. |
| Eligible CLI chat | Look for the Persistent control. Enter bare `/goal`, then send the task. `/persistent` toggles the mode. | The changelog documents Tab for steering, including during sleep. C3 explains why text after the command is ambiguous across clients. |
| Goal workflow | A separately editable goal with pause, resume and clear controls | The [Goals cookbook](https://developers.openai.com/cookbook/examples/codex/using_goals_in_codex) describes a continuing objective. The guide describes Goal mode in the IDE and on other desktop models. |
| Web chat | Continue in the same chat with explicit criteria | The guide recommends a higher reasoning setting for longer work. It does not establish CLI command support on the web. |
| Noninteractive CLI | A process emitting events or a final answer | Record thread and turn identities. Use the documented resume path for a saved session. |
| Responses API | The application supplies persistent reasoning settings and a hosted clock | A beta request contract with its own continuation and deadline rules. See C6–C7. |

**Fact C3.** The CLI [dispatcher](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/tui/src/chatwidget/slash_dispatch.rs#L481-L490)
checks availability. [Command tests](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/tui/src/chatwidget/tests/slash_commands.rs#L977-L1195)
exercise model selection, restoring a supported effort on disable and
falling back to the model default. With the persistent catalog, a typed
`/goal improve benchmark coverage` is preserved as user text. A saved
quick dial containing that objective is refused in another test. The
[queued command cases](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/tui/src/chatwidget/tests/slash_commands.rs#L264-L336)
cover a catalog change between queueing and dispatch. Inspect the selected
mode after a switch. The literal prompt alone is weak evidence of activation.

## Follow a turn through sleep and resumption

**Fact C4.** The desktop guide says Resting consumes no model tokens
between checks. Checking again and acting consume tokens. Ordinary
permissions still apply. In the CLI source, the [sleep handler](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/core/src/tools/handlers/sleep.rs)
allows 1 ms through 12 hours per call, emits a start item, subscribes
to queued activity and waits for input or a timer. It reports interruption
separately from elapsed sleep. The [context implementation](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/core/src/context/world_state/persistent_mode.rs#L135-L209)
tracks turn instructions and deadline updates separately. [Tests](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/core/src/context/world_state/persistent_mode_tests.rs)
cover a fresh context window and retiring stale instructions. This code
describes context rendering. It establishes no host reboot guarantee.

**Fact C5.** The separate [Goal backend tests](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/ext/goal/tests/goal_extension_backend.rs)
exercise rejection on ephemeral threads, descendant usage accounting,
budget exhaustion, blocked turns and accounting on thread resume. A
[fork helper](https://github.com/openai/codex/blob/cc8ab2ea5654c15673ca3095fee461c88429a0c3/codex-rs/app-server/src/request_processors/thread_fork_goal.rs)
can copy a validated goal snapshot under a new thread ID. Neither that
helper nor a copied objective conveys ownership of a running worker.

The [noninteractive guide](https://developers.openai.com/codex/noninteractive/)
documents JSONL with `--json`, skipping rollout files with `--ephemeral`
and continuing by `codex exec resume <SESSION_ID>`. Resume can reuse
workspace roots, working directory and sandbox permissions. Check those
bindings before use. A session chosen by recency can belong to another task.

## Trace the API deadline independently

**Fact C6.** The [persistent reasoning guide](https://developers.openai.com/api/docs/guides/persistent-reasoning)
requires `reasoning.experimental.persistent.deadline` set to `"24h"`,
the hosted `clock` tool and no fixed reasoning effort. Background operation
allows polling. The beta guide excludes the Conversations API, truncation
parameter and Responses API multi-agent mode. These limits apply to this
API surface. The release [announcement](https://openai.com/index/introducing-gpt-6-3-astra/)
describes longer work in general terms. Use the API contract for timers.

| Event | How to interpret the returned timing data |
|---|---|
| Activation | Save the absolute UTC cutoff from `reasoning_deadline`. |
| Tool output or additional instructions during work | Retain the cutoff when there is no new timing item. Waiting consumes time. |
| Compaction | A repeated `activated` can carry the original cutoff. Compare timestamps. |
| A new user turn after a final answer | `turn_start` starts another window. |
| Explicit in-turn renewal | A `configuration_update` following the result can produce `updated`. Repeating top-level settings alone cannot renew. |
| Expiry | An underway step may finish. A later step can yield `incomplete` with `reasoning_deadline_exceeded`. A late tool result alone can receive HTTP 400. |

**Fact C7.** The same guide's sections on timing, continuation and expiry
distinguish several forms of recovery.

* For stored responses, carry forward the last response ID, new input,
  necessary instructions, tools and reasoning settings. After steering,
  distinguish acknowledgement of the update from the next created response ID.
* For stateless HTTP, include encrypted reasoning from the beginning and
  preserve ordered output items including timing, phases and tool calls.
  For a lost WebSocket reference, replay the preserved history as documented.
  Keep protocol history in the approved private store. The task plan only
  needs references and observations.
* For application functions, save intent and call ID before acting. Return
  the saved result under that ID on recovery. If the result is missing,
  consult the destination. A hosted clock call already has its output.

**Inference C7a.** A late result needs a decision about time and a separate
decision about effects. Suppose a tool starts at hour 23 and returns at
hour 25. Preserve its original receipt even if continuation fails. Check
the project budget and authority before renewing or handing off.

**Derivation.** C6 permits an expired continuation despite completed work.
C7 permits reusing that work. Resubmitting the external operation to fix a
protocol error could duplicate it. The project's stop time can be earlier
than the model cutoff. Record both.

## What the stack can recover today

**Fact C8.** In [executor.py](../../phi9t-execute/scripts/executor.py),
`dispatch` claims first, starts a non-ephemeral thread, records its ID,
starts a turn and records the turn ID. It sends no explicit Persistent
mode setting. `reconcile` reads turns on the original thread. It refuses
a missing thread ID, a count other than one or a mismatch with a recorded
turn ID. With a single turn and no stored turn ID it can use that turn.
`verify` runs the plan's command in the specified directory. Zero exit
accepts, and a timeout or operating system error records rejection.

**Fact C9.** Five offline cases exercised the real CLI at stack revision
64aa53f78979 using the app-server fixture in `tests/test_executor.py`
and Python 3.13.5. Each case started with a fresh database. For the
non-discriminating check, substitute task b's always-successful command
for task a's before initialization. For recovery, return `inProgress`
without a finish notification, then vary the turn list on read.

| Input | Observed result | Dependent b ready? |
|---|---|---|
| Exact check, output 16 | accepted | yes |
| Exact check, output wrong | rejected | no |
| Always successful check, output wrong | accepted | yes |
| Lost completion, one matching completed turn | completed, awaiting verification | no |
| Same history with an extra earlier completed turn | reconciliation refused, attempt running, explicit retry refused | no |

**Inference C10.** Keep interactive steering on a separate planning
thread when the executor owns a single-turn assignment. Test any future
multi-turn adapter against a complete history before changing that rule.

**Derivation.** C3–C5 show why chat behavior varies. C8–C9 show that a
second turn can block recovery and that an inadequate verifier can release
dependents. The experiment simulated turn lists. It did not establish that
steering creates another turn, that Persistent mode survives a process
exit or that any hosted worker was launched. A matched live client trace
with turn IDs, mode, interruption and readback would settle those questions.
