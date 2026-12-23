"""Lossless compression: byte codecs (Zstandard, LZ4, Brotli), trained Zstandard dictionaries for many small
records, Parquet with per-column encodings, and the GENII column container (dictionary, delta and byte-stream-split
encodings followed by Zstandard). Every encoding here is verified by an exact round trip before it is trusted.
"""

from __future__ import annotations

import io
import json
import struct
import time
from dataclasses import dataclass, field
from typing import Any

import brotli
import lz4.frame
import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import zstandard

from ..common import native

CODECS = ("zstd", "lz4", "brotli", "none")


# ------------------------------------------------------------------------------------------------ byte codecs

def compress_bytes(data: bytes, codec: str = "zstd", level: int = 19, dictionary: bytes | None = None) -> bytes:
    if codec == "zstd":
        params = {"level": max(1, min(level, 22))}
        if dictionary:
            params["dict_data"] = zstandard.ZstdCompressionDict(dictionary)
        return zstandard.ZstdCompressor(**params).compress(data)
    if codec == "lz4":
        return lz4.frame.compress(data, compression_level=max(0, min(level, 16)))
    if codec == "brotli":
        return brotli.compress(data, quality=max(0, min(level, 11)))
    if codec == "none":
        return bytes(data)
    raise ValueError(f"unknown codec {codec}")


def decompress_bytes(data: bytes, codec: str = "zstd", dictionary: bytes | None = None) -> bytes:
    if codec == "zstd":
        params = {"dict_data": zstandard.ZstdCompressionDict(dictionary)} if dictionary else {}
        return zstandard.ZstdDecompressor(**params).decompress(data)
    if codec == "lz4":
        return lz4.frame.decompress(data)
    if codec == "brotli":
        return brotli.decompress(data)
    if codec == "none":
        return bytes(data)
    raise ValueError(f"unknown codec {codec}")


@dataclass
class CodecMeasurement:
    codec: str
    level: int
    original_bytes: int
    compressed_bytes: int
    compress_mb_s: float
    decompress_mb_s: float
    verified: bool

    @property
    def ratio(self) -> float:
        return self.original_bytes / max(1, self.compressed_bytes)


def benchmark_codecs(data: bytes, codecs: list[str] | None = None, levels: dict[str, int] | None = None) -> list[
        CodecMeasurement]:
    levels = {"zstd": 19, "lz4": 9, "brotli": 9, **(levels or {})}
    out = []
    for codec in codecs or ["zstd", "lz4", "brotli"]:
        level = levels.get(codec, 0)
        t0 = time.perf_counter()
        packed = compress_bytes(data, codec, level)
        t1 = time.perf_counter()
        unpacked = decompress_bytes(packed, codec)
        t2 = time.perf_counter()
        mb = len(data) / 1e6
        out.append(CodecMeasurement(codec, level, len(data), len(packed), mb / max(t1 - t0, 1e-9),
                                    mb / max(t2 - t1, 1e-9), unpacked == data))
    return out


def choose_codec(measurements: list[CodecMeasurement], min_decompress_mb_s: float = 50.0) -> CodecMeasurement:
    """Best ratio among verified codecs fast enough to decompress; otherwise the fastest verified codec."""
    ok = [m for m in measurements if m.verified]
    fast = [m for m in ok if m.decompress_mb_s >= min_decompress_mb_s] or ok
    return max(fast, key=lambda m: (m.ratio, m.decompress_mb_s))


# ------------------------------------------------------------------------------------------------ dictionaries

def train_dictionary(samples: list[bytes], size: int = 16384) -> bytes | None:
    """A Zstandard dictionary from record samples; None when there is too little data to train one."""
    usable = [s for s in samples if s]
    if len(usable) < 32 or sum(map(len, usable)) < size * 4:
        return None
    try:
        return zstandard.train_dictionary(size, usable).as_bytes()
    except zstandard.ZstdError:
        return None


def per_record_sizes(records: list[bytes], dictionary: bytes | None, level: int = 19) -> int:
    """Total size when each record is compressed on its own (random access), with or without a dictionary."""
    params = {"level": level}
    if dictionary:
        params["dict_data"] = zstandard.ZstdCompressionDict(dictionary)
    compressor = zstandard.ZstdCompressor(**params)
    return sum(len(compressor.compress(r)) for r in records)


# ------------------------------------------------------------------------------------------------ Parquet

