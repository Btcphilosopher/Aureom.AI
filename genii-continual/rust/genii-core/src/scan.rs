//! Parallel file scanning for ingestion: size, SHA-256, kind (magic bytes, then extension) and line count of many
//! files at once, on a rayon thread pool. Kind detection matches `detect_kind` in the Python bridge; files it cannot
//! classify are reported as "binary" and the Python side applies its MIME-type fallback.

use rayon::prelude::*;
use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::{self, Read};
use std::path::Path;

#[derive(Debug, Clone)]
pub struct FileScan {
    pub path: String,
    pub size: u64,
    pub sha256: String,
    pub kind: String,
    pub lines: u64,
}

const MAGIC: &[(&[u8], &str)] = &[
    (b"%PDF", "pdf"),
    (b"PAR1", "parquet"),
    (b"\x89HDF\r\n\x1a\n", "hdf5"),
    (b"\x89PNG", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"GIF8", "image"),
    (b"RIFF", "riff"),
    (b"SQLite format 3\x00", "sqlite"),
    (b"\x93NUMPY", "npy"),
    (b"\x1aE\xdf\xa3", "video"),
    (b"ID3", "audio"),
    (b"fLaC", "audio"),
    (b"OggS", "audio"),
];

fn extension_kind(ext: &str) -> Option<&'static str> {
    Some(match ext {
        ".csv" | ".tsv" => "csv",
        ".json" => "json",
        ".jsonl" | ".ndjson" => "jsonl",
        ".parquet" => "parquet",
        ".xml" => "xml",
        ".txt" | ".md" | ".rst" => "txt",
        ".pdf" => "pdf",
        ".docx" => "docx",
        ".xlsx" | ".xlsm" => "xlsx",
        ".db" | ".sqlite" | ".sqlite3" => "sqlite",
        ".h5" | ".hdf5" | ".nc" => "hdf5",
        ".npy" => "npy",
        ".npz" => "npz",
        ".png" | ".jpg" | ".jpeg" | ".gif" | ".bmp" | ".tif" | ".tiff" | ".webp" => "image",
        ".wav" | ".mp3" | ".flac" | ".ogg" | ".m4a" => "audio",
        ".mp4" | ".webm" | ".mkv" | ".mov" | ".avi" => "video",
        ".fvecs" | ".faiss" => "vectors",
        ".zip" => "zip",
        _ => return None,
    })
}

pub fn detect_kind(path: &str, head: &[u8]) -> String {
    let ext = Path::new(path)
        .extension()
        .map(|e| format!(".{}", e.to_string_lossy().to_lowercase()))
        .unwrap_or_default();
    if matches!(ext.as_str(), ".docx" | ".xlsx" | ".xlsm" | ".npz") {
        return extension_kind(&ext).unwrap().to_string();
    }
    for (magic, kind) in MAGIC {
        if head.starts_with(magic) {
            if *kind == "riff" {
                let tag = head.get(8..12).unwrap_or(b"");
                return if tag == b"WAVE" { "audio" } else if tag == b"AVI " { "video" } else { "binary" }.to_string();
            }
            return kind.to_string();
        }
    }
    if head.len() >= 12 && &head[4..8] == b"ftyp" {
        return "video".to_string();
    }
    extension_kind(&ext).unwrap_or("binary").to_string()
}

pub fn scan_one(path: &str) -> io::Result<FileScan> {
    let mut file = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 1 << 20];
    let mut size = 0u64;
    let mut lines = 0u64;
    let mut head: Vec<u8> = Vec::new();
    loop {
        let n = file.read(&mut buf)?;
        if n == 0 {
            break;
        }
        if head.is_empty() {
            head.extend_from_slice(&buf[..n.min(64)]);
        }
        hasher.update(&buf[..n]);
        size += n as u64;
        lines += buf[..n].iter().filter(|&&b| b == b'\n').count() as u64;
    }
    Ok(FileScan { path: path.to_string(), size, sha256: hex::encode(hasher.finalize()), kind: detect_kind(path, &head), lines })
}

/// Scan files in parallel. `threads == 0` uses all cores. Results keep the input order.
pub fn scan_files(paths: &[String], threads: usize) -> io::Result<Vec<FileScan>> {
    let pool = rayon::ThreadPoolBuilder::new().num_threads(threads).build().map_err(io::Error::other)?;
    pool.install(|| paths.par_iter().map(|p| scan_one(p)).collect())
}
