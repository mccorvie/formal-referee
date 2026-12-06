# Tier-3 Live Rehearsal Runbook (Self-Contained Manuscript Slice)

This runbook documents how to validate `formal-referee` end-to-end with **real LLM agents** on a self-contained slice of a real mathematical manuscript (for example, two self-contained sections of an appendix on compactly generated topological spaces and topological groupoids) inside a **walled local workspace outside this repository**.

> [!IMPORTANT]
> Keep the rehearsal checkout completely outside `/path/to/formal-referee` (e.g., in `~/formal-referee-rehearsal`) so unpublished manuscript files, page PNGs, agent logs, and domain-specific proofs never enter the public template repository.

---

## 1. Scaffold & Verify the Wall

```bash
python3 init.py \
  --dest ~/formal-referee-rehearsal \
  --mode local \
  --lib RehearsalSlice \
  --title "Author, Manuscript Appendix Slice" \
  --lean-version v4.36.0 \
  --wall

cd ~/formal-referee-rehearsal
```

1. Point `config/project.toml` at your local manuscript PDF / TeX / transcription path and set `target_declarations` to the target theorem(s) of your chosen slice.
2. Uncomment the pinned `mathlib` requirement in `lakefile.toml`, run `lake exe cache get`, and run `lake build RehearsalSlice Challenge Main` once on `main`.
3. Verify the privacy & offline sandbox before launching any agent:
   ```bash
   scripts/fr wall-test
   # Optional live check against Codex / agy:
   bash scripts/local/wall_test.sh --codex
   bash scripts/local/wall_test.sh --agy
   ```
4. Check `config/models.toml` to assign cross-model roles (e.g., Codex `gpt-5.4` for digesting/sweeping, Antigravity `agy` / `gemini-3.1-pro` for cross-family statement review and parallel sweeps, Claude or Antigravity for integration).

---

## 2. Phase 0 — Source Index, Shared Definitions & Standing Hypotheses

1. Index the TeX source for numbered items, `\label`/`\ref` section dependencies, and standing-hypothesis phrases:
   ```bash
   python3 scripts/source/item_index.py /path/to/manuscript.tex --out .agent/source_index.json
   ```
2. Populate `STANDING_HYPOTHESES.md` with every section-wide assumption, notation convention, and terminology choice found in your slice (verify against rendered page PNGs using `scripts/paper.sh --png A B`).
3. Create `RehearsalSlice/Defs.lean` (`module`, `@[expose] public section`, using `def` + `inferInstanceAs` + characterizing lemmas rather than nested `abbrev`s) and `RehearsalSlice/Sec1_Imports.lean` (import wall).
4. Build and commit Phase 0 on `main`, then sync SQLite:
   ```bash
   lake build RehearsalSlice Challenge Main
   git add -A && git commit -m "Phase 0: shared definitions and standing hypotheses"
   scripts/fr sync
   ```

---

## 3. Phase 1 — Digest + Cross-Model Adversarial Review

1. Create digest tasks in SQLite for your target section(s) (e.g., `§1` and `§4`), run `digester.md` workers, and land via `scripts/fr integrate`.
2. For each digested section branch, run a **cross-model-family** statement reviewer against rendered page PNGs:
   ```bash
   scripts/fr review <task_id> --pages <A>-<B> --role reviewer
   ```
   Confirm `telemetry/reviews.jsonl` records a verified one-time random verdict marker (`FR-VERDICT-...`) and address every must-fix finding before starting proofs.
3. If a reviewer flags a putative manuscript error, run a second independent reader (`--role refuter`) against the page PNGs before recording an erratum JSON in `errata/entries/`.

---

## 4. Phase 2 — Cluster Sweeps & Batch Integration

1. Switch to flood mode and plan bottom-up clusters (5–15 declarations per chunk):
   ```bash
   scripts/fr phase flood
   scripts/fr sync
   scripts/fr next
   ```
2. Launch parallel cluster sweepers across independent files (one active worker per file by default; pass `--shard` only for huge files):
   ```bash
   # Terminal 1 (Codex)
   scripts/fr sweep --provider codex
   # Terminal 2 (Antigravity CLI — auto-handles 5-hour quota waits with --continue)
   scripts/fr sweep --provider agy
   ```
   Optional: run `scripts/runtime/machine_guard.sh` in a third terminal while parallel Lean builds run.
3. Batch-integrate ready branches in topological order (one full build + automatic bounded Fixer loop + computed landing checks):
   ```bash
   scripts/fr integrate --apply
   ```

---

## 5. Phase 3 & Audit Checks

Inspect all computed metrics and artifacts:

```bash
scripts/fr status
python3 scripts/checks.py --work .
python3 scripts/errata_render.py --apply --check
scripts/fr progress
python3 scripts/build_profile.py --root . --log .agent/logs/last-build.log
```

Confirm:
- `.formalizer/state.db` accurately separates `theorems_proved` (no local `sorry`) from `theorems_proved_outright` (zero transitive `sorryAx`).
- `telemetry/runs.jsonl` records duration, token usage, exit code, and outcome for every worker run.
- `ERRATA.md` is computed cleanly from `errata/entries/*.json` + Lean `Deps.lean` status, with every `Deviation:` docstring linked bidirectionally.
- Static HTML progress dashboard opens in a browser and shows target dependency cutsets and outright-proved progress.

---

## 6. Optional Phase 4 — Edition Move Rehearsal

If you have a revised edition (`v2`) of the same manuscript slice:
1. Switch to edition mode: `scripts/fr phase edition`.
2. Run `prompts/comparer.md` followed by `prompts/comparer-check.md` on the v1→v2 diff.
3. Apply mechanical citation renumbering via `python3 scripts/source/renumber.py concordance.tsv --apply`.
4. Land restatement updates as a barrier batch (`restate=1`), then launch `prompts/porter.md` workers to adapt unaffected proofs to restated headers.
