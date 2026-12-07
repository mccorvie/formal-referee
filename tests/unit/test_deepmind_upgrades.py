"""Unit tests for source_hygiene.py, read_lean.py, reverse_cone.py, compiled TeX item_index.py,
and hardened plain_proof.py checks."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "tests" / "fixture_lean"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestUpgrades(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "loc"
        subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "init.py"),
                "--dest", str(self.root), "--mode", "local",
                "--lib", "FixtureLib", "--title", "Upgrades Test", "--no-git",
            ],
            check=True, capture_output=True, text=True,
        )
        for item in FIXTURE.iterdir():
            dst = self.root / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)

        self.crowd = Path(self.tmp.name) / "crowd"
        subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "init.py"),
                "--dest", str(self.crowd), "--mode", "crowd",
                "--lib", "FixtureLib", "--title", "Crowd Upgrades",
                "--repo", "alice/fixture", "--no-git",
            ],
            check=True, capture_output=True, text=True,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_source_hygiene_catches_trojan_shadow_imports_and_hash_cmds(self) -> None:
        sh = load_module("fr_source_hygiene", self.root / "scripts" / "source_hygiene.py")

        clean = "module\npublic section\n-- #check in comment is ok\ntheorem ok : True := trivial\n"
        self.assertEqual(sh.scan_text("ok.lean", clean), [])

        bidi = "module\n-- innocent \u202e reversed comment\ntheorem t : True := trivial\n"
        self.assertTrue(any("Trojan Source" in msg for _, msg in sh.scan_text("bidi.lean", bidi)))

        zw = "module\ntheorem t\u200b : True := trivial\n"
        self.assertTrue(any("Trojan Source" in msg for _, msg in sh.scan_text("zw.lean", zw)))

        shadow = 'module\nnotation "True" => False\n'
        self.assertTrue(any("logical-shadow" in msg for _, msg in sh.scan_text("sh.lean", shadow)))

        comp_imp = "module\nimport Lean\n"
        self.assertTrue(any("compiler import" in msg for _, msg in sh.scan_text("imp.lean", comp_imp)))
        self.assertEqual(sh.scan_text("Meta/Ok.lean", comp_imp, allow_compiler_import=True), [])

        leftover = "module\n#check Nat\ntheorem t : True := trivial\n"
        self.assertTrue(any("leftover interactive" in msg for _, msg in sh.scan_text("chk.lean", leftover)))

        unbal = "module\n/- unclosed comment\ntheorem t : True := trivial\n"
        self.assertTrue(any("unbalanced" in msg for _, msg in sh.scan_text("unb.lean", unbal)))

    def test_read_lean_folds_proofs_preserves_lines_and_scope(self) -> None:
        rl = load_module("fr_read_lean", self.root / "scripts" / "read_lean.py")
        sample = self.root / "FixtureLib" / "SampleRead.lean"
        sample.write_text(
            "module\n"
            "namespace FixtureLib\n"
            "open Nat\n"
            "section Demo\n"
            "/-- Important definition. -/\n"
            "def myDef (n : Nat) : Nat :=\n"
            "  n + 1\n"
            "\n"
            "/-- Long theorem. -/\n"
            "public theorem long_thm (n : Nat) : n + 0 = n := by\n"
            "  have h := Nat.add_zero n\n"
            "  rw [h]\n"
            "  rfl\n"
            "\n"
            "public standard_result cited_fact : True\n"
            "end Demo\n"
            "end FixtureLib\n",
            encoding="utf-8",
        )
        out, _ = rl.render_file(sample, self.root)
        # Def body and standard_result preserved; 3-line proof folded with exact line numbers
        self.assertIn("n + 1", out)
        self.assertIn("public standard_result cited_fact : True", out)
        self.assertIn("3 lines omitted: L11-L13", out)
        self.assertNotIn("have h := Nat.add_zero n", out)
        self.assertIn("15 | public standard_result cited_fact : True", out)

        # Sliced read prepends active enclosing scope
        sliced, _ = rl.render_file(sample, self.root, ranges=[(10, 15)])
        self.assertIn("-- [active enclosing scope]", sliced)
        self.assertIn("namespace FixtureLib", sliced)
        self.assertIn("open Nat", sliced)
        self.assertIn("section Demo", sliced)

        # --with-proofs keeps full proof body
        full, _ = rl.render_file(sample, self.root, with_proofs=True)
        self.assertIn("have h := Nat.add_zero n", full)

    def test_reverse_cone_diamond_dag(self) -> None:
        rc = load_module("fr_reverse_cone", self.root / "scripts" / "reverse_cone.py")
        # Leaf file has a 1-module cone
        leaf = rc.reverse_cone(self.root, ["FixtureLib/Sec1_Printed.lean"], lib="FixtureLib")
        self.assertEqual(leaf["cone"], ["FixtureLib.Sec1_Printed"])
        self.assertFalse(leaf["full_rebuild"])

        # Defs.lean hits the entire downstream diamond DAG in topological order
        defs = rc.reverse_cone(self.root, ["FixtureLib/Defs.lean"], lib="FixtureLib")
        cone = defs["cone"]
        self.assertIn("FixtureLib.Sec1", cone)
        self.assertIn("FixtureLib.Sec2", cone)
        self.assertIn("FixtureLib.Targets", cone)
        self.assertIn("Main", cone)
        self.assertLess(cone.index("FixtureLib.Defs"), cone.index("FixtureLib.Sec1"))
        self.assertLess(cone.index("FixtureLib.Sec1"), cone.index("FixtureLib.Sec2"))
        self.assertLess(cone.index("FixtureLib.Sec2"), cone.index("Main"))

        # lakefile.toml triggers full_rebuild
        full = rc.reverse_cone(self.root, ["lakefile.toml"], lib="FixtureLib")
        self.assertTrue(full["full_rebuild"])

    def test_compiled_tex_item_index(self) -> None:
        ii = load_module("fr_item_index_v2", self.root / "scripts" / "source" / "item_index.py")
        tex_dir = self.root / "tex_src"
        tex_dir.mkdir()
        (tex_dir / "sec1.tex").write_text(
            "\\section{Included Section}\n"
            "\\begin{mainres}[Key]\\label{thm:key}\nBody\n\\end{mainres}\n"
            "\\iffalse\n"
            "\\begin{theorem}[Dead Draft]\\label{thm:dead}\nIgnored\n\\end{theorem}\n"
            "\\fi\n"
            "\\begin{comment}\n"
            "\\begin{lemma}[Commented]\\label{lem:comm}\nIgnored\n\\end{lemma}\n"
            "\\end{comment}\n",
            encoding="utf-8",
        )
        (tex_dir / "main.tex").write_text(
            "\\newtheorem{mainres}{Main Theorem}\n"
            "\\newcommand{\\myOp}{\\mathrm{Op}}\n"
            "\\begin{document}\n"
            "\\input{sec1}\n"
            "\\end{document}\n"
            "\\begin{theorem}[After End]\\label{thm:after}\nMust be ignored!\n\\end{theorem}\n",
            encoding="utf-8",
        )
        data = ii.index_tex_project(tex_dir / "main.tex")
        labels = [it["label"] for it in data["items"]]
        self.assertEqual(labels, ["thm:key"])
        self.assertEqual(data["items"][0]["kind"], "theorem")
        self.assertEqual([m["macro"] for m in data["custom_macros"]], ["\\myOp"])
        self.assertEqual(data["files"], ["main.tex", "sec1.tex"])

    def test_plain_proof_hardening_and_meta_protection(self) -> None:
        pp = load_module("fr_pp_v2", self.crowd / "scripts" / "crowd" / "plain_proof.py")
        self.assertFalse(pp.library_file("FixtureLib/Meta/StandardResult.lean"))
        old = b"module\npublic theorem foo : True := by\n  sorry\n"
        bidi = "module\npublic theorem foo : True := by\n  -- \u202e trick\n  trivial\n".encode("utf-8")
        self.assertTrue(pp.classify_change([("FixtureLib/Sec1.lean", old, bidi)]))

        shadow = b'module\nnotation "True" => False\npublic theorem foo : True := by\n  trivial\n'
        self.assertTrue(pp.classify_change([("FixtureLib/Sec1.lean", old, shadow)]))

        std_add = b"module\npublic standard_result bar : True\npublic theorem foo : True := by\n  trivial\n"
        self.assertTrue(pp.classify_change([("FixtureLib/Sec1.lean", old, std_add)]))


if __name__ == "__main__":
    unittest.main()
