//! Integration tests for automata-temporal: DAG execution, SIGKILL recovery,
//! uncertain dispatch blocking/resume, mTLS detached clients, and SDK replay.
use automata_temporal::journal::{MissionSpec, StepState, load_step, save_step};
use std::{
    fs::{self, OpenOptions},
    io::{BufRead, BufReader},
    os::unix::fs::PermissionsExt,
    os::unix::process::ExitStatusExt,
    path::Path,
    process::{Child, Command, Stdio},
    time::{Duration, Instant},
};

fn bin_path() -> &'static str {
    env!("CARGO_BIN_EXE_automata-temporal")
}

fn write_exec(path: &Path, body: &str) {
    fs::write(path, body).expect("write script");
    fs::set_permissions(path, fs::Permissions::from_mode(0o755)).expect("chmod script");
}

fn make_stub_automata(dir: &Path) -> (std::path::PathBuf, std::path::PathBuf, std::path::PathBuf) {
    let counts = dir.join("counts.log");
    let runs_db = dir.join("runs.jsonl");
    let stub = dir.join("stub-automata");
    let body = format!(
        r#"#!/usr/bin/env python3
import json, os, pathlib, sys, time

COUNTS = pathlib.Path({counts:?})
RUNS = pathlib.Path({runs_db:?})
MODE = os.environ.get("STUB_MODE", "normal")
READY = os.environ.get("STUB_READY")
FAIL_ONCE_STEP = os.environ.get("STUB_FAIL_ONCE")

args = sys.argv[1:]
cmd = args[0]

def load_runs():
    if not RUNS.exists():
        return []
    return [json.loads(line) for line in RUNS.read_text().splitlines() if line.strip()]

if cmd == "runs":
    raise AssertionError("scope scans are forbidden")

if cmd == "inspect":
    rid = args[1]
    for r in load_runs():
        if r["run_id"] == rid:
            print(json.dumps({{"run_id": rid, "receipt": r}}))
            sys.exit(0)
    print(json.dumps({{"error": "missing"}}))
    sys.exit(2)

if cmd == "delegate":
    scope = args[args.index("--scope") + 1]
    agent = args[args.index("--agent") + 1]
    with COUNTS.open("a") as f:
        f.write(f"{{scope}}\n")
    run_id = args[args.index("--run-id") + 1]
    assert run_id.startswith("dispatch-") and len(run_id) == 41
    fields = {{"schema": "automata.delegation/v1", "worker": agent, "ok": True, "exit_code": 0, "timed_out": False}}
    if MODE == "kill_after_publish" and "step2" in scope and READY:
        rec = {{**fields,
            "run_id": run_id,
            "scope": scope,
            "agent": agent,
            "backend": "stub-backend",
            "agent_digest": "deadbeef" * 8,
            "verdict": "ok",
            "sanitized_summary": "published before crash",
        }}
        with RUNS.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        # A later success under the same scope must not be adopted.
        with RUNS.open("a") as f:
            f.write(json.dumps(dict(rec, run_id="other")) + "\n")
        pathlib.Path(READY).write_text(run_id)
        time.sleep(60)
    if FAIL_ONCE_STEP and FAIL_ONCE_STEP in scope and scope.endswith("-a1"):
        rec = {{**fields,
            "run_id": run_id,
            "scope": scope,
            "agent": agent,
            "backend": "stub-backend",
            "agent_digest": "deadbeef" * 8,
            "ok": False,
            "exit_code": 1,
            "verdict": "failed",
            "error": "simulated failure",
        }}
        with RUNS.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        print(json.dumps(rec))
        sys.exit(1)
    rec = {{**fields,
        "run_id": run_id,
        "scope": scope,
        "agent": agent,
        "backend": "stub-backend",
        "agent_digest": "cafebabe" * 8,
        "verdict": "ok",
        "sanitized_summary": f"done {{scope}}",
    }}
    if MODE == "mismatch":
        rec["worker"] = "other-worker"
    with RUNS.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    if MODE == "lost":
        sys.exit(2)
    print(json.dumps(rec))
    sys.exit(0)

sys.exit(2)
"#,
        counts = counts.to_string_lossy(),
        runs_db = runs_db.to_string_lossy(),
    );
    write_exec(&stub, &body);
    (stub, counts, runs_db)
}

