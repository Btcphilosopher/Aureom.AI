//! What runs where, and when. A state machine: every call takes the time as an argument and returns what has to be
//! told to whom, so that all of it can be tested without a network or a clock.

use std::cmp::Reverse;
use std::collections::{BTreeSet, HashMap, HashSet, VecDeque};

use serde_json::value::RawValue;

use crate::protocol::{Outcome, Stats, TaskSpec};

/// A connection, either of a client or of a worker.
pub type Peer = u64;
type Millis = u64;

/// Outcomes of finished tasks are remembered this long, for tasks handed in later that depend on them.
const REMEMBERED: usize = 10_000;

#[derive(Debug, Clone, Copy)]
pub struct Limits {
    /// Payloads held at the same time. A task that would exceed this is refused, so memory cannot run out.
    pub max_bytes: usize,
    pub max_tasks: usize,
    /// A worker silent for longer is taken for lost.
    pub worker_silence_ms: Millis,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            max_bytes: 512 << 20,
            max_tasks: 100_000,
            worker_silence_ms: 20_000,
        }
    }
}

#[derive(Debug)]
pub enum Effect {
    Lease {
        worker: Peer,
        task_id: String,
        kind: String,
        payload: Box<RawValue>,
        attempt: u32,
    },
    Revoke {
        worker: Peer,
        task_id: String,
    },
    Finished {
        client: Peer,
        task_id: String,
        outcome: Outcome,
        result: Option<Box<RawValue>>,
        error: Option<String>,
    },
}

#[derive(Debug)]
enum State {
    /// Waiting for this many other tasks.
    Blocked(usize),
    Ready,
    Leased {
        worker: Peer,
        deadline: Millis,
    },
}

#[derive(Debug)]
struct Task {
    client: Peer,
    kind: String,
    payload: Box<RawValue>,
    priority: i64,
    order: u64,
    timeout: Millis,
    max_attempts: u32,
    attempt: u32,
    state: State,
    dependents: Vec<String>,
}

#[derive(Debug)]
struct Worker {
    room: HashMap<String, usize>,
    leases: HashSet<String>,
    heard: Millis,
}

type Queue = BTreeSet<(Reverse<i64>, u64, String)>;

#[derive(Debug, Default)]
pub struct Scheduler {
    limits: Limits,
    tasks: HashMap<String, Task>,
    ready: HashMap<String, Queue>,
    workers: HashMap<Peer, Worker>,
    outcomes: HashMap<String, Outcome>,
    outcome_order: VecDeque<String>,
    next_order: u64,
    bytes: usize,
    finished: u64,
    requeued: u64,
}

impl Scheduler {
    pub fn new(limits: Limits) -> Self {
        Self {
            limits,
            ..Self::default()
        }
    }

    pub fn stats(&self) -> Stats {
        let count =
            |wanted: fn(&State) -> bool| self.tasks.values().filter(|t| wanted(&t.state)).count();
        Stats {
            workers: self.workers.len(),
            blocked: count(|s| matches!(s, State::Blocked(_))),
            ready: count(|s| matches!(s, State::Ready)),
            leased: count(|s| matches!(s, State::Leased { .. })),
            finished: self.finished,
            requeued: self.requeued,
            bytes: self.bytes,
        }
    }

