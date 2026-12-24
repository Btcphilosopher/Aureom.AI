# Compression benchmark

## Per dataset (lossless results are verified byte-exact)

| dataset | rows | method | lossless | ratio | quality |
|---|---|---|---|---|---|
| elements | 18 | csv+zstd | yes | 1.69 | exact |
| elements | 18 | csv+lz4 | yes | 1.20 | exact |
| elements | 18 | csv+brotli | yes | 1.78 | exact |
| elements | 18 | parquet+zstd | yes | 0.31 | exact |
| elements | 18 | parquet+encodings | yes | 0.35 | exact |
| elements | 18 | genii_columnar | yes | 0.48 | exact |
| elements | 18 | statistical | no | 2.00 | reconstruction_error 0.1217 |
| materials_si | 28 | csv+zstd | yes | 1.80 | exact |
| materials_si | 28 | csv+lz4 | yes | 1.25 | exact |
| materials_si | 28 | csv+brotli | yes | 1.85 | exact |
| materials_si | 28 | parquet+zstd | yes | 0.41 | exact |
| materials_si | 28 | parquet+encodings | yes | 0.45 | exact |
| materials_si | 28 | genii_columnar | yes | 0.62 | exact |
| materials_si | 28 | statistical | no | 2.00 | reconstruction_error 0.1063 |
| constants | 12 | csv+zstd | yes | 1.74 | exact |
| constants | 12 | csv+lz4 | yes | 1.27 | exact |
| constants | 12 | csv+brotli | yes | 1.89 | exact |
| constants | 12 | parquet+zstd | yes | 0.47 | exact |
| constants | 12 | parquet+encodings | yes | 0.51 | exact |
| constants | 12 | genii_columnar | yes | 0.74 | exact |
| constants | 12 | statistical | no | 1.41 | reconstruction_error 0.0000 |
| constants | 12 | semantic | yes | 1.29 |  |
| theorems | 10 | csv+zstd | yes | 1.76 | exact |
| theorems | 10 | csv+lz4 | yes | 1.21 | exact |
| theorems | 10 | csv+brotli | yes | 1.93 | exact |
| theorems | 10 | parquet+zstd | yes | 0.40 | exact |
| theorems | 10 | parquet+encodings | yes | 0.43 | exact |
| theorems | 10 | genii_columnar | yes | 0.75 | exact |
| theorems | 10 | statistical | no | 2.35 | reconstruction_error 0.0000 |
| theorems | 10 | semantic | yes | 1.43 |  |
| observations | 360 | csv+zstd | yes | 9.37 | exact |
| observations | 360 | csv+lz4 | yes | 6.64 | exact |
| observations | 360 | csv+brotli | yes | 9.35 | exact |
| observations | 360 | parquet+zstd | yes | 6.83 | exact |
| observations | 360 | parquet+encodings | yes | 7.75 | exact |
| observations | 360 | genii_columnar | yes | 8.50 | exact |
| observations | 360 | records+zstd_dictionary | yes | 1.57 | exact |
| observations | 360 | semantic | yes | 3.26 |  |
| phase_changes | 2 | csv+zstd | yes | 1.82 | exact |
| phase_changes | 2 | csv+lz4 | yes | 1.33 | exact |
| phase_changes | 2 | csv+brotli | yes | 2.02 | exact |
| phase_changes | 2 | parquet+zstd | yes | 0.29 | exact |
| phase_changes | 2 | parquet+encodings | yes | 0.30 | exact |
| phase_changes | 2 | genii_columnar | yes | 0.94 | exact |
| phase_changes | 2 | semantic | yes | 1.69 |  |
| plant_sensors | 1800 | csv+zstd | yes | 3.33 | exact |
| plant_sensors | 1800 | csv+lz4 | yes | 2.42 | exact |
| plant_sensors | 1800 | csv+brotli | yes | 3.22 | exact |
| plant_sensors | 1800 | parquet+zstd | yes | 2.01 | exact |
| plant_sensors | 1800 | parquet+encodings | yes | 1.69 | exact |
| plant_sensors | 1800 | genii_columnar | yes | 3.36 | exact |
| plant_sensors | 1800 | records+zstd_dictionary | yes | 1.11 | exact |
| plant_sensors | 1800 | statistical | no | 2.98 | reconstruction_error 0.1869 |
| beam_tests | 400 | csv+zstd | yes | 2.66 | exact |
| beam_tests | 400 | csv+lz4 | yes | 1.76 | exact |
| beam_tests | 400 | csv+brotli | yes | 2.56 | exact |
| beam_tests | 400 | parquet+zstd | yes | 1.35 | exact |
| beam_tests | 400 | parquet+encodings | yes | 1.22 | exact |
| beam_tests | 400 | genii_columnar | yes | 1.92 | exact |
| beam_tests | 400 | statistical | no | 1.96 | reconstruction_error 0.0000 |
| alloys | 1 | csv+zstd | yes | 1.82 | exact |
| alloys | 1 | csv+lz4 | yes | 1.30 | exact |
| alloys | 1 | csv+brotli | yes | 1.92 | exact |
| alloys | 1 | parquet+zstd | yes | 0.17 | exact |
| alloys | 1 | parquet+encodings | yes | 0.17 | exact |
| alloys | 1 | genii_columnar | yes | 0.64 | exact |
| alloys | 1 | semantic | yes | 1.51 |  |
| alloys:table1 | 5 | csv+zstd | yes | 1.22 | exact |
| alloys:table1 | 5 | csv+lz4 | yes | 0.93 | exact |
| alloys:table1 | 5 | csv+brotli | yes | 1.21 | exact |
| alloys:table1 | 5 | parquet+zstd | yes | 0.13 | exact |
| alloys:table1 | 5 | parquet+encodings | yes | 0.15 | exact |
| alloys:table1 | 5 | genii_columnar | yes | 0.22 | exact |
| alloys:table1 | 5 | statistical | no | 1.00 | reconstruction_error 0.0000 |
| materials_imperial:properties | 20 | csv+zstd | yes | 1.65 | exact |
| materials_imperial:properties | 20 | csv+lz4 | yes | 1.22 | exact |
| materials_imperial:properties | 20 | csv+brotli | yes | 1.68 | exact |
| materials_imperial:properties | 20 | parquet+zstd | yes | 0.34 | exact |
| materials_imperial:properties | 20 | parquet+encodings | yes | 0.37 | exact |
| materials_imperial:properties | 20 | genii_columnar | yes | 0.52 | exact |
| materials_imperial:properties | 20 | statistical | no | 1.48 | reconstruction_error 0.0000 |
| observations_batch2 | 160 | csv+zstd | yes | 7.20 | exact |
| observations_batch2 | 160 | csv+lz4 | yes | 5.14 | exact |
| observations_batch2 | 160 | csv+brotli | yes | 7.31 | exact |
| observations_batch2 | 160 | parquet+zstd | yes | 4.28 | exact |
| observations_batch2 | 160 | parquet+encodings | yes | 4.69 | exact |
| observations_batch2 | 160 | genii_columnar | yes | 5.57 | exact |
| observations_batch2 | 160 | semantic | yes | 2.52 |  |
| thermodynamics_reader | 1 | csv+zstd | yes | 1.47 | exact |
| thermodynamics_reader | 1 | csv+lz4 | yes | 1.08 | exact |
| thermodynamics_reader | 1 | csv+brotli | yes | 1.59 | exact |
| thermodynamics_reader | 1 | parquet+zstd | yes | 0.16 | exact |
| thermodynamics_reader | 1 | parquet+encodings | yes | 0.17 | exact |
| thermodynamics_reader | 1 | genii_columnar | yes | 0.58 | exact |
| thermodynamics_reader | 1 | semantic | yes | 1.31 |  |
| lab_inventory:samples | 60 | csv+zstd | yes | 3.16 | exact |
| lab_inventory:samples | 60 | csv+lz4 | yes | 2.05 | exact |
| lab_inventory:samples | 60 | csv+brotli | yes | 3.26 | exact |
| lab_inventory:samples | 60 | parquet+zstd | yes | 1.10 | exact |
| lab_inventory:samples | 60 | parquet+encodings | yes | 1.14 | exact |
| lab_inventory:samples | 60 | genii_columnar | yes | 1.50 | exact |
| lab_inventory:samples | 60 | statistical | no | 1.85 | reconstruction_error 0.0000 |
| observations_batch3 | 120 | csv+zstd | yes | 6.20 | exact |
| observations_batch3 | 120 | csv+lz4 | yes | 4.42 | exact |
| observations_batch3 | 120 | csv+brotli | yes | 6.39 | exact |
| observations_batch3 | 120 | parquet+zstd | yes | 3.45 | exact |
| observations_batch3 | 120 | parquet+encodings | yes | 3.73 | exact |
| observations_batch3 | 120 | genii_columnar | yes | 4.54 | exact |
| observations_batch3 | 120 | semantic | yes | 2.22 |  |
| spectra:absorbance | 120 | csv+zstd | yes | 2.74 | exact |
| spectra:absorbance | 120 | csv+lz4 | yes | 1.87 | exact |
| spectra:absorbance | 120 | csv+brotli | yes | 2.48 | exact |
| spectra:absorbance | 120 | parquet+zstd | yes | 1.69 | exact |
| spectra:absorbance | 120 | parquet+encodings | yes | 2.02 | exact |
| spectra:absorbance | 120 | genii_columnar | yes | 2.28 | exact |
| spectra:absorbance | 120 | records+zstd_dictionary | yes | 1.00 | exact |
| spectra:absorbance | 120 | statistical | no | 7.42 | reconstruction_error 0.3604 |
| spectra:wavelength_nm | 64 | csv+zstd | yes | 4.43 | exact |
| spectra:wavelength_nm | 64 | csv+lz4 | yes | 2.51 | exact |
| spectra:wavelength_nm | 64 | csv+brotli | yes | 4.92 | exact |
| spectra:wavelength_nm | 64 | parquet+zstd | yes | 1.29 | exact |
| spectra:wavelength_nm | 64 | parquet+encodings | yes | 1.40 | exact |
| spectra:wavelength_nm | 64 | genii_columnar | yes | 1.95 | exact |
| spectra:wavelength_nm | 64 | statistical | no | 1.86 | reconstruction_error 0.0000 |
| material_embeddings:material_embeddings | 80 | csv+zstd | yes | 1.84 | exact |
| material_embeddings:material_embeddings | 80 | csv+lz4 | yes | 0.91 | exact |
| material_embeddings:material_embeddings | 80 | csv+brotli | yes | 2.11 | exact |
| material_embeddings:material_embeddings | 80 | parquet+zstd | yes | 0.01 | exact |
| material_embeddings:material_embeddings | 80 | parquet+encodings | yes | 0.01 | exact |
| material_embeddings:material_embeddings | 80 | genii_columnar | yes | 0.01 | exact |
| material_embeddings:material_embeddings | 80 | records+zstd_dictionary | yes | 0.00 | exact |
| material_embeddings:material_embeddings | 80 | statistical | no | 1.88 | reconstruction_error 0.0000 |
| media:image | 4 | csv+zstd | yes | 2.34 | exact |
| media:image | 4 | csv+lz4 | yes | 1.54 | exact |
| media:image | 4 | csv+brotli | yes | 2.56 | exact |
| media:image | 4 | parquet+zstd | yes | 0.14 | exact |
| media:image | 4 | parquet+encodings | yes | 0.15 | exact |
| media:image | 4 | genii_columnar | yes | 0.19 | exact |
| media:image | 4 | statistical | no | 1.78 | reconstruction_error 0.0167 |
| media:audio | 9 | csv+zstd | yes | 2.99 | exact |
| media:audio | 9 | csv+lz4 | yes | 1.96 | exact |
| media:audio | 9 | csv+brotli | yes | 3.27 | exact |
| media:audio | 9 | parquet+zstd | yes | 0.30 | exact |
| media:audio | 9 | parquet+encodings | yes | 0.32 | exact |
| media:audio | 9 | genii_columnar | yes | 0.51 | exact |
| media:audio | 9 | statistical | no | 2.57 | reconstruction_error 0.0019 |