fn make_verifier(dir: &Path) -> std::path::PathBuf {
    let script = dir.join("stub-verify");
    write_exec(&script, "#!/usr/bin/env bash\necho verified:$1\nexit 0\n");
    script
}

fn write_spec(path: &Path, mission_id: &str, automata_bin: &Path, verify_bin: &Path, wait_on_block: bool) {
    let spec = serde_json::json!({
        "schema": "automata.durable/v1",
        "mission_id": mission_id,
        "automata_bin": automata_bin,
        "wait_on_block": wait_on_block,
        "steps": [
            {
                "id": "step2",
                "agent": "reviewer-stub",
                "depends": ["step1"],
                "sandbox": "read-only",
                "timeout_seconds": 30,
                "prompt": "review step1 output",
                "verify_argv": [verify_bin, "step2"]
            },
            {
                "id": "step1",
                "agent": "modeler-stub",
                "depends": [],
                "sandbox": "workspace-write",
                "timeout_seconds": 30,
                "prompt": "author step1",
                "verify_argv": [verify_bin, "step1"]
            }
        ]
    });
    fs::write(path, serde_json::to_vec_pretty(&spec).unwrap()).unwrap();
    // Sanity-check topological ordering locally.
    let (loaded, _) = MissionSpec::load_file(path).unwrap();
    let names: Vec<_> = loaded.ordered_steps().unwrap().into_iter().map(|s| s.id).collect();
    assert_eq!(names, vec!["step1", "step2"]);
}

struct ChildGuard(Child);
impl Drop for ChildGuard {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[test]
fn durable_multi_step_dag_and_replay() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let (stub, counts, _) = make_stub_automata(tmp.path());
    let verify_bin = make_verifier(tmp.path());
    let spec = tmp.path().join("mission.json");
    write_spec(&spec, "dag-test", &stub, &verify_bin, false);

    let out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "run", spec.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "run failed: {}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let receipt: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(receipt["status"], "accepted");
    assert_eq!(receipt["steps"][0]["step_id"], "step1");
    assert_eq!(receipt["steps"][1]["step_id"], "step2");
    assert_eq!(receipt["steps"][0]["verify_passed"], true);
    assert_eq!(receipt["steps"][1]["verify_passed"], true);

    let log = fs::read_to_string(&counts).unwrap();
    let lines: Vec<_> = log.lines().collect();
    assert_eq!(lines, vec!["durable-dag-test-step1-a1", "durable-dag-test-step2-a1"]);