    /// Take a task in. A dependency must have been handed in before, which rules out circles.
    pub fn submit(
        &mut self,
        client: Peer,
        spec: TaskSpec,
        now: Millis,
    ) -> Result<Vec<Effect>, String> {
        let size = spec.payload.get().len();
        if self.tasks.contains_key(&spec.task_id) || self.outcomes.contains_key(&spec.task_id) {
            return Err(format!("task {} was already handed in", spec.task_id));
        }
        if self.tasks.len() >= self.limits.max_tasks {
            return Err("the broker holds too many tasks".into());
        }
        if self.bytes + size > self.limits.max_bytes {
            return Err("the broker has no memory left for this task".into());
        }
        let after: BTreeSet<&String> = spec.after.iter().collect();
        for id in &after {
            if !self.tasks.contains_key(*id) && !self.outcomes.contains_key(*id) {
                return Err(format!("it depends on {id}, which is not known"));
            }
        }
        let id = spec.task_id.clone();
        if after
            .iter()
            .any(|d| self.outcomes.get(*d).is_some_and(|o| *o != Outcome::Done))
        {
            self.remember(&id, Outcome::Failed);
            return Ok(vec![Effect::Finished {
                client,
                task_id: id,
                outcome: Outcome::Failed,
                result: None,
                error: Some("a task it depends on did not succeed".into()),
            }]);
        }
        let mut waiting = 0;
        for dependency in after {
            if let Some(task) = self.tasks.get_mut(dependency) {
                task.dependents.push(id.clone());
                waiting += 1;
            }
        }
        self.bytes += size;
        self.next_order += 1;
        self.tasks.insert(
            id.clone(),
            Task {
                client,
                kind: spec.kind,
                payload: spec.payload,
                priority: spec.priority,
                order: self.next_order,
                timeout: spec.timeout_ms,
                max_attempts: spec.max_attempts.max(1),
                attempt: 0,
                state: State::Blocked(waiting),
                dependents: Vec::new(),
            },
        );
        if waiting == 0 {
            self.make_ready(&id);
        }
        Ok(self.assign(now))
    }

    pub fn register(
        &mut self,
        worker: Peer,
        room: HashMap<String, usize>,
        now: Millis,
    ) -> Vec<Effect> {
        let leases = self
            .workers
            .remove(&worker)
            .map(|w| w.leases)
            .unwrap_or_default();
        self.workers.insert(
            worker,
            Worker {
                room,
                leases,
                heard: now,
            },
        );
        self.assign(now)
    }

    pub fn heartbeat(&mut self, worker: Peer, now: Millis) {
        if let Some(worker) = self.workers.get_mut(&worker) {
            worker.heard = now;
        }
    }

    /// A result counts only from the worker that holds the lease, for the attempt it was given.
    fn holds(&self, worker: Peer, id: &str, attempt: u32) -> bool {
        self.tasks.get(id).is_some_and(|t| {
            t.attempt == attempt
                && matches!(t.state, State::Leased { worker: holder, .. } if holder == worker)
        })
    }

    pub fn complete(
        &mut self,
        worker: Peer,
        id: &str,
        attempt: u32,
        result: Box<RawValue>,
        now: Millis,
    ) -> Vec<Effect> {
        self.heartbeat(worker, now);
        if !self.holds(worker, id, attempt) {
            return Vec::new();
        }
        let mut effects = self.finish(id, Outcome::Done, Some(result), None);
        effects.extend(self.assign(now));
        effects
    }

    pub fn fail(
        &mut self,
        worker: Peer,
        id: &str,
        attempt: u32,
        error: String,
        retry: bool,
        now: Millis,
    ) -> Vec<Effect> {
        self.heartbeat(worker, now);
        if !self.holds(worker, id, attempt) {
            return Vec::new();
        }
        let mut effects = if retry {
            self.give_back(id, Outcome::Failed, error)
        } else {
            self.finish(id, Outcome::Failed, None, Some(error))
        };
        effects.extend(self.assign(now));
        effects
    }

    /// Only the client that handed a task in can cancel it.
    pub fn cancel(&mut self, client: Peer, id: &str, now: Millis) -> Vec<Effect> {
        if self.tasks.get(id).is_none_or(|t| t.client != client) {
            return Vec::new();
        }
        let mut effects = self.revoke(id);
        effects.extend(self.finish(id, Outcome::Cancelled, None, None));
        effects.extend(self.assign(now));
        effects
    }

    /// A connection ended. Its tasks are cancelled, and what it was working on goes to others.
    pub fn disconnect(&mut self, peer: Peer, now: Millis) -> Vec<Effect> {
        let mut effects = self.lose_worker(peer);
        let mut own: Vec<(u64, String)> = self
            .tasks
            .iter()
            .filter(|(_, t)| t.client == peer)
            .map(|(id, t)| (t.order, id.clone()))
            .collect();
        own.sort_unstable();
        for (_, id) in own {
            effects.extend(self.revoke(&id));
            effects.extend(self.finish(&id, Outcome::Cancelled, None, None));
        }
        effects.extend(self.assign(now));
        // Nobody is left to tell.
        effects.retain(|e| !matches!(e, Effect::Finished { client, .. } if *client == peer));
        effects
    }