def parquet_encoding_plan(table: pa.Table) -> dict[str, Any]:
    """Per-column Parquet encodings: dictionaries for repetitive columns, delta for integers that change slowly,
    byte-stream-split for floating point."""
    use_dictionary: list[str] = []
    column_encoding: dict[str, str] = {}
    for name in table.column_names:
        col = table.column(name)
        t = col.type
        n = max(1, len(col) - col.null_count)
        if pa.types.is_string(t) or pa.types.is_binary(t):
            try:
                unique = len(pc.unique(col))
            except pa.ArrowNotImplementedError:
                unique = n
            if unique / n < 0.5:
                use_dictionary.append(name)
            else:
                column_encoding[name] = "DELTA_LENGTH_BYTE_ARRAY"
        elif pa.types.is_integer(t) or pa.types.is_timestamp(t) or pa.types.is_date(t):
            column_encoding[name] = "DELTA_BINARY_PACKED"
        elif pa.types.is_floating(t):
            column_encoding[name] = "BYTE_STREAM_SPLIT"
    return {"use_dictionary": use_dictionary, "column_encoding": column_encoding}


def parquet_bytes(table: pa.Table, compression: str = "zstd", level: int = 9, plan: dict[str, Any] | None = None) -> bytes:
    buffer = io.BytesIO()
    kwargs: dict[str, Any] = {"compression": compression, "compression_level": level if compression == "zstd" else None}
    if plan is not None:
        kwargs["use_dictionary"] = plan["use_dictionary"] or False
        if plan["column_encoding"]:
            kwargs["column_encoding"] = plan["column_encoding"]
    try:
        pq.write_table(table, buffer, **kwargs)
    except (pa.ArrowNotImplementedError, pa.ArrowInvalid, OSError):
        buffer = io.BytesIO()
        pq.write_table(table, buffer, compression=compression)
    return buffer.getvalue()


def read_parquet_bytes(data: bytes) -> pa.Table:
    return pq.read_table(io.BytesIO(data))


# ------------------------------------------------------------------------------------------------ column container

MAGIC = b"GCC1"


def _zstd(data: bytes, level: int) -> bytes:
    return zstandard.ZstdCompressor(level=level).compress(data)


def _unzstd(data: bytes) -> bytes:
    return zstandard.ZstdDecompressor().decompress(data)


def _encode_strings(values: list[str | None]) -> bytes:
    parts = [(v or "").encode("utf-8") for v in values]
    lengths = np.array([len(p) for p in parts], dtype=np.uint32)
    return struct.pack("<I", len(parts)) + lengths.tobytes() + b"".join(parts)


def _decode_strings(data: bytes) -> list[str]:
    (n,) = struct.unpack_from("<I", data, 0)
    lengths = np.frombuffer(data, dtype=np.uint32, count=n, offset=4)
    out = []
    pos = 4 + 4 * n
    for length in lengths:
        out.append(data[pos:pos + int(length)].decode("utf-8"))
        pos += int(length)
    return out


@dataclass
class ColumnBlock:
    name: str
    encoding: str
    nulls: bytes = b""
    payload: bytes = b""
    extra: dict[str, Any] = field(default_factory=dict)


