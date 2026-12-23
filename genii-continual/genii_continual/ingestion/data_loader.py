"""Universal data loader: every supported source becomes one or more Arrow tables with metadata.

Tabular formats keep their columns. Documents (TXT, PDF, DOCX) become passages in a ``text`` column. Images, audio
and video become one row per file (or per audio second / sampled video frame) with extracted features and
metadata. SQL databases, vector databases and scientific files (HDF5, NetCDF-4, NumPy) are read table by table.
"""

from __future__ import annotations

import io
import json
import math
import shutil
import sqlite3
import subprocess
import wave
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from ..common.logging import get_logger
from ..common.native import FileScan
from ..common.text import chunk_text

log = get_logger("ingestion.loader")
LOADER_VERSION = "1.0"


@dataclass
class LoadedData:
    """One logical table produced by a loader."""

    table: pa.Table
    modality: str  # tabular | text | image | audio | video | vector | scientific
    loader: str
    part: str = ""  # sheet, table or dataset name inside a container file
    text_column: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


class UnsupportedFormat(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ helpers

def _normalise_arrow(table: pa.Table) -> pa.Table:
    """Plain string/binary types, no dictionary or large types, so downstream code sees one representation."""
    fields = []
    arrays = []
    for name, col in zip(table.column_names, table.columns):
        t = col.type
        is_view = getattr(pa.types, "is_string_view", lambda _t: False)(t)
        if pa.types.is_large_string(t) or is_view:
            col = col.cast(pa.string())
        elif pa.types.is_dictionary(t):
            col = col.cast(t.value_type)
        elif pa.types.is_large_list(t):
            col = col.cast(pa.list_(t.value_type))
        elif pa.types.is_null(t):
            col = col.cast(pa.string())
        fields.append(pa.field(str(name), col.type))
        arrays.append(col)
    return pa.Table.from_arrays(arrays, schema=pa.schema(fields))


def _from_pandas(df: pd.DataFrame) -> pa.Table:
    df = df.copy()
    df.columns = [str(c) if str(c).strip() else f"column_{i}" for i, c in enumerate(df.columns)]
    for col in df.columns:
        if df[col].dtype == object:
            sample = df[col].dropna().head(50).tolist()
            if any(isinstance(v, (dict, list)) for v in sample):
                df[col] = df[col].map(lambda v: json.dumps(v, default=str) if isinstance(v, (dict, list)) else v)
            elif sample and not all(isinstance(v, str) for v in sample):
                df[col] = df[col].map(lambda v: None if v is None or (isinstance(v, float) and math.isnan(v)) else str(v))
    return _normalise_arrow(pa.Table.from_pandas(df, preserve_index=False))


def _text_table(passages: list[dict[str, Any]]) -> pa.Table:
    return pa.Table.from_pylist(passages) if passages else pa.table({"text": pa.array([], pa.string())})


def _passages(text: str, chunk_chars: int, **extra: Any) -> list[dict[str, Any]]:
    return [{"text": p, "passage_index": i, **extra} for i, p in enumerate(chunk_text(text, chunk_chars))]


# ------------------------------------------------------------------------------------------------ tabular

def load_csv(path: Path, **_: Any) -> list[LoadedData]:
    import polars as pl

    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        frame = pl.read_csv(path, separator=sep, infer_schema_length=20000, try_parse_dates=True,
                            ignore_errors=False, truncate_ragged_lines=True)
        table = frame.to_arrow()
    except Exception as exc:  # malformed rows or mixed types: fall back to the tolerant pandas reader
        log.info("polars could not parse %s (%s); using pandas", path.name, exc)
        table = _from_pandas(pd.read_csv(path, sep=sep, on_bad_lines="warn", engine="python"))
    return [LoadedData(_normalise_arrow(table), "tabular", "csv")]


def load_json(path: Path, chunk_chars: int = 700, **_: Any) -> list[LoadedData]:
    data = json.loads(path.read_text(encoding="utf-8"))
    records: list[Any] | None = None
    metadata: dict[str, Any] = {}
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        list_keys = [k for k, v in data.items() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if list_keys:
            key = max(list_keys, key=lambda k: len(data[k]))
            records = data[key]
            metadata = {k: v for k, v in data.items() if k != key and not isinstance(v, (list, dict))}
            metadata["records_path"] = key
        else:
            records = [data]
    if records and all(isinstance(r, str) for r in records):
        passages = [p for i, r in enumerate(records) for p in _passages(r, chunk_chars, doc_index=i)]
        return [LoadedData(_text_table(passages), "text", "json", text_column="text", metadata=metadata)]
    df = pd.json_normalize(records or [], sep=".")
    return [LoadedData(_from_pandas(df), "tabular", "json", metadata=metadata)]


def load_jsonl(path: Path, **_: Any) -> list[LoadedData]:
    rows = []
    bad = 0
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                bad += 1
    df = pd.json_normalize(rows, sep=".")
    warnings = [f"{bad} malformed JSON lines skipped"] if bad else []
    return [LoadedData(_from_pandas(df), "tabular", "jsonl", warnings=warnings)]


def load_parquet(path: Path, **_: Any) -> list[LoadedData]:
    table = pq.read_table(path)
    meta = {k.decode(errors="replace"): v.decode(errors="replace")[:2000]
            for k, v in (table.schema.metadata or {}).items() if k != b"pandas"}
    return [LoadedData(_normalise_arrow(table), "tabular", "parquet", metadata=meta)]


def load_xml(path: Path, chunk_chars: int = 700, **_: Any) -> list[LoadedData]:
    from lxml import etree

    tree = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False))
    root = tree.getroot()

    def local(tag: Any) -> str:
        return etree.QName(tag).localname if isinstance(tag, str) else ""

    # The record element is the most frequent tag whose elements have children or attributes.
    counts: dict[str, int] = {}
    for el in root.iter():
        if isinstance(el.tag, str) and (len(el) or el.attrib) and el is not root:
            counts[local(el.tag)] = counts.get(local(el.tag), 0) + 1
    if not counts:
        text = " ".join(t.strip() for t in root.itertext() if t.strip())
        return [LoadedData(_text_table(_passages(text, chunk_chars)), "text", "xml", text_column="text")]
    record_tag = max(counts, key=lambda k: counts[k])
    rows = []
    for el in root.iter():
        if not isinstance(el.tag, str) or local(el.tag) != record_tag:
            continue
        row: dict[str, Any] = {f"@{k}": v for k, v in el.attrib.items()}
        for child in el:
            if not isinstance(child.tag, str):
                continue
            name = local(child.tag)
            value = (child.text or "").strip() if len(child) == 0 else " ".join(
                t.strip() for t in child.itertext() if t.strip())
            for k, v in child.attrib.items():
                row[f"{name}@{k}"] = v
            if name in row:
                row[name] = f"{row[name]}; {value}"
            else:
                row[name] = value
        if (el.text or "").strip() and not len(el):
            row["text"] = el.text.strip()
        rows.append(row)
    df = pd.DataFrame(rows)
    for col in df.columns:
        converted = pd.to_numeric(df[col], errors="coerce")
        if converted.notna().sum() == df[col].notna().sum() and df[col].notna().any():
            df[col] = converted
    return [LoadedData(_from_pandas(df), "tabular", "xml", metadata={"record_element": record_tag,
                                                                       "root_element": local(root.tag)})]


