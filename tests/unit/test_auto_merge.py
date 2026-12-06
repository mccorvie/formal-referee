"""Unit tests for auto_merge.py staleness barrier, gap_tripwire.py, and next_issue.py."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestAutoMergeAndTripwire(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "crowd"
        subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "init.py"),
                "--dest", str(self.root), "--mode", "crowd",
                "--lib", "DemoLib", "--title", "Crowd Paper",
                "--repo", "alice/demo", "--no-git",
            ],
            check=True, capture_output=True, text=True,
        )
        self.am = load_module("fr_auto_merge", self.root / "scripts" / "crowd" / "auto_merge.py")
        self.gt = load_module("fr_gap_tripwire", self.root / "scripts" / "crowd" / "gap_tripwire.py")
        self.ni = load_module("fr_next_issue", self.root / "scripts" / "crowd" / "next_issue.py")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_main_invalidates_pr_tip_rebuild_barrier(self) -> None:
        pr_files = {"DemoLib/Sec2.lean"}

        # Disjoint plain proof on main does NOT invalidate PR
        disjoint_proof = [("DemoLib/Sec1.lean", "@@ -10,1 +10,1 @@\n-  sorry\n+  exact rfl\n")]
        self.assertIsNone(self.am.main_invalidates_pr(disjoint_proof, pr_files))

        # Overlapping file invalidates PR
        overlap = [("DemoLib/Sec2.lean", "@@ -1,1 +1,1 @@\n-  sorry\n+  trivial\n")]
        self.assertIsNotNone(self.am.main_invalidates_pr(overlap, pr_files))

        # Build / infra file invalidates PR
        infra = [("lakefile.toml", "+maxSynthPendingDepth = 4\n")]
        self.assertIsNotNone(self.am.main_invalidates_pr(infra, pr_files))

        # Definition / import edit in another library file triggers tip-rebuild barrier
        def_edit = [("DemoLib/Defs.lean", "@@ -5,1 +5,1 @@\n+public def Foo := Nat\n")]
        self.assertIn("tip-rebuild barrier", self.am.main_invalidates_pr(def_edit, pr_files) or "")

        imp_edit = [("DemoLib/Sec1.lean", "@@ -2,0 +2,1 @@\n+public import DemoLib.Extra\n")]
        self.assertIn("tip-rebuild barrier", self.am.main_invalidates_pr(imp_edit, pr_files) or "")

    def test_gap_tripwire(self) -> None:
        old = (
            "/-- Paper: Lemma 1.1, p. 2. -/\n"
            "public theorem normal_open : True := by\n"
            "  sorry\n\n"
            "/-- Paper: Claim 1.2, p. 3.\n"
            "Gap: missing continuity assumption.\n"
            "-/\n"
            "public theorem recorded_gap : True := by\n"
            "  sorry\n\n"
            "/-- Paper: Fact 1.3, p. 4.\n"
            "Standard result: standard in literature.\n"
            "-/\n"
            "public theorem std_res : True := by\n"
            "  sorry\n"
        )
        # Proving normal_open or std_res does NOT fire tripwire
        prove_normal = old.replace("public theorem normal_open : True := by\n  sorry",
                                   "public theorem normal_open : True := by\n  trivial")
        self.assertEqual(self.gt.closed_gaps_between_blobs(old, prove_normal), [])

        prove_std = old.replace("public theorem std_res : True := by\n  sorry",
                                "public theorem std_res : True := by\n  trivial")
        self.assertEqual(self.gt.closed_gaps_between_blobs(old, prove_std), [])

        # Closing recorded_gap MUST fire tripwire
        close_gap = old.replace("public theorem recorded_gap : True := by\n  sorry",
                                "public theorem recorded_gap : True := by\n  trivial")
        self.assertEqual(self.gt.closed_gaps_between_blobs(old, close_gap), ["recorded_gap"])

    def test_next_issue_ranking_and_exclusions(self) -> None:
        depths = {"DemoLib.Defs": 0, "DemoLib.Sec1": 1, "DemoLib.Sec2": 2}
        issues = [
            {"number": 10, "title": "Prove sec2_a", "body": "File: DemoLib/Sec2.lean", "labels": [{"name": "proof"}]},
            {"number": 11, "title": "Prove sec1_a", "body": "File: DemoLib/Sec1.lean", "labels": [{"name": "proof"}]},
            {"number": 12, "title": "Claimed", "body": "File: DemoLib/Defs.lean", "labels": [{"name": "proof"}, {"name": "claimed"}]},
            {"number": 13, "title": "Gap", "body": "File: DemoLib/Defs.lean", "labels": [{"name": "proof"}, {"name": "gap"}]},
            {"number": 14, "title": "Std", "body": "File: DemoLib/Defs.lean", "labels": [{"name": "proof"}, {"name": "standard-result"}]},
            {"number": 15, "title": "Has open PR", "body": "File: DemoLib/Defs.lean", "labels": [{"name": "proof"}]},
            {"number": 16, "title": "Prove defs_a", "body": "File: DemoLib/Defs.lean", "labels": [{"name": "proof"}]},
        ]
        open_prs = [{"number": 99, "title": "WIP", "body": "Closes #15"}]
        ranked = self.ni.rank_issues(issues, open_prs, depths)
        self.assertEqual([x["number"] for x in ranked], [16, 11, 10])


if __name__ == "__main__":
    unittest.main()
