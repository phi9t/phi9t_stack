# Automata Provider & Blobstore Protocol

`phi9t_stack` owns the generic Automata control plane (`scripts/automata.py`),
engines (`scripts/automata_ops/`), OSS cohort manifest (`cohort/oss.json`),
and OSS semantic profiles (`cohort/profiles/`). External private repositories
plug into Automata as thin **providers** over versioned JSON and CLI contracts
rather than duplicating engines or modifying `sys.path`.

## Boundary Rule

- `phi9t_stack` keeps only OSS manifests, generic engines, and synthetic tests.
- Private provider repositories live outside `phi9t_stack` and carry their own
  manifests, profiles, and transport adapters.
- Host configuration (`~/.config/automata/config.json`) declares providers:

```json
{
  "repos_root": "/path/to/automata/repos",
  "runs_dir": "/path/to/automata/runs",
  "oss_manifest": "/path/to/phi9t_stack/cohort/oss.json",
  "profiles_dir": "/path/to/phi9t_stack/cohort/profiles",
  "providers": [
    {
      "name": "example-private",
      "boundary": "private",
      "provider_manifest": "/path/to/provider/automata.provider.json"
    }
  ]
}
```

- When a caller runs without permission for a restricted boundary (for example,
  without the boundary allow flag), `automata` **must not**
  open or `stat()` that provider's manifest or files. It reports only the
  config-level descriptor (`status: "delegated"`) and routes work through
  `--via <authorized-worker>`.

## `automata.manifest/v1`

The cohort inventory supplies repository names for `list`, `path`, `status`,
`audit`, `sync`, `update`, `exec`, and named profiles. In OSS mode, Automata
uses only entries marked `"boundary": "oss"`. It never consults a private
overlay to classify an unknown name. An explicit request for a name outside
the OSS inventory returns `boundary_denied` (exit 2), even if a directory
with that name exists.

```json
{
  "schema": "automata.manifest/v1",
  "repos": [
    {
      "name": "example-repo",
      "boundary": "oss",
      "group": "substrate",
      "default_bookmark": "main",
      "transport": "ssh",
      "url": "git@github.com:example/example-repo.git",
      "single_branch": false
    }
  ]
}
```

## `automata.profile/v1`

Workspace profile consumed by `hydrate-profile`, `assemble`, and `hydrate`:

- **Short form:** `{"name": "pilot", "title": "Pilot", "repos": ["repo-a"]}`
- **Explicit form:**
  `{"name": "pilot", "title": "Pilot", "repositories": [{"path": "repo-a", "label": "repo-a", "branch": "main"}]}`

`hydrate-profile` and `assemble` take a profile name. Both forms keep only
repositories in the visible inventory, in profile order. For an explicit
entry Automata matches the last component of `path`, preserves the label
and branch, and builds the path under the selected checkout root.
If no repositories remain, both commands exit 2 before writing output.
Use `automata hydrate-profile pilot-all` to preview the selection.

`hydrate --profile FILE` takes a standalone explicit profile and checks the
listed checkouts against `--checkout-root` directly.

## `automata.provider/v1`

Declared in `automata.provider.json` at the provider repository root:

```json
{
  "schema": "automata.provider/v1",
  "name": "example-private",
  "boundary": "private",
  "manifest": "cohorts/private.json",
  "profiles_dir": "cohorts/profiles",
  "authorized_workers": ["worker-a"],
  "blobstores": {
    "object-store": {
      "command": ["python3", "./scripts/object-blobstore"]
    }
  }
}
```

Validation rules:
- `schema` must equal `"automata.provider/v1"`.
- `name` and `boundary` must be non-empty strings.
- `manifest` and `profiles_dir` resolve relative to `automata.provider.json`'s
  parent directory and must stay contained within the provider root (absolute
  paths and `..` traversal are rejected).
- `authorized_workers` is an optional list of non-empty worker names.
- `blobstores` maps a store name to `{"command": [...]}` with a non-empty list
  of strings. Any command argument starting with `./` resolves relative to the
  provider root and must stay contained within it.

## `automata.blobstore/v1`

CLI contract implemented by provider blobstore adapters and invoked by
`automata_ops.blobstore.SubprocessBlobStore`:

- **Upload:** `<command...> put <key> <local_path> [extra_args...]`
- **Download:** `<command...> get <key> <local_path> [extra_args...]`

Contract invariants:
- `<key>` is always a strict relative slash-separated key
  (`<snapshot-digest>/<object-digest>` or `<snapshot-digest>/manifest`).
  Leading `/`, `..`, `\`, empty segments, and NUL bytes are rejected.
- Exit code `0` indicates success; any non-zero exit fails the operation.
- On `get`, `<local_path>` must exist as a file when the command exits `0`.
- `automata_ops.estate` owns archive format (`estate/v1`), SHA-256 verification,
  manifest-last upload ordering, and staged atomic publication. The adapter
  owns only single-file transfer, authentication, and backend-specific flags.