def load_xlsx(path: Path, **_: Any) -> list[LoadedData]:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = []
    for sheet in workbook.worksheets:
        rows = [list(r) for r in sheet.iter_rows(values_only=True)]
        rows = [r for r in rows if any(v is not None and str(v).strip() for v in r)]
        if not rows:
            continue
        # header row: the first row whose cells are mostly non-empty strings
        header_index = 0
        for i, r in enumerate(rows[:10]):
            filled = [v for v in r if v is not None]
            if filled and sum(isinstance(v, str) for v in filled) / len(filled) > 0.7 and len(filled) >= 2:
                header_index = i
                break
        header = [str(v).strip() if v is not None else f"column_{j}" for j, v in enumerate(rows[header_index])]
        body = [r[: len(header)] + [None] * (len(header) - len(r)) for r in rows[header_index + 1:]]
        df = pd.DataFrame(body, columns=header).dropna(axis=1, how="all")
        if df.empty:
            continue
        out.append(LoadedData(_from_pandas(df), "tabular", "xlsx", part=sheet.title,
                              metadata={"sheet": sheet.title, "header_row": header_index + 1}))
    workbook.close()
    return out


# ------------------------------------------------------------------------------------------------ documents

def load_txt(path: Path, chunk_chars: int = 700, **_: Any) -> list[LoadedData]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    passages = _passages(text, chunk_chars, doc_index=0)
    title = next((line.strip("# ").strip() for line in text.splitlines() if line.strip()), path.stem)
    return [LoadedData(_text_table(passages), "text", "txt", text_column="text",
                       metadata={"title": title[:200], "characters": len(text)})]


