//! The network side: one task owns the scheduler, one pair of tasks serves each connection.

use std::collections::HashMap;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::mpsc;
use tokio::time::Instant;
use tokio_util::codec::{Framed, LinesCodec};

use crate::protocol::{Reply, Request};
use crate::scheduler::{Effect, Limits, Peer, Scheduler};

const MAX_LINE: usize = 32 << 20;
/// Messages waiting for one connection. A peer that does not read its messages is disconnected.
const MAX_WAITING: usize = 4096;
const HELLO_SECONDS: u64 = 10;

enum Input {
    Opened(Peer, mpsc::Sender<String>),
    Said(Peer, Request),
    Closed(Peer),
}

/// Serve until the listener fails.
pub async fn serve(listener: TcpListener, token: String, limits: Limits) -> std::io::Result<()> {
    let (sender, receiver) = mpsc::channel(1024);
    let broker = tokio::spawn(run(receiver, limits));
    let mut next: Peer = 0;
    loop {
        let (stream, _) = match listener.accept().await {
            Ok(accepted) => accepted,
            // Too many open files, or a connection that was gone at once. Neither ends the broker.
            Err(_) if !broker.is_finished() => {
                tokio::time::sleep(Duration::from_millis(50)).await;
                continue;
            }
            Err(error) => return Err(error),
        };
        next += 1;
        tokio::spawn(connection(next, stream, token.clone(), sender.clone()));
    }
}

fn line(reply: &Reply) -> String {
    serde_json::to_string(reply).expect("replies are plain data")
}

/// Compare without telling by the time it takes how much of the token was right.
fn same(a: &str, b: &str) -> bool {
    a.len() == b.len() && a.bytes().zip(b.bytes()).fold(0, |d, (x, y)| d | (x ^ y)) == 0
}

async fn connection(peer: Peer, stream: TcpStream, token: String, broker: mpsc::Sender<Input>) {
    let _ = stream.set_nodelay(true);
    let mut framed = Framed::new(stream, LinesCodec::new_with_max_length(MAX_LINE));
    let hello = tokio::time::timeout(Duration::from_secs(HELLO_SECONDS), framed.next()).await;
    let accepted = matches!(hello, Ok(Some(Ok(text)))
        if matches!(serde_json::from_str(&text), Ok(Request::Hello { token: given }) if same(&given, &token)));
    if !accepted {
        let _ = framed
            .send(line(&Reply::Error {
                error: "the token is wrong",
            }))
            .await;
        return;
    }
    if framed.send(line(&Reply::Welcome)).await.is_err() {
        return;
    }
    let (sender, mut outgoing) = mpsc::channel::<String>(MAX_WAITING);
    if broker.send(Input::Opened(peer, sender)).await.is_err() {
        return;
    }
    let (mut write, mut read) = framed.split();
    loop {
        tokio::select! {
            message = outgoing.recv() => match message {
                Some(text) => if write.send(text).await.is_err() { break },
                None => break,
            },
            incoming = read.next() => match incoming {
                Some(Ok(text)) => match serde_json::from_str(&text) {
                    Ok(request) => if broker.send(Input::Said(peer, request)).await.is_err() { break },
                    Err(error) => {
                        let text = format!("not understood: {error}");
                        if write.send(line(&Reply::Error { error: &text })).await.is_err() { break }
                    }
                },
                _ => break,
            },
        }
    }
    let _ = broker.send(Input::Closed(peer)).await;
}

async fn run(mut inputs: mpsc::Receiver<Input>, limits: Limits) {
    let start = Instant::now();
    let mut scheduler = Scheduler::new(limits);
    let mut peers: HashMap<Peer, mpsc::Sender<String>> = HashMap::new();
    let mut ticker = tokio::time::interval(Duration::from_millis(250));
    loop {
        let input = tokio::select! {
            input = inputs.recv() => match input { Some(input) => Some(input), None => return },
            _ = ticker.tick() => None,
        };
        let now = start.elapsed().as_millis() as u64;
        let mut lost = Vec::new();
        let effects = match input {
            None => scheduler.tick(now),
            Some(Input::Opened(peer, sender)) => {
                peers.insert(peer, sender);
                Vec::new()
            }
            Some(Input::Closed(peer)) => {
                peers.remove(&peer);
                scheduler.disconnect(peer, now)
            }
            Some(Input::Said(peer, request)) => match request {
                Request::Hello { .. } => Vec::new(),
                Request::Submit { task } => {
                    let id = task.task_id.clone();
                    scheduler.submit(peer, task, now).unwrap_or_else(|error| {
                        vec![Effect::Finished {
                            client: peer,
                            task_id: id,
                            outcome: crate::protocol::Outcome::Failed,
                            result: None,
                            error: Some(error),
                        }]
                    })
                }
                Request::Cancel { task_id } => scheduler.cancel(peer, &task_id, now),
                Request::Stats => {
                    send(
                        &peers,
                        peer,
                        line(&Reply::Stats(scheduler.stats())),
                        &mut lost,
                    );
                    Vec::new()
                }
                Request::Work { room } => scheduler.register(peer, room, now),
                Request::Heartbeat => {
                    scheduler.heartbeat(peer, now);
                    Vec::new()
                }
                Request::Complete {
                    task_id,
                    attempt,
                    result,
                } => scheduler.complete(peer, &task_id, attempt, result, now),
                Request::Fail {
                    task_id,
                    attempt,
                    error,
                    retry,
                } => scheduler.fail(peer, &task_id, attempt, error, retry, now),
            },
        };
        deliver(effects, &peers, &mut lost);
        while let Some(peer) = lost.pop() {
            if peers.remove(&peer).is_some() {
                let effects = scheduler.disconnect(peer, now);
                deliver(effects, &peers, &mut lost);
            }
        }
    }
}

fn deliver(
    effects: Vec<Effect>,
    peers: &HashMap<Peer, mpsc::Sender<String>>,
    lost: &mut Vec<Peer>,
) {
    for effect in effects {
        match effect {
            Effect::Lease {
                worker,
                task_id,
                kind,
                payload,
                attempt,
            } => {
                let reply = Reply::Lease {
                    task_id: &task_id,
                    kind: &kind,
                    payload: &payload,
                    attempt,
                };
                send(peers, worker, line(&reply), lost);
            }
            Effect::Revoke { worker, task_id } => {
                send(
                    peers,
                    worker,
                    line(&Reply::Revoke { task_id: &task_id }),
                    lost,
                );
            }
            Effect::Finished {
                client,
                task_id,
                outcome,
                result,
                error,
            } => {
                let reply = Reply::Result {
                    task_id: &task_id,
                    state: outcome,
                    result: result.as_deref(),
                    error: error.as_deref(),
                };
                send(peers, client, line(&reply), lost);
            }
        }
    }
}

fn send(
    peers: &HashMap<Peer, mpsc::Sender<String>>,
    peer: Peer,
    text: String,
    lost: &mut Vec<Peer>,
) {
    if let Some(sender) = peers.get(&peer) {
        if sender.try_send(text).is_err() {
            lost.push(peer);
        }
    }
}
