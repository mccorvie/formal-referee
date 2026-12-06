# Engineering Lessons Learned

Every guardrail in `formal-referee` traces back to a concrete incident observed during large-scale Lean 4 autoformalization (10,000+ theorems across 500–675 modules). This file records *why* each rule ships on commit 1.

## 1. Build-Speed Incidents

- **Exponential `abbrev` instance blowup:** A synonym for a topological/module space declared `abbrev` borrows instances by unfolding. When synonyms stack on synonyms, instance terms grow exponentially (measured up to $10^{14}$ tree nodes), causing trivial proofs to hang indefinitely.
  - *Guard:* `def` + `inferInstanceAs` + characterizing lemmas from day 1, enforced by `AbbrevSizes.lean`.
- **`import all` rebuild cascades:** `import all` makes the importer depend on the private implementation of the imported file. One single-line proof edit in a low file rebuilt 76 downstream modules.
  - *Guard:* Mandatory leading `module` verified on `.olean`s (`ModuleSystem.lean`), zero `import all` enforced at parse time (`CheckImportAll.lean`), and per-section `Sec<N>_Imports.lean` private import files.
- **Lazy `maxHeartbeats` raises:** Agents immediately reach for `set_option maxHeartbeats 800000` (or `0`) whenever a proof is slow. Every subsequent build and agent pays that tax forever, and full build time is governed by the longest chain of modules. Also, commands like `#count_heartbeats!` disable limits internally.
  - *Guard:* Zero-exception `set_option` and heartbeat-command ban in `lint.sh`, plus `timeout 600 lake lean <file>` per changed file and `build_profile.py` critical-path measurement.
- **`lake env lean` vs. `lake lean`:** Only `lake lean` applies `lakefile.toml` options. Running `lake env lean` silently turned on `linter.unusedSectionVars`, which took 20 minutes on a single four-line proof.
  - *Guard:* `linter.unusedSectionVars = false` in `lakefile.toml`, and `lake lean` enforced in prompts and hand-in checks.
- **Raw `Expr` `repr` OOM:** Printing `repr info.type` expands shared DAG subterms into trees, consuming >70 GB of RAM on a single declaration and crashing the host.
  - *Guard:* Compare statements strictly by `info.type.hash` (`Signatures.lean`) and inspect types only by constant names (`InstanceAudit.lean`) or `ppExpr` with `pp.maxSteps`.

## 2. Statement Fidelity & Mathematical Traps

- **Silently dropped standing hypotheses (`variable` Props):** Lean includes a `variable (h : P)` hypothesis in a theorem *only* if the theorem's statement mentions it. Theorems that needed the standing hypothesis silently omitted it (becoming stronger or false), or a `variable` failed to elaborate and silently became `sorry` with no error.
  - *Guard:* Phase 0 `STANDING_HYPOTHESES.md` registry, `lint.sh` warning/ban on `variable` `Prop` hypotheses in statement files, `Signatures.lean --sorry-in-defs`, and encoding standing assumptions via explicit arguments or named `Situation` structures.
- **Coercion moving inside a notation:** `(⨆ i, p i : Set E)` elaborates as the union of underlying sets rather than the underlying set of the submodule supremum `((⨆ i, p i : Submodule ℂ E) : Set E)`. It compiles cleanly and says something false.
  - *Guard:* Multi-line parenthesis- and notation-aware `coercion_scan.py`, tested on known positives in every shape.
- **Vacuous type ascription between defeq types:** `IsHomeomorph (fun z : A ↦ (z : B))` where `A` and `B` share a carrier elaborates as `id : A → A`, proved in one line by `Homeomorph.refl`.
  - *Guard:* Name both spaces explicitly (`@IsHomeomorph A B _ _ id`) and flag `rfl`/1-line proofs of nontrivial printed theorems in `checks.py`.
- **Silent default topologies:** `Continuous f` on a subtype/submodule defaults to the pointwise/subtype topology rather than a custom locally convex topology defined elsewhere.
  - *Guard:* Constant-name-only `InstanceAudit.lean`.
- **Provers invert forward references:** If Chapter 4 cites a Chapter 6 theorem whose statement sits low in the import graph, provers in Chapter 6 will happily prove earlier lemmas *from* the open Chapter 6 theorem.
  - *Guard:* Tag forward-referenced statements at digest time with the module where their proof will live; report both **proved** and **proved outright** (zero transitive `sorryAx`) plus the top open statements carrying the most proved theorems.
- **False error reports against the author:** Roughly 20–35% of initial agent claims that the paper is wrong turned out to be misreadings of the text or missing standing hypotheses.
  - *Guard:* Mandatory **Second Reader (`refuter.md`)** instructed to knock down every claimed error against the PDF page image before recording it.
- **Shared-definition normalization changes:** When a shared definition changed from an integral to a probability average, downstream theorems still type-checked and compiled — and silently became false with the wrong scalar.
  - *Guard:* Settle shared definitions in Phase 0; whenever a shared definition changes normalization in an edition move, re-read every downstream statement using it, not merely recompile.

## 3. DevOps, Host Stability & Coordination Incidents

- **Toolchain re-checker OOM (`leanchecker --help`):** `leanchecker` has no `--help` flag; invoked without a module name it re-checks the entire library, growing to 46 GB in four minutes while watchdogs watching only `lean` missed it and `systemd-oomd` killed the operator's terminal.
  - *Guard:* Run workers in per-run `systemd-run --user --scope` cgroups, monitor all toolchain binaries in `machine_guard.sh`, gate compiler starts with `lean_pressure_gate.py`, and forbid running toolchain binaries with `--help`.
- **Mid-flight shared-definition hand-in rejections:** Checking an agent's finished proof against *current* `main` rejected 10/10 valid proofs because a definition changed on `main` while the agent worked.
  - *Guard:* Hand-in compares signatures against the **`base_sha` the agent started from**, and the integrator enforces a tip-rebuild barrier after any statement/definition/import merge.
- **GitHub 500/hr content-creation limit & Actions storms:** Opening 1 issue per `sorry` or triggering a workflow on every `Claiming` comment hit silent GitHub rate limits (`gh issue create` exiting 0 with empty output!) and piled up 67 queued workflow runs.
  - *Guard:* Local mode uses **SQLite WAL + local git** (zero GitHub API calls). Crowd mode batches `Claiming` comments in a 5-minute cron and supports atomic git-ref CAS claims (`refs/claims/*`).
- **Two agents editing the same file:** Parallel sweeps in one file wrote identically named private helpers at different lines; git merged cleanly and Lean failed on duplicate private names.
  - *Guard:* One active worker per file by default; if sharded, cut from the sweeper's own listing and assign explicit per-shard helper prefixes.
- **Shared table conflicts & errata prose drift:** Appending to monolithic `ERRATA.md` and `ATTRIBUTION.md` caused constant merge conflicts, and prose drifted out of sync once proofs landed.
  - *Guard:* One JSON file per entry in `errata/entries/` and `attribution/entries/`, rendered into Markdown with status computed directly from compiled Lean.
