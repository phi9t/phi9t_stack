# Automata protocol v1

The host supplies configuration and grants. A provider supplies an inventory,
profiles, or transfer commands. The host can list a restricted provider by name
without reading any of its files.

[protocol.py](../scripts/automata_ops/protocol.py) owns input validation,
authorization, catalog construction, and verification. The CLI owns host
overrides, dispatch, result handoff, and rendering. The requirements below
also apply to CLI callers. A successful core check alone does not establish
that a particular CLI or external worker implements the whole protocol.

The [repository task contract](automata-tasks.md) adds admission,
scheduling, result snapshots and independent acceptance above supervised
delegation. The [task model](../models/automata/task.py) checks when that
decision may release dependents. Run it with the worker Estate checks.

## Authority and paths

1. Read the host descriptor. Reserve each restricted provider directory and
   each inventory path by its lexical name. An OSS `--manifest` override
   cannot select a file in a restricted provider directory. Neither
   `--provider` nor `--provider-boundary` can reassign a protected source.
2. Allow `oss` implicitly. Deny every other boundary unless the host grants
   that exact, case-sensitive name. The selector `all` never grants access.
3. On denial, return only `name`, `boundary`, and `status: "delegated"`.
   Do **zero** resolution, stat, existence checks, opens, directory scans,
   globbing, or adapter discovery on that provider. This rule includes
   command-line overrides, legacy inventory fallback, and name lookups.
4. After authorization, check each symlink target before following it. Bind
   the canonical source, provider name and boundary before admitting its
   inventory. Never probe an unknown checkout to infer its boundary.

The host can explicitly bind distinct adjacent files. An override has no
such exception. Use a single-link file for an override because other hard
link names cannot be checked without inspecting the protected tree.

Repository, profile, run, provider, worker, and blobstore identifiers are
single components matching `[A-Za-z0-9][A-Za-z0-9_.-]*`. This excludes
`.`, `..`, leading hyphens, separators, whitespace, NUL, and controls.

For provider-relative resources, reject empty paths, absolute paths, drive
prefixes, backslashes, NUL, and every `..` segment **before** resolution.
Even `a/../b` fails. After resolution the canonical path must stay under the
provider root. Check individual profile files as well as the directory.
A symlink cannot stand in for a profile file.

## Host configuration

### `automata.config/v1`

```json
{
  "schema": "automata.config/v1",
  "repos_root": "/work/repos",
  "runs_dir": "/work/runs",
  "oss_manifest": "/work/cohort/oss.json",
  "profiles_dir": "/work/cohort/profiles",
  "providers": [
    {
      "name": "sample",
      "boundary": "private",
      "provider_manifest": "/work/sample/automata.provider.json",
      "authorized_workers": ["worker-a"]
    }
  ]
}
```

The host reads `~/.config/automata/config.json` unless given a config path.
The default checkout and run directories are `~/automata/repos` and
`~/automata/runs`. The bundled inventory and profiles live in `cohort/oss.json`
and `cohort/profiles/`. The default provider list is empty.
When the default config is absent, supervised children also use defaults.

Each descriptor can supply `authorized_workers`. The host checks this list
before dispatch without opening the provider document. An empty list denies
every worker. When a provider is already authorized, the host also checks
the provider document's worker list. An omitted descriptor list leaves the
host and loaded provider policies in force. To delegate access to a provider
whose boundary the supervisor cannot read, list the worker in the trusted
descriptor. Otherwise the supervisor refuses the new grant without a probe.

The CLI applies `AUTOMATA_REPOS_ROOT`, `AUTOMATA_RUNS_DIR`, and the explicit
manifest option ahead of configuration defaults. Configuration can carry
one legacy `<boundary>_manifest` path in addition to `oss_manifest`. Use that
fallback only after granting its boundary and only if no active provider
supplies that boundary's inventory. Ignore obsolete worktree settings.

Config, inventory, and profile documents can omit `schema` for compatibility.
An explicit tag must be the exact v1 string for the document. Null, an empty
string, and an unknown version all fail.

## Worker execution

