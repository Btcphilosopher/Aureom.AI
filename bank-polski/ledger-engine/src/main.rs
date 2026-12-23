use ledger_engine::db::{connect, Res};
use ledger_engine::verify;
use postgres::error::SqlState;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

const HELP: &str = "ledger-engine - independent verification and high-volume posting for the Bank Polski ledger

  ledger-engine verify [--threads N]                 recompute all balances, hashes and seals; exit code 1 if anything differs
  ledger-engine serve  [--port P] [--interval SEC]   verify continuously and publish /healthz, /verify and /metrics
  ledger-engine post   [--threads N] < journals.ndjson   post one journal per line through core.post_journal
  ledger-engine bench  [--threads N] [--journals N]  measure posting speed; only in a database whose name contains 'bench'

The database is taken from BP_DATABASE_URL.";

fn option(args: &[String], name: &str, default: usize) -> usize {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).and_then(|v| v.parse().ok()).unwrap_or(default)
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let url = std::env::var("BP_DATABASE_URL").unwrap_or_else(|_| "postgresql://bp_app:dev-app@localhost:5432/bankpolski".into());
    let threads = option(&args, "--threads", 4).clamp(1, 64);
    let result = match args.first().map(String::as_str) {
        Some("verify") => verify::run(&url, threads).map(|r| (r["ok"] == json!(true), r)),
        Some("serve") => serve(&url, option(&args, "--port", 9100) as u16, option(&args, "--interval", 300) as u64, threads).map(|_| (true, json!({}))),
        Some("post") => {
            let lines = std::io::stdin().lock().lines().map_while(Result::ok).filter(|l| !l.trim().is_empty());
            post(&url, threads, lines)
        }
        Some("bench") => bench(&url, threads, option(&args, "--journals", 20_000)),
        _ => {
            println!("{HELP}");
            return;
        }
    };
    match result {
        Ok((ok, report)) => {
            println!("{}", serde_json::to_string_pretty(&report).unwrap_or_default());
            std::process::exit(if ok { 0 } else { 1 });
        }
        Err(e) => {
            eprintln!("ledger-engine: {e}");
            std::process::exit(2);
        }
    }
}

/// Every line is posted in its own transaction. Idempotency keys make it safe to run the same file again after a failure.
fn post(url: &str, threads: usize, lines: impl Iterator<Item = String>) -> Res<(bool, Value)> {
    let started = Instant::now();
    let (send, receive) = mpsc::sync_channel::<(usize, String)>(threads * 64);
    let receive = Arc::new(Mutex::new(receive));
    let outcome: Vec<Res<(u64, Vec<Value>)>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..threads)
            .map(|_| {
                let receive = receive.clone();
                scope.spawn(move || post_worker(url, &receive))
            })
            .collect();
        drop(receive);
        for (n, line) in lines.enumerate() {
            if send.send((n + 1, line)).is_err() {
                break; // all workers have stopped; their errors are returned below
            }
        }
        drop(send);
        handles.into_iter().map(|h| h.join().unwrap_or_else(|_| Err("a worker stopped".into()))).collect()
    });
    let (mut posted, mut refused) = (0, vec![]);
    for r in outcome {
        let (n, errors) = r?;
        posted += n;
        refused.extend(errors);
    }
    let seconds = started.elapsed().as_secs_f64();
    let count = refused.len();
    refused.truncate(50);
    Ok((count == 0, json!({"posted": posted, "refused": count, "errors": refused, "seconds": (seconds * 1000.0).round() / 1000.0, "journals_per_second": (posted as f64 / seconds.max(0.001)).round()})))
}

fn post_worker(url: &str, receive: &Mutex<mpsc::Receiver<(usize, String)>>) -> Res<(u64, Vec<Value>)> {
    let mut client = connect(url)?;
    let statement = client.prepare("SELECT id FROM core.post_journal($1)")?;
    let (mut posted, mut errors) = (0, vec![]);
    loop {
        let next = receive.lock().map_err(|_| "queue poisoned")?.recv();
        let Ok((n, line)) = next else { return Ok((posted, errors)) };
        let journal: Value = match serde_json::from_str(&line) {
            Ok(v) => v,
            Err(e) => {
                errors.push(json!({"line": n, "error": e.to_string()}));
                continue;
            }
        };
        let mut attempts = 0;
        loop {
            match client.query_one(&statement, &[&journal]) {
                Ok(_) => {
                    posted += 1;
                    break;
                }
                Err(e) if attempts < 5 && matches!(e.code(), Some(c) if *c == SqlState::T_R_DEADLOCK_DETECTED || *c == SqlState::T_R_SERIALIZATION_FAILURE) => attempts += 1,
                Err(e) if e.is_closed() => return Err(e.into()),
                Err(e) => {
                    errors.push(json!({"line": n, "error": e.as_db_error().map(|d| d.message().to_string()).unwrap_or_else(|| e.to_string())}));
                    break;
                }
            }
        }
    }
}

