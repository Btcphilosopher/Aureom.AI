use std::net::SocketAddr;
use std::process::ExitCode;

use genii_broker::scheduler::Limits;
use genii_broker::server::serve;
use tokio::net::TcpListener;

const USAGE: &str = "genii-broker [--listen ADDRESS:PORT] [--memory-mb N]

Hands jobs of GENII-RECURSIVE to workers. The token that clients and workers must know is read from
GENII_BROKER_TOKEN. Without a token the broker listens on this computer only.";

#[tokio::main]
async fn main() -> ExitCode {
    match start().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("{error}");
            ExitCode::FAILURE
        }
    }
}

async fn start() -> Result<(), String> {
    let mut address: SocketAddr = ([127, 0, 0, 1], 7461).into();
    let mut limits = Limits::default();
    let mut arguments = std::env::args().skip(1);
    while let Some(argument) = arguments.next() {
        let mut value = || arguments.next().ok_or(format!("{argument} needs a value"));
        match argument.as_str() {
            "--listen" => address = value()?.parse().map_err(|e| format!("--listen: {e}"))?,
            "--memory-mb" => {
                let megabytes: usize = value()?.parse().map_err(|e| format!("--memory-mb: {e}"))?;
                limits.max_bytes = megabytes << 20;
            }
            "--help" | "-h" => {
                println!("{USAGE}");
                return Ok(());
            }
            other => return Err(format!("{other} is not known\n\n{USAGE}")),
        }
    }
    let token = std::env::var("GENII_BROKER_TOKEN").unwrap_or_default();
    if token.is_empty() && !address.ip().is_loopback() {
        return Err(format!(
            "Set GENII_BROKER_TOKEN before listening on {address}, or anyone could hand in work."
        ));
    }
    let listener = TcpListener::bind(address)
        .await
        .map_err(|e| format!("Cannot listen on {address}: {e}"))?;
    println!(
        "genii-broker listens on {}",
        listener.local_addr().map_err(|e| e.to_string())?
    );
    tokio::select! {
        result = serve(listener, token, limits) => result.map_err(|e| e.to_string()),
        _ = tokio::signal::ctrl_c() => Ok(()),
    }
}