When deploying Automata, launch the CLI with its managed Python runtime through `scripts/automata`, which resolves the checkout root and selects a uv-managed Python 3.13+ interpreter explicitly, and refuses before dispatch when that runtime is unavailable. The base library remains Python 3.9 compatible for direct use. Python worker launchers with an env-python3 shebang use that same interpreter for discovery and execution, rather than an unrelated system Python. Other executables retain their own launch semantics. Recognized env-based Python shims with explicit interpreter versions, flags or ambiguous interpreter names are refused until the managed shim is installed; Automata does not silently reinterpret those declarations. A missing, timed-out or invalid UTF-8 status probe does not establish worker availability. Codex workers request the workspace-write sandbox and retain ordinary approval and hook-trust checks. A successful worker status report is not proof of model inference or artifact delivery. New run receipts record the requested launcher mode and, for managed Python, its version without recording host interpreter paths; this does not establish the runtime used by downstream worker subprocesses.

Use the same supervisor for a scoped prompt and for collection commands
with `--via`. Supply absolute paths to authorized inputs. For example,

```sh
automata delegate --worker paimodex --scope launch-check --json -- \
  'Check your working directory against AUTOMATA_ESTATE_ROOT. Return only a boolean.'
automata runs --current-thread --include-incomplete --json
automata inspect RUN_ID --json
```

Each launch starts in a fresh private `runs/RUN_ID/estate/`. The worker
receives `AUTOMATA_RUN_ID` and `AUTOMATA_ESTATE_ROOT`. Keep outputs in
`artifacts/`. Temporary files, XDG cache and state use `tmp/`, `cache/`
and `state/` there. The launcher forwards a limited set of account, path,
locale, routing, certificate and authentication settings. The wrapper still
owns its home and credentials. This scopes ordinary writes. It cannot
prevent absolute writes, network access or shell overrides. The optional
independent verifier runs in the caller's environment and directory.

The ledger records start before dispatch and finish after the receipt.
Join events to `run.json` and `receipt.json` by `run_id`. Resolve the
relative `estate` field under the run directory. When available,
`thread_sha256`, `call_sha256` and `parent_run_sha256` are lowercase SHA-256
hex digests of UTF-8 Codex thread ID, tool call ID and enclosing Automata
run ID respectively. Hash the corresponding trajectory IDs without a
newline to join them. Missing fields mean unknown ancestry. The thread
filter selects completed runs before applying the limit and refuses
without a thread ID. Keep raw streams and artifacts private.

Use `automata runs --worker NAME --include-incomplete --json` to inspect a
worker even when other workers fill the default 20 rows. Repeat `--worker`
to select any of several exact recorded names, including retired names.
The CLI reconciles starts and finishes first, applies the worker selection
within the requested thread view, then limits the combined result. Use
`--last 0` for every matching row. An empty history says nothing about
current worker availability. Check the supervisor decision and independently
verify the output before counting the work as accepted.

### Recover an incomplete observation

By default `runs` shows finished entries. Add `--include-incomplete` to
include starts without a matching finish. Each has `event=started` and
`verdict=unknown`. The view pairs records by run ID and the thread and
call digests, in order of the latest event for each attempt. A missing
finish can mean a running worker, an interrupted supervisor or a receipt
written before a crash. Check `inspect RUN_ID --json` for a receipt before
deciding what to do. A query never retries work.

`inspect RUN_ID --json` returns a published receipt first, even if the
receipt records failure or `run.json` still says `running`. The supervisor
publishes the receipt before replacing `run.json` with terminal metadata.
If the first receipt read misses and `inspect` then sees matching terminal
metadata, it checks for the receipt once more in the same open directory.
Terminal metadata alone is not a receipt and is refused if the second read
also misses. If no receipt is seen but a matching `automata.run/v1` start
records a worker and status `running`, `inspect` exits nonzero and writes
only this JSON to stderr:

```json
{"schema":"automata.error/v1","error":"receipt_pending","state":"unknown","run_id":"RUN_ID"}
```

`receipt_pending` means a start was recorded, not that a worker is alive
or a receipt will eventually appear. If neither record exists, the error
is `run_not_found`. Invalid, mismatched or redirected records are refused,
not treated as pending. `inspect` does not modify run files or expose
start previews or raw worker output.

If the last line lacks a newline and fails UTF-8 or JSON decoding,
`runs` returns the complete prefix and exits zero. JSON output adds
`"diagnostic": "incomplete_tail"`. Table output warns on stderr with the
same code. A complete JSON event remains visible without a final newline.
An invalid newline-terminated record fails the entire query, even when
a thread filter would exclude it.

The reader leaves the ledger untouched. A partial finish leaves its start
unknown. Use `inspect` with the saved run ID and reconcile the original
effects before any retry. Once the original line is complete, the next query
shows the finish once. Appending a different record to a torn line would
turn it into a corrupt record.

