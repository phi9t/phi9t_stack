---
name: phi9t-scrub
description: "Verify zero secrets, private environment paths, encoded leaks, or org-specific data before an OSS export, repo split, cross-boundary port, or external push. Uses a policy-driven, non-leaking scanner across files, archives, symlinks, diffs, and VCS history."
---

# Scrub before publication

For engineering commands and edits, follow [Insula execution](../phi9t/references/architecture.md#2-insula-execution).

Use the [default voice](../phi9t-explain/SKILL.md#default-voice) for prose
you write for people.

Run [scrub.py](scripts/scrub.py) before any OSS export, repository split,
cross-boundary code port, public PR, or first push to an external remote. Pair
it with [verify](../phi9t-verify/SKILL.md) and [land](../phi9t-land/SKILL.md)
so publication rests on a fresh, reproducible receipt.

## Keep policy outside OSS repos

Never commit org-specific blocklists, internal repository names, domains, or
emails into an OSS checkout. Store them in an external mode-`0600` policy file
(default `~/.config/phi9t-scrub/policy.json`, or `$PHI9T_SCRUB_POLICY`). Read
[policy-schema.md](references/policy-schema.md) for the exact
`phi9t-scrub.policy/v1` and `phi9t-scrub.waivers/v1` schemas.

## Run the checks

Prove the scanner catches both built-in rules and every literal, word, and
domain in your policy without leaking specimens into output:

```sh
python "$skill_dir/scripts/scrub.py" selftest --require-policy --json
```

Scan working files (including symlinks, binary printable runs, base64 payloads,
and `.tar`/`.zip` archive members):

```sh
python "$skill_dir/scripts/scrub.py" scan --require-policy path/to/target --json
```

Scan pending changes (supports both plain Git and colocated Jujutsu):

```sh
python "$skill_dir/scripts/scrub.py" diff path/to/repo --require-policy --json
```

Scan commit metadata, messages, diffs, refs, and remotes before publishing
history:

```sh
python "$skill_dir/scripts/scrub.py" history path/to/repo --require-policy --json
```

## Interpret results and waivers

- Exit `0`: clean (`findings_count == 0`).
- Exit `1`: unwaived findings. Fix the source file or history and re-run.
- Exit `2`: refusal, missing policy, loose policy permissions, or bad input.

Receipts never print raw matched strings or raw policy entries. Each finding
records its path, rule ID, SHA-256 match prefix, and a redacted excerpt where
every match on the line is masked.

Suppress false positives only with SHA-256-pinned waivers via `--waivers`.
Editing a waived file changes its SHA-256 and automatically invalidates the
waiver. Review and remove any entries listed under `unused_waivers`.
