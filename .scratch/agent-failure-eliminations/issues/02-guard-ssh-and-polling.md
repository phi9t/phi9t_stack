# Guard R2 and R3: managed SSH only, no sleep polling

Status: ready-for-agent

Spec: `../spec.md`, Unit 1 (R2, R3). Depends on 01.

Add R2 (deny IP-literal destinations, `-J`, `-o ProxyJump/ProxyCommand` for
ssh, scp, sftp and `rsync -e ssh`) and R3 (deny `sleep N` with N ≥ 5 in
compound commands, and `while`/`until` loops containing `sleep`). Until 03
lands, R3's replacement text names the harness's native background facility.
Extend the table to at least 40 cases, including the allowed lookalikes in
the spec.
