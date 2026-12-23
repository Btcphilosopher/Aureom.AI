//! `genii-scan`: scan and chunk files from the command line (an ingestion worker can run this on a data host and
//! ship the JSON lines to the engine).
//!
//!     genii-scan [--chunks] [--threads N] PATH...
//!
//! Prints one JSON object per file: path, size, sha256, kind, lines and, with --chunks, the content-defined chunks.

use genii_core::{kernels, scan};
use std::fs;
use std::path::Path;

fn walk(path: &Path, out: &mut Vec<String>) {
    if path.is_dir() {
        if let Ok(entries) = fs::read_dir(path) {
            let mut entries: Vec<_> = entries.flatten().map(|e| e.path()).collect();
            entries.sort();
            for p in entries {
                let hidden = p.file_name().map(|n| n.to_string_lossy().starts_with('.')).unwrap_or(false);
                if !hidden {
                    walk(&p, out);
                }
            }
        }
    } else if path.is_file() {
        out.push(path.to_string_lossy().into_owned());
    }
}

fn json_str(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

fn main() {
    let mut args = std::env::args().skip(1).peekable();
    let mut chunks = false;
    let mut threads = 0usize;
    let mut roots = Vec::new();
    while let Some(a) = args.next() {
        match a.as_str() {
            "--chunks" => chunks = true,
            "--threads" => threads = args.next().and_then(|v| v.parse().ok()).unwrap_or(0),
            "-h" | "--help" => {
                eprintln!("usage: genii-scan [--chunks] [--threads N] PATH...");
                return;
            }
            _ => roots.push(a),
        }
    }
    let mut files = Vec::new();
    for r in &roots {
        walk(Path::new(r), &mut files);
    }
    match scan::scan_files(&files, threads) {
        Ok(scans) => {
            for s in scans {
                let mut line = format!(
                    "{{\"path\":{},\"size\":{},\"sha256\":\"{}\",\"kind\":\"{}\",\"lines\":{}",
                    json_str(&s.path), s.size, s.sha256, s.kind, s.lines
                );
                if chunks {
                    if let Ok(data) = fs::read(&s.path) {
                        let parts: Vec<String> = kernels::cdc_chunks(&data, 2048, 8192, 65536)
                            .into_iter()
                            .map(|c| format!("[{},{},\"{}\"]", c.offset, c.length, c.sha256))
                            .collect();
                        line.push_str(&format!(",\"chunks\":[{}]", parts.join(",")));
                    }
                }
                line.push('}');
                println!("{line}");
            }
        }
        Err(e) => {
            eprintln!("genii-scan: {e}");
            std::process::exit(1);
        }
    }
}
