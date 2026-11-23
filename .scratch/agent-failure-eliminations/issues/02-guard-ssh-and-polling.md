# Guard R2 and R3: managed SSH only, no sleep polling

Status: resolved

Spec: `../spec.md`, Unit 1 (R2, R3). Depends on 01.

Add R2 (deny IP-literal destinations, `-J`, `-o ProxyJump/ProxyCommand` for
ssh, scp, sftp and `rsync -e ssh`) and R3 (deny `sleep N` with N ≥ 5 in
compound commands, and `while`/`until` loops containing `sleep`). Until 03
lands, R3's replacement text names the harness's native background facility.
Extend the table to at least 40 cases, including the allowed lookalikes in
the spec.

## Resolution

R2 and R3 are in `skills/phi9t/scripts/guard.py`. The table in
`tests/test_guard.py` has 55 cases (35 denials, 20 allowed lookalikes),
covering:

- IPv4, IPv6 and `ssh://` destinations;
- `-J`;
- attached and spaced `-o ProxyJump/ProxyCommand`;
- scp, sftp and rsync targets, and `rsync -e` shells;
- `while`/`until` sleep loops, standalone and compound long sleeps, and
  minute units.

Allowed: managed aliases, DNS names, `ssh -F` profiles, `armada ssh`, short
sleeps, IPs in non-ssh tools such as curl, and loop words used as plain
arguments.

R3 now denies standalone long sleeps too (spec updated). Its replacement text
names `job run`/`job wait`, which ticket 03 provides.