def load_pdf(path: Path, chunk_chars: int = 700, **_: Any) -> list[LoadedData]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    passages: list[dict[str, Any]] = []
    for page_number, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        for p in _passages(text, chunk_chars, page=page_number):
            passages.append(p)
    meta = {k.strip("/").lower(): str(v)[:300] for k, v in (reader.metadata or {}).items()}
    meta["pages"] = len(reader.pages)
    warnings = [] if passages else ["no extractable text (scanned PDF?); OCR is not part of this loader"]
    return [LoadedData(_text_table(passages), "text", "pdf", text_column="text", metadata=meta, warnings=warnings)]


def load_docx(path: Path, chunk_chars: int = 700, **_: Any) -> list[LoadedData]:
    import docx

    document = docx.Document(str(path))
    text = "\n\n".join(p.text for p in document.paragraphs if p.text.strip())
    props = document.core_properties
    meta = {"title": props.title or "", "author": props.author or "",
            "created": props.created.isoformat() if props.created else None}
    out = [LoadedData(_text_table(_passages(text, chunk_chars)), "text", "docx", text_column="text", metadata=meta)]
    for t_index, table in enumerate(document.tables):
        cells = [[c.text.strip() for c in row.cells] for row in table.rows]
        if len(cells) < 2:
            continue
        df = pd.DataFrame(cells[1:], columns=[h or f"column_{i}" for i, h in enumerate(cells[0])])
        for col in df.columns:
            converted = pd.to_numeric(df[col], errors="coerce")
            if converted.notna().all():
                df[col] = converted
        out.append(LoadedData(_from_pandas(df), "tabular", "docx", part=f"table{t_index + 1}", metadata=meta))
    return out


# ------------------------------------------------------------------------------------------------ databases

def load_sqlite(path: Path, **_: Any) -> list[LoadedData]:
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        out = []
        for name in names:
            df = pd.read_sql_query(f'SELECT * FROM "{name}"', connection)
            out.append(LoadedData(_from_pandas(df), "tabular", "sqlite", part=name, metadata={"table": name}))
        return out
    finally:
        connection.close()


def load_sql_source(url: str, tables: list[str] | None = None, incremental_column: str | None = None,
                    offsets: dict[str, Any] | None = None) -> tuple[list[LoadedData], dict[str, Any]]:
    """Read tables from any SQLAlchemy database. With ``incremental_column`` only rows beyond the stored offset are
    read, and the new offsets are returned."""
    from sqlalchemy import MetaData, Table, create_engine, func, select

    engine = create_engine(url)
    metadata = MetaData()
    metadata.reflect(engine, only=tables)
    offsets = dict(offsets or {})
    out = []
    with engine.connect() as connection:
        for name, table in metadata.tables.items():
            query = select(table)
            column = table.c.get(incremental_column) if incremental_column else None
            if column is not None and offsets.get(name) is not None:
                query = query.where(column > offsets[name])
            if column is not None:
                query = query.order_by(column)
            df = pd.read_sql(query, connection)
            if column is not None and not df.empty:
                latest = connection.execute(select(func.max(column))).scalar()
                offsets[name] = latest.isoformat() if hasattr(latest, "isoformat") else latest
            if df.empty:
                continue
            out.append(LoadedData(_from_pandas(df), "tabular", "sql", part=name,
                                  metadata={"table": name, "dialect": engine.dialect.name}))
    engine.dispose()
    return out, offsets


def load_qdrant(url: str, collection: str, offset: Any = None, limit: int = 256,
                max_points: int = 100_000) -> tuple[list[LoadedData], Any]:  # pragma: no cover - needs Qdrant
    """Scroll a Qdrant collection: vectors and payloads become a vector table."""
    import httpx

    rows: list[dict[str, Any]] = []
    next_offset = offset
    with httpx.Client(timeout=60) as client:
        while len(rows) < max_points:
            body: dict[str, Any] = {"limit": limit, "with_payload": True, "with_vector": True}
            if next_offset is not None:
                body["offset"] = next_offset
            response = client.post(f"{url.rstrip('/')}/collections/{collection}/points/scroll", json=body)
            response.raise_for_status()
            result = response.json()["result"]
            for point in result["points"]:
                vector = point.get("vector")
                if isinstance(vector, dict):
                    vector = next(iter(vector.values()))
                rows.append({"point_id": str(point["id"]), "vector": vector,
                             **{f"payload.{k}": v for k, v in (point.get("payload") or {}).items()}})
            next_offset = result.get("next_page_offset")
            if next_offset is None:
                break
    df = pd.DataFrame(rows)
    table = _from_pandas(df.drop(columns=["vector"])) if not df.empty else pa.table({})
    if not df.empty:
        table = table.append_column("vector", pa.array(df["vector"].tolist(), pa.list_(pa.float32())))
    return [LoadedData(table, "vector", "qdrant", part=collection, metadata={"collection": collection})], next_offset


