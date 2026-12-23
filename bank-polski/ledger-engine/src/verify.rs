//! Recomputes every balance, journal hash and seal from the raw entries.
use crate::db::{connect, Res};
use crate::{format_minor, hex, parse_minor, Entry, Journal, Minor};
use postgres::fallible_iterator::FallibleIterator;
use postgres::{Client, IsolationLevel, Transaction};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::Instant;

const SHOWN: usize = 20;
const GENESIS: &str = "0000000000000000000000000000000000000000000000000000000000000000";

/// One unit of work: the journals of a seal, or those posted after the last one.
#[derive(Clone, Debug)]
struct Part {
    from: i64,
    to: i64,
    seal: Option<Seal>,
}
#[derive(Clone, Debug)]
struct Seal {
    id: i64,
    prev_hash: String,
    seal_hash: String,
    count: i32,
}

#[derive(Default)]
struct Totals {
    journals: u64,
    entries: u64,
    accounts: HashMap<i64, (Minor, Minor)>,
    problems: Vec<Value>,
}

impl Totals {
    fn problem(&mut self, check: &str, id: i64, detail: String) {
        self.problems.push(json!({"check": check, "id": id, "detail": detail}));
    }
    fn merge(&mut self, other: Totals) {
        self.journals += other.journals;
        self.entries += other.entries;
        for (account, (d, c)) in other.accounts {
            let t = self.accounts.entry(account).or_default();
            t.0 += d;
            t.1 += c;
        }
        self.problems.extend(other.problems);
    }
}

fn check_journal(j: &Journal, totals: &mut Totals, chain: &mut Option<Sha256>) {
    totals.journals += 1;
    totals.entries += j.entries.len() as u64;
    if !j.balanced() {
        totals.problem("JOURNAL_UNBALANCED", j.id, j.txn_id.clone());
    }
    let hash = j.computed_hash();
    if hash != j.content_hash {
        totals.problem("JOURNAL_CHANGED", j.id, j.txn_id.clone());
    }
    if let Some(sha) = chain {
        sha.update(hash.as_bytes()); // the recomputed hash: a rewritten journal breaks the seal even if its stored hash was rewritten too
    }
    for e in &j.entries {
        let t = totals.accounts.entry(e.account).or_default();
        if e.debit {
            t.0 += e.amount
        } else {
            t.1 += e.amount
        }
    }
}

fn verify_part(tx: &mut Transaction, part: &Part, totals: &mut Totals) -> Res<()> {
    let mut chain = part.seal.as_ref().map(|s| {
        let mut sha = Sha256::new();
        sha.update(s.prev_hash.as_bytes());
        sha
    });
    let before = totals.journals;
    let mut rows = tx.query_raw(
        "SELECT j.id, j.txn_id, j.kind, j.booking_date::text, j.value_date::text, j.reversal_of, j.idempotency_key, j.content_hash,
                e.line_no, e.account_id, e.side::text, e.amount::text, e.currency::text
         FROM core.journals j LEFT JOIN core.entries e ON e.journal_id = j.id
         WHERE j.id BETWEEN $1 AND $2 ORDER BY j.id, e.line_no",
        [part.from, part.to],
    )?;
    let mut current: Option<Journal> = None;
    while let Some(r) = rows.next()? {
        let id: i64 = r.get(0);
        if current.as_ref().is_none_or(|j| j.id != id) {
            if let Some(done) = current.take() {
                check_journal(&done, totals, &mut chain);
            }
            current = Some(Journal {
                id,
                txn_id: r.get(1),
                kind: r.get(2),
                booking_date: r.get(3),
                value_date: r.get(4),
                reversal_of: r.get(5),
                key: r.get(6),
                content_hash: r.get(7),
                entries: Vec::with_capacity(4),
            });
        }
        if let (Some(j), Some(line)) = (current.as_mut(), r.get::<_, Option<i32>>(8)) {
            let amount: &str = r.get(11);
            j.entries.push(Entry {
                line,
                account: r.get(9),
                debit: r.get::<_, &str>(10) == "D",
                amount: parse_minor(amount).ok_or_else(|| format!("unreadable amount {amount}"))?,
                currency: r.get(12),
            });
        }
    }
    drop(rows);
    if let Some(done) = current.take() {
        check_journal(&done, totals, &mut chain);
    }
    if let (Some(seal), Some(sha)) = (&part.seal, chain) {
        if hex(&sha.finalize()) != seal.seal_hash {
            totals.problem("SEAL_BROKEN", seal.id, format!("journals {}-{}", part.from, part.to));
        }
        let found = totals.journals - before;
        if found != seal.count as u64 {
            totals.problem("SEAL_COUNT", seal.id, format!("{} journals sealed, {found} found", seal.count));
        }
    }
    Ok(())
}