## Engine results by method (all cycles)

| method | versions | ratio | reconstruction error | semantic retention | retrieval | downstream |
|---|---|---|---|---|---|---|
| knowledge_graph | 7 | 25.6298 | — | 0.3258 | 1.0000 | — |
| product_quantisation | 3 | 6.3366 | 0.4716 | — | 0.8083 | — |
| csv+zstd | 22 | 3.4496 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |
| statistical | 13 | 3.4004 | 0.0747 | — | — | 1.0000 |
| csv+brotli | 22 | 3.2824 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |
| csv+lz4 | 22 | 2.4179 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |
| genii_columnar | 22 | 2.3278 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |
| semantic | 7 | 1.8211 | — | 0.9393 | 0.9771 | — |
| parquet+encodings | 22 | 1.5518 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |
| parquet+zstd | 22 | 1.5145 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |
| neural_vae | 4 | 1.3326 | 0.1275 | — | 0.8835 | — |
| records+zstd_dictionary | 5 | 0.8794 | 0.0000 | 1.0000 | 1.0000 | 1.0000 |

Totals: 593,624 dataset bytes → 91,482 lossless (6.49×), 91,482 in selected representations.

## Kernels

```
{
 "native_available": true,
 "cdc_mb_s": 967.4467471990425,
 "minhash_texts_s": 100609.2847982184,
 "delta_zigzag_mvalues_s": 102.90801587581625,
 "python_cdc_mb_s": 13.083052617890228,
 "python_minhash_texts_s": 12769.42815024052
}
```