# ------------------------------------------------------------------------------------------------ scientific

def load_hdf5(path: Path, **_: Any) -> list[LoadedData]:
    import h5py

    out: list[LoadedData] = []
    with h5py.File(path, "r") as handle:
        root_attrs = {k: _attr(v) for k, v in handle.attrs.items()}

        def visit(name: str, obj: Any) -> None:
            if not isinstance(obj, h5py.Dataset) or obj.size == 0 or obj.size > 50_000_000:
                return
            attrs = {k: _attr(v) for k, v in obj.attrs.items()}
            data = obj[()]
            if obj.dtype.names:  # compound type -> one column per field
                df = pd.DataFrame({f: data[f] for f in obj.dtype.names})
            elif data.ndim == 1:
                df = pd.DataFrame({name.split("/")[-1]: data})
            elif data.ndim == 2:
                df = pd.DataFrame(data, columns=[f"{name.split('/')[-1]}_{i}" for i in range(data.shape[1])])
            else:
                flat = data.reshape(data.shape[0], -1)
                df = pd.DataFrame(flat, columns=[f"v{i}" for i in range(flat.shape[1])])
                attrs["original_shape"] = list(data.shape)
            for col in df.columns:
                if df[col].dtype.kind == "S":
                    df[col] = df[col].str.decode("utf-8", errors="replace")
            out.append(LoadedData(_from_pandas(df), "scientific", "hdf5", part=name,
                                  metadata={"dataset": name, "shape": list(obj.shape), "dtype": str(obj.dtype),
                                            "attributes": attrs, "file_attributes": root_attrs}))

        handle.visititems(visit)
    return out


def _attr(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, np.ndarray):
        return value.tolist() if value.size <= 64 else f"array{value.shape}"
    if isinstance(value, np.generic):
        return value.item()
    return value


def load_numpy(path: Path, **_: Any) -> list[LoadedData]:
    arrays: dict[str, np.ndarray]
    if path.suffix.lower() == ".npz":
        with np.load(path, allow_pickle=False) as data:
            arrays = {k: data[k] for k in data.files}
    else:
        arrays = {path.stem: np.load(path, allow_pickle=False)}
    out = []
    for name, arr in arrays.items():
        if arr.ndim == 1:
            df = pd.DataFrame({name: arr})
        else:
            flat = arr.reshape(arr.shape[0], -1)
            if flat.shape[1] > 64:  # wide matrices are embeddings / feature vectors
                table = pa.table({"row": pa.array(np.arange(flat.shape[0])),
                                  "vector": pa.array(list(flat.astype(np.float32)), pa.list_(pa.float32()))})
                out.append(LoadedData(table, "vector", "numpy", part=name, metadata={"shape": list(arr.shape)}))
                continue
            df = pd.DataFrame(flat, columns=[f"{name}_{i}" for i in range(flat.shape[1])])
        out.append(LoadedData(_from_pandas(df), "scientific", "numpy", part=name, metadata={"shape": list(arr.shape)}))
    return out


def load_fvecs(path: Path, **_: Any) -> list[LoadedData]:
    raw = np.fromfile(path, dtype=np.int32)
    if raw.size == 0:
        return []
    dim = int(raw[0])
    vectors = raw.reshape(-1, dim + 1)[:, 1:].view(np.float32)
    table = pa.table({"row": pa.array(np.arange(len(vectors))),
                      "vector": pa.array(list(vectors), pa.list_(pa.float32()))})
    return [LoadedData(table, "vector", "fvecs", metadata={"dim": dim})]


# ------------------------------------------------------------------------------------------------ media

