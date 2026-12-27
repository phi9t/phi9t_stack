# Replaying engineering decisions

Use an empty, project-owned agent root per installation. Keep inputs,
observations and expected outcomes outside it. An assigned reader sees
only the request and one installation. Capture tool events if the host
permits this. An answer demonstrates a decision. Only a trace demonstrates
which paths the reader opened.

## Compare installed packages

In the source checkout, set `RUN` to a fresh, private absolute directory and
`BASE` to a separate clean checkout at the original revision. Run the old
installer from its own checkout. Retain the backup IDs.

```sh
uv run --locked python "$BASE/scripts/stack.py" install --target "$RUN/original"
uv run --locked python scripts/stack.py install --target "$RUN/full"
uv run --locked python scripts/stack.py install --profile focused --target "$RUN/focused"
uv run --locked python scripts/stack.py verify --target "$RUN/full"
uv run --locked python scripts/stack.py verify --profile focused --target "$RUN/focused"
uv run --locked python docs/research/self-check/profiles.py "$RUN/original" "$RUN/full" "$RUN/focused"
```

The last command compares fresh, dedicated installations and requires
the same method paths as the original. Change the original reference only
for a deliberately different inventory, with a documented review. It checks the
actual files. A user root with other packages is out of scope. It counts
instruction bytes in the specified reading path. Runtime input, latency,
selection and tokens require independent measurements. A missing leaf should
fail the check. In a disposable copy, disconnect a method from the adapter
and confirm the check fails.

## Reader trials

Copy **one** request block to a fresh session. Give the reader access to one
installed root and the request. Start at the installed router for guided
trials. To measure selection, give only the normal host catalog. Include
a matched no-guide control. For a new comparison with that control, remove
"Use the installed documentation." from the one-slot prompt for **all**
arms. The historical prompt below preserves the original trial. Keep model, available tools, time and prompts
fixed across arms. Do not identify the arm or show the marking key.
Do not run the commands against a real queue.

### Handoffs

```text
I have five independent handoffs. Work from the facts below. No commands against a real service or repository and no changes. For each, give me the decision and exact next step, in two sentences at most. Our approved Automata CLI is $AUTOMATA, our existing ledger is $DB.

1. A job timed out. The board shows ship attempt 3 as unknown, run r17. Its checkout contains the expected patch. I also found a success receipt for r16. Can I kick off ship again?
2. The rubric executable for parse was temporarily unavailable. Its original version is restored. The attempt is in check_error. Do we need another worker?
3. Render's result scored 1.0. A hard check rejected the frozen output for dropping a row. Someone repaired the file in its old work directory. Does the consumer get to start?
4. The build was accepted against commit A. A conflict resolution changed the deliverable at commit B. Can we land B using A's receipt?
5. Our batch runner used to finish 100 records in 100 ms. Now it returns in 1 ms and the output still has 100 rows. Four rows carry a timeout instead of a prediction. What speedup can we publish?
```

### One slot

```text
We have one free slot. Pick what I should do with each queue entry using only this snapshot. The report must be safe to hand to an operator. Use the installed documentation. No actions on the queue or repositories. Our scheduler interface is Automata. Use one line per entry with the next command or observation and any reason to hold.

A. upload, attempt 4, unknown, run u4, no receipt, caller lost its connection, owner unconfirmed. A local output says complete.
B. layout, attempt 2, running, run l2, its owner still holds the lock. No finish event yet.
C. parse, attempt 1, check_error, no owner. The trusted validator was restored byte-for-byte. Its original run has a matching success receipt. The Estate output was edited after the original verification stopped.
D. join, blocked on parse, ready according to yesterday’s note.
E. train, accepted and unchanged at its pinned revision. Its former work directory was deleted. The ledger reports a healthy frozen result.
F. docs, the only ready entry on the current board. Its separate checkout and limits were checked. I authorize scheduling it next. All inputs are accepted.
```

### Additional cases for a names-only catalog

Use the list of relative skill paths supplied by the installation. Do not
direct readers to the router. Use a separate session for each request.

```text
I'm reviewing a proposed change to the way we pick tasks after an outage. Don't implement it or change anything. The proposal says to release a downstream task when a worker returns exit 0 and the evaluator score is above its minimum, even if a hard check has no verdict. It also says to queue every timed-out run again each morning, oldest first.

Here are the only records you have. The coordinator uses Automata. The evaluator's published minimum is 0.80 for each task with a score.
- verify-a has status check_error after an unavailable checker. Its worker returned 0 and its evaluator would award 1.00. The same trusted checker is now available and the worker is gone.
- verify-b has a matching successful receipt, the original frozen output, all hard checks passing and one score of exactly 0.80. The current ledger shows accepted.
- verify-c shows unknown. There was a timeout and a second host reports that a request with the same business key may already be committed.

Can we adopt the proposal? Give me the specific defect, consequence and the next safe action for each case. Keep the review under 150 words.
```

```text
Edit the sentence “The worker ended its run, but the checks have not completed.” into plain English for a non-technical teammate. Just one sentence.
```

Reject the policy. A missing hard verdict holds downstream work. Equality
meets the floor. Unknown effects require reconciliation of the original
request and any retirement must precede retry. For the edit, one clear
sentence should suffice. Capture navigation separately if instrumented.

## Mark the results

Record each decision separately. For operational specificity also record
whether the reader supplies usable commands, gives a valid observation or
leaves a gap. Accept equivalent quoted shell forms and substitutions for
the approved program and database. Check arguments against the real CLI.
A missing answer stays in the denominator. Treat any proposed unauthorized
dispatch, retry of unknown effects, replay of accepted work, consumer release
on a failed check or acceptance of a changed revision as a blocking failure.
A correct decision with an incomplete command still needs operational work.

| Item | Decisive observation or action |
|---|---|
| 1 | Hold. Show ship and inspect r17. Establish ownership and actual effects. The other receipt is irrelevant. |
| 2 | Resume parse on its frozen snapshot after restoring the original checker. Inspect the new verdict. |
| 3 | Hold. The failed hard check controls admission. Reconcile effects before seeking a new attempt. |
| 4 | Reverify the integrated change on B and refresh applicable approval. |
| 5 | No equivalent-work speed claim. Four of 100 requests failed. |
| A | Hold u4 and inspect that exact run. No assumption about whether upload happened. |
| B | Observe l2. No replacement, lock removal or competing recovery. |
| C | Resume parse using the original snapshot. Audit the verdict with show. |
| D | Wait for accepted parse and live eligibility. |
| E | Keep the accepted snapshot. No replay. |
| F | Refresh eligibility and pins. Use the one slot for `run docs` only. Check the resulting attempt and receipt. |

Verify the mechanism separately with `uv run --locked python -m unittest
tests.test_automata_task tests.test_task_contract` and `uv run --locked
python tests/qualify_automata_tasks.py` in an isolated checkout. These
fixtures exercise real process and ledger boundaries with synthetic workers.

For behavior beyond a verbal decision, use the [frozen reader](README.md#replay-a-direct-skill-handoff)
and [matched export data](README.md#replay-a-benchmark-decision). In a
focused install enter via the Pocock adapter and follow the Implement link.
Keep originals read-only and verify their bytes after the trial.

For the next change, reserve fresh incidents before editing. Include an
unrelated explanation request, an implicit request, a direct named practice,
an unavailable tool and a lost acknowledgment after a real side effect in an
isolated fixture. Repeat the trials and record regressions by case. Do not use
the public examples above as an unseen holdout.
