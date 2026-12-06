# Scaling Crowdsourced Formalization Beyond Tier 1

`formal-referee` ships with **Tier-1 GitHub Actions** (`pr_check.yml`, `main_state.yml`, `auto_merge.yml`, batched `claims.yml`) out of the box. Tier 1 requires zero servers and cleanly handles up to **~10–15 PRs/hour**.

If a public formalization catches fire and reaches **30–50+ PRs/hour** (as happened on Days 2–4 of `riemann-masullo`), GitHub Pro's 40-job runner cap and per-PR CI latency (~20 min incremental builds) will cause the PR queue to grow faster than hosted runners drain it.

## How to Graduate to Tier 2 Safely

1. **Never attach a GitHub self-hosted Actions runner to a public repository.** Any fork PR can rewrite workflow files or exploit triggers to execute arbitrary code on the host.
2. **Instead, run a pull-only local check lane** on a dedicated Linux workstation:
   - Poll open PRs via **GitHub REST API** (`gh api repos/.../pulls`) into one local metadata cache (never poll GraphQL `gh pr list` from multiple loops — it exhausts GraphQL quota).
   - Fetch PR heads as read-only git objects (`git fetch origin pull/N/head`), never check out PR scripts or lakefiles, and run `scripts/crowd/verdict.py` inside offline `bwrap` (`scripts/crowd/sandbox.sh`).
3. **Use a rolling pool + same-file trains (not lock-step batches):**
   - Keep one continuously updated **seed build** of `main`; copy it into check worktrees via `cp -a --reflink=auto` (or OverlayFS).
   - Check each PR against the seed active when its check *starts* (giving 25% of slots to the oldest PRs and 75% to the cheapest/highest modules first).
   - Group PRs touching the same file into **trains** (connected components of shared files), build the combined train once, and squash-merge in order while verifying exact tree equality before and after each merge.
   - Put a single-file live switch (e.g., `.agent/pool.apply`) on machine merging so removing one file switches instantly to dry-run.
4. **For industrial scale (100+ PRs/day across many authors):**
   - Adopt an attributed linear-chain batch merge queue (Bors or `TauCetiProject/TauCetiWorker`'s `tauceti_queue` architecture): one sealed head batch + one open collecting batch in SQLite, `Source-PR:` / `Accepted-Head:` commit trailers, pre-insertion import/declaration-collision scanning, bounded AI conflict repair on trivial duplicate private helpers, and fast-forward pushes to `main`.