def image_features(path: Path, thumbnail: int = 16) -> dict[str, Any]:
    from PIL import ExifTags, Image

    with Image.open(path) as img:
        exif = {}
        try:
            for k, v in (img.getexif() or {}).items():
                exif[ExifTags.TAGS.get(k, str(k))] = str(v)[:120]
        except Exception:  # noqa: BLE001 - EXIF is optional decoration
            pass
        info = {"width": img.width, "height": img.height, "mode": img.mode, "format": img.format or ""}
        rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
        grey = np.asarray(img.convert("L").resize((thumbnail, thumbnail)), dtype=np.float32) / 255.0
    gx, gy = np.gradient(rgb.mean(axis=2))
    info.update({
        "mean_r": float(rgb[..., 0].mean()), "mean_g": float(rgb[..., 1].mean()), "mean_b": float(rgb[..., 2].mean()),
        "std_luma": float(rgb.mean(axis=2).std()), "edge_density": float(np.mean(np.hypot(gx, gy) > 0.1)),
        "aspect_ratio": info["width"] / max(1, info["height"]),
        "thumbnail": grey.reshape(-1).tolist(), "exif": json.dumps(exif) if exif else None,
    })
    return info


def load_images(paths: list[Path], thumbnail: int = 16, **_: Any) -> list[LoadedData]:
    rows = []
    warnings = []
    for p in paths:
        try:
            rows.append({"file": p.name, **image_features(p, thumbnail)})
        except Exception as exc:  # noqa: BLE001 - a broken image should not stop the batch
            warnings.append(f"{p.name}: {exc}")
    if not rows:
        return []
    thumbs = [r.pop("thumbnail") for r in rows]
    table = _from_pandas(pd.DataFrame(rows)).append_column("thumbnail", pa.array(thumbs, pa.list_(pa.float32())))
    return [LoadedData(table, "image", "image", warnings=warnings, metadata={"files": len(rows)})]


def _decode_audio(path: Path) -> tuple[np.ndarray, int, int]:
    """Mono float32 samples, sample rate, channels. WAV natively; anything else through ffmpeg."""
    if path.suffix.lower() == ".wav":
        with wave.open(str(path), "rb") as handle:
            rate, channels, width = handle.getframerate(), handle.getnchannels(), handle.getsampwidth()
            frames = handle.readframes(handle.getnframes())
        dtype = {1: np.uint8, 2: np.int16, 4: np.int32}[width]
        data = np.frombuffer(frames, dtype=dtype).astype(np.float32)
        if width == 1:
            data = (data - 128.0) / 128.0
        else:
            data /= float(np.iinfo(dtype).max)
        return data.reshape(-1, channels).mean(axis=1), rate, channels
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise UnsupportedFormat(f"{path.suffix} audio needs ffmpeg")
    proc = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
                          capture_output=True, timeout=600, check=True)
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32767.0, 16000, 1


def audio_frames(samples: np.ndarray, rate: int, frame_seconds: float = 1.0) -> list[dict[str, float]]:
    size = max(1, int(rate * frame_seconds))
    rows = []
    for i, start in enumerate(range(0, len(samples), size)):
        frame = samples[start:start + size]
        if len(frame) < size // 4:
            break
        spectrum = np.abs(np.fft.rfft(frame * np.hanning(len(frame))))
        freqs = np.fft.rfftfreq(len(frame), 1.0 / rate)
        power = spectrum ** 2
        total = power.sum() or 1.0
        centroid = float((freqs * power).sum() / total)
        cumulative = np.cumsum(power) / total
        rolloff = float(freqs[min(len(freqs) - 1, np.searchsorted(cumulative, 0.85))])
        rows.append({
            "second": i * frame_seconds, "rms": float(np.sqrt(np.mean(frame ** 2))),
            "zero_crossing_rate": float(np.mean(np.abs(np.diff(np.sign(frame))) > 0)),
            "spectral_centroid_hz": centroid, "spectral_rolloff_hz": rolloff,
            "dominant_frequency_hz": float(freqs[int(np.argmax(spectrum))]), "peak": float(np.max(np.abs(frame))),
        })
    return rows


def load_audio(paths: list[Path], **_: Any) -> list[LoadedData]:
    rows = []
    warnings = []
    for p in paths:
        try:
            samples, rate, channels = _decode_audio(p)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{p.name}: {exc}")
            continue
        for frame in audio_frames(samples, rate):
            rows.append({"file": p.name, "sample_rate": rate, "channels": channels,
                         "duration_s": len(samples) / rate, **frame})
    if not rows:
        return []
    return [LoadedData(_from_pandas(pd.DataFrame(rows)), "audio", "audio", warnings=warnings)]


