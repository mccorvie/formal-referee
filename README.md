# `formal-referee`

**A Millennium-Problem-Strength Forensic Formalization Engine**

`formal-referee` is a battle-tested template repository, prompt library, Lean 4 governance suite, and dual-backend orchestration engine for formalizing and forensically auditing long mathematical manuscripts (100–1,200+ pages) with teams of AI agents.

The workflow was forged at scale on a 1,000-page claimed proof of the Generalized Riemann Hypothesis — first as a crowdsourced GitHub project (675 Lean files, ~590k lines, 105 contributors, peak 35–45 PRs/hr) and then as a local multi-agent effort (565 Lean files, ~415k lines, 13,600 theorems). Nearly every guardrail in this repository exists because an agent or an integration loop hit that exact failure mode in production.

---

## Core Philosophy

1. **Statements first, proofs second.** Lean checks proofs; nothing checks that a Lean statement says what the paper says. Statement formalization, standing-hypothesis extraction, cross-model adversarial review, and counterexample refutation are where the highest leverage lives.
2. **Build speed is devops, not style.** This engine does *not* enforce Mathlib library-reusability style audits. Every Lean guardrail here exists for one reason: keeping builds fast and preventing agents' lazy habits (`maxHeartbeats` raises, nested `abbrev` towers, `import all`, raw `Expr` printing, `variable` `Prop` hypotheses) from turning a 30-second module into a 45-minute bottleneck.
3. **Forensic honesty ("Fidelity, not archaeology").** False printed claims are never left as `theorem ... := by sorry`. They live in leaf `_Printed.lean` files as `def Printed.<name> : Prop` paired with a Lean proof of `¬ Printed.<name>`. Missing steps become named `Gap:` theorems. Quoted literature results become named `Standard result:` lemmas with citations. Progress reports both **proved** (no local `sorry`) and **proved outright** (zero transitive `sorryAx`), computed by walking the dependency graph of the target theorems.
4. **One repo, two clean backends.** Run `init.py` to stamp out a completely standalone project configured for either **local** orchestration (SQLite WAL + local Git batch train, zero GitHub API rate limits) or **crowdsourced** orchestration (GitHub Issues/PRs + sandboxed GitHub Actions auto-merge).

---

## Quickstart

Requires Python 3.11+ (standard library only — zero `pip` installs), `git` 2.38+, `bash`, and Lean 4 (`elan`/`lake`, default `v4.36.0`). Optional/mode-specific tools: `poppler-utils` (`pdftotext`/`pdftoppm` for page PNGs), `bwrap` (Linux bubblewrap sandbox for `--wall` and local PR checks), `gh` (for `crowd` mode), and at least one AI CLI (`codex`, `claude`, `agy`).

Run the built-in environment checker first — it detects missing tools, explains Linux `bwrap` / Ubuntu 24.04+ AppArmor user-namespace settings in plain English, and prints copy-paste install commands:

```bash
python3 doctor.py                     # check local mode dependencies
python3 doctor.py --mode local --wall # also verify bwrap + AppArmor offline wall
python3 doctor.py --mode crowd        # check crowdsourced GitHub mode dependencies
```

### Option A: Local Formalization (SQLite + Local Git Batch Train)

Best when one operator runs a fleet of agents on a workstation or server (supports optional `--wall` for private/unpublished manuscripts):

```bash
python3 init.py \
  --dest ~/my-paper-formalization \
  --mode local \
  --lib MyPaper \
  --title "Author, Paper Title" \
  --lean-version v4.36.0 \
  --wall   # optional: strict offline/no-leak fence for private manuscripts

cd ~/my-paper-formalization
# 1. Check dependencies (auto-reads config/project.toml & lean-toolchain):
scripts/fr doctor
# 2. Fill in config/project.toml, config/models.toml, Statements.lean, Challenge.lean
# 3. Verify sandbox wall before exposing any private manuscript:
scripts/fr wall-test
# 3. Sync declarations into SQLite and view status:
scripts/fr sync
scripts/fr status
# 4. Launch a cluster sweeper (default: 10 neighbouring proofs in one file):
scripts/fr sweep MyPaper/Ch01/Sec1.lean --chunk 10
# 5. Batch-merge ready branches, build once, run fixer loop, run landing checks, fast-forward main:
scripts/fr integrate --apply
```