    let vout = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "verify"])
        .output()
        .unwrap();
    assert!(vout.status.success(), "verify failed: {}", String::from_utf8_lossy(&vout.stderr));

    let hout = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "history", "dag-test"])
        .output()
        .unwrap();
    assert!(hout.status.success(), "history failed: {}", String::from_utf8_lossy(&hout.stderr));
    let hist = tmp.path().join("history.json");
    fs::write(&hist, &hout.stdout).unwrap();

    let rout = Command::new(bin_path())
        .args(["replay", hist.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(rout.status.success(), "replay failed: {}", String::from_utf8_lossy(&rout.stderr));
}

#[test]
fn verified_commit_binding_detects_post_verify_mutation() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let repo = tmp.path().join("repo");
    fs::create_dir_all(&repo).unwrap();
    let jj_bin = {
        let cand = std::env::var("HOME")
            .ok()
            .map(|h| std::path::PathBuf::from(h).join(".local/bin/jj"));
        match cand {
            Some(p) if p.is_file() => p.to_string_lossy().into_owned(),
            _ => "jj".to_string(),
        }
    };
    let init = Command::new(&jj_bin)
        .args(["--no-pager", "git", "init", "--colocate"])
        .arg(&repo)
        .output()
        .unwrap();
    assert!(init.status.success(), "jj init failed: {}", String::from_utf8_lossy(&init.stderr));
    fs::write(repo.join("hello.txt"), "v1\n").unwrap();
    let base_out = Command::new(&jj_bin)
        .args(["--no-pager", "-R"])
        .arg(&repo)
        .args(["log", "-r", "@", "--no-graph", "-T", "commit_id"])
        .output()
        .unwrap();
    assert!(base_out.status.success());
    let base_commit = String::from_utf8_lossy(&base_out.stdout).trim().to_string();
    assert_eq!(base_commit.len(), 40);

    let (stub, _, _) = make_stub_automata(tmp.path());
    let spec_path = tmp.path().join("jj-mission.json");
    let spec = serde_json::json!({
        "schema": "automata.durable/v1",
        "mission_id": "jj-bind-test",
        "automata_bin": stub,
        "repo": "demo",
        "base_commit": base_commit,
        "wait_on_block": false,
        "steps": [
            {
                "id": "author",
                "agent": "modeler-stub",
                "depends": [],
                "workdir": repo,
                "sandbox": "workspace-write",
                "timeout_seconds": 30,
                "prompt": "author change",
                "verify_argv": ["/usr/bin/true"]
            }
        ]
    });
    fs::write(&spec_path, serde_json::to_vec_pretty(&spec).unwrap()).unwrap();

    let out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "run", spec_path.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "run failed: {}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let receipt: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(receipt["status"], "accepted");
    assert_eq!(receipt["steps"][0]["verified_commit_id"], base_commit);
    assert_eq!(receipt["steps"][0]["verified_conflicts"], false);

    // Mutate repo after verification; jj snapshot yields a different commit id.
    fs::write(repo.join("hello.txt"), "v2-tampered\n").unwrap();
    let after_out = Command::new(&jj_bin)
        .args(["--no-pager", "-R"])
        .arg(&repo)
        .args(["log", "-r", "@", "--no-graph", "-T", "commit_id"])
        .output()
        .unwrap();
    assert!(after_out.status.success());
    let after_commit = String::from_utf8_lossy(&after_out.stdout).trim().to_string();
    assert_ne!(after_commit, base_commit);

    let iout = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "inspect", "jj-bind-test"])
        .output()
        .unwrap();
    assert!(iout.status.success());
    let doc: serde_json::Value = serde_json::from_slice(&iout.stdout).unwrap();
    assert_eq!(doc["repo"], "demo");
    assert_eq!(doc["base_commit"], base_commit);
    assert_eq!(doc["spec_steps"][0]["has_verifier"], true);
}

#[test]
fn sigkill_mid_mission_recovers_without_duplicate_step() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let ready = tmp.path().join("ready");
    let (stub, counts, _) = make_stub_automata(tmp.path());
    let verify_bin = make_verifier(tmp.path());
    let spec = tmp.path().join("mission.json");
    write_spec(&spec, "sigkill-test", &stub, &verify_bin, false);

    let mut child = ChildGuard(
        Command::new(bin_path())
            .args(["--state", state.to_str().unwrap(), "run", spec.to_str().unwrap()])
            .env("STUB_MODE", "kill_after_publish")
            .env("STUB_READY", &ready)
            .spawn()
            .unwrap(),
    );
    let start = Instant::now();
    while !ready.exists() {
        assert!(child.0.try_wait().unwrap().is_none(), "child exited before ready");
        assert!(start.elapsed() < Duration::from_secs(30), "ready timeout");
        std::thread::sleep(Duration::from_millis(25));
    }
    child.0.kill().unwrap();
    let status = child.0.wait().unwrap();
    assert_eq!(status.signal(), Some(9));

    // Reopen and finish without re-running step1 OR duplicating step2.
    let out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "run", spec.to_str().unwrap()])
        .env("STUB_MODE", "normal")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "recovery run failed: {}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let receipt: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(receipt["status"], "accepted");

    assert_eq!(receipt["steps"][1]["automata_run_id"], fs::read_to_string(&ready).unwrap());
    let log = fs::read_to_string(&counts).unwrap();
    let lines: Vec<_> = log.lines().collect();
    assert_eq!(lines.iter().filter(|l| l.contains("step1")).count(), 1, "{lines:?}");
    assert_eq!(lines.iter().filter(|l| l.contains("step2")).count(), 1, "{lines:?}");

    let vout = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "verify"])
        .output()
        .unwrap();
    assert!(vout.status.success(), "verify failed: {}", String::from_utf8_lossy(&vout.stderr));
}

