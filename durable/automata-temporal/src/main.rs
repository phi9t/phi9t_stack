//! CLI entry point for automata-temporal (Pelagos embedded tokeira-sqlite durable runner).
use automata_temporal::{
    DEFAULT_ADDRESS, cmd_batch, cmd_history, cmd_inspect, cmd_replay, cmd_resume, cmd_run,
    cmd_serve, cmd_status, cmd_submit, cmd_verify, cmd_wait, emit, initialize,
};
use std::path::{Path, PathBuf};

const HELP: &str = "\
automata-temporal --state DIR init [--address https://127.0.0.1:17333]
automata-temporal --state DIR serve [--no-worker]
automata-temporal --state DIR run MISSION.json
automata-temporal --state DIR batch [--concurrency N] MISSION1.json ...
automata-temporal --state DIR submit MISSION.json
automata-temporal --state DIR status|wait|history|inspect MISSION_ID
automata-temporal --state DIR resume MISSION_ID [--retry-step STEP_ID]
automata-temporal --state DIR verify
automata-temporal replay HISTORY.json";

async fn dispatch() -> Result<i32, automata_temporal::journal::Error> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() || args == ["--help"] || args == ["help"] {
        println!("{HELP}");
        return Ok(0);
    }
    if args[0] == "replay" && args.len() == 2 {
        return cmd_replay(Path::new(&args[1])).await;
    }
    if args.len() < 3 || args[0] != "--state" { return Err(HELP.into()); }
    let (state, cmd, rest) = (Path::new(&args[1]), args[2].as_str(), &args[3..]);
    match (cmd, rest) {
        ("init", []) => ok_init(state, DEFAULT_ADDRESS),
        ("init", [f, v]) if f == "--address" => ok_init(state, v),
        ("serve", []) => cmd_serve(state, false).await,
        ("serve", [f]) if f == "--no-worker" => cmd_serve(state, true).await,
        ("run", [spec]) => cmd_run(state, Path::new(spec)).await,
        ("submit", [spec]) => cmd_submit(state, Path::new(spec)).await,
        ("batch", _) => {
            let (mut conc, mut specs) = (4usize, Vec::new());
            let mut i = 0;
            while i < rest.len() {
                if rest[i] == "--concurrency" && i + 1 < rest.len() {
                    conc = rest[i + 1].parse::<usize>()?.max(1);
                    i += 2;
                } else {
                    specs.push(PathBuf::from(&rest[i]));
                    i += 1;
                }
            }
            if specs.is_empty() { return Err(HELP.into()); }
            cmd_batch(state, conc, &specs).await
        }
        ("status", [id]) => cmd_status(state, id).await,
        ("wait", [id]) => cmd_wait(state, id).await,
        ("history", [id]) => cmd_history(state, id).await,
        ("inspect", [id]) => cmd_inspect(state, id),
        ("resume", [id]) => cmd_resume(state, id, None).await,
        ("resume", [id, f, step]) if f == "--retry-step" => cmd_resume(state, id, Some(step)).await,
        ("verify", []) => cmd_verify(state),
        _ => Err(HELP.into()),
    }
}

fn ok_init(state: &Path, addr: &str) -> Result<i32, automata_temporal::journal::Error> {
    let p = initialize(state, addr)?;
    emit(&serde_json::json!({"initialized": true, "instance_id": p.instance_id, "task_queue": p.task_queue, "address": p.address}))?;
    Ok(0)
}

#[tokio::main(worker_threads = 4)]
async fn main() {
    let _ = rustls::crypto::ring::default_provider().install_default();
    let code = dispatch().await.unwrap_or_else(|e| {
        eprintln!("{}", serde_json::json!({"error": e.to_string()}));
        2
    });
    std::process::exit(code);
}
