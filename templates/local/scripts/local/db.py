#!/usr/bin/env python3
"""SQLite WAL state store for local formalization mode (.formalizer/state.db).

Replaces GitHub issues/PRs with transactional local coordination: zero API rate limits,
atomic leases, heartbeats, batch history, and run telemetry.

    python3 scripts/local/db.py init
    python3 scripts/local/db.py status
"""
from __future__ import annotations

import argparse
import datetime
import json
import sqlite3
import sys
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS declarations (
    decl_key TEXT PRIMARY KEY,
    module TEXT NOT NULL,
    file_path TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    line INTEGER NOT NULL DEFAULT 0,
    stmt_hash TEXT NOT NULL DEFAULT '',
    local_sorry INTEGER NOT NULL DEFAULT 0,
    transitive_sorry INTEGER NOT NULL DEFAULT 0,
    on_target_path INTEGER NOT NULL DEFAULT 0,
    classification TEXT NOT NULL DEFAULT 'open',
    paper_ref TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_decl_file ON declarations(file_path, line);
CREATE INDEX IF NOT EXISTS idx_decl_class ON declarations(classification);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    target_file TEXT NOT NULL DEFAULT '',
    target_decls_json TEXT NOT NULL DEFAULT '[]',
    import_depth INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 100,
    status TEXT NOT NULL DEFAULT 'pending',
    base_sha TEXT NOT NULL DEFAULT '',
    branch TEXT NOT NULL DEFAULT '',
    worker_id TEXT NOT NULL DEFAULT '',
    lease_expires_at INTEGER NOT NULL DEFAULT 0,
    heartbeat_at INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    restate INTEGER NOT NULL DEFAULT 0,
    helper_prefix TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    report_path TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, import_depth, priority, id);
CREATE INDEX IF NOT EXISTS idx_tasks_file ON tasks(target_file, status);

CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    base_sha TEXT NOT NULL,
    staging_branch TEXT NOT NULL,
    status TEXT NOT NULL,
    member_task_ids_json TEXT NOT NULL DEFAULT '[]',
    build_duration_s REAL NOT NULL DEFAULT 0.0,
    fix_rounds INTEGER NOT NULL DEFAULT 0,
    landed_sha TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    landed_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    task_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    effort TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL DEFAULT '',
    duration_s REAL NOT NULL DEFAULT 0.0,
    exit_code INTEGER,
    tokens_in INTEGER,
    tokens_out INTEGER,
    proofs_closed INTEGER NOT NULL DEFAULT 0,
    lines_changed INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL DEFAULT 'running',
    log_dir TEXT NOT NULL DEFAULT ''
);
"""


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def db_path(root: Path) -> Path:
    return root / ".formalizer" / "state.db"


def connect(root: Path) -> sqlite3.Connection:
    p = db_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=15000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(root: Path) -> Path:
    conn = connect(root)
    try:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('active_phase', 'digest'), ('paused', '0')"
        )
    finally:
        conn.close()
    return db_path(root)


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return str(row["value"]) if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def create_task(
    conn: sqlite3.Connection,
    *,
    role: str,
    scope_type: str,
    target_file: str = "",
    target_decls: list[str] | None = None,
    import_depth: int = 0,
    priority: int = 100,
    restate: bool = False,
    helper_prefix: str = "",
    notes: str = "",
) -> int:
    now = utc_now()
    cur = conn.execute(
        """
        INSERT INTO tasks(
            role, scope_type, target_file, target_decls_json, import_depth, priority,
            status, restate, helper_prefix, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
        """,
        (
            role,
            scope_type,
            target_file,
            json.dumps(target_decls or []),
            import_depth,
            priority,
            int(restate),
            helper_prefix,
            notes,
            now,
            now,
        ),
    )
    return int(cur.lastrowid)


def claim_task(
    conn: sqlite3.Connection,
    task_id: int,
    worker_id: str,
    lease_seconds: int = 7200,
    allow_shared_file: bool = False,
) -> bool:
    """Atomically claim a pending task, enforcing 1 active worker per file by default."""
    now_ts = int(time.time())
    now_iso = utc_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None or row["status"] != "pending":
            conn.execute("ROLLBACK")
            return False
        if not allow_shared_file and row["target_file"]:
            busy = conn.execute(
                "SELECT id FROM tasks WHERE target_file = ? AND status = 'claimed' AND lease_expires_at > ? AND id != ?",
                (row["target_file"], now_ts, task_id),
            ).fetchone()
            if busy is not None:
                conn.execute("ROLLBACK")
                return False
        branch = row["branch"] or f"task/{task_id}"
        conn.execute(
            """
            UPDATE tasks
               SET status = 'claimed',
                   worker_id = ?,
                   branch = ?,
                   lease_expires_at = ?,
                   heartbeat_at = ?,
                   attempts = attempts + 1,
                   updated_at = ?
             WHERE id = ? AND status = 'pending'
            """,
            (worker_id, branch, now_ts + lease_seconds, now_ts, now_iso, task_id),
        )
        conn.execute("COMMIT")
        return True
    except Exception:
        conn.execute("ROLLBACK")
        raise


def heartbeat_task(conn: sqlite3.Connection, task_id: int, worker_id: str, extend_seconds: int = 1800) -> bool:
    now_ts = int(time.time())
    cur = conn.execute(
        """
        UPDATE tasks
           SET heartbeat_at = ?, lease_expires_at = MAX(lease_expires_at, ?), updated_at = ?
         WHERE id = ? AND worker_id = ? AND status = 'claimed'
        """,
        (now_ts, now_ts + extend_seconds, utc_now(), task_id, worker_id),
    )
    return cur.rowcount > 0


def reap_expired_leases(conn: sqlite3.Connection, stale_heartbeat_s: int = 1800) -> list[int]:
    """Release claimed tasks whose lease expired or whose heartbeat went silent."""
    now_ts = int(time.time())
    now_iso = utc_now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        rows = conn.execute(
            """
            SELECT id FROM tasks
             WHERE status = 'claimed'
               AND (lease_expires_at <= ? OR (heartbeat_at > 0 AND ? - heartbeat_at > ?))
            """,
            (now_ts, now_ts, stale_heartbeat_s),
        ).fetchall()
        ids = [int(r["id"]) for r in rows]
        for tid in ids:
            conn.execute(
                """
                UPDATE tasks
                   SET status = 'pending', worker_id = '', lease_expires_at = 0, updated_at = ?
                 WHERE id = ?
                """,
                (now_iso, tid),
            )
        conn.execute("COMMIT")
        return ids
    except Exception:
        conn.execute("ROLLBACK")
        raise


def status_summary(conn: sqlite3.Connection) -> dict:
    decl_counts = {
        r["classification"]: r["c"]
        for r in conn.execute("SELECT classification, COUNT(*) AS c FROM declarations GROUP BY classification")
    }
    proved_outright = conn.execute(
        "SELECT COUNT(*) FROM declarations WHERE kind = 'theorem' AND local_sorry = 0 AND transitive_sorry = 0"
    ).fetchone()[0]
    proved_local = conn.execute(
        "SELECT COUNT(*) FROM declarations WHERE kind = 'theorem' AND local_sorry = 0"
    ).fetchone()[0]
    target_open = conn.execute(
        "SELECT COUNT(*) FROM declarations WHERE local_sorry = 1 AND on_target_path = 1"
    ).fetchone()[0]
    task_counts = {
        r["status"]: r["c"]
        for r in conn.execute("SELECT status, COUNT(*) AS c FROM tasks GROUP BY status")
    }
    batch_counts = {
        r["status"]: r["c"]
        for r in conn.execute("SELECT status, COUNT(*) AS c FROM batches GROUP BY status")
    }
    return {
        "phase": get_meta(conn, "active_phase", "digest"),
        "paused": get_meta(conn, "paused", "0") == "1",
        "seed_sha": get_meta(conn, "seed_sha", ""),
        "theorems_proved": proved_local,
        "theorems_proved_outright": proved_outright,
        "target_open": target_open,
        "declarations": decl_counts,
        "tasks": task_counts,
        "batches": batch_counts,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Manage local formal-referee SQLite database.")
    p.add_argument("--root", default=".")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("status")
    sub.add_parser("reap")

    at = sub.add_parser("add-task", help="Enqueue a digest, proof, or custom task into SQLite.")
    at.add_argument("--role", required=True, help="Worker role (e.g. digester, sweeper, prover, scout, porter).")
    at.add_argument("--scope", default="section", help="Task scope type (e.g. section, file, cluster, decl).")
    at.add_argument("--file", default="", help="Target repo-relative Lean file path (e.g. MyLib/Sec1.lean).")
    at.add_argument("--decls", default="", help="Optional comma-separated declaration names.")
    at.add_argument("--depth", type=int, default=0, help="Import depth for bottom-up ordering (default: 0).")
    at.add_argument("--priority", type=int, default=100, help="Priority (lower runs first; default: 100).")
    at.add_argument("--restate", action="store_true", help="Authorize statement/definition edits on this task.")
    at.add_argument("--helper-prefix", default="", help="Optional private helper prefix for sharded sweeps.")
    at.add_argument("--notes", default="", help="Integrator notes appended to .agent/PROMPT.md.")
    at.add_argument("--json", action="store_true", help="Emit created task details as JSON.")

    args = p.parse_args(argv)
    root = Path(args.root).resolve()
    if args.cmd == "init":
        path = init_db(root)
        print(f"initialized {path}")
    elif args.cmd == "status":
        conn = connect(root)
        try:
            print(json.dumps(status_summary(conn), indent=2))
        finally:
            conn.close()
    elif args.cmd == "reap":
        conn = connect(root)
        try:
            ids = reap_expired_leases(conn)
            print(f"reaped {len(ids)} expired lease(s): {ids}")
        finally:
            conn.close()
    elif args.cmd == "add-task":
        init_db(root)
        decls = [d.strip() for d in args.decls.split(",") if d.strip()] if args.decls else []
        conn = connect(root)
        try:
            tid = create_task(
                conn,
                role=args.role,
                scope_type=args.scope,
                target_file=args.file,
                target_decls=decls,
                import_depth=args.depth,
                priority=args.priority,
                restate=args.restate,
                helper_prefix=args.helper_prefix,
                notes=args.notes,
            )
            row = dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())
        finally:
            conn.close()
        if args.json:
            print(json.dumps(row, indent=2))
        else:
            print(
                f"created task {tid} (role={args.role}, scope={args.scope}, "
                f"file={args.file or '-'}, depth={args.depth}, priority={args.priority})"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