#[test]
fn uncertain_dispatch_blocks_until_explicit_retry() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let (stub, counts, _) = make_stub_automata(tmp.path());
    let verify_bin = make_verifier(tmp.path());
    let spec = tmp.path().join("mission.json");
    write_spec(&spec, "block-test", &stub, &verify_bin, true);

    // Initialize and seed step1 as Dispatched with NO published run receipt.
    let init_out = Command::new(bin_path())
        .args([
            "--state",
            state.to_str().unwrap(),
            "init",
            "--address",
            "https://127.0.0.1:17441",
        ])
        .output()
        .unwrap();
    assert!(init_out.status.success(), "{}", String::from_utf8_lossy(&init_out.stderr));
    let (loaded, sha) = MissionSpec::load_file(&spec).unwrap();
    automata_temporal::journal::persist_mission_if_absent(&state, &loaded, &sha).unwrap();
    let mut s1 = load_step(&state, "block-test", "step1").unwrap();
    s1.state = StepState::Dispatched;
    s1.scope = Some("durable-block-test-step1-a1".to_string());
    save_step(&state, &s1).unwrap();

    // Start mTLS server + worker.
    let mut srv = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "serve"])
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .unwrap();
    let mut reader = BufReader::new(srv.stdout.take().unwrap());
    let mut line = String::new();
    reader.read_line(&mut line).unwrap();
    assert!(line.contains("serving"), "unexpected serve line: {line}");
    let _srv_guard = ChildGuard(srv);

    let sub = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "submit", spec.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(sub.status.success(), "{}", String::from_utf8_lossy(&sub.stderr));

    // Wait until workflow observes blocked_step == step1.
    let start = Instant::now();
    loop {
        let st = Command::new(bin_path())
            .args(["--state", state.to_str().unwrap(), "status", "block-test"])
            .output()
            .unwrap();
        assert!(st.status.success());
        let doc: serde_json::Value = serde_json::from_slice(&st.stdout).unwrap();
        if doc["progress"]["blocked_step"] == "step1" {
            break;
        }
        assert!(start.elapsed() < Duration::from_secs(20), "did not block: {doc}");
        std::thread::sleep(Duration::from_millis(100));
    }
    // Confirm step1 was NOT auto-re-launched!
    assert!(!counts.exists() || fs::read_to_string(&counts).unwrap().trim().is_empty());

    // Explicitly authorize retry on step1 and resume.
    let res = Command::new(bin_path())
        .args([
            "--state",
            state.to_str().unwrap(),
            "resume",
            "block-test",
            "--retry-step",
            "step1",
        ])
        .output()
        .unwrap();
    assert!(res.status.success(), "{}", String::from_utf8_lossy(&res.stderr));

    let wait_out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "wait", "block-test"])
        .output()
        .unwrap();
    assert!(
        wait_out.status.success(),
        "wait failed: {}\n{}",
        String::from_utf8_lossy(&wait_out.stdout),
        String::from_utf8_lossy(&wait_out.stderr)
    );
    let receipt: serde_json::Value = serde_json::from_slice(&wait_out.stdout).unwrap();
    assert_eq!(receipt["status"], "accepted");
    assert_eq!(receipt["steps"][0]["attempt"], 2);
    assert_eq!(receipt["steps"][1]["attempt"], 1);

    let hout = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "history", "block-test"])
        .output()
        .unwrap();
    assert!(hout.status.success());
    let hist = tmp.path().join("block-history.json");
    let _ = OpenOptions::new().create(true).truncate(true).write(true).open(&hist).unwrap();
    fs::write(&hist, &hout.stdout).unwrap();
    let rout = Command::new(bin_path())
        .args(["replay", hist.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(rout.status.success(), "replay failed: {}", String::from_utf8_lossy(&rout.stderr));
}

#[test]
fn reconcile_only_exact_dispatch_after_lost_output() {
    for (mode, expected, launches) in [
        ("lost", StepState::Accepted, 2),
        ("mismatch", StepState::Blocked, 1),
        ("failure", StepState::Failed, 1),
    ] {
        let tmp = tempfile::tempdir().unwrap();
        let state = tmp.path().join("state");
        let (stub, counts, _) = make_stub_automata(tmp.path());
        let spec = tmp.path().join("mission.json");
        write_spec(&spec, "lost-test", &stub, &make_verifier(tmp.path()), false);
        let out = Command::new(bin_path())
            .args(["--state", state.to_str().unwrap(), "run", spec.to_str().unwrap()])
            .env("STUB_MODE", mode)
            .env("STUB_FAIL_ONCE", if mode == "failure" { "step1" } else { "" })
            .output().unwrap();
        let first = load_step(&state, "lost-test", "step1").unwrap();
        assert_eq!(first.state, expected, "{mode}: {}", String::from_utf8_lossy(&out.stderr));
        assert!(first.automata_run_id.unwrap().starts_with("dispatch-"));
        assert_eq!(fs::read_to_string(counts).unwrap().lines().count(), launches);
    }
}

#[test]
fn batch_parallel_missions_single_engine_and_replay() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let (stub, counts, _) = make_stub_automata(tmp.path());
    let verify_bin = make_verifier(tmp.path());
    let mut specs = Vec::new();
    for id in ["batch-a", "batch-b"] {
        let p = tmp.path().join(format!("{id}.json"));
        let spec = serde_json::json!({
            "schema": "automata.durable/v1",
            "mission_id": id,
            "automata_bin": stub,
            "wait_on_block": false,
            "steps": [
                {"id": "p1", "agent": "r1", "depends": [], "sandbox": "read-only", "timeout_seconds": 30, "prompt": "p1", "verify_argv": []},
                {"id": "p2", "agent": "r2", "depends": [], "sandbox": "read-only", "timeout_seconds": 30, "prompt": "p2", "verify_argv": []},
                {"id": "join", "agent": "m1", "depends": ["p1", "p2"], "sandbox": "workspace-write", "timeout_seconds": 30, "prompt": "join", "verify_argv": [verify_bin, id]}
            ]
        });
        fs::write(&p, serde_json::to_vec_pretty(&spec).unwrap()).unwrap();
        specs.push(p);
    }
    let out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "batch", "--concurrency", "2"])
        .args(&specs)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "batch failed: {}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let doc: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(doc["schema"], "automata.batch/v1");
    assert_eq!(doc["verified"], true);
    assert_eq!(doc["all_accepted"], true);
    assert_eq!(doc["missions"].as_array().unwrap().len(), 2);
    for m in doc["missions"].as_array().unwrap() {
        assert_eq!(m["status"], "accepted");
        assert_eq!(m["replay"], "passed");
    }
    assert_eq!(fs::read_to_string(counts).unwrap().lines().count(), 6);
}