The supervisor pins the Estate and its four immediate directories with
open handles. Before accepting output it checks identity and mode 0700.
A missing, replaced or permission-changed directory yields
`estate_invalid` even if the process exited zero. Keep the original
evidence for investigation. These checks observe directory identity at
handoff. They cannot establish continuous write confinement, file content
integrity, absence of surviving children or completion of downstream effects.

### Verify the execution contract

From the stack checkout, supply an explicit trusted Vignette checkout.
Use an owned temporary directory and the pinned development environment.
The offline check needs a uv-managed Python 3.13 or later. See the
[observed checks](evidence/2026-12-26-worker-model.md).

```sh
./scripts/verify-worker-estates.sh /absolute/path/to/vignette
```

[WorkerEstate](../models/automata/worker.py) follows one attempt through
admission, recording the start, observing the worker, publishing the
receipt and appending the finish. An interruption can end the history
at any of the three steps after the start. The three-step bound counts
model transitions and says nothing about elapsed time.

[ThreadView](../models/automata/lineage.py) follows two runs with distinct
IDs. It explores all legal event orders with either shared or separate
threads. [The comparison](../model_tests/test_worker_estate.py) checks the
CLI after every ledger prefix and exercises the supervisor with synthetic
local executables. It requires no credentials or deployed worker. The
runtime has no Vignette dependency.

[CohortHandoff](../models/automata/handoff.py) checks the receipt for a
finished worker with an intact Estate. [The audit comparison](../model_tests/test_cohort_handoff.py)
holds the outer exit at zero. Only a valid result with inner exit zero
succeeds. Malformed JSON fails, and a valid failed audit still returns
its rows with a failed receipt.

## Provider inputs

### `automata.provider/v1`

```json
{
  "schema": "automata.provider/v1",
  "name": "sample",
  "boundary": "private",
  "manifest": "inventory.json",
  "profiles_dir": "profiles",
  "authorized_workers": ["worker-a"],
  "blobstores": {
    "cache": {"command": ["python3", "./scripts/store.py"]}
  }
}
```

The provider tag, name, and boundary are mandatory. A display name inferred
from a CLI path can be provisional. Only the authorized document can supply
its final name. The boundary must always agree.

The remaining fields declare capabilities. Resolve `manifest`, `profiles_dir`,
and each command token starting with `./` under the canonical directory of
the provider document. A command is a nonempty array of nonempty strings.
A worker list narrows the host allowlist. An empty list excludes every
worker. An omitted list leaves the host restriction in force.

### `automata.manifest/v1`

```json
{
  "schema": "automata.manifest/v1",
  "repos": [
    {
      "name": "library",
      "boundary": "private",
      "group": "tools",
      "default_bookmark": "main",
      "transport": "https",
      "url": "https://example.invalid/library.git",
      "single_branch": false
    }
  ]
}
```

Each row requires a unique name, the owning inventory's boundary, a transport,
and a matching URL. A restricted row cannot claim `oss`. Use `ssh` for SSH
URLs or scp-style locations, `https` for HTTPS, and `file` for local paths or
file URLs. The optional group is a string. The bookmark defaults to `main`.
The boolean `single_branch` defaults to false. A manifest can specify
`repos_root`. The host supplies the effective checkout root to the resolver.

### `automata.profile/v1`

A profile has a name, an optional title, and exactly one nonempty repository
list. A named file can supply the default name from its stem. The title
defaults to the name. These forms select the same checkout.

```json
{"schema":"automata.profile/v1","name":"pilot","repos":["library"]}
```

```json
{"name":"pilot","repositories":[{"path":"library","label":"library","branch":"main"}]}
```

Catalog-bound hydration resolves each name against the active inventory.
This applies to named profiles and to `hydrate` with an explicit `--config`,
`--manifest` or `--provider`. An explicit path can be
a checkout name or an absolute path to that direct child of the checkout
root. Reject unknown repositories, symlink redirects, duplicate aliases,
and conflicting branch pins. Preserve labels and use the inventory bookmark
when the branch is absent. A failed selection fails the entire profile.

For standalone hydration, pass an explicit file and checkout root without
those catalog options.

```text
automata hydrate --profile ./pilot.json --checkout-root /work/repos --output /work/pilot
```

The file supplies the explicit `repositories` list and any branch pins.
Standalone hydration does not load a default host catalog. It accepts
checkouts outside the bundled inventory, verifies each direct checkout
under the supplied root, and checks every supplied branch or bookmark.

