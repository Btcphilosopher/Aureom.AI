//! GENII-CONTINUAL native backend.
//!
//! * `scan`     – parallel file scanning for ingestion (SHA-256, kind, size, lines)
//! * `kernels`  – content-defined chunking, MinHash, delta + zig-zag codec (bit-identical to the Python versions)
//! * `compress` – parallel Zstandard compression of independent blocks
//! * `index`    – compact, persistable record-id set for incremental ingestion
//!
//! Built as the Python extension module `genii_core` with `maturin develop --release` (feature `python`), and as a
//! plain Rust library and the `genii-scan` command-line tool without it.

pub mod compress;
pub mod index;
pub mod kernels;
pub mod scan;

#[cfg(feature = "python")]
mod python {
    use super::*;
    use pyo3::exceptions::{PyIOError, PyValueError};
    use pyo3::prelude::*;
    use pyo3::types::PyBytes;

    #[pyfunction]
    #[pyo3(signature = (texts, num_perm=128, shingle=5, seed=7))]
    fn minhash_signatures(py: Python<'_>, texts: Vec<String>, num_perm: usize, shingle: usize, seed: u64) -> Vec<u32> {
        py.allow_threads(|| kernels::minhash_signatures(&texts, num_perm, shingle, seed))
    }

    #[pyfunction]
    #[pyo3(signature = (data, min_size=2048, avg_size=8192, max_size=65536))]
    fn cdc_chunks(py: Python<'_>, data: &[u8], min_size: usize, avg_size: usize, max_size: usize) -> Vec<(usize, usize, String)> {
        let owned = data.to_vec();
        py.allow_threads(move || {
            kernels::cdc_chunks(&owned, min_size, avg_size, max_size)
                .into_iter()
                .map(|c| (c.offset, c.length, c.sha256))
                .collect()
        })
    }

    #[pyfunction]
    #[pyo3(signature = (paths, threads=0))]
    fn scan_files(py: Python<'_>, paths: Vec<String>, threads: usize) -> PyResult<Vec<(String, u64, String, String, u64)>> {
        let scans = py.allow_threads(|| scan::scan_files(&paths, threads)).map_err(|e| PyIOError::new_err(e.to_string()))?;
        Ok(scans.into_iter().map(|s| (s.path, s.size, s.sha256, s.kind, s.lines)).collect())
    }

    #[pyfunction]
    fn delta_zigzag_encode<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
        if data.len() % 8 != 0 {
            return Err(PyValueError::new_err("expected int64 little-endian bytes"));
        }
        let values: Vec<i64> = data.chunks_exact(8).map(|c| i64::from_le_bytes(c.try_into().unwrap())).collect();
        let out: Vec<u8> = kernels::delta_zigzag_encode(&values).iter().flat_map(|v| v.to_le_bytes()).collect();
        Ok(PyBytes::new(py, &out))
    }

    #[pyfunction]
    fn delta_zigzag_decode<'py>(py: Python<'py>, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
        if data.len() % 8 != 0 {
            return Err(PyValueError::new_err("expected uint64 little-endian bytes"));
        }
        let values: Vec<u64> = data.chunks_exact(8).map(|c| u64::from_le_bytes(c.try_into().unwrap())).collect();
        let out: Vec<u8> = kernels::delta_zigzag_decode(&values).iter().flat_map(|v| v.to_le_bytes()).collect();
        Ok(PyBytes::new(py, &out))
    }

    #[pyfunction]
    #[pyo3(signature = (blocks, level=19))]
    fn zstd_compress_many<'py>(py: Python<'py>, blocks: Vec<Vec<u8>>, level: i32) -> PyResult<Vec<Bound<'py, PyBytes>>> {
        let frames = py.allow_threads(|| compress::compress_many(&blocks, level)).map_err(|e| PyIOError::new_err(e.to_string()))?;
        Ok(frames.iter().map(|f| PyBytes::new(py, f)).collect())
    }

    #[pyfunction]
    fn zstd_decompress_many<'py>(py: Python<'py>, frames: Vec<Vec<u8>>, capacities: Vec<usize>) -> PyResult<Vec<Bound<'py, PyBytes>>> {
        if frames.len() != capacities.len() {
            return Err(PyValueError::new_err("one capacity per frame is required"));
        }
        let blocks = py
            .allow_threads(|| compress::decompress_many(&frames, &capacities))
            .map_err(|e| PyIOError::new_err(e.to_string()))?;
        Ok(blocks.iter().map(|b| PyBytes::new(py, b)).collect())
    }

    #[pyclass(name = "RecordIndex")]
    struct PyRecordIndex {
        inner: index::RecordIndex,
    }

    #[pymethods]
    impl PyRecordIndex {
        #[new]
        fn new() -> Self {
            Self { inner: index::RecordIndex::new() }
        }

        fn __len__(&self) -> usize {
            self.inner.len()
        }

        fn add_many(&mut self, ids: Vec<String>) -> Vec<bool> {
            ids.iter().map(|id| self.inner.add(id)).collect()
        }

        fn contains_many(&self, ids: Vec<String>) -> Vec<bool> {
            ids.iter().map(|id| self.inner.contains(id)).collect()
        }

        fn to_bytes<'py>(&self, py: Python<'py>) -> Bound<'py, PyBytes> {
            PyBytes::new(py, &self.inner.to_bytes())
        }

        #[staticmethod]
        fn from_bytes(data: &[u8]) -> PyResult<Self> {
            index::RecordIndex::from_bytes(data).map(|inner| Self { inner }).map_err(PyValueError::new_err)
        }
    }

    #[pymodule]
    fn genii_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
        m.add("__version__", env!("CARGO_PKG_VERSION"))?;
        m.add_function(wrap_pyfunction!(minhash_signatures, m)?)?;
        m.add_function(wrap_pyfunction!(cdc_chunks, m)?)?;
        m.add_function(wrap_pyfunction!(scan_files, m)?)?;
        m.add_function(wrap_pyfunction!(delta_zigzag_encode, m)?)?;
        m.add_function(wrap_pyfunction!(delta_zigzag_decode, m)?)?;
        m.add_function(wrap_pyfunction!(zstd_compress_many, m)?)?;
        m.add_function(wrap_pyfunction!(zstd_decompress_many, m)?)?;
        m.add_class::<PyRecordIndex>()?;
        Ok(())
    }
}