### Option B: Crowdsourced Formalization (Tier-1 GitHub Actions)

Best for public projects where external contributors and independent agents open PRs against GitHub:

```bash
python3 init.py \
  --dest ~/my-crowd-formalization \
  --mode crowd \
  --lib MyPaper \
  --title "Author, Paper Title" \
  --repo your-org/my-crowd-formalization \
  --lean-version v4.36.0

cd ~/my-crowd-formalization
# Push to GitHub, enable repository variable AUTOMERGE_ENABLED=true when entering Phase 2 (flood).
# Docs-only PRs skip Lean builds; plain proof PRs whose statement hashes are unchanged auto-merge;
# splits, new definitions, and gap-closing PRs are automatically held for the integrator/owner.
```

See `docs/SCALING_BEYOND_TIER1.md` (included in crowd projects) for how to layer a pull-only local rolling pool, same-file PR trains, or Bors-style batch queue if a public project ever catches fire past ~15–20 PRs/hr.

---

## The Four Phases (`config/phases.toml`)

Large formalizations go through distinct operational regimes. Switch regimes in one file (`config/phases.toml`) rather than editing scripts:

| Phase | Goal | Auto-Merge | Default Prover Unit | Key Activity |
|---|---|---|---|---|
| **`digest`** | State shared definitions, standing hypotheses, and sections | OFF | N/A | Digesters + **cross-model-family Reviewers** against page PNGs + Refuters on claimed errors |
| **`flood`** | Close 80–95% of open proofs quickly | ON (plain proofs only) | **Cluster sweep** (5–15 neighbouring proofs/file) | Bottom-up sweeps in import order; module-only builds + batched integration |
| **`tail`** | Close hard proofs, isolate real gaps, prove refutations | OFF / gap-tripwire strict | **Single prover** (splitting allowed) | Strongest models, splits reviewed as statements, `Printed.<name>_false` refutations |
| **`edition`** | Move an existing formalization onto a revised paper v2 | OFF | **Comparer → Digester → Porter** | Mechanical item concordance + citation renumbering, parallel comparison + second reader, batch restate + port |

---

## Optimal Agent Mix & Subscription Juggling

