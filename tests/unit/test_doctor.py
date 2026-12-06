"""Unit tests for doctor.py environment and dependency diagnostics."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCTOR_PY = REPO_ROOT / "doctor.py"


class TestDoctor(unittest.TestCase):
    def test_root_doctor_json_output(self) -> None:
        r = subprocess.run(
            [sys.executable, str(DOCTOR_PY), "--mode", "local", "--no-wall", "--skip-live-bwrap", "--json"],
            cwd=REPO_ROOT, capture_output=True, text=True,
        )
        # Note: inside isolated CI/sandbox ~/.elan may be hidden so returncode can be 0 or 1,
        # but JSON structure and core checks must always be valid.
        self.assertIn(r.returncode, (0, 1), r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["meta"]["mode"], "local")
        self.assertFalse(data["meta"]["wall"])
        ids = {c["id"] for c in data["checks"]}
        self.assertTrue({"env", "python3", "git", "bash", "lean", "poppler", "sqlite3"} <= ids)
        py_chk = next(c for c in data["checks"] if c["id"] == "python3")
        self.assertEqual(py_chk["status"], "ok")

    def test_scaffolded_project_doctor_autodetects_mode_and_wall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            loc = Path(tmp) / "loc"
            subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "init.py"),
                    "--dest", str(loc), "--mode", "local", "--lib", "DocLib",
                    "--title", "Doctor Test", "--wall", "--no-git",
                ],
                check=True, capture_output=True, text=True,
            )
            r = subprocess.run(
                [sys.executable, str(loc / "scripts" / "doctor.py"), "--root", str(loc), "--skip-live-bwrap", "--json"],
                cwd=loc, capture_output=True, text=True,
            )
            data = json.loads(r.stdout)
            self.assertEqual(data["meta"]["mode"], "local")
            self.assertTrue(data["meta"]["wall"])

            crowd = Path(tmp) / "crowd"
            subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "init.py"),
                    "--dest", str(crowd), "--mode", "crowd", "--lib", "DocLib",
                    "--title", "Doctor Crowd Test", "--repo", "alice/doclib", "--no-git",
                ],
                check=True, capture_output=True, text=True,
            )
            r2 = subprocess.run(
                [sys.executable, str(crowd / "scripts" / "doctor.py"), "--root", str(crowd), "--skip-live-bwrap", "--json"],
                cwd=crowd, capture_output=True, text=True,
            )
            data2 = json.loads(r2.stdout)
            self.assertEqual(data2["meta"]["mode"], "crowd")
            ids2 = {c["id"] for c in data2["checks"]}
            self.assertIn("gh", ids2)
            self.assertIn("zstd", ids2)


if __name__ == "__main__":
    unittest.main()
