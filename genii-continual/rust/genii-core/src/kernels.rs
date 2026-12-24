//! Hashing, chunking and numeric codecs. Every function is bit-identical to its Python counterpart in
//! `genii_continual/common/native.py`; the parity tests check this on random inputs.

use rayon::prelude::*;
use sha2::{Digest, Sha256};

pub const MERSENNE_31: u64 = 2_147_483_647;
pub const GEAR_SEED: u64 = 0x6765_6E69_692D_6364; // "genii-cd"

/// One SplitMix64 step: returns (new_state, output).
#[inline]
pub fn splitmix64(state: u64) -> (u64, u64) {
    let state = state.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = state;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    (state, z ^ (z >> 31))
}

#[inline]
pub fn fnv1a32(data: &[u8]) -> u32 {
    let mut h: u32 = 0x811C_9DC5;
    for &b in data {
        h ^= b as u32;
        h = h.wrapping_mul(0x0100_0193);
    }
    h
}

pub fn gear_table() -> [u64; 256] {
    let mut table = [0u64; 256];
    let mut state = GEAR_SEED;
    for slot in table.iter_mut() {
        let (s, out) = splitmix64(state);
        state = s;
        *slot = out;
    }
    table
}

pub fn cdc_mask(avg_size: usize) -> u64 {
    let bits = ((avg_size.max(2) as f64).log2().round() as u32).max(1);
    let ones: u64 = if bits >= 64 { u64::MAX } else { (1u64 << bits) - 1 };
    if bits >= 64 { ones } else { ones << (64 - bits) }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Chunk {
    pub offset: usize,
    pub length: usize,
    pub sha256: String,
}

/// Content-defined chunking with a gear rolling hash: h_i = (h_{i-1} << 1) + gear[b_i]. A position i is a
/// boundary candidate when h_i & mask == 0; a chunk ends after the first candidate at least `min_size` bytes
/// from its start, or at `max_size`.
pub fn cdc_boundaries(data: &[u8], min_size: usize, avg_size: usize, max_size: usize) -> Vec<(usize, usize)> {
    let n = data.len();
    if n == 0 {
        return Vec::new();
    }
    let gear = gear_table();
    let mask = cdc_mask(avg_size);
    let mut candidates: Vec<usize> = Vec::with_capacity(n / avg_size.max(1) * 2 + 1);
    let mut h: u64 = 0;
    for (i, &b) in data.iter().enumerate() {
        h = (h << 1).wrapping_add(gear[b as usize]);
        if h & mask == 0 {
            candidates.push(i);
        }
    }
    let mut out = Vec::new();
    let mut start = 0usize;
    while start < n {
        let end = if n - start <= min_size {
            n
        } else {
            let target = start + min_size - 1;
            let idx = candidates.partition_point(|&c| c < target);
            let mut end = n.min(start + max_size);
            if idx < candidates.len() && candidates[idx] + 1 <= end {
                end = candidates[idx] + 1;
            }
            end
        };
        out.push((start, end - start));
        start = end;
    }
    out
}

pub fn cdc_chunks(data: &[u8], min_size: usize, avg_size: usize, max_size: usize) -> Vec<Chunk> {
    let bounds = cdc_boundaries(data, min_size, avg_size, max_size);
    bounds
        .par_iter()
        .map(|&(offset, length)| Chunk {
            offset,
            length,
            sha256: hex::encode(Sha256::digest(&data[offset..offset + length])),
        })
        .collect()
}

pub fn minhash_params(num_perm: usize, seed: u64) -> (Vec<u64>, Vec<u64>) {
    let mut state = seed;
    let mut a = Vec::with_capacity(num_perm);
    let mut b = Vec::with_capacity(num_perm);
    for _ in 0..num_perm {
        let (s, x) = splitmix64(state);
        state = s;
        a.push(x % (MERSENNE_31 - 1) + 1);
        let (s, y) = splitmix64(state);
        state = s;
        b.push(y % MERSENNE_31);
    }
    (a, b)
}

/// MinHash signature of one normalised text over character (code point) shingles.
pub fn minhash_one(text: &str, a: &[u64], b: &[u64], shingle: usize) -> Vec<u32> {
    let num_perm = a.len();
    let mut sig = vec![MERSENNE_31; num_perm];
    if text.is_empty() {
        return sig.into_iter().map(|v| v as u32).collect();
    }
    let bounds: Vec<usize> = text.char_indices().map(|(i, _)| i).chain(std::iter::once(text.len())).collect();
    let n_chars = bounds.len() - 1;
    let mut update = |gram: &str| {
        let x = fnv1a32(gram.as_bytes()) as u64;
        for k in 0..num_perm {
            // x < 2^32 and a < 2^31: the product fits in 63 bits, no overflow
            let v = (x * a[k] + b[k]) % MERSENNE_31;
            if v < sig[k] {
                sig[k] = v;
            }
        }
    };
    if n_chars <= shingle {
        update(text);
    } else {
        for i in 0..=(n_chars - shingle) {
            update(&text[bounds[i]..bounds[i + shingle]]);
        }
    }
    sig.into_iter().map(|v| v as u32).collect()
}

pub fn minhash_signatures(texts: &[String], num_perm: usize, shingle: usize, seed: u64) -> Vec<u32> {
    let (a, b) = minhash_params(num_perm, seed);
    texts
        .par_iter()
        .map(|t| minhash_one(t, &a, &b, shingle))
        .collect::<Vec<_>>()
        .concat()
}

pub fn delta_zigzag_encode(values: &[i64]) -> Vec<u64> {
    let mut out = Vec::with_capacity(values.len());
    let mut prev: i64 = 0;
    for (i, &v) in values.iter().enumerate() {
        let d = if i == 0 { v } else { v.wrapping_sub(prev) };
        prev = v;
        out.push(((d << 1) ^ (d >> 63)) as u64);
    }
    out
}

pub fn delta_zigzag_decode(encoded: &[u64]) -> Vec<i64> {
    let mut out = Vec::with_capacity(encoded.len());
    let mut acc: i64 = 0;
    for &u in encoded {
        let d = ((u >> 1) as i64) ^ -((u & 1) as i64);
        acc = acc.wrapping_add(d);
        out.push(acc);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn zigzag_roundtrip() {
        let v: Vec<i64> = vec![0, 5, -3, i64::MAX, i64::MIN, 7, 7, -1];
        assert_eq!(delta_zigzag_decode(&delta_zigzag_encode(&v)), v);
    }

    #[test]
    fn chunks_cover_input() {
        let mut state = 1u64;
        let data: Vec<u8> = (0..300_000).map(|_| { let (s, o) = splitmix64(state); state = s; o as u8 }).collect();
        let chunks = cdc_chunks(&data, 2048, 8192, 65536);
        assert_eq!(chunks.iter().map(|c| c.length).sum::<usize>(), data.len());
        assert!(chunks.iter().all(|c| c.length <= 65536));
        assert!(chunks[..chunks.len() - 1].iter().all(|c| c.length >= 2048));
    }

    #[test]
    fn minhash_identical_texts_match() {
        let t = vec!["thermal conductivity of copper".to_string(), "thermal conductivity of copper".to_string()];
        let s = minhash_signatures(&t, 64, 5, 7);
        assert_eq!(&s[..64], &s[64..]);
    }

    #[test]
    fn fnv_reference() {
        assert_eq!(fnv1a32(b""), 0x811C9DC5);
        assert_eq!(fnv1a32(b"a"), 0xE40C292C);
    }
}