def video_metadata(path: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise UnsupportedFormat("video needs ffprobe (FFmpeg)")
    proc = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                          capture_output=True, text=True, timeout=120, check=True)
    info = json.loads(proc.stdout)
    fmt = info.get("format", {})
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    rate = video.get("avg_frame_rate", "0/1")
    num, _, den = rate.partition("/")
    return {
        "duration_s": float(fmt.get("duration", 0) or 0), "bit_rate": int(fmt.get("bit_rate", 0) or 0),
        "container": fmt.get("format_name", ""), "video_codec": video.get("codec_name"),
        "width": video.get("width"), "height": video.get("height"),
        "fps": float(num) / float(den) if den and float(den) else None, "audio_codec": audio.get("codec_name"),
        "streams": len(info.get("streams", [])),
    }


def video_frames(path: Path, every_seconds: float, thumbnail: int) -> list[dict[str, Any]]:
    """Sample one frame every ``every_seconds`` and describe it like an image."""
    from PIL import Image

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return []
    proc = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-vf", f"fps=1/{every_seconds},scale=64:-2",
                           "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=600)
    data = proc.stdout
    rows = []
    marker = b"\x89PNG\r\n\x1a\n"
    pieces = [marker + p for p in data.split(marker) if p]
    for i, png in enumerate(pieces):
        try:
            img = Image.open(io.BytesIO(png)).convert("RGB")
        except Exception:  # noqa: BLE001
            continue
        rgb = np.asarray(img, dtype=np.float32) / 255.0
        grey = np.asarray(img.convert("L").resize((thumbnail, thumbnail)), dtype=np.float32) / 255.0
        rows.append({"second": i * every_seconds, "mean_r": float(rgb[..., 0].mean()),
                     "mean_g": float(rgb[..., 1].mean()), "mean_b": float(rgb[..., 2].mean()),
                     "std_luma": float(rgb.mean(axis=2).std()), "thumbnail": grey.reshape(-1).tolist()})
    return rows


def load_videos(paths: list[Path], thumbnail: int = 16, **_: Any) -> list[LoadedData]:
    rows = []
    warnings = []
    for p in paths:
        try:
            meta = video_metadata(p)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{p.name}: {exc}")
            continue
        every = max(1.0, (meta["duration_s"] or 1.0) / 20.0)
        frames = video_frames(p, every, thumbnail) or [{"second": 0.0}]
        for frame in frames:
            rows.append({"file": p.name, **meta, **frame})
    if not rows:
        return []
    thumbs = [r.pop("thumbnail", None) for r in rows]
    table = _from_pandas(pd.DataFrame(rows))
    if any(t is not None for t in thumbs):
        width = thumbnail * thumbnail
        table = table.append_column("thumbnail", pa.array([t or [0.0] * width for t in thumbs],
                                                          pa.list_(pa.float32())))
    return [LoadedData(table, "video", "video", warnings=warnings)]


def load_zip(path: Path, **_: Any) -> list[LoadedData]:
    """Archives are listed, not expanded: their members are described so they can be extracted deliberately."""
    with zipfile.ZipFile(path) as archive:
        rows = [{"member": i.filename, "size": i.file_size, "compressed_size": i.compress_size,
                 "modified": "%04d-%02d-%02dT%02d:%02d:%02d" % i.date_time} for i in archive.infolist()]
    return [LoadedData(_from_pandas(pd.DataFrame(rows)), "tabular", "zip", metadata={"members": len(rows)})]


FILE_LOADERS = {
    "csv": load_csv, "json": load_json, "jsonl": load_jsonl, "parquet": load_parquet, "xml": load_xml,
    "txt": load_txt, "pdf": load_pdf, "docx": load_docx, "xlsx": load_xlsx, "sqlite": load_sqlite,
    "hdf5": load_hdf5, "npy": load_numpy, "npz": load_numpy, "vectors": load_fvecs, "zip": load_zip,
}
GROUP_LOADERS = {"image": load_images, "audio": load_audio, "video": load_videos}
SUPPORTED_KINDS = set(FILE_LOADERS) | set(GROUP_LOADERS)


def load_file(path: Path, scan: FileScan, chunk_chars: int = 700, thumbnail: int = 16) -> list[LoadedData]:
    loader = FILE_LOADERS.get(scan.kind)
    if loader is None:
        if scan.kind in GROUP_LOADERS:
            return GROUP_LOADERS[scan.kind]([path], thumbnail=thumbnail)
        raise UnsupportedFormat(f"no loader for kind {scan.kind!r} ({path.name})")
    return loader(path, chunk_chars=chunk_chars)


def load_group(kind: str, paths: list[Path], thumbnail: int = 16) -> list[LoadedData]:
    return GROUP_LOADERS[kind](sorted(paths), thumbnail=thumbnail)