    /// To be called regularly: gives up on silent workers and on attempts that take too long.
    pub fn tick(&mut self, now: Millis) -> Vec<Effect> {
        let silence = self.limits.worker_silence_ms;
        let lost: Vec<Peer> = self
            .workers
            .iter()
            .filter(|(_, w)| now.saturating_sub(w.heard) > silence)
            .map(|(p, _)| *p)
            .collect();
        let mut effects: Vec<Effect> = lost.into_iter().flat_map(|w| self.lose_worker(w)).collect();
        let late: Vec<String> = self
            .tasks
            .iter()
            .filter(|(_, t)| matches!(t.state, State::Leased { deadline, .. } if now >= deadline))
            .map(|(id, _)| id.clone())
            .collect();
        for id in late {
            effects.extend(self.revoke(&id));
            effects.extend(self.finish(
                &id,
                Outcome::Expired,
                None,
                Some("it took too long".into()),
            ));
        }
        effects.extend(self.assign(now));
        effects
    }

    fn lose_worker(&mut self, peer: Peer) -> Vec<Effect> {
        let Some(worker) = self.workers.remove(&peer) else {
            return Vec::new();
        };
        worker
            .leases
            .into_iter()
            .flat_map(|id| self.give_back(&id, Outcome::Failed, "the worker was lost".into()))
            .collect()
    }

    /// Queue a leased task again, or end it when its attempts are used up.
    fn give_back(&mut self, id: &str, outcome: Outcome, error: String) -> Vec<Effect> {
        let Some(task) = self.tasks.get(id) else {
            return Vec::new();
        };
        if task.attempt >= task.max_attempts {
            return self.finish(id, outcome, None, Some(error));
        }
        self.release(id);
        self.requeued += 1;
        self.make_ready(id);
        Vec::new()
    }

    fn make_ready(&mut self, id: &str) {
        if let Some(task) = self.tasks.get_mut(id) {
            task.state = State::Ready;
            let key = (Reverse(task.priority), task.order, id.to_owned());
            self.ready.entry(task.kind.clone()).or_default().insert(key);
        }
    }

    fn release(&mut self, id: &str) {
        if let Some(Task {
            state: State::Leased { worker, .. },
            ..
        }) = self.tasks.get(id)
        {
            if let Some(worker) = self.workers.get_mut(worker) {
                worker.leases.remove(id);
            }
        }
    }

    fn revoke(&mut self, id: &str) -> Vec<Effect> {
        match self.tasks.get(id).map(|t| &t.state) {
            Some(State::Leased { worker, .. }) => vec![Effect::Revoke {
                worker: *worker,
                task_id: id.to_owned(),
            }],
            _ => Vec::new(),
        }
    }

    /// End a task, free its memory and settle the tasks that depend on it.
    fn finish(
        &mut self,
        id: &str,
        outcome: Outcome,
        result: Option<Box<RawValue>>,
        error: Option<String>,
    ) -> Vec<Effect> {
        let mut effects = Vec::new();
        let mut pending = VecDeque::from([(id.to_owned(), outcome, result, error)]);
        while let Some((id, outcome, result, error)) = pending.pop_front() {
            self.release(&id);
            let Some(task) = self.tasks.remove(&id) else {
                continue;
            };
            if let Some(queue) = self.ready.get_mut(&task.kind) {
                queue.remove(&(Reverse(task.priority), task.order, id.clone()));
            }
            self.bytes -= task.payload.get().len();
            self.finished += 1;
            self.remember(&id, outcome);
            for dependent in task.dependents {
                if outcome != Outcome::Done {
                    let why = Some("a task it depends on did not succeed".to_owned());
                    pending.push_back((dependent, Outcome::Failed, None, why));
                } else if let Some(State::Blocked(n)) =
                    self.tasks.get_mut(&dependent).map(|t| &mut t.state)
                {
                    *n -= 1;
                    if *n == 0 {
                        self.make_ready(&dependent);
                    }
                }
            }
            effects.push(Effect::Finished {
                client: task.client,
                task_id: id,
                outcome,
                result,
                error,
            });
        }
        effects
    }

