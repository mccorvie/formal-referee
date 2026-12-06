"""Unit tests for plain_proof.py command-keyword lexer and guardrails."""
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


class TestPlainProof(unittest.TestCase):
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
        self.pp = load_module("fr_plain_proof", self.root / "scripts" / "crowd" / "plain_proof.py")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_clean_proof_with_private_helper_passes(self) -> None:
        old = (
            "module\n"
            "public import DemoLib.Defs\n"
            "namespace DemoLib\n"
            "/-- Paper: Lemma 1, p. 1. -/\n"
            "public theorem foo (n : Nat) : n + 0 = n := by\n"
            "  sorry\n"
            "end DemoLib\n"
        ).encode()
        new = (
            "module\n"
            "public import DemoLib.Defs\n"
            "namespace DemoLib\n"
            "private lemma foo_aux (n : Nat) : n + 0 = n := by\n"
            "  exact Nat.add_zero n\n"
            "/-- Paper: Lemma 1, p. 1. -/\n"
            "public theorem foo (n : Nat) : n + 0 = n := by\n"
            "  exact foo_aux n\n"
            "end DemoLib\n"
        ).encode()
        self.assertEqual(self.pp.classify_change([("DemoLib/Sec1.lean", old, new)]), [])

    def test_rejects_set_option_and_build_killers(self) -> None:
        old = b"module\npublic theorem foo : True := by\n  sorry\n"
        for snippet in (
            b"module\nset_option maxHeartbeats 400000\npublic theorem foo : True := by\n  trivial\n",
            b"module\npublic theorem foo : True := by\n  #count_heartbeats!\n  trivial\n",
            b"module\npublic theorem foo : True := by\n  native_decide\n",
            b"module\n#eval 1 + 1\npublic theorem foo : True := by\n  trivial\n",
            b"module\nprivate lemma helper : True := by\n  sorry\npublic theorem foo : True := by\n  exact helper\n",
            b"module\npublic theorem foo : True := by\n  admit\n",
            b"module\nset_option doc.verso true\npublic theorem foo : True := by\n  trivial\n",
        ):
            reasons = self.pp.classify_change([("DemoLib/Sec1.lean", old, snippet)])
            self.assertTrue(reasons, f"Expected hold/rejection for:\n{snippet.decode()}")

    def test_rejects_new_public_decl_and_def_edits(self) -> None:
        old = b"module\ndef base : Nat := 0\npublic theorem foo (n : Nat) : n = n := by\n  sorry\n"
        edited_def = b"module\ndef base : Nat := 1\npublic theorem foo (n : Nat) : n = n := by\n  rfl\n"
        self.assertTrue(self.pp.classify_change([("DemoLib/Sec1.lean", old, edited_def)]))

        added_def = (
            b"module\ndef base : Nat := 0\ndef sneaky : Nat := 1\npublic theorem foo (n : Nat) : n = n := by\n  rfl\n"
        )
        self.assertTrue(self.pp.classify_change([("DemoLib/Sec1.lean", old, added_def)]))

        added_pub_thm = (
            b"module\ndef base : Nat := 0\npublic theorem split_lemma : True := by trivial\n"
            b"public theorem foo (n : Nat) : n = n := by\n  rfl\n"
        )
        self.assertTrue(self.pp.classify_change([("DemoLib/Sec1.lean", old, added_pub_thm)]))

    def test_nested_comments_and_library_paths(self) -> None:
        old = (
            "module\n"
            "/- outer /- nested comment with theorem fake := sorry -/ still comment -/\n"
            "public theorem foo : True := by\n"
            "  sorry\n"
        ).encode()
        new = (
            "module\n"
            "/- outer /- nested comment with theorem fake := sorry -/ still comment -/\n"
            "public theorem foo : True := by\n"
            "  -- plain explanation comment\n"
            "  trivial\n"
        ).encode()
        self.assertEqual(self.pp.classify_change([("DemoLib/Sec1.lean", old, new)]), [])
        # Conservatively holds even comment lines introducing the word `sorry`
        new_comment_sorry = new.replace(b"-- plain explanation comment", b"-- still sorry here")
        self.assertTrue(self.pp.classify_change([("DemoLib/Sec1.lean", old, new_comment_sorry)]))

        self.assertTrue(self.pp.library_file("DemoLib/Sec1.lean"))
        self.assertTrue(self.pp.library_file("DemoLib/Ch01/Sec1.lean"))
        self.assertFalse(self.pp.library_file("DemoLib/External/Vendor.lean"))
        self.assertFalse(self.pp.library_file("README.md"))
        self.assertFalse(self.pp.library_file("scripts/crowd/verdict.py"))


if __name__ == "__main__":
    unittest.main()
