"""Unit tests for static analysis, errata, attribution, build profile, and source tools."""
from __future__ import annotations

import importlib.util
import json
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


class TestStaticTools(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "proj"
        subprocess.run(
            [
                sys.executable, str(REPO_ROOT / "init.py"),
                "--dest", str(self.root), "--mode", "local",
                "--lib", "DemoLib", "--title", "Static Test Paper", "--no-git",
            ],
            check=True, capture_output=True, text=True,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_coercion_scan(self) -> None:
        cs = load_module("fr_coercion_scan", self.root / "scripts" / "coercion_scan.py")
        bad_single = "theorem t : (⨆ i, p i : Set E) = s := rfl\n"
        self.assertEqual(len(cs.scan_text("a.lean", bad_single)), 1)

        bad_multi = "theorem t : (\n  p ⊔ q\n  : Set E) = s := rfl\n"
        self.assertEqual(len(cs.scan_text("b.lean", bad_multi)), 1)

        bad_notation = (
            'notation3 "mySup" i ", " f => ⨆ i, f\n'
            "theorem t : (mySup i, p i : Set E) = s := rfl\n"
        )
        self.assertEqual(len(cs.scan_text("c.lean", bad_notation)), 1)

        good = "theorem t : ((⨆ i, p i : Submodule ℂ E) : Set E) = s := rfl\n"
        self.assertEqual(cs.scan_text("d.lean", good), [])

    def test_prop_var_lint(self) -> None:
        pvl = load_module("fr_prop_var_lint", self.root / "scripts" / "prop_var_lint.py")
        f = self.root / "DemoLib" / "Sample.lean"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            "variable (α : Type*)\n"
            "variable (h : x = 0)\n"
            "variable (hCont : Continuous f)\n"
            "variable (hOk : x = 0) -- lint:allow-prop-var\n",
            encoding="utf-8",
        )
        hits = pvl.scan_file(f)
        self.assertEqual([ln for ln, _ in hits], [2, 3])

    def test_statements_view(self) -> None:
        sv = load_module("fr_stmt_view", self.root / "scripts" / "statements_view.py")
        sample = (
            "module\n"
            "private lemma secret : True := by trivial\n"
            "/-- Paper: Thm 1, p. 1. -/\n"
            "public theorem main_one (n : Nat) : let m := n; m = n := by\n"
            "  rfl\n"
            "/-- Paper: Thm 2, p. 2. -/\n"
            "public theorem main_two : True := by\n"
            "  sorry\n"
        )
        view = sv.render_view("DemoLib/Sec1.lean", sample)
        self.assertNotIn("secret", view)
        self.assertIn("let m := n; m = n", view)
        self.assertIn("-- proved", view)
        self.assertIn("-- PROOF OPEN (sorry)", view)

    def test_errata_and_attribution_render(self) -> None:
        er = load_module("fr_errata", self.root / "scripts" / "errata_render.py")
        ar = load_module("fr_attrib", self.root / "scripts" / "attribution_render.py")

        # Write Lean file with Deviation: E1
        lean_f = self.root / "DemoLib" / "Sec1.lean"
        lean_f.parent.mkdir(parents=True, exist_ok=True)
        lean_f.write_text("/-- Paper: Thm 1, p. 2.\nDeviation: E1 added positivity hypothesis.\n-/\npublic theorem t1 : True := trivial\n", encoding="utf-8")

        entries_dir = self.root / "errata" / "entries"
        entries_dir.mkdir(parents=True, exist_ok=True)
        (entries_dir / "E1.json").write_text(
            json.dumps({
                "id": "E1", "chapter": "Ch1", "item": "Theorem 1.1", "page": 2,
                "kind": "imprecise", "summary": "Missing positivity", "evidence": "Counterexample at 0",
                "checked_by": ["codex", "agy"], "settlement_wording": "Assume x > 0.",
                "lean_names": ["DemoLib.t1"],
            }),
            encoding="utf-8",
        )
        deps_path = self.root / "deps.jsonl"
        deps_path.write_text(json.dumps({"n": "DemoLib.t1", "s": False}) + "\n", encoding="utf-8")

        self.assertEqual(er.main(["--root", str(self.root), "--deps-json", str(deps_path), "--apply"]), 0)
        self.assertIn("`proved`", (self.root / "ERRATA.md").read_text(encoding="utf-8"))
        self.assertEqual(er.main(["--root", str(self.root), "--deps-json", str(deps_path), "--check"]), 0)

        # Adding an uncited Deviation fails --check
        lean_f.write_text(lean_f.read_text(encoding="utf-8") + "/-- Deviation: forgot ID -/\n", encoding="utf-8")
        self.assertEqual(er.main(["--root", str(self.root), "--deps-json", str(deps_path), "--check"]), 1)

        # Attribution render
        attr_dir = self.root / "attribution" / "entries"
        attr_dir.mkdir(parents=True, exist_ok=True)
        (attr_dir / "A1.json").write_text(
            json.dumps({
                "id": "A1", "source_project": "example/lib", "commit": "abcdef1234567890",
                "license": "Apache-2.0", "target_path": "DemoLib/External/Foo.lean",
                "declarations": ["foo_thm"], "notes": "Adapted helper",
            }),
            encoding="utf-8",
        )
        self.assertEqual(ar.main(["--root", str(self.root), "--apply"]), 0)
        self.assertEqual(ar.main(["--root", str(self.root), "--check"]), 0)

    def test_build_profile_critical_path(self) -> None:
        bp = load_module("fr_bp", self.root / "scripts" / "build_profile.py")
        d = self.root / "DemoLib"
        d.mkdir(parents=True, exist_ok=True)
        (d / "A.lean").write_text("module\n", encoding="utf-8")
        (d / "B.lean").write_text("module\npublic import DemoLib.A\n", encoding="utf-8")
        (d / "C.lean").write_text("module\npublic import DemoLib.A\n", encoding="utf-8")
        (d / "D.lean").write_text("module\npublic import DemoLib.B\npublic import DemoLib.C\n", encoding="utf-8")
        log = (
            "✔ [1/4] Built DemoLib.A (2.0s)\n"
            "✔ [2/4] Built DemoLib.B (1m 5.0s)\n"
            "✔ [3/4] Built DemoLib.C (500ms)\n"
            "✔ [4/4] Built DemoLib.D (3.0s)\n"
        )
        graph = bp.build_import_graph(self.root, "DemoLib")
        times = bp.parse_build_times(log)
        total, chain = bp.critical_path(graph, times)
        self.assertAlmostEqual(total, 70.0)
        self.assertEqual([m for m, _ in chain], ["DemoLib.A", "DemoLib.B", "DemoLib.D"])

    def test_source_item_index_and_renumber(self) -> None:
        ii = load_module("fr_item_index", self.root / "scripts" / "source" / "item_index.py")
        rn = load_module("fr_renumber", self.root / "scripts" / "source" / "renumber.py")

        tex = (
            "\\section{Setup}\n"
            "Throughout this section we fix a compact space $X$.\n"
            "\\begin{definition}[Base]\\label{def:base}\nBody\n\\end{definition}\n"
            "\\section{Main}\n"
            "\\begin{theorem}[Main]\\label{thm:main}\nBy \\ref{def:base}.\n\\end{theorem}\n"
        )
        idx = ii.index_tex(tex)
        self.assertEqual(len(idx["sections"]), 2)
        self.assertEqual(len(idx["items"]), 2)
        self.assertEqual(len(idx["standing_candidates"]), 1)
        self.assertEqual(idx["section_dependencies"]["section:Main"], ["section:Setup"])

        mapping = {"1.1": ("2.3", "14")}
        src = "/-- Paper: Lemma 1.1, p. 2. -/\n/-- Paper: Lemma 9.9, p. 99. -/\n"
        updated, n, unresolved = rn.renumber_text(src, mapping)
        self.assertEqual(n, 1)
        self.assertIn("Paper: Lemma 2.3, p. 14.", updated)
        self.assertEqual(unresolved, ["9.9"])


if __name__ == "__main__":
    unittest.main()
