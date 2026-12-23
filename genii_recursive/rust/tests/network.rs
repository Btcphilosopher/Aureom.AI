//! The broker as clients and workers see it: over a socket, one JSON object per line.

use std::time::Duration;

use genii_broker::scheduler::Limits;
use genii_broker::server::serve;
use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader, Lines};
use tokio::net::tcp::{OwnedReadHalf, OwnedWriteHalf};
use tokio::net::{TcpListener, TcpStream};
use tokio::time::timeout;

struct Peer {
    read: Lines<BufReader<OwnedReadHalf>>,
    write: OwnedWriteHalf,
}

impl Peer {
    async fn connect(address: &str, token: &str) -> Self {
        let (read, write) = TcpStream::connect(address).await.unwrap().into_split();
        let mut peer = Self {
            read: BufReader::new(read).lines(),
            write,
        };
        peer.say(json!({"op": "hello", "token": token})).await;
        peer
    }

    async fn ready(address: &str) -> Self {
        let mut peer = Self::connect(address, "secret").await;
        assert_eq!(peer.hear().await["op"], "welcome");
        peer
    }

    async fn worker(address: &str, room: usize) -> Self {
        let mut peer = Self::ready(address).await;
        peer.say(json!({"op": "work", "room": {"solve": room}}))
            .await;
        peer
    }

    async fn say(&mut self, message: Value) {
        self.write
            .write_all(format!("{message}\n").as_bytes())
            .await
            .unwrap();
    }

    async fn hear(&mut self) -> Value {
        let line = timeout(Duration::from_secs(5), self.read.next_line()).await;
        serde_json::from_str(&line.expect("no answer").unwrap().expect("closed")).unwrap()
    }
}

async fn broker() -> String {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap().to_string();
    tokio::spawn(serve(listener, "secret".into(), Limits::default()));
    address
}

fn task(id: &str, after: &[&str]) -> Value {
    json!({"op": "submit", "task": {"task_id": id, "kind": "solve", "payload": {"text": "ü 1.50"}, "after": after}})
}

#[tokio::test]
async fn a_job_goes_to_a_worker_and_its_result_comes_back() {
    let address = broker().await;
    let mut client = Peer::ready(&address).await;
    client.say(task("a", &[])).await;
    let mut worker = Peer::worker(&address, 1).await;
    let lease = worker.hear().await;
    assert_eq!(lease["op"], "lease");
    assert_eq!(lease["payload"], json!({"text": "ü 1.50"}));
    worker
        .say(json!({"op": "complete", "task_id": "a", "attempt": lease["attempt"], "result": {"value": [1, null]}}))
        .await;
    let result = client.hear().await;
    assert_eq!(result["state"], "done");
    assert_eq!(result["result"], json!({"value": [1, null]}));
}

#[tokio::test]
async fn a_job_waits_for_what_it_depends_on() {
    let address = broker().await;
    let mut client = Peer::ready(&address).await;
    let mut worker = Peer::worker(&address, 4).await;
    client.say(task("first", &[])).await;
    client.say(task("second", &["first"])).await;
    let lease = worker.hear().await;
    assert_eq!(lease["task_id"], "first");
    worker
        .say(
            json!({"op": "complete", "task_id": "first", "attempt": lease["attempt"], "result": 1}),
        )
        .await;
    assert_eq!(worker.hear().await["task_id"], "second");
}

#[tokio::test]
async fn the_job_of_a_lost_worker_is_given_to_another() {
    let address = broker().await;
    let mut client = Peer::ready(&address).await;
    let mut first = Peer::worker(&address, 1).await;
    client.say(task("a", &[])).await;
    assert_eq!(first.hear().await["attempt"], 1);
    drop(first);
    let mut second = Peer::worker(&address, 1).await;
    let lease = second.hear().await;
    assert_eq!(
        (lease["task_id"].as_str(), lease["attempt"].as_u64()),
        (Some("a"), Some(2))
    );
}

#[tokio::test]
async fn a_cancelled_job_is_taken_from_its_worker() {
    let address = broker().await;
    let mut client = Peer::ready(&address).await;
    let mut worker = Peer::worker(&address, 1).await;
    client.say(task("a", &[])).await;
    worker.hear().await;
    client.say(json!({"op": "cancel", "task_id": "a"})).await;
    assert_eq!(worker.hear().await["op"], "revoke");
    assert_eq!(client.hear().await["state"], "cancelled");
}

#[tokio::test]
async fn strangers_are_turned_away() {
    let address = broker().await;
    let mut stranger = Peer::connect(&address, "guess").await;
    assert_eq!(stranger.hear().await["op"], "error");
    assert!(stranger.read.next_line().await.unwrap().is_none());
}

#[tokio::test]
async fn what_is_not_understood_is_answered() {
    let address = broker().await;
    let mut client = Peer::ready(&address).await;
    client.say(json!({"op": "submit", "task": 5})).await;
    assert_eq!(client.hear().await["op"], "error");
}