`WorkspaceSpec.as_dict()` produces the explicit untagged form for the
[workspace engine](../scripts/automata_ops/workspace.py). The engine also
accepts tagged explicit profiles. Reject symlinks in the output or its
ancestors before staging. Stage the selected output in a fresh private
sibling directory and publish it with one exclusive atomic rename.
Preserve pre-existing output and concurrent winners.

## Discovery and verification

Build the catalog from authorized owners only. Repeated bindings to the same
canonical provider document coalesce when their descriptors agree. Reject
distinct providers with one name, conflicting identities for one document,
and competing repository, profile, or blobstore names. The base inventory
and base profiles participate in these checks. Never choose by load order.

### `automata.providers/v1`

The `providers` array holds delegated descriptors or loaded summaries.
A loaded summary adds `manifest_count`, `profiles`, `blobstores`, and
`authorized_workers` to the provider identity and `status: "loaded"`.
An invalid inventory is an error. Only a valid empty or absent inventory
has a zero count. A supervised response can include `delegated_via` and
`supervision_run_id`.

### `automata.provider-verification/v1`

```json
{
  "schema": "automata.provider-verification/v1",
  "ok": true,
  "providers": [{
    "name": "sample",
    "boundary": "private",
    "status": "verified",
    "checks": [
      {"name": "provider", "status": "pass"},
      {"name": "manifest", "status": "pass"},
      {"name": "collisions", "status": "pass"},
      {"name": "profiles", "status": "pass"},
      {"name": "worker", "status": "pass"},
      {"name": "adapter.cache", "status": "pass"},
      {"name": "blobstore_probe", "status": "skipped"}
    ]
  }]
}
```

Each check has a name and a status of `pass`, `fail`, or `skipped`. Failures
can include a stable code and sanitized detail. Recheck schemas, containment,
referenced files, collisions, profile resolution, worker eligibility, and
adapter availability. Any failed check makes `ok` false. Delegated metadata
alone cannot certify a provider. A supervised report must include all five
core checks above and an adapter check. Use `adapter.<name>` for each store
and a skipped `adapter` check when there are none. Static verification runs
no adapter.

## Transfers and estates

### `automata.blobstore/v1`

```text
<command...> put <key> <local_path> [extra_args...]
<command...> get <key> <local_path> [extra_args...]
```

Run an argument vector in the provider directory with closed stdin, discarded
stdout and stderr, a timeout, and no shell. Pass absolute local paths. Report only
the operation, failure category, and return code. Keep commands, paths,
credentials, and child output out of errors.

Keys are relative slash-separated components. Reject empty components,
`.`, `..`, backslashes, drive prefixes, NUL, and option-like subprocess
components. Local storage must refuse symlinks in the root, prefix, or key.
Estate keys are `<snapshot>/<object>` or `<snapshot>/manifest`. Both digests
are 64 lowercase hexadecimal SHA-256 characters.

A successful put preserves the bytes under an immutable key. Repeating the
same bytes must succeed. Conflicting bytes must fail. A missing key must
produce a nonzero get exit. For a download, supply an absent filename in a
private sibling directory. After exit zero, require a regular non-symlink
file, sync it, then replace the destination atomically. Reject a symlink
destination. A failed transfer must leave the old destination intact.

The opt-in probe uses a fresh synthetic key. It checks exact readback after
each of two identical puts, conflicting-write refusal, preservation of the
original bytes, and missing-key failure. Use disposable storage or a retention
policy. The protocol has no delete operation.

### Persisted `estate/v1` and CLI `automata.estate/v1`

The [estate engine](../scripts/automata_ops/estate.py) persists an `estate/v1`
manifest whose `entries` map selections to object digests. Verify the source
objects locally. After each upload, download the object into private staging
and verify its SHA-256 against the object digest. Upload the manifest only
after every object passes. Read the manifest back and verify its SHA-256
against the snapshot key before reporting success. On pull, fetch the pinned
manifest first, verify its digest and each object in staging, then publish
the whole generation atomically. The CLI's `automata.estate/v1` response
reports the action, `ok`, key, and operation-specific locations or store
selection. It cannot serve as the stored manifest.

## Supervision and errors

### `automata.run/v1`

