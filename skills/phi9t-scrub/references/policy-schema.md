# Policy and Waiver Schemas

Store private policy files outside every OSS repository with mode `0600`
(`chmod 600 ~/.config/phi9t-scrub/policy.json`). The scanner refuses policies
with group or other permission bits unless `--allow-loose-policy-perms` is
explicitly passed.

## `phi9t-scrub.policy/v1`

Unknown top-level keys are rejected. All lists are optional.

```json
{
  "schema": "phi9t-scrub.policy/v1",
  "deny_literals": ["internal-codename-example"],
  "deny_words": ["secretproj"],
  "deny_regexes": [
    {
      "id": "ticket_id",
      "pattern": "\\bINT-[0-9]{4,}\\b",
      "case_sensitive": true
    }
  ],
  "deny_domains": ["corp.example.invalid"],
  "allowed_emails": ["maintainer@example.invalid"],
  "allowed_email_domains": ["example.invalid"],
  "allowed_remote_hosts": ["github.com"]
}
```

- `deny_literals`: case-insensitive substring matches.
- `deny_words`: case-insensitive token-boundary matches.
- `deny_regexes`: objects with unique `id`, valid Python `pattern`, and
  optional `case_sensitive` boolean (default `false`).
- `deny_domains`: case-insensitive exact or subdomain matches.
- `allowed_emails` / `allowed_email_domains`: metadata allowlist for VCS
  history author and committer addresses.
- `allowed_remote_hosts`: host allowlist for VCS remote URLs in `history`.

## `phi9t-scrub.waivers/v1`

Waivers apply only when `path`, `rule_id`, and exact `file_sha256` all match.
Any edit to the file invalidates the waiver.

```json
{
  "schema": "phi9t-scrub.waivers/v1",
  "waivers": [
    {
      "path": "path/to/file.bin",
      "rule_id": "binary_unreviewed",
      "file_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
      "reason": "Checked fixture asset"
    }
  ]
}
```

## OSS publication checklist

1. Run `selftest --require-policy` against the external `0600` policy.
2. Run `scan --require-policy` over the full export directory.
3. Run `diff --require-policy` for pending changes.
4. Run `history --require-policy` before pushing history to an external remote.
5. Confirm `findings_count` is `0`, `unused_waivers` is empty, and
   `policy_sha256` matches the intended policy.