#[test]
fn verify_argv_does_not_inherit_automata_env() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let (stub, _, _) = make_stub_automata(tmp.path());
    let checker = tmp.path().join("check-env.sh");
    fs::write(
        &checker,
        "#!/bin/sh\nfor k in AUTOMATA_INSTANCE_ROOT AUTOMATA_AGENTS_DIR AUTOMATA_TEMPORAL_BIN AUTOMATA_CONFIG AUTOMATA_MANIFEST AUTOMATA_REPOS_ROOT AUTOMATA_RUNS_DIR AUTOMATA_ALLOWED_BOUNDARIES; do\n  eval \"v=\\${$k-__UNSET__}\"\n  if [ \"$v\" != \"__UNSET__\" ]; then echo \"LEAK:$k=$v\"; exit 1; fi\ndone\necho ENV_CLEAN\n",
    )
    .unwrap();
    let mut perms = fs::metadata(&checker).unwrap().permissions();
    perms.set_mode(0o755);
    fs::set_permissions(&checker, perms).unwrap();

    let spec = tmp.path().join("env-mission.json");
    let doc = serde_json::json!({
        "schema": "automata.durable/v1",
        "mission_id": "env-isolation",
        "automata_bin": stub,
        "wait_on_block": false,
        "steps": [
            {"id": "s1", "agent": "r1", "depends": [], "sandbox": "read-only", "timeout_seconds": 30, "prompt": "check", "verify_argv": [checker]}
        ]
    });
    fs::write(&spec, serde_json::to_vec_pretty(&doc).unwrap()).unwrap();
    let out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "run", spec.to_str().unwrap()])
        .env("AUTOMATA_INSTANCE_ROOT", "/tmp/leaked-root")
        .env("AUTOMATA_AGENTS_DIR", "/tmp/leaked-agents")
        .env("AUTOMATA_TEMPORAL_BIN", "/tmp/leaked-bin")
        .env("AUTOMATA_CONFIG", "/tmp/leaked-cfg")
        .env("AUTOMATA_MANIFEST", "/tmp/leaked-manifest")
        .env("AUTOMATA_REPOS_ROOT", "/tmp/leaked-repos")
        .env("AUTOMATA_RUNS_DIR", "/tmp/leaked-runs")
        .env("AUTOMATA_ALLOWED_BOUNDARIES", "oss")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "env check failed: {}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let step = load_step(&state, "env-isolation", "s1").unwrap();
    assert_eq!(step.state, StepState::Accepted);
    assert!(step.verify_output.unwrap_or_default().contains("ENV_CLEAN"));
}