fn plan(tx: &mut Transaction, totals: &mut Totals) -> Res<(Vec<Part>, u64)> {
    let mut parts = vec![];
    let (mut expected, mut last) = (GENESIS.to_string(), 0i64);
    for r in tx.query("SELECT id, from_journal, to_journal, prev_hash, seal_hash, journal_count FROM core.ledger_seals ORDER BY id", &[])? {
        let seal = Seal { id: r.get(0), prev_hash: r.get(3), seal_hash: r.get(4), count: r.get(5) };
        let (from, to): (i64, i64) = (r.get(1), r.get(2));
        if seal.prev_hash != expected {
            totals.problem("CHAIN_BROKEN", seal.id, "the seal does not continue the previous one".into());
        }
        if from <= last {
            totals.problem("CHAIN_OVERLAP", seal.id, format!("starts at {from}, previous seal ended at {last}"));
        }
        if from > last + 1 {
            parts.push(Part { from: last + 1, to: from - 1, seal: None }); // gaps come from rolled-back transactions and must be empty
        }
        expected = seal.seal_hash.clone();
        last = to;
        parts.push(Part { from, to, seal: Some(seal) });
    }
    let seals = parts.iter().filter(|p| p.seal.is_some()).count() as u64;
    parts.push(Part { from: last + 1, to: i64::MAX, seal: None });
    Ok((parts, seals))
}

fn compare_balances(tx: &mut Transaction, totals: &mut Totals) -> Res<u64> {
    let mut n = 0;
    for r in tx.query("SELECT account_id, sum(debit_total)::numeric(28,2)::text, sum(credit_total)::numeric(28,2)::text FROM core.balances GROUP BY 1", &[])? {
        let id: i64 = r.get(0);
        let stored = (parse_minor(r.get(1)).ok_or("unreadable balance")?, parse_minor(r.get(2)).ok_or("unreadable balance")?);
        let derived = totals.accounts.remove(&id).unwrap_or_default();
        if stored != derived {
            totals.problem("BALANCE_DIFFERS", id, format!("stored {}/{}, entries {}/{}", format_minor(stored.0), format_minor(stored.1), format_minor(derived.0), format_minor(derived.1)));
        }
        n += 1;
    }
    let missing: Vec<i64> = totals.accounts.keys().copied().collect();
    for id in missing {
        totals.problem("BALANCE_MISSING", id, "entries exist but no balance is stored".into());
    }
    Ok(n)
}

/// Verify the whole ledger with `threads` connections that share one snapshot, so posting can continue meanwhile.
pub fn run(url: &str, threads: usize) -> Res<Value> {
    let started = Instant::now();
    let mut client = connect(url)?;
    let mut tx = client.build_transaction().isolation_level(IsolationLevel::RepeatableRead).read_only(true).start()?;
    let snapshot: String = tx.query_one("SELECT pg_export_snapshot()", &[])?.get(0);
    let business_date: String = tx.query_one("SELECT business_date::text FROM core.system_state", &[])?.get(0);
    let mut totals = Totals::default();
    let (parts, seals) = plan(&mut tx, &mut totals)?;
    let queue = Arc::new(Mutex::new(parts));
    let results: Vec<Res<Totals>> = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..threads.max(1))
            .map(|_| {
                let (queue, snapshot) = (queue.clone(), snapshot.clone());
                scope.spawn(move || work(url, &snapshot, &queue))
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap_or_else(|_| Err("a worker stopped".into()))).collect()
    });
    for r in results {
        totals.merge(r?);
    }
    let accounts = compare_balances(&mut tx, &mut totals)?;
    let seconds = started.elapsed().as_secs_f64();
    let count = totals.problems.len();
    totals.problems.truncate(SHOWN);
    Ok(json!({
        "ok": count == 0, "business_date": business_date, "journals": totals.journals, "entries": totals.entries, "accounts": accounts, "seals": seals,
        "problems": count, "examples": totals.problems, "seconds": (seconds * 1000.0).round() / 1000.0,
        "entries_per_second": (totals.entries as f64 / seconds.max(0.001)).round(),
    }))
}

fn work(url: &str, snapshot: &str, queue: &Mutex<Vec<Part>>) -> Res<Totals> {
    let mut client: Client = connect(url)?;
    let mut tx = client.build_transaction().isolation_level(IsolationLevel::RepeatableRead).read_only(true).start()?;
    if !snapshot.bytes().all(|b| b.is_ascii_hexdigit() || b == b'-') {
        return Err("unexpected snapshot id".into());
    }
    tx.batch_execute(&format!("SET TRANSACTION SNAPSHOT '{snapshot}'"))?;
    let mut totals = Totals::default();
    loop {
        let part = queue.lock().map_err(|_| "queue poisoned")?.pop();
        match part {
            Some(p) => verify_part(&mut tx, &p, &mut totals)?,
            None => return Ok(totals),
        }
    }
}
