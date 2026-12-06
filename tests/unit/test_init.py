"""Unit tests for init.py scaffolding across local, local --wall, and crowd modes."""
from __future__ import annotations

import json
import py_compile
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INIT_PY = REPO_ROOT / "init.py"
PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")


def scaffold(dest: Path, mode: str, lib: str = "DemoLib", title: str = "Doe, Sample Paper",
             repo: str = "", wall: bool = False, extra: list[str] | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [
        sys.executable, str(INIT_PY),
        "--dest", str(dest),
        "--mode", mode,
        "--lib", lib,
        "--title", title,
    ]
    if repo:
        cmd.extend(["--repo", repo])
    if wall:
        cmd.append("--wall")
    if extra:
        cmd.extend(extra)
    return subprocess.run(cmd, capture_output=True, text=True)


class TestScaffolder(unittest.TestCase):
    def _assert_tree_valid(self, root: Path) -> None:
        py_files: list[Path] = []
        sh_files: list[Path] = []
        for path in sorted(root.rglob("*")):
            if ".git" in path.parts or ".formalizer" in path.parts or not path.is_file():
                continue
            raw = path.read_bytes()
            if b"\x00" not in raw:
                text = raw.decode("utf-8")
                leftovers = PLACEHOLDER_RE.findall(text)
                self.assertEqual(leftovers, [], f"Leftover placeholder(s) in {path}: {leftovers}")
                # User terminology check: never ship `Classical input:` instead of `Standard result:`
                self.assertNotIn("Classical input:", text, f"Deprecated term in {path}")
            if path.suffix == ".py":
                py_files.append(path)
            elif path.suffix == ".sh" or path.name == "fr":
                sh_files.append(path)
            elif path.suffix == ".toml":
                tomllib.loads(path.read_text(encoding="utf-8"))
            elif path.suffix == ".json":
                json.loads(path.read_text(encoding="utf-8"))

        self.assertGreater(len(py_files), 10)
        self.assertGreater(len(sh_files), 3)
        for pf in py_files:
            py_compile.compile(str(pf), doraise=True)
        for sf in sh_files:
            r = subprocess.run(["bash", "-n", str(sf)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"bash -n failed on {sf}: {r.stderr}")

    def test_dry_run_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "dry"
            res = scaffold(dest, "local", extra=["--dry-run"])
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(dest.exists())
            self.assertIn("dry-run ok:", res.stdout)

    def test_local_scaffold_and_wall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "loc"
            res = scaffold(dest, "local", wall=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self._assert_tree_valid(dest)

            self.assertTrue((dest / "DemoLib.lean").is_file())
            self.assertTrue((dest / ".formalizer" / "state.db").is_file())
            self.assertTrue((dest / "scripts" / "fr").is_file())
            self.assertTrue((dest / "scripts" / "local" / "integrate.py").is_file())
            self.assertTrue((dest / ".git" / "hooks" / "pre-push").is_file())
            self.assertFalse((dest / "scripts" / "crowd").exists())
            self.assertFalse((dest / ".github" / "workflows").exists())

            cfg = tomllib.loads((dest / "config" / "project.toml").read_text(encoding="utf-8"))
            self.assertEqual(cfg["project"]["mode"], "local")
            self.assertTrue(cfg["project"]["wall"])
            self.assertEqual(cfg["project"]["lib_name"], "DemoLib")

    def test_crowd_scaffold(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "crowd"
            # Crowd requires --repo
            bad = scaffold(dest, "crowd")
            self.assertNotEqual(bad.returncode, 0)

            res = scaffold(dest, "crowd", repo="alice/demo-formal")
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self._assert_tree_valid(dest)

            self.assertTrue((dest / "COORDINATION.md").is_file())
            self.assertTrue((dest / "docs" / "SCALING_BEYOND_TIER1.md").is_file())
            self.assertTrue((dest / "scripts" / "crowd" / "verdict.py").is_file())
            self.assertTrue((dest / "scripts" / "crowd" / "next_issue.py").is_file())
            for wf in ("pr_check.yml", "auto_merge.yml", "main_state.yml", "claims.yml", "full_build.yml", "ci_selftest.yml"):
                self.assertTrue((dest / ".github" / "workflows" / wf).is_file(), f"missing workflow {wf}")
            self.assertFalse((dest / "scripts" / "local").exists())
            self.assertFalse((dest / ".formalizer" / "state.db").exists())

            pr_wf = (dest / ".github" / "workflows" / "pr_check.yml").read_text(encoding="utf-8")
            self.assertIn("'DemoLib/**'", pr_wf)
            self.assertIn("${{ github.repository }}", pr_wf)


if __name__ == "__main__":
    unittest.main()