fn bench(url: &str, threads: usize, journals: usize) -> Res<(bool, Value)> {
    let mut client = connect(url)?;
    let name: String = client.query_one("SELECT current_database()::text", &[])?.get(0);
    if !name.contains("bench") {
        return Err(format!("posted journals are permanent; '{name}' is not a benchmark database").into());
    }
    let accounts: Vec<i64> = client
        .query("SELECT id FROM core.accounts WHERE kind='CUSTOMER' AND currency='PLN' AND status='ACTIVE' AND matures_on IS NULL AND NOT block_debit ORDER BY id LIMIT 500", &[])?
        .iter()
        .map(|r| r.get(0))
        .collect();
    if accounts.len() < 2 {
        return Err("seed the benchmark database first".into());
    }
    let run = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_nanos();
    let lines = (0..journals).map(|i| {
        let (a, b) = (accounts[i % accounts.len()], accounts[(i * 7 + 1) % accounts.len()]);
        let b = if a == b { accounts[(i + 1) % accounts.len()] } else { b };
        json!({"idempotency_key": format!("bench:{run}:{i}"), "kind": "BENCHMARK", "description": "benchmark", "source_service": "ledger-engine",
            "entries": [{"account_id": a, "side": "D", "amount": "0.01", "currency": "PLN"}, {"account_id": b, "side": "C", "amount": "0.01", "currency": "PLN"}]})
        .to_string()
    });
    post(url, threads, lines)
}

/// A verification every `interval` seconds, published for the monitoring system.
fn serve(url: &str, port: u16, interval: u64, threads: usize) -> Res<()> {
    let latest: Arc<Mutex<Value>> = Arc::new(Mutex::new(json!({"ok": null})));
    let shared = latest.clone();
    let owned = url.to_string();
    std::thread::spawn(move || loop {
        let report = verify::run(&owned, threads).unwrap_or_else(|e| json!({"ok": null, "error": e.to_string()}));
        eprintln!("{}", json!({"logger": "ledger-engine", "ok": report["ok"], "journals": report["journals"], "problems": report["problems"], "error": report["error"]}));
        if let Ok(mut v) = shared.lock() {
            *v = report;
        }
        std::thread::sleep(Duration::from_secs(interval.max(5)));
    });
    let listener = TcpListener::bind(("0.0.0.0", port))?;
    eprintln!("{}", json!({"logger": "ledger-engine", "listening": port}));
    for stream in listener.incoming() {
        let Ok(mut stream) = stream else { continue };
        let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
        let mut line = String::new();
        if BufReader::new((&stream).take(4096)).read_line(&mut line).is_err() {
            continue;
        }
        let report = latest.lock().map(|v| v.clone()).unwrap_or_default();
        let path = line.split_whitespace().nth(1).unwrap_or("/");
        let (status, kind, body) = match path {
            "/healthz" => ("200 OK", "text/plain", "ok".to_string()),
            "/verify" => (if report["ok"] == json!(false) { "500 Internal Server Error" } else { "200 OK" }, "application/json", report.to_string()),
            "/metrics" => ("200 OK", "text/plain; version=0.0.4", metrics(&report)),
            _ => ("404 Not Found", "text/plain", "not found".to_string()),
        };
        let _ = write!(stream, "HTTP/1.1 {status}\r\nContent-Type: {kind}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len());
    }
    Ok(())
}

fn metrics(r: &Value) -> String {
    let ok = match r["ok"].as_bool() {
        Some(true) => 1,
        Some(false) => 0,
        None => -1, // not verified yet, or the database could not be read
    };
    let mut out = format!("# HELP bankpolski_ledger_ok 1 verified, 0 differences found, -1 not verified\n# TYPE bankpolski_ledger_ok gauge\nbankpolski_ledger_ok {ok}\n");
    for (key, name) in [("journals", "journals"), ("entries", "entries"), ("problems", "problems"), ("seconds", "verification_seconds")] {
        if let Some(v) = r[key].as_f64() {
            out += &format!("# TYPE bankpolski_ledger_{name} gauge\nbankpolski_ledger_{name} {v}\n");
        }
    }
    out
}
