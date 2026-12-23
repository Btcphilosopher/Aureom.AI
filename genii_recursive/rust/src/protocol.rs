use std::collections::HashMap;

use serde::{Deserialize, Serialize};
use serde_json::value::RawValue;

/// A job as a client hands it in. The payload is passed on as it came and is never looked into.
#[derive(Debug, Deserialize)]
pub struct TaskSpec {
    pub task_id: String,
    pub kind: String,
    pub payload: Box<RawValue>,
    #[serde(default)]
    pub priority: i64,
    /// Tasks that must have succeeded first.
    #[serde(default)]
    pub after: Vec<String>,
    /// How long one attempt may take.
    #[serde(default = "default_timeout")]
    pub timeout_ms: u64,
    #[serde(default = "default_attempts")]
    pub max_attempts: u32,
}

fn default_timeout() -> u64 {
    600_000
}

fn default_attempts() -> u32 {
    3
}

#[derive(Debug, Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Request {
    Hello {
        token: String,
    },
    // From clients.
    #[serde(skip_deserializing)]
    Submit {
        task: TaskSpec,
    },
    Cancel {
        task_id: String,
    },
    Stats,
    // From workers. `room` is how many jobs of each kind the worker does at the same time.
    Work {
        room: HashMap<String, usize>,
    },
    Heartbeat,
    #[serde(skip_deserializing)]
    Complete {
        task_id: String,
        attempt: u32,
        result: Box<RawValue>,
    },
    Fail {
        task_id: String,
        attempt: u32,
        error: String,
        #[serde(default)]
        retry: bool,
    },
}

impl Request {
    /// Payloads and results stay the text they came as. serde cannot do that inside a tagged enum, so the two messages
    /// that carry one are read here.
    pub fn parse(text: &str) -> serde_json::Result<Self> {
        #[derive(Deserialize)]
        struct Op {
            op: String,
        }
        #[derive(Deserialize)]
        struct Submit {
            task: TaskSpec,
        }
        #[derive(Deserialize)]
        struct Complete {
            task_id: String,
            attempt: u32,
            result: Box<RawValue>,
        }
        match serde_json::from_str::<Op>(text)?.op.as_str() {
            "submit" => serde_json::from_str(text).map(|Submit { task }| Self::Submit { task }),
            "complete" => serde_json::from_str(text).map(|c: Complete| Self::Complete {
                task_id: c.task_id,
                attempt: c.attempt,
                result: c.result,
            }),
            _ => serde_json::from_str(text),
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Outcome {
    Done,
    Failed,
    Cancelled,
    Expired,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
pub struct Stats {
    pub workers: usize,
    pub blocked: usize,
    pub ready: usize,
    pub leased: usize,
    pub finished: u64,
    pub requeued: u64,
    pub bytes: usize,
}

#[derive(Debug, Serialize)]
#[serde(tag = "op", rename_all = "snake_case")]
pub enum Reply<'a> {
    Welcome,
    Error {
        error: &'a str,
    },
    Lease {
        task_id: &'a str,
        kind: &'a str,
        payload: &'a RawValue,
        attempt: u32,
    },
    Revoke {
        task_id: &'a str,
    },
    Result {
        task_id: &'a str,
        state: Outcome,
        #[serde(skip_serializing_if = "Option::is_none")]
        result: Option<&'a RawValue>,
        #[serde(skip_serializing_if = "Option::is_none")]
        error: Option<&'a str>,
    },
    Stats(Stats),
}