#[test]
fn verify_output_preserves_tail_marker_in_step_journal() {
    let tmp = tempfile::tempdir().unwrap();
    let state = tmp.path().join("state");
    let (stub, _, _) = make_stub_automata(tmp.path());
    let emitter = tmp.path().join("emit-long.py");
    fs::write(
        &emitter,
        "#!/usr/bin/env python3\nprint('HEAD_MARKER_START')\nprint('é' * 5200)\nprint('FAILED_TAIL_MARKER_END')\n",
    )
    .unwrap();
    let mut perms = fs::metadata(&emitter).unwrap().permissions();
    perms.set_mode(0o755);
    fs::set_permissions(&emitter, perms).unwrap();

    let spec = tmp.path().join("tail-mission.json");
    let doc = serde_json::json!({
        "schema": "automata.durable/v1",
        "mission_id": "tail-preserve",
        "automata_bin": stub,
        "wait_on_block": false,
        "steps": [
            {"id": "s1", "agent": "r1", "depends": [], "sandbox": "read-only", "timeout_seconds": 30, "prompt": "emit", "verify_argv": [emitter]}
        ]
    });
    fs::write(&spec, serde_json::to_vec_pretty(&doc).unwrap()).unwrap();
    let out = Command::new(bin_path())
        .args(["--state", state.to_str().unwrap(), "run", spec.to_str().unwrap()])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "tail check failed: {}\n{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    let step = load_step(&state, "tail-preserve", "s1").unwrap();
    assert_eq!(step.state, StepState::Accepted);
    let vout = step.verify_output.unwrap();
    assert!(vout.chars().count() <= 4096);
    assert!(vout.contains("HEAD_MARKER_START"));
    assert!(vout.contains("\n... [truncated] ...\n"));
    assert!(vout.contains("FAILED_TAIL_MARKER_END"));
}
