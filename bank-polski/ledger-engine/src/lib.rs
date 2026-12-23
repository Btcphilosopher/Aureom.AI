//! Independent verification of the Bank Polski ledger.
//!
//! The posting function in PostgreSQL maintains balances and hashes incrementally. This program derives all of them
//! again from the raw entries, in a different language and without calling any database function, so that an error or a
//! manipulation in one implementation is found by the other.

use sha2::{Digest, Sha256};
use std::collections::HashMap;

pub mod db;
pub mod verify;

/// Money as whole hundredths. `numeric(20,2)` always fits.
pub type Minor = i128;

pub fn parse_minor(text: &str) -> Option<Minor> {
    let (negative, digits) = match text.strip_prefix('-') {
        Some(rest) => (true, rest),
        None => (false, text),
    };
    let (whole, cents) = digits.split_once('.').unwrap_or((digits, "00"));
    if whole.is_empty() || cents.len() != 2 || !whole.bytes().chain(cents.bytes()).all(|b| b.is_ascii_digit()) {
        return None;
    }
    let value = whole.parse::<Minor>().ok()?.checked_mul(100)?.checked_add(cents.parse::<Minor>().ok()?)?;
    Some(if negative { -value } else { value })
}

pub fn format_minor(v: Minor) -> String {
    let sign = if v < 0 { "-" } else { "" };
    format!("{sign}{}.{:02}", v.abs() / 100, v.abs() % 100)
}

pub fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    bytes.iter().flat_map(|b| [DIGITS[(b >> 4) as usize] as char, DIGITS[(b & 15) as usize] as char]).collect()
}

#[derive(Debug, Clone)]
pub struct Entry {
    pub line: i32,
    pub account: i64,
    pub debit: bool,
    pub amount: Minor,
    pub currency: String,
}

#[derive(Debug, Clone)]
pub struct Journal {
    pub id: i64,
    pub txn_id: String,
    pub kind: String,
    pub booking_date: String,
    pub value_date: String,
    pub reversal_of: Option<i64>,
    pub key: String,
    pub content_hash: String,
    pub entries: Vec<Entry>,
}

impl Journal {
    /// The canonical text covers everything with financial meaning; the free-text description is left out.
    pub fn canonical(&self) -> String {
        let lines: Vec<String> = self
            .entries
            .iter()
            .map(|e| format!("{}:{}:{}:{}:{}", e.line, e.account, if e.debit { 'D' } else { 'C' }, format_minor(e.amount), e.currency))
            .collect();
        let reversal = self.reversal_of.map(|v| v.to_string()).unwrap_or_default();
        format!("{}|{}|{}|{}|{}|{}|{}", self.txn_id, self.kind, self.booking_date, self.value_date, reversal, self.key, lines.join(";"))
    }

    pub fn computed_hash(&self) -> String {
        hex(&Sha256::digest(self.canonical().as_bytes()))
    }

    /// Double entry: debits equal credits in every currency, and there are at least two lines.
    pub fn balanced(&self) -> bool {
        let mut net: HashMap<&str, Minor> = HashMap::new();
        for e in &self.entries {
            *net.entry(&e.currency).or_default() += if e.debit { e.amount } else { -e.amount };
        }
        self.entries.len() >= 2 && self.entries.iter().all(|e| e.amount > 0) && net.values().all(|v| *v == 0)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn journal(amounts: &[(bool, Minor, &str)]) -> Journal {
        Journal {
            id: 1,
            txn_id: "BP2606120000000001".into(),
            kind: "PAYMENT".into(),
            booking_date: "2026-06-12".into(),
            value_date: "2026-06-12".into(),
            reversal_of: None,
            key: "k-1".into(),
            content_hash: String::new(),
            entries: amounts
                .iter()
                .enumerate()
                .map(|(i, (d, a, c))| Entry { line: i as i32 + 1, account: 10 + i as i64, debit: *d, amount: *a, currency: c.to_string() })
                .collect(),
        }
    }

    #[test]
    fn money_round_trip() {
        for (text, minor) in [("0.01", 1), ("1234567890123456.78", 123456789012345678), ("-5.00", -500), ("7", 700)] {
            assert_eq!(parse_minor(text), Some(minor));
        }
        assert_eq!(format_minor(parse_minor("999999999999999999.99").unwrap()), "999999999999999999.99");
        assert_eq!(format_minor(-5), "-0.05");
        for bad in ["", ".", "1.2", "1.234", "1,00", "abc", "--1.00", "1e5"] {
            assert_eq!(parse_minor(bad), None, "{bad}");
        }
    }

    #[test]
    fn balance_is_checked_per_currency() {
        assert!(journal(&[(true, 100, "PLN"), (false, 60, "PLN"), (false, 40, "PLN")]).balanced());
        assert!(!journal(&[(true, 100, "PLN"), (false, 99, "PLN")]).balanced());
        assert!(!journal(&[(true, 100, "PLN"), (false, 100, "EUR")]).balanced());
        assert!(!journal(&[(true, 0, "PLN"), (false, 0, "PLN")]).balanced());
        assert!(!journal(&[]).balanced());
    }

    #[test]
    fn canonical_text_and_hash() {
        let j = journal(&[(true, 1050, "PLN"), (false, 1050, "PLN")]);
        assert_eq!(j.canonical(), "BP2606120000000001|PAYMENT|2026-06-12|2026-06-12||k-1|1:10:D:10.50:PLN;2:11:C:10.50:PLN");
        let mut changed = j.clone();
        changed.entries[0].amount += 1;
        assert_ne!(j.computed_hash(), changed.computed_hash());
        assert_eq!(hex(&Sha256::digest(b"abc")), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad");
    }
}