    fn remember(&mut self, id: &str, outcome: Outcome) {
        self.outcomes.insert(id.to_owned(), outcome);
        self.outcome_order.push_back(id.to_owned());
        if self.outcome_order.len() > REMEMBERED {
            if let Some(oldest) = self.outcome_order.pop_front() {
                self.outcomes.remove(&oldest);
            }
        }
    }

    /// Give ready tasks to workers with room: the most urgent first, to the worker with the most room.
    fn assign(&mut self, now: Millis) -> Vec<Effect> {
        let mut effects = Vec::new();
        let mut kinds: Vec<String> = self
            .ready
            .iter()
            .filter(|(_, queue)| !queue.is_empty())
            .map(|(kind, _)| kind.clone())
            .collect();
        kinds.sort_unstable();
        for kind in kinds {
            loop {
                let best = self
                    .workers
                    .iter()
                    .map(|(peer, w)| {
                        let busy = w
                            .leases
                            .iter()
                            .filter(|id| self.tasks.get(*id).is_some_and(|t| t.kind == kind));
                        (
                            w.room
                                .get(&kind)
                                .copied()
                                .unwrap_or(0)
                                .saturating_sub(busy.count()),
                            Reverse(*peer),
                        )
                    })
                    .max();
                let Some((free, Reverse(peer))) = best else {
                    break;
                };
                if free == 0 {
                    break;
                }
                let Some((_, _, id)) = self.ready.get_mut(&kind).and_then(BTreeSet::pop_first)
                else {
                    break;
                };
                let Some(task) = self.tasks.get_mut(&id) else {
                    continue;
                };
                task.attempt += 1;
                task.state = State::Leased {
                    worker: peer,
                    deadline: now.saturating_add(task.timeout),
                };
                effects.push(Effect::Lease {
                    worker: peer,
                    task_id: id.clone(),
                    kind: kind.clone(),
                    payload: task.payload.clone(),
                    attempt: task.attempt,
                });
                if let Some(worker) = self.workers.get_mut(&peer) {
                    worker.leases.insert(id);
                }
            }
        }
        effects
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn raw(text: &str) -> Box<RawValue> {
        RawValue::from_string(text.to_owned()).unwrap()
    }

    fn task(id: &str, priority: i64, after: &[&str]) -> TaskSpec {
        TaskSpec {
            task_id: id.into(),
            kind: "solve".into(),
            payload: raw("{\"n\":1}"),
            priority,
            after: after.iter().map(|s| (*s).into()).collect(),
            timeout_ms: 1000,
            max_attempts: 2,
        }
    }

    fn room(n: usize) -> HashMap<String, usize> {
        HashMap::from([("solve".to_owned(), n)])
    }

    fn leased(effects: &[Effect]) -> Vec<&str> {
        effects
            .iter()
            .filter_map(|e| match e {
                Effect::Lease { task_id, .. } => Some(task_id.as_str()),
                _ => None,
            })
            .collect()
    }

    fn finished(effects: &[Effect]) -> Vec<(&str, Outcome)> {
        effects
            .iter()
            .filter_map(|e| match e {
                Effect::Finished {
                    task_id, outcome, ..
                } => Some((task_id.as_str(), *outcome)),
                _ => None,
            })
            .collect()
    }

    #[test]
    fn urgent_tasks_go_first_and_equals_in_order() {
        let mut s = Scheduler::new(Limits::default());
        for (id, priority) in [("low", 0), ("first", 5), ("second", 5)] {
            assert!(s.submit(1, task(id, priority, &[]), 0).unwrap().is_empty());
        }
        assert_eq!(leased(&s.register(9, room(2), 0)), ["first", "second"]);
        assert_eq!(leased(&s.complete(9, "first", 1, raw("1"), 1)), ["low"]);
    }

    #[test]
    fn a_task_waits_for_what_it_depends_on() {
        let mut s = Scheduler::new(Limits::default());
        s.register(9, room(4), 0);
        assert_eq!(leased(&s.submit(1, task("a", 0, &[]), 0).unwrap()), ["a"]);
        assert_eq!(leased(&s.submit(1, task("b", 0, &[]), 0).unwrap()), ["b"]);
        assert!(s
            .submit(1, task("c", 0, &["a", "b"]), 0)
            .unwrap()
            .is_empty());
        assert!(leased(&s.complete(9, "a", 1, raw("1"), 1)).is_empty());
        assert_eq!(leased(&s.complete(9, "b", 1, raw("1"), 1)), ["c"]);
        // A dependency that is already done does not hold anything up.
        assert_eq!(
            leased(&s.submit(1, task("d", 0, &["a"]), 2).unwrap()),
            ["d"]
        );
        assert!(s.submit(1, task("e", 0, &["unknown"]), 2).is_err());
    }

    #[test]
    fn a_failure_ends_everything_that_depends_on_it() {
        let mut s = Scheduler::new(Limits::default());
        s.register(9, room(1), 0);
        s.submit(1, task("a", 0, &[]), 0).unwrap();
        s.submit(1, task("b", 0, &["a"]), 0).unwrap();
        s.submit(1, task("c", 0, &["b"]), 0).unwrap();
        let effects = s.fail(9, "a", 1, "broken".into(), false, 1);
        assert_eq!(
            finished(&effects),
            [
                ("a", Outcome::Failed),
                ("b", Outcome::Failed),
                ("c", Outcome::Failed)
            ]
        );
        assert_eq!(
            finished(&s.submit(1, task("d", 0, &["c"]), 1).unwrap()),
            [("d", Outcome::Failed)]
        );
        assert_eq!(s.stats().bytes, 0);
    }

    #[test]
    fn work_of_a_lost_worker_goes_to_another_and_its_late_result_is_ignored() {
        let mut s = Scheduler::new(Limits::default());
        s.register(8, room(1), 0);
        assert_eq!(leased(&s.submit(1, task("a", 0, &[]), 0).unwrap()), ["a"]);
        s.register(9, room(1), 0);
        s.heartbeat(9, 19_000);
        assert!(
            s.complete(9, "a", 1, raw("1"), 500).is_empty(),
            "worker 9 does not hold the task"
        );
        let effects = s.disconnect(8, 600);
        assert!(matches!(
            &effects[..],
            [Effect::Lease {
                worker: 9,
                attempt: 2,
                ..
            }]
        ));
        assert!(s.complete(8, "a", 1, raw("1"), 700).is_empty());
        assert_eq!(
            finished(&s.complete(9, "a", 2, raw("2"), 800)),
            [("a", Outcome::Done)]
        );
        assert_eq!(s.stats().requeued, 1);
    }

    #[test]
    fn silence_and_lateness_are_noticed() {
        let mut s = Scheduler::new(Limits {
            worker_silence_ms: 100,
            ..Limits::default()
        });
        s.register(8, room(1), 0);
        s.submit(1, task("a", 0, &[]), 0).unwrap();
        s.tick(101);
        assert_eq!((s.stats().workers, s.stats().ready), (0, 1));
        s.register(9, room(1), 200);
        s.heartbeat(9, 1199);
        assert!(finished(&s.tick(1199)).is_empty());
        let effects = s.tick(1200);
        assert!(matches!(effects[0], Effect::Revoke { worker: 9, .. }));
        assert_eq!(finished(&effects), [("a", Outcome::Expired)]);
    }

    #[test]
    fn only_the_owner_cancels_and_a_running_task_is_revoked() {
        let mut s = Scheduler::new(Limits::default());
        s.register(9, room(1), 0);
        s.submit(1, task("a", 0, &[]), 0).unwrap();
        s.submit(1, task("b", 0, &[]), 0).unwrap();
        assert!(s.cancel(2, "a", 1).is_empty());
        let effects = s.cancel(1, "a", 1);
        assert!(matches!(effects[0], Effect::Revoke { worker: 9, .. }));
        assert_eq!(finished(&effects), [("a", Outcome::Cancelled)]);
        assert_eq!(leased(&effects), ["b"]);
    }

    #[test]
    fn memory_is_bounded() {
        let mut s = Scheduler::new(Limits {
            max_bytes: 14,
            ..Limits::default()
        });
        s.submit(1, task("a", 0, &[]), 0).unwrap();
        s.submit(1, task("b", 0, &[]), 0).unwrap();
        assert!(s.submit(1, task("c", 0, &[]), 0).is_err());
        s.cancel(1, "a", 0);
        assert!(s.submit(1, task("c", 0, &[]), 0).is_ok());
        assert!(
            s.submit(1, task("a", 0, &[]), 0).is_err(),
            "an identifier is used once"
        );
    }

    /// Random submissions, failures, losses and cancellations. Every task must end exactly once, and nothing may leak.
    #[test]
    fn every_task_ends_exactly_once_whatever_happens() {
        for seed in 1..200_u64 {
            let mut random = seed;
            let mut next = |n: u64| {
                random ^= random << 13;
                random ^= random >> 7;
                random ^= random << 17;
                random % n
            };
            let mut s = Scheduler::new(Limits {
                worker_silence_ms: 50,
                ..Limits::default()
            });
            let mut ended: HashMap<String, u32> = HashMap::new();
            let mut held: Vec<(Peer, String, u32)> = Vec::new();
            let (mut submitted, mut peer, mut now) = (0_u64, 100, 0);
            let mut account = |effects: Vec<Effect>, held: &mut Vec<(Peer, String, u32)>| {
                for effect in effects {
                    match effect {
                        Effect::Lease {
                            worker,
                            task_id,
                            attempt,
                            ..
                        } => held.push((worker, task_id, attempt)),
                        Effect::Revoke { worker, task_id } => {
                            held.retain(|h| h.0 != worker || h.1 != task_id)
                        }
                        Effect::Finished { task_id, .. } => *ended.entry(task_id).or_default() += 1,
                    }
                }
            };
            for _ in 0..300 {
                now += next(20);
                let effects = match next(10) {
                    0..=3 => {
                        submitted += 1;
                        let after: Vec<String> = (0..next(3))
                            .filter(|_| submitted > 1)
                            .map(|_| format!("t{}", 1 + next(submitted - 1)))
                            .collect();
                        let after: Vec<&str> = after.iter().map(String::as_str).collect();
                        s.submit(
                            1,
                            task(&format!("t{submitted}"), next(3) as i64, &after),
                            now,
                        )
                        .unwrap()
                    }
                    4 => {
                        peer += 1;
                        s.register(peer, room(1 + next(3) as usize), now)
                    }
                    5 if !held.is_empty() => {
                        let (worker, id, attempt) =
                            held.swap_remove(next(held.len() as u64) as usize);
                        s.fail(worker, &id, attempt, "x".into(), next(2) == 0, now)
                    }
                    6 => s.disconnect(100 + next(peer - 99), now),
                    7 => s.cancel(1, &format!("t{}", 1 + next(submitted.max(1))), now),
                    8 => s.tick(now),
                    _ if !held.is_empty() => {
                        let (worker, id, attempt) =
                            held.swap_remove(next(held.len() as u64) as usize);
                        s.complete(worker, &id, attempt, raw("1"), now)
                    }
                    _ => Vec::new(),
                };
                account(effects, &mut held);
            }
            account(s.register(1_000_000, room(1000), now), &mut held);
            while let Some((worker, id, attempt)) = held.pop() {
                account(s.complete(worker, &id, attempt, raw("1"), now), &mut held);
                account(s.tick(now), &mut held);
            }
            for _ in 0..5 {
                now += 2000;
                s.heartbeat(1_000_000, now);
                account(s.tick(now), &mut held);
            }
            assert_eq!(
                ended.len() as u64,
                submitted,
                "seed {seed}: {:?}",
                s.stats()
            );
            assert!(ended.values().all(|n| *n == 1), "seed {seed}");
            assert_eq!((s.stats().bytes, s.stats().leased), (0, 0), "seed {seed}");
        }
    }
}
