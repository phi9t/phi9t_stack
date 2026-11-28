# Diagnose SSH access by hop

Start with retained evidence. Follow the project's access policy. Probe only
with authorization. Diagnosis does not authorize changes to routes, accounts,
credentials or host trust.

Read every `Authenticated to … using …` line in order. Map each line to its
named peer, including nested proxy hops. Do not assume a proxied failure is a
jump failure. Forwarding can fail after the jump authenticates, and the
destination can refuse after forwarding succeeds. Record the route, peer,
last successful stage and first failure: TCP, banner, key exchange (KEX), host-key
verification, user authentication or forwarding. For GSSAPI, note whether the
refusal came before or after the client sent its message integrity code (MIC).
Sending the MIC does not prove acceptance. Leave the peer or cause unknown if
the trace does not establish it.

| Class | Signal | Interpretation and next step |
| --- | --- | --- |
| `kex_stall` | Remote SSH banner and client KEXINIT, but no server KEXINIT or NEWKEYS by the deadline. | Check for a path-MTU problem. Note if one address family stalls while the other completes; a stall alone does not prove an MTU problem. Use the address family the access owner documents. If comparing families is authorized, record both results. |
| `source_denied` | Same principal accepted on one approved route but refused at the same destination on another. | Suspect source-dependent authorization. Compare routes with the policy owner. Do not switch routes to bypass a restriction. |
| `user_denied_destination` | Destination reports that the account is not permitted. | Check entitlement. Try the documented service account only if authorized for that endpoint. A pre-MIC refusal alone does not prove the account is absent. |
| `too_many_auth_failures` | Disconnect after agent key offers with "too many authentication failures". | Suspect an exhausted authentication-attempt budget. Use `IdentitiesOnly=yes` with the documented identity policy. |
| `host_key_changed` | Presented host key differs from the previously trusted key. | Stop. Compare presented and previously trusted fingerprints with the owner over a trusted channel. Never auto-accept. |
| `jump_transient_refusal` | Explicit shared-jump refusal before authentication, with no policy or credential error, in an owner-defined transient case. | Serialize and pace attempts that share the jump. If policy permits, retry once after a jittered delay. Stop if it fails again. |
| `ok_after_retry` | Prior refusal on the same hop, then a successful retry. | Record `ok_after_retry`, not a clean pass. Keep the retry bounded and report the refusal rate to the jump owner. |
| `jump_policy_denied` | Explicit jump policy denial, or forwarding refusal after jump authentication. | Stop unattended attempts and refer to the owner. Do not retry unattended. |
| `mfa_required` | MFA or a keyboard-interactive second factor, including after partial authentication. | Stop unattended attempts and refer to the owner or authorized operator. Do not retry unattended. |
| `kerberos_ticket_missing` / `kerberos_ticket_expired` | Evidence of a missing or expired Kerberos ticket, respectively. | Check validity without printing ticket contents. Use the approved renewal service. Never prompt interactively in an agent run. A failed silent check means no usable ticket; it does not establish why or rule out public-key authentication. |
| `vpn_down` | Expected VPN route absent on a local route precheck. | Verify VPN state and routing before probing again. A connection timeout alone is not evidence that the VPN is down. |
| `gpu_driver_unhealthy` (health annotation) | GPU or driver query fails. | Record separately from the access verdict. SSH login success does not establish host health. |

Use `BatchMode=yes`, `ControlMaster=no` and no existing control socket for fresh
probes, including jump clients where supported. Bound connection setup and total
runtime. Serialize and pace probes that share a jump. When Armada is the
project's managed access tool, prefer `armada doctor <alias>` and `armada audit`
over implementing hop pacing or the single eligible retry by hand.

Run read-only probes. Retain only needed, redacted evidence: fingerprints, not
keys. Never print tickets or keys. Checkpoint long sweeps with completed,
pending and uncertain results so resuming does not repeat finished probes.

Never hand-edit generated SSH config, the trust store or credentials. Propose a
manifest change and wait for approval. A sandboxed agent needs network access,
the Kerberos ticket cache and the SSH agent socket to probe. If any are
unavailable in the sandbox, report the gap rather than a remote refusal.

Use only classes supported by the evidence: `kex_stall`, `source_denied`,
`user_denied_destination`, `too_many_auth_failures`, `host_key_changed`,
`jump_transient_refusal`, `ok_after_retry`, `jump_policy_denied`, `mfa_required`,
`kerberos_ticket_missing`, `kerberos_ticket_expired` and `vpn_down`. Keep
`gpu_driver_unhealthy` as a separate health annotation.

Armada owns the production classifiers and fleet policy: `armada doctor <alias>` and `armada audit`. See `docs/auth-routes.md` and `docs/guides/nvidia-hosts.md` in the Armada repo, pinned to branch `authsmith/robust-diagnostics` at commit `e688c61b` until that work lands on Armada main. The copy of `docs/auth-routes.md` currently on Armada main still uses an older class taxonomy; do not treat it as the source of these names.
