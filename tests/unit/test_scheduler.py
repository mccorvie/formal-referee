"""Unit tests for bottom-up import-depth cluster scheduler (scheduler.py)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_LIB = REPO_ROOT / "tests" / "fixture_lean" / "FixtureLib"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestScheduler(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "init.py"),
                "--dest", str(self.root), "--mode", "local",
                "--lib", "FixtureLib", "--title", "Fixture Paper", "--no-git",
            ],
            check=True, capture_output=True, text=True,
        )
        shutil.copytree(FIXTURE_LIB, self.root / "FixtureLib", dirs_exist_ok=True)
        self.db = load_module("fr_sched_db", self.root / "scripts" / "local" / "db.py")
        self.sched = load_module("fr_sched", self.root / "scripts" / "local" / "scheduler.py")
        self.db.init_db(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_module_depths_diamond_dag(self) -> None:
        depths = self.sched.module_depths(self.root, "FixtureLib")
        self.assertEqual(depths["FixtureLib/Defs.lean"], 0)
        self.assertEqual(depths["FixtureLib/Sec1_Imports.lean"], 1)
        self.assertEqual(depths["FixtureLib/Sec1_Printed.lean"], 1)
        self.assertEqual(depths["FixtureLib/Sec1.lean"], 2)
        self.assertEqual(depths["FixtureLib/Sec2.lean"], 3)
        self.assertEqual(depths["FixtureLib/Targets.lean"], 4)

    def test_cluster_planning_sharding_and_file_lock(self) -> None:
        conn = self.db.connect(self.root)
        now = self.db.utc_now()
        try:
            # 12 open decls in Sec1 (depth 2) and 2 in Sec2 (depth 3)
            for i in range(12):
                conn.execute(
                    "INSERT INTO declarations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"FixtureLib.Sec1.t{i}", "FixtureLib.Sec1", "FixtureLib/Sec1.lean", f"t{i}",
                     "theorem", 10 + i * 5, "", 1, 1, 1 if i == 0 else 0, "open", "", now),
                )
            for i in range(2):
                conn.execute(
                    "INSERT INTO declarations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"FixtureLib.Sec2.s{i}", "FixtureLib.Sec2", "FixtureLib/Sec2.lean", f"s{i}",
                     "theorem", 10 + i * 5, "", 1, 1, 1, "open", "", now),
                )
            # Recorded gap & standard-result must NOT be scheduled
            conn.execute(
                "INSERT INTO declarations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("FixtureLib.Sec1.g", "FixtureLib.Sec1", "FixtureLib/Sec1.lean", "g",
                 "theorem", 200, "", 1, 1, 1, "gap", "", now),
            )
            conn.execute(
                "INSERT INTO declarations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("FixtureLib.Sec1.sr", "FixtureLib.Sec1", "FixtureLib/Sec1.lean", "sr",
                 "theorem", 210, "", 1, 1, 1, "standard-result", "", now),
            )
        finally:
            conn.close()

        ids = self.sched.plan_clusters(self.root, "FixtureLib", chunk_size=5, shard=True)
        # 12 / 5 -> 3 chunks in Sec1 + 1 chunk in Sec2 = 4 tasks
        self.assertEqual(len(ids), 4)
        # Re-planning is idempotent
        self.assertEqual(self.sched.plan_clusters(self.root, "FixtureLib", chunk_size=5, shard=True), [])

        conn = self.db.connect(self.root)
        try:
            tasks = [dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY id")]
            sec1_tasks = [t for t in tasks if t["target_file"] == "FixtureLib/Sec1.lean"]
            self.assertEqual([t["helper_prefix"] for t in sec1_tasks], ["fr_s1_", "fr_s2_", "fr_s3_"])
            self.assertEqual(len(json.loads(sec1_tasks[0]["target_decls_json"])), 5)
            self.assertEqual(sec1_tasks[0]["priority"], 10)  # t0 is on_target_path
            self.assertEqual(sec1_tasks[1]["priority"], 100)

            # Bottom-up: first picked is Sec1 (depth 2, prio 10)
            nxt1 = self.sched.pick_next_task(self.root)
            self.assertEqual(nxt1["id"], sec1_tasks[0]["id"])
            self.assertTrue(self.db.claim_task(conn, nxt1["id"], "w1"))

            # With 1-worker-per-file lock, next picked jumps to Sec2 (depth 3) instead of another Sec1 chunk
            nxt2 = self.sched.pick_next_task(self.root, allow_shared_file=False)
            self.assertEqual(nxt2["target_file"], "FixtureLib/Sec2.lean")

            # With allow_shared_file=True, next picked is Sec1 shard 2
            nxt2_sh = self.sched.pick_next_task(self.root, allow_shared_file=True)
            self.assertEqual(nxt2_sh["target_file"], "FixtureLib/Sec1.lean")

            # Paused returns None
            self.db.set_meta(conn, "paused", "1")
            self.assertIsNone(self.sched.pick_next_task(self.root))
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
