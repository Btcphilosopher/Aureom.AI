"""Streaming and incremental sources: growing JSON-lines files, paginated HTTP APIs, SQL tables with an
incremental column, and vector databases. Each poll returns only what is new since the stored offset; every batch
becomes an append-only version of the source's dataset."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from ..common.config import SourceConfig
from ..common.logging import get_logger
from .data_loader import LoadedData, _from_pandas, load_qdrant, load_sql_source

log = get_logger("ingestion.stream")


@dataclass
class StreamBatch:
    data: LoadedData
    offset: dict[str, Any]
    raw: bytes  # exactly what was received, for the raw archive
    uri: str


class JsonlTailStream:
    """Reads complete lines appended to a JSON-lines file since the last byte offset. Detects truncation or
    rotation (file smaller than the offset) and starts again from the beginning."""

    def __init__(self, source: SourceConfig, batch_size: int = 500) -> None:
        if not source.path:
            raise ValueError(f"source {source.name} needs a path")
        self.source = source
        self.path = Path(source.path)
        self.batch_size = batch_size

    def poll(self, offset: dict[str, Any]) -> Iterator[StreamBatch]:
        if not self.path.exists():
            return
        position = int(offset.get("byte", 0))
        inode = os.stat(self.path).st_ino
        size = self.path.stat().st_size
        if size < position or (offset.get("inode") and offset["inode"] != inode):
            log.info("%s was truncated or rotated; reading from the start", self.path)
            position = 0
        with open(self.path, "rb") as handle:
            handle.seek(position)
            while True:
                rows: list[dict[str, Any]] = []
                raw_lines: list[bytes] = []
                bad = 0
                while len(rows) < self.batch_size:
                    line = handle.readline()
                    if not line:
                        break
                    if not line.endswith(b"\n"):  # partial line still being written: leave it for the next poll
                        handle.seek(-len(line), os.SEEK_CUR)
                        break
                    raw_lines.append(line)
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        bad += 1
                if not raw_lines:
                    return
                position = handle.tell()
                frame = pd.json_normalize(rows, sep=".") if rows else pd.DataFrame()
                warnings = [f"{bad} malformed lines skipped"] if bad else []
                data = LoadedData(_from_pandas(frame), "tabular", "jsonl_stream", warnings=warnings,
                                  metadata={"stream": str(self.path)})
                yield StreamBatch(data, {"byte": position, "inode": inode}, b"".join(raw_lines), str(self.path))


class HttpPollingStream:  # pragma: no cover - exercised against a live API in deployment
    """Polls a JSON API page by page. ``cursor_param`` is sent with the last seen ``cursor_field`` value."""

    def __init__(self, source: SourceConfig, timeout: float = 30.0, max_pages: int = 100) -> None:
        if not source.url:
            raise ValueError(f"source {source.name} needs a url")
        self.source = source
        self.timeout = timeout
        self.max_pages = max_pages

    def _headers(self) -> dict[str, str]:
        if self.source.headers_env and os.environ.get(self.source.headers_env):
            return json.loads(os.environ[self.source.headers_env])
        return {}

    def poll(self, offset: dict[str, Any]) -> Iterator[StreamBatch]:
        import httpx

        cursor = offset.get("cursor")
        with httpx.Client(timeout=self.timeout, headers=self._headers()) as client:
            for _ in range(self.max_pages):
                params = {self.source.cursor_param: cursor} if self.source.cursor_param and cursor is not None else {}
                response = client.get(self.source.url, params=params)
                response.raise_for_status()
                body = response.json()
                items = body
                for part in (self.source.items_path or "").split("."):
                    if part and isinstance(items, dict):
                        items = items.get(part, [])
                if not isinstance(items, list) or not items:
                    return
                if self.source.cursor_field:
                    cursor = items[-1].get(self.source.cursor_field, cursor)
                frame = pd.json_normalize(items, sep=".")
                data = LoadedData(_from_pandas(frame), "tabular", "http", metadata={"url": self.source.url})
                yield StreamBatch(data, {"cursor": cursor}, response.content, self.source.url)
                if not self.source.cursor_param:
                    return


class SqlIncrementalStream:
    def __init__(self, source: SourceConfig) -> None:
        if not source.url:
            raise ValueError(f"source {source.name} needs a url")
        self.source = source

    def poll(self, offset: dict[str, Any]) -> Iterator[StreamBatch]:
        loaded, new_offsets = load_sql_source(self.source.url, self.source.tables, self.source.incremental_column,
                                              offset.get("tables"))
        for data in loaded:
            raw = data.table.to_pandas().to_json(orient="records", lines=True, date_format="iso").encode()
            yield StreamBatch(data, {"tables": new_offsets}, raw, f"{self.source.url.split('@')[-1]}#{data.part}")


class QdrantStream:  # pragma: no cover - needs a Qdrant server
    def __init__(self, source: SourceConfig) -> None:
        if not source.url or not source.collection:
            raise ValueError(f"source {source.name} needs url and collection")
        self.source = source

    def poll(self, offset: dict[str, Any]) -> Iterator[StreamBatch]:
        loaded, next_offset = load_qdrant(self.source.url, self.source.collection, offset.get("offset"))
        for data in loaded:
            if data.table.num_rows == 0:
                continue
            raw = data.table.to_pandas().to_json(orient="records", lines=True).encode()
            yield StreamBatch(data, {"offset": next_offset}, raw, f"{self.source.url}#{self.source.collection}")


def make_stream(source: SourceConfig, batch_size: int = 500):  # noqa: ANN201
    if source.kind == "jsonl_stream":
        return JsonlTailStream(source, batch_size)
    if source.kind == "http":
        return HttpPollingStream(source)
    if source.kind == "sql":
        return SqlIncrementalStream(source)
    if source.kind == "qdrant":
        return QdrantStream(source)
    raise ValueError(f"{source.kind} is not a streaming source")
