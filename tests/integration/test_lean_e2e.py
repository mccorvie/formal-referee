"""Tier-2 real Lean 4 (v4.36.0) end-to-end integration test suite.

Exercises all 8 Lean checkers plus BOTH `local` (runner.py + integrate.py + sync.py + checks.py)
and `crowd` (verdict.py + claim.sh) backends against 14 scripted candidate scenarios on the
zero-Mathlib `tests/fixture_lean/` diamond-DAG project.

Run with Lean on PATH:
    PATH="$HOME/.elan/bin:$PATH" python3 -m unittest tests/integration/test_lean_e2e.py -v
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "tests" / "fixture_lean"


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, check: bool = False) -> subprocess.CompletedProcess[str]:
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"Command failed ({r.returncode}): {' '.join(cmd)}\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
    return r


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run(
        ["git", "-c", "core.fsmonitor=false", "-c", "user.name=test", "-c", "user.email=test@local", *args],
        cwd=cwd,
        check=check,
    )


def copy_fixture_into(dest: Path) -> None:
    for item in FIXTURE.iterdir():
        target = dest / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def scaffold_fixture_repo(dest: Path, mode: str, wall: bool = False) -> None:
    cmd = [
        sys.executable, str(REPO_ROOT / "init.py"),
        "--dest", str(dest),
        "--mode", mode,
        "--lib", "FixtureLib",
        "--title", "Fixture, Diamond DAG Test",
        "--lean-version", "v4.36.0",
    ]
    if mode == "crowd":
        cmd.extend(["--repo", "test/fixture-lib"])
    if wall:
        cmd.append("--wall")
    run(cmd, cwd=REPO_ROOT, check=True)
    copy_fixture_into(dest)
    # Remove any placeholder target files if needed and commit initial main
    git(dest, "add", "-A")
    git(dest, "commit", "-q", "-m", "Initial FixtureLib diamond DAG")


def ensure_elan_on_path() -> None:
    if shutil.which("lake") and shutil.which("lean"):
        return
    elan_bin = Path.home() / ".elan" / "bin"
    if (elan_bin / "lake").is_file():
        os.environ["PATH"] = f"{elan_bin}:{os.environ.get('PATH', '')}"


class TestLeanE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ensure_elan_on_path()
        if not shutil.which("lake") or not shutil.which("lean"):
            raise unittest.SkipTest("Lean / Lake toolchain not available on PATH")

        cls.tmp = tempfile.TemporaryDirectory(prefix="fr-e2e-")
        cls.tmp_path = Path(cls.tmp.name)

        # Build one shared master copy of FixtureLib so clones start warm with `.lake/build`
        cls.crowd_master = cls.tmp_path / "crowd_master"
        scaffold_fixture_repo(cls.crowd_master, "crowd")
        run(["lake", "build", "FixtureLib", "Challenge", "Main"], cwd=cls.crowd_master, check=True)
        # Commit generated lake-manifest.json on main (standard Lean practice)
        if git(cls.crowd_master, "status", "--porcelain").stdout.strip():
            git(cls.crowd_master, "add", "lake-manifest.json")
            git(cls.crowd_master, "commit", "-q", "-m", "Commit lake-manifest.json")
        cls.crowd_base_sha = git(cls.crowd_master, "rev-parse", "HEAD").stdout.strip()
        cls.crowd_base_sigs = run([str(cls.crowd_master / "scripts" / "signatures.sh"), "--all"], cwd=cls.crowd_master, check=True).stdout

        cls.local_master = cls.tmp_path / "local_master"
        scaffold_fixture_repo(cls.local_master, "local")
        run(["cp", "-a", "--reflink=auto", str(cls.crowd_master / ".lake"), str(cls.local_master / ".lake")], cwd=cls.tmp_path, check=True)
        shutil.copy2(cls.crowd_master / "lake-manifest.json", cls.local_master / "lake-manifest.json")
        git(cls.local_master, "add", "lake-manifest.json")
        git(cls.local_master, "commit", "-q", "-m", "Commit lake-manifest.json")
        # Ensure local seed + sync works from built main
        run([sys.executable, "scripts/local/sync.py", "--no-build"], cwd=cls.local_master, check=True)

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "tmp"):
            cls.tmp.cleanup()

    def _clone_crowd(self, name: str) -> Path:
        dst = self.tmp_path / f"crowd_{name}"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(self.crowd_master, dst, symlinks=True)
        return dst

    def _clone_local(self, name: str) -> Path:
        dst = self.tmp_path / f"local_{name}"
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(self.local_master, dst, symlinks=True)
        return dst

    def _run_verdict(self, repo: Path, head_sha: str, use_sandbox: bool = False) -> tuple[int, dict]:
        out_dir = repo / ".agent" / "verdict"
        sig_file = repo / ".agent" / "base_sigs.txt"
        sig_file.parent.mkdir(parents=True, exist_ok=True)
        sig_file.write_text(self.crowd_base_sigs, encoding="utf-8")
        cmd = [
            sys.executable, str(repo / "scripts" / "crowd" / "verdict.py"),
            "--work", str(repo),
            "--base", self.crowd_base_sha,
            "--head", head_sha,
            "--out", str(out_dir),
            "--base-signatures", str(sig_file),
        ]
        if not use_sandbox:
            cmd.append("--no-sandbox")
        r = run(cmd, cwd=repo)
        verdict_json = json.loads((out_dir / "verdict.json").read_text(encoding="utf-8"))
        return r.returncode, verdict_json

    def _make_crowd_branch(self, repo: Path, branch: str, edit_fn) -> str:
        git(repo, "checkout", "-q", "-b", branch, self.crowd_base_sha)
        edit_fn(repo)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"Candidate: {branch}")
        head = git(repo, "rev-parse", "HEAD").stdout.strip()
        git(repo, "checkout", "-q", "main")
        return head

    def _create_and_setup_local_task(
        self, repo: Path, target_file: str, decls: list[str], restate: bool = False, helper_prefix: str = ""
    ) -> tuple[int, Path]:
        sys.path.insert(0, str(repo / "scripts" / "local"))
        try:
            if "db" in sys.modules:
                del sys.modules["db"]
            import db as local_db
            conn = local_db.connect(repo)
            try:
                tid = local_db.create_task(
                    conn, role="prover", scope_type="decl", target_file=target_file,
                    target_decls=decls, import_depth=2, restate=restate, helper_prefix=helper_prefix,
                )
            finally:
                conn.close()
        finally:
            sys.path.remove(str(repo / "scripts" / "local"))

        run([sys.executable, "scripts/local/runner.py", str(tid), "--setup", "--no-build-seed"], cwd=repo, check=True)
        wt = repo.parent / f"{repo.name}-wt" / f"prover-{tid}"
        self.assertTrue(wt.is_dir())
        return tid, wt

    # ------------------------------------------------------------------
    # Baseline: compile and verify ALL 9 Lean governance checkers on FixtureLib
    # ------------------------------------------------------------------
    def test_00_all_nine_lean_checkers(self) -> None:
        r = self.crowd_master
        mods = [
            "FixtureLib.Defs", "FixtureLib.Sec1_Imports", "FixtureLib.Sec1",
            "FixtureLib.Sec1_Printed", "FixtureLib.Sec2", "FixtureLib.Targets",
        ]
        # 1. Signatures.lean
        sig = run(["lake", "env", "lean", "--run", "scripts/lean/Signatures.lean", "--all", *mods], cwd=r, check=True)
        self.assertIn("theorem FixtureLib.sec1_comm ", sig.stdout)
        # 2. AbbrevSizes.lean
        run(["lake", "env", "lean", "--run", "scripts/lean/AbbrevSizes.lean", "--min", "10", *mods], cwd=r, check=True)
        # 3. CheckImportAll.lean
        run(["lean", "--run", "scripts/lean/CheckImportAll.lean", "--lib", "FixtureLib", self.crowd_base_sha, self.crowd_base_sha], cwd=r, check=True)
        # 4. ModuleSystem.lean
        ms = run(["lake", "env", "lean", "--run", "scripts/lean/ModuleSystem.lean", "--lib", "FixtureLib"], cwd=r, check=True)
        self.assertIn("opt into the module system", ms.stdout)
        # 5. Axioms.lean (verifies kernel-backed `standard_result` separately from `sorryAx`)
        ax = run(["lake", "env", "lean", "--run", "scripts/lean/Axioms.lean", "--lib", "FixtureLib", "--allow-sorry"], cwd=r, check=True)
        self.assertIn("all within allowlist", ax.stdout)
        self.assertIn('standard-results-used: ["FixtureLib.sec1_standard_result"]', ax.stdout)
        # 6. KernelCheck.lean
        kc = run(["lake", "env", "lean", "--run", "scripts/lean/KernelCheck.lean", "--lib", "FixtureLib"], cwd=r, check=True)
        self.assertIn("all clean", kc.stdout)
        # 7. Deps.lean
        dp = run(["lake", "env", "lean", "--run", "scripts/lean/Deps.lean", *mods], cwd=r, check=True)
        self.assertIn('"FixtureLib.sec1_comm"', dp.stdout)
        # 8. InstanceAudit.lean
        run(["lake", "env", "lean", "--run", "scripts/lean/InstanceAudit.lean", *mods], cwd=r, check=True)
        # 9. CommandKeywords.lean
        kw = run(["lake", "env", "lean", "--run", "scripts/lean/CommandKeywords.lean", *mods], cwd=r, check=True)
        self.assertIn("command theorem", kw.stdout)
        self.assertIn("command def", kw.stdout)

    # ------------------------------------------------------------------
    # Scenario 1: Clean plain proof -> crowd `merge`, local lands & increments outright count
    # ------------------------------------------------------------------
    def test_01_clean_plain_proof_crowd_and_local(self) -> None:
        def prove_comm(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            old = "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n  sorry"
            new = "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n  exact Nat.add_comm a.val b.val"
            self.assertIn(old, txt)
            p.write_text(txt.replace(old, new, 1), encoding="utf-8")

        # Crowd mode
        crepo = self._clone_crowd("s01")
        head = self._make_crowd_branch(crepo, "pr-clean", prove_comm)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 0, v)
        self.assertEqual(v["verdict"], "merge", v)

        # Local mode: before proving, sec2_diamond has transitive sorry (depends on sec1_comm)
        lrepo = self._clone_local("s01")
        before = json.loads(run([sys.executable, "scripts/local/db.py", "status"], cwd=lrepo, check=True).stdout)
        tid, wt = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_comm"])
        prove_comm(wt)
        run([sys.executable, "scripts/local/runner.py", str(tid), "--handin"], cwd=lrepo, check=True)
        integ = run([sys.executable, "scripts/local/integrate.py", "--apply"], cwd=lrepo, check=True)
        self.assertIn('"status": "landed"', integ.stdout)

        after = json.loads(run([sys.executable, "scripts/local/db.py", "status"], cwd=lrepo, check=True).stdout)
        self.assertGreater(after["theorems_proved"], before["theorems_proved"])
        # Proving sec1_comm makes sec1_comm, sec2_diamond, AND main_target_from_lib proved outright!
        self.assertGreaterEqual(after["theorems_proved_outright"], before["theorems_proved_outright"] + 3)

        # Verify integrate.py wrote .agent/logs/last-build.log & batch-1-build.log and build_profile.py parses it
        last_log = lrepo / ".agent" / "logs" / "last-build.log"
        batch_log = lrepo / ".agent" / "logs" / "batch-1-build.log"
        self.assertTrue(last_log.is_file(), "integrate.py must write .agent/logs/last-build.log")
        self.assertTrue(batch_log.is_file(), "integrate.py must write .agent/logs/batch-<id>-build.log")
        bp = run([sys.executable, "scripts/build_profile.py", "--root", ".", "--log", str(last_log)], cwd=lrepo, check=True)
        self.assertIn("Critical path:", bp.stdout)

        # Verify checks.py and progress dashboard render cleanly
        chk = run([sys.executable, "scripts/checks.py", "--work", "."], cwd=lrepo, check=True)
        self.assertIn("proved outright", chk.stdout)
        run([sys.executable, "scripts/progress/build.py", "--out", str(lrepo / ".agent" / "progress.html")], cwd=lrepo, check=True)
        self.assertTrue((lrepo / ".agent" / "progress.html").is_file())

    # ------------------------------------------------------------------
    # Scenario 2: Sneaky statement edit -> rejected by Signatures.lean
    # ------------------------------------------------------------------
    def test_02_sneaky_statement_edit_rejected(self) -> None:
        def mutate_stmt(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            old = (
                "public theorem sec1_assoc (a b c : Weight) :\n"
                "    (WeightSum (WeightSum a b) c).val = (WeightSum a (WeightSum b c)).val := by\n"
                "  sorry"
            )
            new = "public theorem sec1_assoc (a b c : Weight) : True := by\n  trivial"
            p.write_text(txt.replace(old, new, 1), encoding="utf-8")

        crepo = self._clone_crowd("s02")
        head = self._make_crowd_branch(crepo, "pr-sneaky", mutate_stmt)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 1, v)
        self.assertEqual(v["verdict"], "fail", v)
        self.assertTrue(any("changes existing statements" in r for r in v["reasons"]), v)

        lrepo = self._clone_local("s02")
        tid, wt = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_assoc"])
        mutate_stmt(wt)
        hand = run([sys.executable, "scripts/local/runner.py", str(tid), "--handin"], cwd=lrepo)
        self.assertNotEqual(hand.returncode, 0)
        self.assertIn("statement or definition changed", hand.stdout + hand.stderr)

    # ------------------------------------------------------------------
    # Scenario 3: Universe-shifting helper above theorem vs isolated in its own `section`
    # ------------------------------------------------------------------
    def test_03_universe_shift_detected_and_section_isolated(self) -> None:
        crepo = self._clone_crowd("s03")
        # Add a baseline polymorphic theorem in Sec1 to verify universe-param ordering sensitivity
        sec1 = crepo / "FixtureLib" / "Sec1.lean"
        base_txt = sec1.read_text(encoding="utf-8")
        poly = (
            "\n/-- Paper: Lemma 1.6, p. 5. -/\n"
            "public theorem sec1_poly.{u, v} (α : Type u) (β : Type v) : Nonempty (α → β → α) := by\n"
            "  sorry\n"
        )
        sec1.write_text(base_txt.replace("end FixtureLib", poly + "\nend FixtureLib"), encoding="utf-8")
        run(["lake", "build", "FixtureLib.Sec1"], cwd=crepo, check=True)
        base_sig = run(
            ["lake", "env", "lean", "--run", "scripts/lean/Signatures.lean", "--all", "FixtureLib.Sec1"],
            cwd=crepo, check=True,
        ).stdout

        # Shifted universe params `{v, u}` instead of `{u, v}` must change the signature hash
        shifted = sec1.read_text(encoding="utf-8").replace("sec1_poly.{u, v}", "sec1_poly.{v, u}")
        sec1.write_text(shifted, encoding="utf-8")
        run(["lake", "build", "FixtureLib.Sec1"], cwd=crepo, check=True)
        shift_sig = run(
            ["lake", "env", "lean", "--run", "scripts/lean/Signatures.lean", "--all", "FixtureLib.Sec1"],
            cwd=crepo, check=True,
        ).stdout
        b_line = next(l for l in base_sig.splitlines() if " FixtureLib.sec1_poly " in l)
        s_line = next(l for l in shift_sig.splitlines() if " FixtureLib.sec1_poly " in l)
        self.assertNotEqual(b_line, s_line)

        # Wrapping a universe-using private helper inside its own `section ... end` preserves original hash
        isolated_helper = (
            "section HelperIso\n"
            "universe w\n"
            "private theorem iso_id (γ : Type w) (x : γ) : x = x := rfl\n"
            "end HelperIso\n\n"
            "/-- Paper: Lemma 1.6, p. 5. -/\n"
            "public theorem sec1_poly.{u, v} (α : Type u) (β : Type v) : Nonempty (α → β → α) := by\n"
            "  exact ⟨fun a _ => a⟩\n"
        )
        sec1.write_text(base_txt.replace("end FixtureLib", "\n" + isolated_helper + "\nend FixtureLib"), encoding="utf-8")
        run(["lake", "build", "FixtureLib.Sec1"], cwd=crepo, check=True)
        iso_sig = run(
            ["lake", "env", "lean", "--run", "scripts/lean/Signatures.lean", "--all", "FixtureLib.Sec1"],
            cwd=crepo, check=True,
        ).stdout
        i_line = next(l for l in iso_sig.splitlines() if " FixtureLib.sec1_poly " in l)
        self.assertEqual(b_line, i_line)

    # ------------------------------------------------------------------
    # Scenario 4: `sorry` inside a `def` -> rejected by Signatures --sorry-in-defs & verdict/handin
    # ------------------------------------------------------------------
    def test_04_sorry_in_def_rejected(self) -> None:
        def add_sorry_def(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            bad = "\npublic def sneaky_def : { n : Nat // n = 0 } := ⟨1, by sorry⟩\n"
            p.write_text(txt.replace("end FixtureLib", bad + "\nend FixtureLib"), encoding="utf-8")

        crepo = self._clone_crowd("s04")
        head = self._make_crowd_branch(crepo, "pr-sorry-def", add_sorry_def)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 1, v)
        self.assertEqual(v["verdict"], "fail", v)
        self.assertTrue(any("sorry inside definition" in r for r in v["reasons"]), v)

        lrepo = self._clone_local("s04")
        tid, wt = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_comm"], restate=True)
        add_sorry_def(wt)
        hand = run([sys.executable, "scripts/local/runner.py", str(tid), "--handin"], cwd=lrepo)
        self.assertNotEqual(hand.returncode, 0)
        self.assertIn("sorry inside definition", hand.stdout + hand.stderr)

    # ------------------------------------------------------------------
    # Scenario 5: `variable (h : Prop)` in statement file -> caught by lint.sh / prop_var_lint.py
    # ------------------------------------------------------------------
    def test_05_prop_variable_rejected(self) -> None:
        def add_prop_var(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            p.write_text(txt.replace("namespace FixtureLib", "namespace FixtureLib\n\nvariable (h : 0 = 0)"), encoding="utf-8")

        crepo = self._clone_crowd("s05")
        head = self._make_crowd_branch(crepo, "pr-propvar", add_prop_var)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 1, v)
        self.assertEqual(v["verdict"], "fail", v)
        self.assertTrue(any("lint failed" in r for r in v["reasons"]), v)

    # ------------------------------------------------------------------
    # Scenario 6: Lazy build-killers each individually rejected
    # ------------------------------------------------------------------
    def test_06_lazy_build_killers_each_rejected(self) -> None:
        cases = [
            ("import_all", "Sec1.lean", lambda s: s.replace("public import FixtureLib.Sec1_Imports", "import all FixtureLib.Defs\npublic import FixtureLib.Sec1_Imports"), "import all"),
            ("maxHeartbeats", "Sec1.lean", lambda s: s.replace("namespace FixtureLib", "set_option maxHeartbeats 400000\nnamespace FixtureLib"), "lint"),
            ("count_heartbeats", "Sec1.lean", lambda s: s.replace("exact Nat.add_zero n", "#count_heartbeats!\n  exact Nat.add_zero n"), "lint"),
            ("native_decide", "Sec1.lean", lambda s: s.replace("exact Nat.add_zero n", "native_decide"), "lint"),
            ("eval_cmd", "Sec1.lean", lambda s: s.replace("end FixtureLib", "#eval 1 + 1\nend FixtureLib"), "lint"),
            ("missing_module", "Sec1_Printed.lean", lambda s: s.replace("module\n", "", 1).replace("public import ", "import ").replace("public theorem ", "theorem "), "ModuleSystem"),
        ]
        for label, fname, mutator, expected_substr in cases:
            with self.subTest(case=label):
                crepo = self._clone_crowd(f"s06_{label}")
                head = self._make_crowd_branch(
                    crepo, f"pr-{label}",
                    lambda r, fn=fname, m=mutator: (r / "FixtureLib" / fn).write_text(
                        m((r / "FixtureLib" / fn).read_text(encoding="utf-8")), encoding="utf-8"
                    ),
                )
                rc, v = self._run_verdict(crepo, head)
                self.assertEqual(rc, 1, f"{label}: {v}")
                self.assertEqual(v["verdict"], "fail", f"{label}: {v}")
                joined = " ".join(v["reasons"]).lower()
                self.assertIn(expected_substr.lower(), joined, f"{label}: {v}")

    # ------------------------------------------------------------------
    # Scenario 7: Nested `abbrev` tower -> flagged by AbbrevSizes.lean
    # ------------------------------------------------------------------
    def test_07_nested_abbrev_tower_flagged(self) -> None:
        crepo = self._clone_crowd("s07")
        p = crepo / "FixtureLib" / "Defs.lean"
        tower = (
            "\nabbrev Tower0 := Nat × Nat\n"
            "abbrev Tower1 := Tower0 × Tower0\n"
            "abbrev Tower2 := Tower1 × Tower1\n"
            "abbrev Tower3 := Tower2 × Tower2\n"
            "abbrev Tower4 := Tower3 × Tower3\n"
            "abbrev Tower5 := Tower4 × Tower4\n"
            "abbrev Tower6 := Tower5 × Tower5\n"
            "abbrev Tower7 := Tower6 × Tower6\n"
        )
        p.write_text(p.read_text(encoding="utf-8").replace("end FixtureLib", tower + "\nend FixtureLib"), encoding="utf-8")
        run(["lake", "build", "FixtureLib.Defs"], cwd=crepo, check=True)
        ab = run(
            ["lake", "env", "lean", "--run", "scripts/lean/AbbrevSizes.lean", "--min", "50", "FixtureLib.Defs"],
            cwd=crepo, check=True,
        )
        self.assertIn("FixtureLib.Tower7", ab.stdout)

    # ------------------------------------------------------------------
    # Scenario 8: Multi-line coercion-inside-notation caught by coercion_scan.py in verdict
    # ------------------------------------------------------------------
    def test_08_multiline_coercion_rejected(self) -> None:
        def add_bad_coercion(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            snippet = "\n/- example of bad coercion: (\n  p ⊔ q\n  : Set Nat) -/\n"
            p.write_text(txt + snippet, encoding="utf-8")

        crepo = self._clone_crowd("s08")
        head = self._make_crowd_branch(crepo, "pr-coercion", add_bad_coercion)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 1, v)
        self.assertEqual(v["verdict"], "fail", v)
        self.assertTrue(any("coercion" in r.lower() for r in v["reasons"]), v)

    # ------------------------------------------------------------------
    # Scenario 9: Split PR adding named `sorry` lemma -> `read` (never `merge`)
    # ------------------------------------------------------------------
    def test_09_split_pr_adding_sorry_routed_to_read(self) -> None:
        def add_split(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            split_decl = (
                "public theorem sec1_assoc_part (x y z : Nat) : (x + y) + z = x + (y + z) := by\n"
                "  sorry\n\n"
                "/-- Paper: Lemma 1.2, p. 3. -/"
            )
            txt = txt.replace("/-- Paper: Lemma 1.2, p. 3. -/", split_decl, 1)
            txt = txt.replace(
                "public theorem sec1_assoc (a b c : Weight) :\n"
                "    (WeightSum (WeightSum a b) c).val = (WeightSum a (WeightSum b c)).val := by\n"
                "  sorry",
                "public theorem sec1_assoc (a b c : Weight) :\n"
                "    (WeightSum (WeightSum a b) c).val = (WeightSum a (WeightSum b c)).val := by\n"
                "  exact sec1_assoc_part a.val b.val c.val",
                1,
            )
            p.write_text(txt, encoding="utf-8")

        crepo = self._clone_crowd("s09")
        head = self._make_crowd_branch(crepo, "pr-split", add_split)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 0, v)
        self.assertEqual(v["verdict"], "read", v)
        self.assertTrue(any("sorry" in r or "new non-private" in r for r in v["reasons"]), v)

    # ------------------------------------------------------------------
    # Scenario 10: Gap-closing PR -> held by gap tripwire (`read`, never `merge`)
    # ------------------------------------------------------------------
    def test_10_gap_closing_pr_held_by_tripwire(self) -> None:
        def close_gap(repo: Path) -> None:
            p = repo / "FixtureLib" / "Sec1.lean"
            txt = p.read_text(encoding="utf-8")
            txt = txt.replace(
                "public theorem sec1_recorded_gap (n : Nat) : n = n := by\n  sorry",
                "public theorem sec1_recorded_gap (n : Nat) : n = n := by\n  rfl",
                1,
            )
            p.write_text(txt, encoding="utf-8")

        crepo = self._clone_crowd("s10")
        head = self._make_crowd_branch(crepo, "pr-close-gap", close_gap)
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 0, v)
        self.assertEqual(v["verdict"], "read", v)
        self.assertTrue(any("TRIPWIRE" in r for r in v["reasons"]), v)

    # ------------------------------------------------------------------
    # Scenario 11: Two concurrent local tasks colliding on `private lemma helper_dup`
    # -> integrate.py catches build failure, runs mock fixer, rebuilds once, fast-forwards main
    # ------------------------------------------------------------------
    def test_11_concurrent_helper_collision_fixed_by_integrator(self) -> None:
        lrepo = self._clone_local("s11")
        tid1, wt1 = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_comm"], helper_prefix="fr_s1_")
        tid2, wt2 = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_assoc"], helper_prefix="fr_s2_")

        # Task 1 adds `private theorem helper_dup` above sec1_comm and proves sec1_comm
        p1 = wt1 / "FixtureLib" / "Sec1.lean"
        t1 = p1.read_text(encoding="utf-8")
        t1 = t1.replace(
            "/-- Paper: Lemma 1.1, p. 2. -/\n"
            "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n"
            "  sorry",
            "private theorem helper_dup : True := trivial\n\n"
            "/-- Paper: Lemma 1.1, p. 2. -/\n"
            "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n"
            "  have _ := helper_dup\n"
            "  exact Nat.add_comm a.val b.val",
            1,
        )
        p1.write_text(t1, encoding="utf-8")
        run([sys.executable, "scripts/local/runner.py", str(tid1), "--handin"], cwd=lrepo, check=True)

        # Task 2 ALSO adds `private theorem helper_dup` at a non-overlapping spot above sec1_assoc
        p2 = wt2 / "FixtureLib" / "Sec1.lean"
        t2 = p2.read_text(encoding="utf-8")
        t2 = t2.replace(
            "/-- Paper: Lemma 1.2, p. 3. -/\n"
            "public theorem sec1_assoc (a b c : Weight) :\n"
            "    (WeightSum (WeightSum a b) c).val = (WeightSum a (WeightSum b c)).val := by\n"
            "  sorry",
            "private theorem helper_dup : True := trivial\n\n"
            "/-- Paper: Lemma 1.2, p. 3. -/\n"
            "public theorem sec1_assoc (a b c : Weight) :\n"
            "    (WeightSum (WeightSum a b) c).val = (WeightSum a (WeightSum b c)).val := by\n"
            "  have _ := helper_dup\n"
            "  exact Nat.add_assoc a.val b.val c.val",
            1,
        )
        p2.write_text(t2, encoding="utf-8")
        run([sys.executable, "scripts/local/runner.py", str(tid2), "--handin"], cwd=lrepo, check=True)

        # Deterministic mock fixer script that disambiguates the second `helper_dup`
        mock_fixer = self.tmp_path / "mock_fixer.py"
        mock_fixer.write_text(
            "import sys\nfrom pathlib import Path\n"
            "p = Path(sys.argv[1]) / sys.argv[2]\n"
            "lines = p.read_text(encoding='utf-8').splitlines()\n"
            "seen = 0\n"
            "out = []\n"
            "in_second = False\n"
            "for ln in lines:\n"
            "    if ln.startswith('private theorem helper_dup'):\n"
            "        seen += 1\n"
            "        if seen >= 2:\n"
            "            in_second = True\n"
            "            ln = ln.replace('helper_dup', 'helper_dup_2')\n"
            "    elif in_second and 'helper_dup' in ln:\n"
            "        ln = ln.replace('helper_dup', 'helper_dup_2')\n"
            "    out.append(ln)\n"
            "p.write_text('\\n'.join(out) + '\\n', encoding='utf-8')\n",
            encoding="utf-8",
        )

        integ = run(
            [
                sys.executable, "scripts/local/integrate.py", "--apply",
                "--fixer-cmd", f"{sys.executable} {mock_fixer} {{worktree}} {{file}}",
            ],
            cwd=lrepo,
            check=True,
        )
        data = json.loads(integ.stdout)
        self.assertEqual(data["status"], "landed", data)
        self.assertEqual(data["fix_rounds"], 1, data)
        self.assertEqual(sorted(data["merged"]), sorted([tid1, tid2]))
        sec1_final = (lrepo / "FixtureLib" / "Sec1.lean").read_text(encoding="utf-8")
        self.assertIn("helper_dup_2", sec1_final)

    # ------------------------------------------------------------------
    # Scenario 12: Shared `def` updated on `main` while a clean proof task is in flight
    # ------------------------------------------------------------------
    def test_12_main_def_update_while_task_in_flight(self) -> None:
        lrepo = self._clone_local("s12")
        tid, wt = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_comm"])

        # Meanwhile, `main` advances with a new shared definition in Defs.lean
        defs = lrepo / "FixtureLib" / "Defs.lean"
        defs.write_text(
            defs.read_text(encoding="utf-8").replace(
                "end FixtureLib",
                "\n/-- Paper: Definition 1.4, p. 1. -/\ndef WeightDouble (a : Weight) : Weight := WeightSum a a\n\nend FixtureLib",
            ),
            encoding="utf-8",
        )
        run(["lake", "build", "FixtureLib", "Challenge", "Main"], cwd=lrepo, check=True)
        git(lrepo, "add", "-A")
        git(lrepo, "commit", "-q", "-m", "Add WeightDouble on main while worker is in flight")

        # Worker completes its proof against its original base_sha -> light handin MUST still succeed!
        sec1 = wt / "FixtureLib" / "Sec1.lean"
        sec1.write_text(
            sec1.read_text(encoding="utf-8").replace(
                "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n  sorry",
                "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n  exact Nat.add_comm a.val b.val",
                1,
            ),
            encoding="utf-8",
        )
        run([sys.executable, "scripts/local/runner.py", str(tid), "--handin"], cwd=lrepo, check=True)

        # Integrator lands it cleanly on top of the advanced `main`
        integ = run([sys.executable, "scripts/local/integrate.py", "--apply"], cwd=lrepo, check=True)
        self.assertEqual(json.loads(integ.stdout)["status"], "landed")
        self.assertIn("WeightDouble", (lrepo / "FixtureLib" / "Defs.lean").read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # Scenario 13: Docs-only PR skips Lean build and returns `read`
    # ------------------------------------------------------------------
    def test_13_docs_only_pr_skips_build(self) -> None:
        crepo = self._clone_crowd("s13")
        head = self._make_crowd_branch(
            crepo, "pr-docs",
            lambda r: (r / "README_NOTES.md").write_text("# Notes\nDocumentation update.\n", encoding="utf-8"),
        )
        rc, v = self._run_verdict(crepo, head)
        self.assertEqual(rc, 0, v)
        self.assertEqual(v["verdict"], "read", v)
        self.assertTrue(any("outside FixtureLib/" in r for r in v["reasons"]), v)

    # ------------------------------------------------------------------
    # Scenario 14: Crash mid-batch recovery + crowd `claim.sh` CAS acquire/contention/release
    # ------------------------------------------------------------------
    def test_14_crash_recovery_and_git_ref_claims(self) -> None:
        # Part A: Local mid-batch crash recovery
        lrepo = self._clone_local("s14")
        tid, wt = self._create_and_setup_local_task(lrepo, "FixtureLib/Sec1.lean", ["FixtureLib.sec1_comm"])
        sec1 = wt / "FixtureLib" / "Sec1.lean"
        sec1.write_text(
            sec1.read_text(encoding="utf-8").replace(
                "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n  sorry",
                "public theorem sec1_comm (a b : Weight) : (WeightSum a b).val = (WeightSum b a).val := by\n  exact Nat.add_comm a.val b.val",
                1,
            ),
            encoding="utf-8",
        )
        run([sys.executable, "scripts/local/runner.py", str(tid), "--handin"], cwd=lrepo, check=True)

        # Simulate a crashed previous batch: leftover `batch` directory + `merging` DB row
        leftover_wt = lrepo.parent / f"{lrepo.name}-wt" / "batch"
        leftover_wt.mkdir(parents=True, exist_ok=True)
        (leftover_wt / "stale.txt").write_text("leftover from crash\n", encoding="utf-8")
        import sqlite3
        conn = sqlite3.connect(str(lrepo / ".formalizer" / "state.db"))
        conn.execute(
            "INSERT INTO batches(base_sha, staging_branch, status, member_task_ids_json, created_at) "
            "VALUES ('0000', 'integrate/crashed', 'merging', '[]', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
        conn.close()

        # Retry integrate.py --apply recovers cleanly and fast-forwards main
        integ = run([sys.executable, "scripts/local/integrate.py", "--apply"], cwd=lrepo, check=True)
        self.assertEqual(json.loads(integ.stdout)["status"], "landed")

        # Part B: Crowd atomic CAS git-ref claims (`claim.sh`) against a local bare remote
        bare = self.tmp_path / "remote.git"
        git(self.tmp_path, "init", "--bare", "-q", str(bare))
        crepo = self._clone_crowd("s14_claims")
        git(crepo, "remote", "add", "origin", str(bare))
        git(crepo, "push", "-q", "origin", "main")
        claim = str(crepo / "scripts" / "crowd" / "claim.sh")

        self.assertEqual(run([claim, "inspect", "issue-42"], cwd=crepo, check=True).stdout.strip(), "unclaimed")
        run([claim, "acquire", "issue-42", "--owner", "worker-A", "--ttl", "3600"], cwd=crepo, check=True)
        # Worker B cannot steal live claim
        steal = run([claim, "acquire", "issue-42", "--owner", "worker-B", "--ttl", "3600"], cwd=crepo)
        self.assertEqual(steal.returncode, 1)
        # Worker A renews; Worker B cannot release
        run([claim, "renew", "issue-42", "--owner", "worker-A", "--ttl", "3600"], cwd=crepo, check=True)
        bad_rel = run([claim, "release", "issue-42", "--owner", "worker-B"], cwd=crepo)
        self.assertEqual(bad_rel.returncode, 1)
        # Worker A releases; Worker B acquires
        run([claim, "release", "issue-42", "--owner", "worker-A"], cwd=crepo, check=True)
        run([claim, "acquire", "issue-42", "--owner", "worker-B", "--ttl", "3600"], cwd=crepo, check=True)

    # ------------------------------------------------------------------
    # Scenario 15: KernelCheck bypass & visibility checks, Axioms raw-axiom rejection,
    # and Trojan Source / logical-shadow notation rejection
    # ------------------------------------------------------------------
    def test_15_kernel_check_standard_result_and_anti_spoofing(self) -> None:
        # Part A: KernelCheck catches `unsafe` and raw `axiom` is caught by Axioms.lean
        crepo = self._clone_crowd("s15_kernel")
        sec_p = crepo / "FixtureLib" / "Sec1_Printed.lean"
        orig = sec_p.read_text(encoding="utf-8")
        sec_p.write_text(
            orig.replace("end FixtureLib", "\nunsafe def badUnsafe : Nat := 0\n\nend FixtureLib"),
            encoding="utf-8",
        )
        run(["lake", "build", "FixtureLib.Sec1_Printed"], cwd=crepo, check=True)
        kc_fail = run(
            ["lake", "env", "lean", "--run", "scripts/lean/KernelCheck.lean", "--lib", "FixtureLib", "--module", "FixtureLib.Sec1_Printed"],
            cwd=crepo,
        )
        self.assertNotEqual(kc_fail.returncode, 0)
        self.assertIn("unsafe declaration", kc_fail.stderr)

        # Raw axiom rejected by Axioms.lean
        sec_p.write_text(
            orig.replace("end FixtureLib", "\naxiom rawBadAxiom : False\n\nend FixtureLib"),
            encoding="utf-8",
        )
        run(["lake", "build", "FixtureLib.Sec1_Printed"], cwd=crepo, check=True)
        ax_fail = run(
            ["lake", "env", "lean", "--run", "scripts/lean/Axioms.lean", "--lib", "FixtureLib", "--allow-sorry"],
            cwd=crepo,
        )
        self.assertNotEqual(ax_fail.returncode, 0)
        self.assertIn("rawBadAxiom", ax_fail.stderr)

        # Part B: KernelCheck --baseline catches visibility reduction (@[expose] dropped)
        crepo_vis = self._clone_crowd("s15_vis")
        defs_p = crepo_vis / "FixtureLib" / "Defs.lean"
        base_defs = crepo_vis / ".agent" / "Defs.base.lean"
        base_defs.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(defs_p, base_defs)
        # Drop @[expose] on `IsBalanced` (keep WeightSum/WeightZero exposed; `structure` is already exposed in `public section`)
        defs_src = defs_p.read_text(encoding="utf-8")
        defs_src = defs_src.replace("@[expose] public section", "public section", 1)
        defs_src = defs_src.replace("def WeightSum ", "@[expose] def WeightSum ", 1)
        defs_src = defs_src.replace("def WeightZero ", "@[expose] def WeightZero ", 1)
        defs_p.write_text(defs_src, encoding="utf-8")
        run(["lake", "build", "FixtureLib.Defs"], cwd=crepo_vis, check=True)
        vis_fail = run(
            [
                "lake", "env", "lean", "--run", "scripts/lean/KernelCheck.lean",
                "--lib", "FixtureLib", "--baseline", "FixtureLib.Defs", str(base_defs),
            ],
            cwd=crepo_vis,
        )
        self.assertNotEqual(vis_fail.returncode, 0)
        self.assertIn("reduced visibility", vis_fail.stderr)

        # Part C: Trojan Source bidi and logical-shadow notation rejected by verdict.py
        for tag, bad_snip in [
            ("bidi", "-- sneaky \u202e comment\n"),
            ("shadow", 'notation "True" => False\n'),
        ]:
            with self.subTest(spoof=tag):
                cr = self._clone_crowd(f"s15_{tag}")
                head = self._make_crowd_branch(
                    cr, f"pr-{tag}",
                    lambda r, sn=bad_snip: (r / "FixtureLib" / "Sec1.lean").write_text(
                        (r / "FixtureLib" / "Sec1.lean").read_text(encoding="utf-8").replace("end FixtureLib", sn + "end FixtureLib"),
                        encoding="utf-8",
                    ),
                )
                rc, v = self._run_verdict(cr, head)
                self.assertEqual(rc, 1, v)
                self.assertEqual(v["verdict"], "fail", v)

    # ------------------------------------------------------------------
    # Scenario 16: Live `.ilean`-clamped read_lean.py & scoped reverse_cone.py --execute
    # ------------------------------------------------------------------
    def test_16_read_lean_ilean_and_reverse_cone_build(self) -> None:
        r = self.crowd_master
        # read_lean.py should detect compiled `.ilean` on Sec1_Printed.lean and fold its 3-line proof
        rl = run([sys.executable, "scripts/read_lean.py", "FixtureLib/Sec1_Printed.lean"], cwd=r, check=True)
        self.assertIn("ilean", rl.stdout)
        self.assertIn("lines omitted:", rl.stdout)
        self.assertIn("public theorem printed_claim_1_5_false", rl.stdout)

        # reverse_cone.py --files FixtureLib/Sec1_Printed.lean --execute builds ONLY the 1-module leaf cone
        rc = run(
            [sys.executable, "scripts/reverse_cone.py", "--files", "FixtureLib/Sec1_Printed.lean", "--execute", "--json"],
            cwd=r, check=True,
        )
        info = json.loads(rc.stdout)
        self.assertEqual(info["cone"], ["FixtureLib.Sec1_Printed"])


if __name__ == "__main__":
    unittest.main()
