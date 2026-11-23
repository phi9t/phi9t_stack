# `probe`: typed exists, search and read

Status: ready-for-agent

Spec: `../spec.md`, Unit 3.

Implement `skills/phi9t/scripts/probe.py` with JSON Lines output where
expected absence exits 0. Replay 20 negative-probe exemplars from the private
mining set (`~/workspace/traj/target/private/failure-mining-20261122/`; quote
none of their content in the repository) and record the before/after exit
status in a dated evidence note.