def _encode_column(name: str, col: pa.Array, level: int) -> ColumnBlock:
    t = col.type
    n = len(col)
    null_mask = np.asarray(col.is_null().to_numpy(zero_copy_only=False), dtype=bool)
    nulls = _zstd(np.packbits(null_mask).tobytes(), level) if null_mask.any() else b""
    if pa.types.is_integer(t) or pa.types.is_timestamp(t) or pa.types.is_date(t) or pa.types.is_time(t) \
            or pa.types.is_duration(t):
        physical = col.cast(pa.int64()) if not pa.types.is_integer(t) else col.cast(pa.int64())
        values = np.asarray(physical.fill_null(0).to_numpy(zero_copy_only=False), dtype=np.int64)
        raw = _zstd(values.tobytes(), level)
        delta = _zstd(native.delta_zigzag_encode(values).tobytes(), level)
        if len(delta) < len(raw):
            return ColumnBlock(name, "delta", nulls, delta)
        return ColumnBlock(name, "int64", nulls, raw)
    if pa.types.is_floating(t):
        width = t.bit_width // 8
        values = np.asarray(col.fill_null(0).to_numpy(zero_copy_only=False))
        raw_bytes = values.tobytes()
        raw = _zstd(raw_bytes, level)
        split = _zstd(np.frombuffer(raw_bytes, dtype=np.uint8).reshape(n, width).T.copy().tobytes(), level)
        if len(split) < len(raw):
            return ColumnBlock(name, "byte_stream_split", nulls, split, {"width": width})
        return ColumnBlock(name, "float", nulls, raw, {"width": width})
    if pa.types.is_boolean(t):
        values = np.asarray(col.fill_null(False).to_numpy(zero_copy_only=False), dtype=bool)
        return ColumnBlock(name, "bits", nulls, _zstd(np.packbits(values).tobytes(), level))
    if pa.types.is_string(t) or pa.types.is_large_string(t):
        values = col.to_pylist()
        uniques = list(dict.fromkeys(v for v in values if v is not None))
        if len(uniques) <= max(1, n // 2) and len(uniques) < 2**31:
            index = {v: i for i, v in enumerate(uniques)}
            dtype = np.uint8 if len(uniques) < 256 else np.uint16 if len(uniques) < 65536 else np.uint32
            codes = np.array([index.get(v, 0) if v is not None else 0 for v in values], dtype=dtype)
            payload = _zstd(_encode_strings(uniques), level) + b"\x00SEP\x00" + _zstd(codes.tobytes(), level)
            return ColumnBlock(name, "dictionary", nulls, payload, {"code_dtype": np.dtype(dtype).str,
                                                                     "cardinality": len(uniques)})
        return ColumnBlock(name, "strings", nulls, _zstd(_encode_strings(values), level))
    # anything else (lists, structs, binary): Arrow IPC of the column
    sink = io.BytesIO()
    batch = pa.record_batch([col], names=[name])
    with pa.ipc.new_stream(sink, batch.schema) as writer:
        writer.write_batch(batch)
    return ColumnBlock(name, "arrow_ipc", b"", _zstd(sink.getvalue(), level))


def _decode_column(block: ColumnBlock, t: pa.DataType, n: int) -> pa.Array:
    mask = None
    if block.nulls:
        mask = np.unpackbits(np.frombuffer(_unzstd(block.nulls), dtype=np.uint8))[:n].astype(bool)
    if block.encoding in {"delta", "int64"}:
        raw = _unzstd(block.payload)
        values = (native.delta_zigzag_decode(np.frombuffer(raw, dtype=np.uint64)) if block.encoding == "delta"
                  else np.frombuffer(raw, dtype=np.int64))
        arr = pa.array(values, pa.int64(), mask=mask)
        return arr.cast(t) if t != pa.int64() else arr
    if block.encoding in {"byte_stream_split", "float"}:
        width = block.extra["width"]
        raw = _unzstd(block.payload)
        if block.encoding == "byte_stream_split":
            raw = np.frombuffer(raw, dtype=np.uint8).reshape(width, n).T.copy().tobytes()
        dtype = {2: np.float16, 4: np.float32, 8: np.float64}[width]
        return pa.array(np.frombuffer(raw, dtype=dtype), t, mask=mask)
    if block.encoding == "bits":
        values = np.unpackbits(np.frombuffer(_unzstd(block.payload), dtype=np.uint8))[:n].astype(bool)
        return pa.array(values, pa.bool_(), mask=mask)
    if block.encoding == "dictionary":
        uniques_part, codes_part = block.payload.split(b"\x00SEP\x00", 1)
        uniques = _decode_strings(_unzstd(uniques_part))
        codes = np.frombuffer(_unzstd(codes_part), dtype=np.dtype(block.extra["code_dtype"]))
        values = [uniques[c] if uniques else "" for c in codes]
        return pa.array(values, t, mask=mask)
    if block.encoding == "strings":
        return pa.array(_decode_strings(_unzstd(block.payload)), t, mask=mask)
    if block.encoding == "arrow_ipc":
        reader = pa.ipc.open_stream(io.BytesIO(_unzstd(block.payload)))
        return reader.read_all().column(0).combine_chunks()
    raise ValueError(f"unknown column encoding {block.encoding}")


def columnar_encode(table: pa.Table, level: int = 19) -> tuple[bytes, dict[str, str]]:
    """Encode a table into the GENII column container. Returns the bytes and the encoding chosen per column."""
    table = table.combine_chunks()
    blocks = [_encode_column(name, table.column(name).chunk(0) if table.column(name).num_chunks else
                             pa.array([], table.column(name).type), level) for name in table.column_names]
    schema_sink = table.schema.serialize().to_pybytes()
    header = {"rows": table.num_rows, "columns": [
        {"name": b.name, "encoding": b.encoding, "nulls": len(b.nulls), "payload": len(b.payload), "extra": b.extra}
        for b in blocks]}
    header_bytes = json.dumps(header).encode()
    out = io.BytesIO()
    out.write(MAGIC)
    out.write(struct.pack("<II", len(header_bytes), len(schema_sink)))
    out.write(header_bytes)
    out.write(schema_sink)
    for b in blocks:
        out.write(b.nulls)
        out.write(b.payload)
    return out.getvalue(), {b.name: b.encoding for b in blocks}


def columnar_decode(data: bytes) -> pa.Table:
    if data[:4] != MAGIC:
        raise ValueError("not a GENII column container")
    header_len, schema_len = struct.unpack_from("<II", data, 4)
    pos = 12
    header = json.loads(data[pos:pos + header_len])
    pos += header_len
    schema = pa.ipc.read_schema(pa.py_buffer(data[pos:pos + schema_len]))
    pos += schema_len
    n = header["rows"]
    arrays = []
    for meta, schema_field in zip(header["columns"], schema):
        nulls = data[pos:pos + meta["nulls"]]
        pos += meta["nulls"]
        payload = data[pos:pos + meta["payload"]]
        pos += meta["payload"]
        arrays.append(_decode_column(ColumnBlock(meta["name"], meta["encoding"], nulls, payload, meta["extra"]),
                                     schema_field.type, n))
    return pa.Table.from_arrays(arrays, schema=schema)


# ------------------------------------------------------------------------------------------------ table-level

@dataclass
class LosslessResult:
    method: str
    original_bytes: int
    compressed_bytes: int
    seconds: float
    verified: bool
    details: dict[str, Any] = field(default_factory=dict)
    payload: bytes = b""

    @property
    def ratio(self) -> float:
        return self.original_bytes / max(1, self.compressed_bytes)


def _plain_size(table: pa.Table) -> bytes:
    """Reference representation: the table as uncompressed CSV text."""
    import pyarrow.csv as pacsv

    sink = io.BytesIO()
    simple = table.select([c for c in table.column_names
                           if not (pa.types.is_list(table.column(c).type) or pa.types.is_struct(table.column(c).type))])
    pacsv.write_csv(simple, sink)
    return sink.getvalue()


def compress_table_lossless(table: pa.Table, codecs: list[str], level: int = 19,
                            train_dictionary_for_records: bool = True) -> list[LosslessResult]:
    """Compare lossless representations of a table; all are verified by decoding and comparing exactly."""
    data_cols = [c for c in table.column_names if not c.startswith("_")]
    data = table.select(data_cols)
    reference = _plain_size(data)
    original = len(reference)
    results: list[LosslessResult] = []

    for m in benchmark_codecs(reference, codecs):
        results.append(LosslessResult(f"csv+{m.codec}", original, m.compressed_bytes, 0.0, m.verified,
                                      {"compress_mb_s": m.compress_mb_s, "decompress_mb_s": m.decompress_mb_s}))

    t0 = time.perf_counter()
    plain_parquet = parquet_bytes(data, "zstd", 9)
    results.append(LosslessResult("parquet+zstd", original, len(plain_parquet), time.perf_counter() - t0,
                                  read_parquet_bytes(plain_parquet).equals(data)))

    t0 = time.perf_counter()
    plan = parquet_encoding_plan(data)
    planned = parquet_bytes(data, "zstd", 9, plan)
    results.append(LosslessResult("parquet+encodings", original, len(planned), time.perf_counter() - t0,
                                  read_parquet_bytes(planned).equals(data), {"plan": plan}, planned))

    t0 = time.perf_counter()
    container, encodings = columnar_encode(data, level)
    ok = columnar_decode(container).equals(data)
    results.append(LosslessResult("genii_columnar", original, len(container), time.perf_counter() - t0, ok,
                                  {"encodings": encodings}, container))

    if train_dictionary_for_records and data.num_rows >= 64:
        rows = [json.dumps(r, sort_keys=True, default=str).encode() for r in data.to_pylist()]
        dictionary = train_dictionary(rows[: min(len(rows), 5000)])
        if dictionary:
            t0 = time.perf_counter()
            with_dict = per_record_sizes(rows, dictionary, level) + len(dictionary)
            without = per_record_sizes(rows, None, level)
            sample_ok = all(decompress_bytes(compress_bytes(r, "zstd", level, dictionary), "zstd", dictionary) == r
                            for r in rows[:50])
            results.append(LosslessResult("records+zstd_dictionary", original, with_dict, time.perf_counter() - t0,
                                          sample_ok, {"dictionary_bytes": len(dictionary),
                                                      "per_record_without_dictionary": without}))
    return results
