"""Ingestion: loaders for every sample format, schema detection, validation, versioning, provenance, streaming."""

from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa
import pytest
from sqlalchemy import select

from genii_continual.common.config import SourceConfig
from genii_continual.common.hashing import is_holdout
from genii_continual.common.native import scan_files
from genii_continual.infrastructure.database import (
    DatasetRow,
    DatasetVersionRow,
    RecordRow,
)
from genii_continual.ingestion.data_loader import load_file, load_group
from genii_continual.ingestion.data_validator import validate
from genii_continual.ingestion.pipeline import (
    IngestionEngine,
    record_texts,
    versions_for_cycle,
)
from genii_continual.ingestion.provenance import record_lineage, version_lineage
from genii_continual.ingestion.schema_detector import detect_schema, schema_drift
from genii_continual.ingestion.streaming_ingestion import JsonlTailStream
from genii_continual.memory.raw_memory import RawArchive

from .conftest import deliver, make_runtime


def test_every_sample_format_loads(arrivals: Path) -> None:
    files = [p for p in arrivals.rglob("*") if p.is_file()]
    scans = {Path(s.path): s for s in scan_files([str(p) for p in files])}
    groups: dict[str, list[Path]] = {}
    kinds = set()
    for path, scan in scans.items():
        kinds.add(scan.kind)
        if scan.kind in {"image", "audio"}:
            groups.setdefault(scan.kind, []).append(path)
            continue
        parts = load_file(path, scan)
        assert parts and all(p.table.num_rows > 0 for p in parts), path
    for kind, paths in groups.items():
        parts = load_group(kind, paths)
        assert parts[0].table.num_rows == len(paths) or parts[0].table.num_rows > 0
    assert {"csv", "json", "jsonl", "xml", "txt", "pdf", "docx", "xlsx", "parquet", "sqlite", "hdf5", "npy",
            "image", "audio"} <= kinds


def test_schema_detection_and_drift() -> None:
    t1 = pa.table({"id": [1, 2, 3, 4], "temp_c": [20.5, 21.0, None, 22.1], "name": ["a", "b", "c", "d"],
                   "when": ["2026-01-01T00:00:00", "2026-01-01T01:00:00", "2026-01-01T02:00:00", "2026-01-01T03:00:00"]})
    s1 = detect_schema(t1)
    temp = s1.field("temp_c")
    assert temp is not None and temp.unit in {"°C", "degC", "C"} and "temp_c" in s1.numeric_fields()
    assert s1.field("when").semantic_type == "datetime"
    t2 = t1.drop(["name"]).append_column("pressure_kpa", pa.array([101.0, 100.5, 100.9, 101.2]))
    drift = schema_drift(s1, detect_schema(t2))
    assert "name" in drift["removed"] and "pressure_kpa" in drift["added"]


def test_validation_finds_missing_duplicates_and_implausible_values() -> None:
    from genii_continual.common.hashing import record_hash

    rows = [{"material": "steel", "melting_point_k": 1700.0}, {"material": "steel", "melting_point_k": 1700.0},
            {"material": "copper", "melting_point_k": 1358.0}, {"material": "iron", "melting_point_k": -5.0},
            {"material": "lead", "melting_point_k": None}, {"material": "tin", "melting_point_k": 505.0}]
    table = pa.Table.from_pylist(rows)
    table = table.append_column("_record_id", pa.array([record_hash(r) for r in rows]))
    report = validate(table, detect_schema(table))
    assert report.exact_duplicates == 1
    assert report.missing["melting_point_k"] > 0
    assert report.plausibility_violations.get("melting_point_k") == 1  # below absolute zero


def test_ingestion_versions_dedupes_and_archives(tmp_path: Path, arrivals: Path) -> None:
    rt = make_runtime(tmp_path / "ws")
    deliver(rt, arrivals, 1)
    engine = IngestionEngine(rt.settings, rt.db, rt.store, rt.stats)
    first = engine.run("c1")
    assert first.records_new > 1000 and not first.errors
    again = engine.run("c1b")  # unchanged files: nothing new
    assert again.records_new == 0 and not again.versions
    deliver(rt, arrivals, 2)  # plant_sensors.csv grows; new datasets arrive
    second = engine.run("c2")
    assert second.versions and second.records_new > 0
    with rt.db.session() as s:
        sensors = s.execute(select(DatasetRow).where(DatasetRow.name.like("%plant_sensors%"))).scalars().first()
        versions = list(s.execute(select(DatasetVersionRow).where(DatasetVersionRow.dataset_id == sensors.id)
                                  .order_by(DatasetVersionRow.number)).scalars())
        assert [v.number for v in versions] == [1, 2]
        v2 = versions[-1]
        assert v2.parent_version_id == versions[0].id and v2.n_new_records > 0
        # the archive restores the exact original bytes
        data = RawArchive(rt.store).restore(v2.archive_manifest_key)
        assert len(data) == v2.size_bytes
        rec = s.execute(select(RecordRow).where(RecordRow.dataset_id == sensors.id)).scalars().first()
    lineage = version_lineage(rt.db, v2.id)
    assert [x["number"] for x in lineage] == [2, 1]
    origin = record_lineage(rt.db, rec.id)
    assert origin and origin["dataset"]["id"] == sensors.id and origin["introduced_in"]["archive_manifest_key"]
    version = next(v for v in versions_for_cycle(rt.db, rt.store, "c2") if v.dataset_id == sensors.id)
    splits = {split for _, split, _ in record_texts(version)}
    assert splits == {"train", "holdout"}


def test_jsonl_stream_resumes_from_offset(tmp_path: Path) -> None:
    path = tmp_path / "events.jsonl"
    path.write_text("".join(json.dumps({"i": i, "v": i * 1.5}) + "\n" for i in range(5)))
    stream = JsonlTailStream(SourceConfig(name="events", kind="jsonl_stream", path=str(path)), batch_size=100)
    batches = list(stream.poll({}))
    assert sum(b.data.table.num_rows for b in batches) == 5
    offset = batches[-1].offset
    with path.open("a") as handle:
        handle.write(json.dumps({"i": 5, "v": 7.5}) + "\n" + '{"i": 6, "v"')  # one complete line, one partial
    more = list(stream.poll(offset))
    assert sum(b.data.table.num_rows for b in more) == 1


@pytest.mark.parametrize("fraction", [0.2, 0.1])
def test_holdout_split_is_deterministic(fraction: float) -> None:
    ids = [f"{i:024x}" for i in range(4000)]
    a = [is_holdout(i, fraction) for i in ids]
    assert a == [is_holdout(i, fraction) for i in ids]
    assert abs(sum(a) / len(a) - fraction) < 0.03
