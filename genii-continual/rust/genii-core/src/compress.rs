//! Parallel Zstandard compression of many independent blocks (archive chunks, column blocks). Output is the standard
//! zstd frame format, readable by any zstd implementation (the Python `zstandard` package included).

use rayon::prelude::*;
use std::io;

pub fn compress_many(blocks: &[Vec<u8>], level: i32) -> io::Result<Vec<Vec<u8>>> {
    blocks.par_iter().map(|b| zstd::bulk::compress(b, level)).collect()
}

pub fn decompress_many(frames: &[Vec<u8>], capacities: &[usize]) -> io::Result<Vec<Vec<u8>>> {
    frames
        .par_iter()
        .zip(capacities.par_iter())
        .map(|(f, &cap)| zstd::bulk::decompress(f, cap))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip() {
        let blocks: Vec<Vec<u8>> = (0..16).map(|i| format!("block {i} ").repeat(500).into_bytes()).collect();
        let frames = compress_many(&blocks, 9).unwrap();
        let caps: Vec<usize> = blocks.iter().map(|b| b.len()).collect();
        assert_eq!(decompress_many(&frames, &caps).unwrap(), blocks);
        assert!(frames.iter().zip(&blocks).all(|(f, b)| f.len() < b.len()));
    }
}