Authorize the worker before creating a run or dispatching work. The worker
must belong to the host allowlist and any provider allowlist. Create an
exclusive private run directory using a validated run ID. Record `run_id`,
`worker`, `model`, `scope`, `started_at`, `timeout_s`, `status`,
`prompt_leak_flags`, and a sanitized `prompt_preview`. Transition from
`running` to a terminal status and record `finished_at`.

### `automata.delegation/v1`

A refusal carries `worker`, `scope`, `error`, `ok: false`, and
`verdict: "refused"`. A completed receipt binds the run and worker to the
scope, timing, process exit, timeout, verifier result, leak flags, sanitized
summary, verdict, and `ok`.

1. Use a file-backed handoff in the run directory. Treat stdout as diagnostics.
   Open the result without following links. Check the same descriptor for
   regular-file type and a positive size within the configured byte limit.
   Bound the read itself and reject size changes or malformed JSON.
2. Reconcile the worker exit and the inner operation exit independently.
   Both must be zero for success. A failed requested verifier also blocks
   success. An outer failure or timeout returns 1 even when the inner
   operation reports a usage error.
3. Require the expected schema, the dispatched `worker`, and an integer
   `count` equal to the number of results, providers or doctor checks.
   These handoff fields do not change public v1 output. Check the boundary,
   typed rows and requested identities. Match the complete selection exactly.
4. Sanitize the entire result before truncation or projection. Preserve leak
   flags. Retain only declared row and check fields. Reconcile
   uncertain effects before retrying the run.

### `automata.error/v1`

An error envelope requires `schema` and `error`. It can add a field, a
sanitized message, or command-specific supervision metadata. Exit 0 indicates
success, 1 an operational or verification failure, and 2 an authorization
or usage refusal.

## Verified model references

The verified Vignette specifications define the safety properties for each
transition. Their finite examples illustrate the rules, including the handoff
size bound. Production limits belong to the host.

Two publication rules differ in v1. The assembly model publishes a workspace
and estate together. Each `assemble` invocation publishes one of them, with
no joint transaction across invocations. The transfer model allows atomic
replacement of an existing generation. In v1, `estate pull` requires a fresh
destination and leaves an existing generation intact.

| Specification | Property |
| --- | --- |
| `vignette/models/automata/boundary.py` | Exact grants before probes and unambiguous source bindings |
| `vignette/models/automata/delegation.py` | Authorized dispatch, bounded file handoff, reconciled exits, and redacted receipts |
| `vignette/models/automata/transfer.py` | Immutable byte identities, fresh staging, and complete generation publication |
| `vignette/models/automata/assembly.py` | Pinned checkouts, exclusive publication, and preservation of existing output |

## Local landing

The configured repository is authoritative. Workspaces are temporary.
After verifying a candidate, run `automata land REPO COMMIT --apply` with
12 to 40 hexadecimal digits from the tested commit. With a staging clone
in `work/integration/REPO`, the selected revision must match its default
bookmark. Otherwise import the candidate into the canonical repository
first. The operation requires a clean canonical checkout and fast-forward
ancestry. It does not push. Run the same command without `--apply` to
verify the resulting checkout. A pending staging default bookmark or registered
staging workspace tip outside canonical history fails audit. Local JSON checks
list distinct pending staging revisions in `unlanded_integration_tips`. Pending
canonical task revisions appear separately in `unlanded_workspace_tips` and
can coexist with a clean checkout. An empty, undescribed single-parent working
copy represents its parent. Revision identity alone cannot prove unique content.

Audit and landing reject redirected staging paths and symbolic links at the
staging `.jj` marker, including dangling links. An ordinary directory without
a marker may still serve as a placeholder.
Audit reads registered snapshots without visiting linked directories. Before
retiring any copy check live edits, other heads, ignored and untracked evidence,
dependent workspaces and active users. The command does not delete workspaces.

### Reconcile a lost delegate reply

For an assignment without a task ledger, generate a fresh opaque run ID before
launch. Save it with the assignment. Use `dispatch-` followed by 32 lowercase
hexadecimal digits, for example a random UUID without its hyphens. Pass it as
`delegate --run-id "$ID"`. If the connection drops use
`automata inspect "$ID" --json`, including from a new thread.

One private directory reserves the ID in this instance. Concurrent or repeated
claims refuse a second launch, even after completion. Keep the directory for
the entire reconciliation period. A missing or partial record requires checking
the original attempt and its effects. The reservation does not exclude another
instance or another ID from changing the same external target. Coordinated work
already has a stable task ID and an attempt ledger.
