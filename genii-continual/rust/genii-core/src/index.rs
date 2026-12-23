//! Compact set of record ids for incremental ingestion. Record ids are hex digests (24 hex characters = 96 bits);
//! they are stored as 128-bit integers, about a fifth of the memory of Python strings, and the set serialises to a
//! flat little-endian byte array so it can be persisted in the object store.

use std::collections::HashSet;

#[derive(Default, Debug, Clone)]
pub struct RecordIndex {
    keys: HashSet<u128>,
    other: HashSet<String>,
}

fn parse(id: &str) -> Option<u128> {
    if id.is_empty() || id.len() > 32 || !id.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    // the length is folded in so that "0a" and "00a" stay distinct
    u128::from_str_radix(id, 16).ok().map(|v| v ^ ((id.len() as u128) << 124))
}

impl RecordIndex {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn len(&self) -> usize {
        self.keys.len() + self.other.len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    pub fn add(&mut self, id: &str) -> bool {
        match parse(id) {
            Some(k) => self.keys.insert(k),
            None => self.other.insert(id.to_string()),
        }
    }

    pub fn contains(&self, id: &str) -> bool {
        match parse(id) {
            Some(k) => self.keys.contains(&k),
            None => self.other.contains(id),
        }
    }

    /// Serialise: u64 count of numeric keys, the keys (16 bytes each), then newline-separated other ids.
    pub fn to_bytes(&self) -> Vec<u8> {
        let mut keys: Vec<u128> = self.keys.iter().copied().collect();
        keys.sort_unstable();
        let mut out = Vec::with_capacity(8 + keys.len() * 16);
        out.extend_from_slice(&(keys.len() as u64).to_le_bytes());
        for k in keys {
            out.extend_from_slice(&k.to_le_bytes());
        }
        let mut other: Vec<&String> = self.other.iter().collect();
        other.sort();
        for (i, s) in other.iter().enumerate() {
            if i > 0 {
                out.push(b'\n');
            }
            out.extend_from_slice(s.as_bytes());
        }
        out
    }

    pub fn from_bytes(data: &[u8]) -> Result<Self, String> {
        if data.len() < 8 {
            return Err("truncated record index".into());
        }
        let n = u64::from_le_bytes(data[..8].try_into().unwrap()) as usize;
        let end = 8 + n * 16;
        if data.len() < end {
            return Err("truncated record index".into());
        }
        let mut idx = RecordIndex::new();
        for i in 0..n {
            let s = 8 + i * 16;
            idx.keys.insert(u128::from_le_bytes(data[s..s + 16].try_into().unwrap()));
        }
        if data.len() > end {
            for part in data[end..].split(|&b| b == b'\n') {
                idx.other.insert(String::from_utf8_lossy(part).into_owned());
            }
        }
        Ok(idx)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn add_contains_persist() {
        let mut idx = RecordIndex::new();
        assert!(idx.add("00ff12ab34cd56ef78901234"));
        assert!(!idx.add("00ff12ab34cd56ef78901234"));
        assert!(idx.add("not-hex"));
        assert!(idx.add("0a") && idx.add("00a"));
        let back = RecordIndex::from_bytes(&idx.to_bytes()).unwrap();
        assert_eq!(back.len(), 4);
        assert!(back.contains("00ff12ab34cd56ef78901234") && back.contains("not-hex") && back.contains("00a"));
    }
}
