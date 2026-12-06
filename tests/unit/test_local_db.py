"""Unit tests for local SQLite WAL coordination (db.py)."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestLocalDB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "init.py"),
                "--dest", str(self.root), "--mode", "local",
                "--lib", "DemoLib", "--title", "Test Paper", "--no-git",
            ],
            check=True, capture_output=True, text=True,
        )
        self.db = load_module("fr_test_db", self.root / "scripts" / "local" / "db.py")
        self.db.init_db(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_wal_mode_and_one_worker_per_file_lock(self) -> None:
        conn = self.db.connect(self.root)
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")

            t1 = self.db.create_task(conn, role="sweeper", scope_type="cluster", target_file="DemoLib/Sec1.lean", target_decls=["a", "b"])
            t2 = self.db.create_task(conn, role="sweeper", scope_type="cluster", target_file="DemoLib/Sec1.lean", target_decls=["c", "d"])
            t3 = self.db.create_task(conn, role="sweeper", scope_type="cluster", target_file="DemoLib/Sec2.lean", target_decls=["e"])

            self.assertTrue(self.db.claim_task(conn, t1, "worker-A"))
            # Same file blocked by default
            self.assertFalse(self.db.claim_task(conn, t2, "worker-B"))
            # Different file allowed
            self.assertTrue(self.db.claim_task(conn, t3, "worker-B"))
            # Explicit shared-file shard allowed
            self.assertTrue(self.db.claim_task(conn, t2, "worker-C", allow_shared_file=True))
        finally:
            conn.close()

    def test_concurrent_claim_single_winner(self) -> None:
        conn = self.db.connect(self.root)
        try:
            tid = self.db.create_task(conn, role="prover", scope_type="decl", target_file="DemoLib/Sec1.lean", target_decls=["a"])
        finally:
            conn.close()

        winners: list[str] = []
        lock = threading.Lock()
        barrier = threading.Barrier(6)

        def worker(wid: str) -> None:
            c = self.db.connect(self.root)
            try:
                barrier.wait()
                if self.db.claim_task(c, tid, wid):
                    with lock:
                        winners.append(wid)
            finally:
                c.close()

        threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(6)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(len(winners), 1)

    def test_heartbeat_and_lease_reaping(self) -> None:
        conn = self.db.connect(self.root)
        try:
            tid = self.db.create_task(conn, role="prover", scope_type="decl", target_file="DemoLib/Sec1.lean", target_decls=["x"])
            self.assertTrue(self.db.claim_task(conn, tid, "w1", lease_seconds=60))
            self.assertTrue(self.db.heartbeat_task(conn, tid, "w1", extend_seconds=120))
            self.assertFalse(self.db.heartbeat_task(conn, tid, "wrong-worker", extend_seconds=120))

            # Force expired lease
            conn.execute("UPDATE tasks SET lease_expires_at = ? WHERE id = ?", (int(time.time()) - 5, tid))
            reaped = self.db.reap_expired_leases(conn)
            self.assertEqual(reaped, [tid])
            row = conn.execute("SELECT status, worker_id FROM tasks WHERE id = ?", (tid,)).fetchone()
            self.assertEqual(row["status"], "pending")
            self.assertEqual(row["worker_id"], "")
        finally:
            conn.close()

    def test_status_summary_counts(self) -> None:
        conn = self.db.connect(self.root)
        now = self.db.utc_now()
        try:
            rows = [
                ("DemoLib.Sec1.p1", "DemoLib.Sec1", "DemoLib/Sec1.lean", "p1", "theorem", 10, "", 0, 0, 1, "proved", "", now),
                ("DemoLib.Sec1.p2", "DemoLib.Sec1", "DemoLib/Sec1.lean", "p2", "theorem", 20, "", 0, 1, 1, "proved", "", now),
                ("DemoLib.Sec1.o1", "DemoLib.Sec1", "DemoLib/Sec1.lean", "o1", "theorem", 30, "", 1, 1, 1, "open", "", now),
                ("DemoLib.Sec1.g1", "DemoLib.Sec1", "DemoLib/Sec1.lean", "g1", "theorem", 40, "", 1, 1, 0, "gap", "", now),
            ]
            conn.executemany(
                "INSERT INTO declarations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows
            )
            summary = self.db.status_summary(conn)
            self.assertEqual(summary["theorems_proved"], 2)
            self.assertEqual(summary["theorems_proved_outright"], 1)
            self.assertEqual(summary["target_open"], 1)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