Operating a multi-thousand-theorem formalization is rarely bottlenecked by wall-clock or CPU once the build rules are in place — **it is bottlenecked by model quotas and token efficiency**. Below are the measured patterns from our runs, guided by [MathArena `arxivlean`](https://matharena.ai/?comp=arxivlean--september&view=problem) and logged production sweeps:

### 1. Task Shape Beats Model Downgrading
The single largest cost reduction came from **task sizing**, not switching to weaker models or lower reasoning effort:
- **Single-theorem provers** (Codex `sol` @ `xhigh`): **~2.3 proofs/agent-hr**, **~119k tokens/proof** (most tokens spent re-reading the file and imports).
- **Cluster sweeps of 10 neighbouring proofs in one file** (Codex `sol` @ `xhigh`): **~15 proofs/agent-hr**, **~45–49k tokens/proof**, with **264 of 265 proved** across early waves — a **2.5× token reduction** and **6.5× throughput gain**.
- **Rule of thumb:** Chunk by **5–15 neighbouring declarations** (which share context and private helper lemmas), **one agent per file at a time**. Whole 10,000-line files in one sitting are too large; single proofs should be reserved for the hard tail (or small/open-weight local models, configured via `chunk_size` in `config/models.toml`).

### 2. Role Specialization & Cross-Model Separation
- **Stating (`digester`) & Adversarial Review (`reviewer`, `refuter`)**: Spend your strongest models here (`astra`, `neon`, `fable`/`opus` at `xhigh` with page PNGs). Reviews took ~43% of token spend in one measured day (~210k tokens/review) and prevented catastrophic downstream rework. **Always use a different model family for review than for digesting** so shared blind spots don't slip past both passes.
- **Bulk Proving & Sweeping (`sweeper`)**: Models tuned for efficient Lean coding — especially **Codex `sol`** and **Antigravity `neon`** (and **`astra`** for hard tails / splits) — deliver the best proofs-per-dollar and proofs-per-hour.
- **Integration & DevOps (`integrator`)**: Needs tool discipline and long-horizon hygiene more than raw proof depth. Both Claude (`fable`/`opus`) and Gemini (`neon`) excel here. **Crucial rule:** keep the orchestrator on a **separate quota/account** from worker fan-outs (a 50-agent fan-out once consumed 75% of the integrator's own weekly quota in under two hours).
- **Future Local Provers (e.g., Goedel-Prover-V3)**: Small specialized Lean provers shine on narrow single-lemma tasks (`chunk_size = 1` or `2`), ideally orchestrated by a frontier model (`astra`/`neon`) that handles planning, statement checking, and splitting. `scripts/providers/custom.py` and per-role `chunk_size` in `config/models.toml` are designed so local prover backends drop straight in.

### 3. Practical Quota Hygiene
- **Log every run from Day 1** (`telemetry/runs.jsonl`): providers change meters and caps without warning; logged tokens-per-proof let you re-plan the mix in minutes.
- **Pace rolling windows** (e.g., Antigravity/Gemini's 5-hour window): burst launches drain the window in 4 hours and cut off 20 sessions simultaneously. The built-in `agy` adapter recognizes `RESOURCE_EXHAUSTED ... Resets in Xm`, waits cleanly, and resumes with `--continue` while preserving compiled partial work.
- **Never spend a paid reset right before a free scheduled reset**, and **always keep a small reserve for `fixer` agents** so an assembled batch integration can always build green and land.
- **Don't cheap out blindly on proofs:** failed low-effort attempts cost a second full session plus context re-reads; measure effort vs. success rate in `telemetry/runs.jsonl` before lowering effort.

---

## What's Inside `formal-referee`

| Path | Contents |
|---|---|
| `init.py` | Zero-dependency scaffolder (`--mode local\|crowd`, `--wall`, placeholder verification) |
| `templates/common/scripts/lean/` | 8 parameterized Lean 4 governance checkers (`Signatures`, `AbbrevSizes`, `CheckImportAll`, `ModuleSystem`, `Axioms`, `Deps`, `InstanceAudit`, `CommandKeywords`) |
| `templates/common/scripts/` | `lint.sh`, `coercion_scan.py`, `statements_view.py`, `checks.py`, `build_profile.py`, `paper.sh`, `source/`, `errata_render.py`, `attribution_render.py`, `progress/` |
| `templates/common/scripts/runtime/` | `machine_guard.sh`, `lean_pressure_gate.py`, `lake_guard.py`, `scope_exec.sh`, `telemetry.py` |
| `templates/common/scripts/providers/` | First-class adapters for `codex`, `claude`, `agy` (3-layer wall + quota resume), and `custom` |
| `templates/common/prompts/` | 11 battle-tested role prompts (`integrator`, `scout`, `digester`, `reviewer`, `refuter`, `sweeper`, `prover`, `fixer`, `porter`, `comparer`, `comparer-check`) |
| `templates/local/` | SQLite WAL state store (`db.py`), `sync.py`, bottom-up cluster `scheduler.py`, worktree `runner.py`, batch-train `integrate.py`, `review.py`, `wall_test.sh`, `fr` CLI |
| `templates/crowd/` | Tier-1 GitHub Actions workflows, `COORDINATION.md`, `claim.sh`, `plain_proof.py`, `verdict.py`, `auto_merge.py`, `gap_tripwire.py`, `sandbox.sh`, scaling guide |
| `tests/` | Fast unit tests, a zero-Mathlib Lean 4 diamond-DAG fixture with 14 known-positive traps, E2E integration tests, and live rehearsal runbook |

---

## Testing This Engine

```bash
# Tier 1: Fast unit, scaffolder, and syntax tests (<15s, no Lean needed)
python3 -m unittest discover -s tests/unit -v

# Tier 2: Real Lean 4 end-to-end integration tests against tests/fixture_lean/ (14 traps)
python3 -m unittest tests/integration/test_lean_e2e.py -v
```

See [docs/LESSONS_LEARNED.md](docs/LESSONS_LEARNED.md) for the engineering post-mortems behind every guardrail, and [tests/rehearsal/APPENDIX_E_TEST_RUNBOOK.md](tests/rehearsal/APPENDIX_E_TEST_RUNBOOK.md) for running a live multi-agent rehearsal.
