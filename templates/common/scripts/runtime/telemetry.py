#!/usr/bin/env python3
"""Append-only JSONL telemetry logger with file locking and source-stamped ISO-8601 timestamps."""
from __future__ import annotations

import datetime
import fcntl
import json
from pathlib import Path


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def append_event(root: Path, stream: str, payload: dict) -> Path:
    """Atomically append one JSON record to `<root>/telemetry/<stream>.jsonl`."""
    tdir = root / "telemetry"
    tdir.mkdir(parents=True, exist_ok=True)
    path = tdir / f"{stream}.jsonl"
    record = {"ts": utc_now(), **payload}
    line = json.dumps(record, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(line)
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    return path
