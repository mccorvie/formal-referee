"""Unit tests for the 6 post-rehearsal PR spec improvements."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_PY = REPO_ROOT / "init.py"


class TestRehearsalImprovements(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        subprocess.run(
            [
                sys.executable, str(INIT_PY),
                "--dest", str(self.root), "--mode", "local",
                "--lib", "DemoLib", "--title", "Rehearsal Spec Test", "--wall",
            ],
            check=True, capture_output=True, text=True,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_01_initial_commit_created_by_init(self) -> None:
        r = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = subprocess.run(["git", "log", "-1", "--format=%s"], cwd=self.root, capture_output=True, text=True, check=True)
        self.assertIn("Initial formal-referee scaffold", log.stdout)

        # --no-initial-commit leaves HEAD unborn
        no_ic = Path(self.tmp.name) / "no_ic"
        subprocess.run(
            [
                sys.executable, str(INIT_PY),
                "--dest", str(no_ic), "--mode", "local",
                "--lib", "DemoLib", "--title", "No Commit", "--no-initial-commit",
            ],
            check=True, capture_output=True, text=True,
        )
        r2 = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=no_ic, capture_output=True, text=True)
        self.assertNotEqual(r2.returncode, 0)

    def test_02_doctor_and_wall_test_detect_external_source_paths(self) -> None:
        cfg_p = self.root / "config" / "project.toml"
        orig = cfg_p.read_text(encoding="utf-8")

        # External path ~/outside.tex -> doctor warns & wall_test fails before bwrap
        cfg_p.write_text(orig.replace('tex_path = ""', 'tex_path = "~/outside.tex"'), encoding="utf-8")
        doc_r = subprocess.run(
            [sys.executable, str(self.root / "scripts" / "doctor.py"), "--root", str(self.root), "--skip-live-bwrap", "--json"],
            cwd=self.root, capture_output=True, text=True,
        )
        data = json.loads(doc_r.stdout)
        chk = next((c for c in data["checks"] if c["id"] == "wall-source-tex_path"), None)
        self.assertIsNotNone(chk)
        self.assertEqual(chk["status"], "warn")
        self.assertIn("paper-local/", chk["fix"])

        wt_r = subprocess.run(
            ["bash", str(self.root / "scripts" / "local" / "wall_test.sh")],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertNotEqual(wt_r.returncode, 0)
        self.assertIn("paper-local/outside.tex", wt_r.stderr)

        # Internal path paper-local/manuscript.tex -> doctor reports ok
        cfg_p.write_text(orig.replace('tex_path = ""', 'tex_path = "paper-local/manuscript.tex"'), encoding="utf-8")
        doc_ok = subprocess.run(
            [sys.executable, str(self.root / "scripts" / "doctor.py"), "--root", str(self.root), "--skip-live-bwrap", "--json"],
            cwd=self.root, capture_output=True, text=True,
        )
        data_ok = json.loads(doc_ok.stdout)
        chk_ok = next((c for c in data_ok["checks"] if c["id"] == "wall-source-tex_path"), None)
        self.assertIsNotNone(chk_ok)
        self.assertEqual(chk_ok["status"], "ok")

    def test_03_fr_add_task_cli(self) -> None:
        r = subprocess.run(
            [
                str(self.root / "scripts" / "fr"), "add-task",
                "--role", "digester", "--scope", "section",
                "--file", "DemoLib/Sec1.lean", "--decls", "foo,bar",
                "--depth", "2", "--priority", "15", "--notes", "Digest section 1", "--json",
            ],
            cwd=self.root, capture_output=True, text=True, check=True,
        )
        task = json.loads(r.stdout)
        self.assertEqual(task["id"], 1)
        self.assertEqual(task["role"], "digester")
        self.assertEqual(task["scope_type"], "section")
        self.assertEqual(task["target_file"], "DemoLib/Sec1.lean")
        self.assertEqual(json.loads(task["target_decls_json"]), ["foo", "bar"])
        self.assertEqual(task["import_depth"], 2)
        self.assertEqual(task["priority"], 15)
        self.assertEqual(task["status"], "pending")
        self.assertEqual(task["notes"], "Digest section 1")

    def test_04_review_tex_only_mode(self) -> None:
        # Configure tex_path only (pdf_path stays "")
        tex_dir = self.root / "paper-local"
        tex_dir.mkdir(parents=True, exist_ok=True)
        (tex_dir / "manuscript.tex").write_text(
            "Line 1 preamble\n"
            "\\section{Intro}\n"
            "\\begin{theorem}A = B\\end{theorem}\n"
            "Line 4 proof\n"
            "Line 5 tail\n",
            encoding="utf-8",
        )
        cfg_p = self.root / "config" / "project.toml"
        cfg_p.write_text(
            cfg_p.read_text(encoding="utf-8").replace('tex_path = ""', 'tex_path = "paper-local/manuscript.tex"'),
            encoding="utf-8",
        )
        # Create a task and branch `task/1` with a Lean file change
        subprocess.run(
            [str(self.root / "scripts" / "fr"), "add-task", "--role", "digester", "--file", "DemoLib/Sec1.lean"],
            cwd=self.root, check=True, capture_output=True, text=True,
        )
        subprocess.run(["git", "checkout", "-q", "-b", "task/1"], cwd=self.root, check=True)
        (self.root / "DemoLib" / "Sec1.lean").write_text("module\npublic theorem demo : True := by sorry\n", encoding="utf-8")
        subprocess.run(["git", "add", "DemoLib/Sec1.lean"], cwd=self.root, check=True)
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@local", "commit", "-q", "-m", "Add Sec1"],
            cwd=self.root, check=True,
        )
        subprocess.run(["git", "checkout", "-q", "main"], cwd=self.root, check=True)

        # Calling without --pages or --tex-lines must fail with usage error
        bad = subprocess.run(
            [str(self.root / "scripts" / "fr"), "review", "1", "--dry-run"],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertNotEqual(bad.returncode, 0)

        # Calling with --tex-lines 2-4 populates audit_dir/paper.tex and PROMPT.md cleanly
        ok = subprocess.run(
            [str(self.root / "scripts" / "fr"), "review", "1", "--tex-lines", "2-4", "--dry-run"],
            cwd=self.root, capture_output=True, text=True, check=True,
        )
        meta = json.loads(ok.stdout)
        self.assertEqual(meta["tex_lines"], "2-4")
        self.assertIn("paper.tex", meta["files"])
        self.assertNotIn("pages", meta["files"])

        audit_dir = Path(meta["audit_dir"])
        paper_tex = (audit_dir / "paper.tex").read_text(encoding="utf-8")
        self.assertIn("\\section{Intro}", paper_tex)
        self.assertIn("Line 4 proof", paper_tex)
        self.assertNotIn("Line 1 preamble", paper_tex)
        self.assertNotIn("Line 5 tail", paper_tex)

        prompt_md = (audit_dir / "PROMPT.md").read_text(encoding="utf-8")
        self.assertIn("paper.tex`, lines 2-4", prompt_md)
        self.assertNotIn("pages/*.png", prompt_md)

    def test_05_worker_loop_and_flag_only_sweep(self) -> None:
        # Empty queue -> worker --loop exits cleanly with 0
        w_empty = subprocess.run(
            [str(self.root / "scripts" / "fr"), "worker", "--loop", "--poll-seconds", "0.1"],
            cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertIn("no pending tasks remaining", w_empty.stdout)

        # Add a sweeper task and verify `scripts/fr sweep --dry-run` works without <file>
        subprocess.run(
            [str(self.root / "scripts" / "fr"), "add-task", "--role", "sweeper", "--scope", "cluster", "--file", "DemoLib/Sec1.lean"],
            cwd=self.root, check=True, capture_output=True, text=True,
        )
        sw = subprocess.run(
            [str(self.root / "scripts" / "fr"), "sweep", "--dry-run"],
            cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertIn("Your Task (id=1, role=sweeper", sw.stdout)

        # Worker --loop --dry-run picks task 1 and renders prompt cleanly
        wl = subprocess.run(
            [str(self.root / "scripts" / "fr"), "worker", "--loop", "--dry-run"],
            cwd=self.root, capture_output=True, text=True, check=True,
        )
        self.assertIn("starting task 1", wl.stdout)


if __name__ == "__main__":
    unittest.main()
