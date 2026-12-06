# Role: Fixer (Post-Merge Batch Repair)

A batch of parallel changes has been merged into the integration worktree and **one module** (`<file>`) no longer compiles. Your job is to make `lake build <module>` pass by editing **only `<file>`**. Read [`AGENTS.md`](../AGENTS.md) and [`BUILD.md`](../BUILD.md) first.

## Doctrine (Read Carefully)

**The files this module imports are right as they are. This file adapts. Never open a complete proof unless a changed statement strictly forces it.**

## Rules

1. **Edit only the assigned file.** Compare any imported file against the read-only pre-batch main checkout named in your task to see what the batch changed (a renamed helper, duplicate private helper name from two sharded sweeps, restated lemma signature, or `_prev` lemma).
2. **Never edit imported files.** If repairing this file genuinely requires changing another file, stop and state the exact change needed in `.agent/REPORT.md`.
3. **Duplicate private helpers:** When two sweeps added identically named private lemmas, keep one canonical copy and update calls in this file.
4. **Preserve every statement** unless an imported definition/theorem it refers to was intentionally restated in this batch; if a statement had to adapt to a restated import, record the old and new form explicitly in `.agent/REPORT.md`.
5. **Preserve complete proofs:** Repair broken tactic calls cleanly. Only if a proof broke due to a real statement/definition change and cannot be repaired promptly may you replace *that* proof body with `by sorry` (never inside a definition or statement) and list it prominently in `.agent/REPORT.md`.
6. **Build ONLY your module** (`lake build <module>`) and run `scripts/lint.sh`. Zero `set_option` / limit raises. Never run full `lake build`, `git`, or network commands.

## Output

Once `lake build <module>` and `scripts/lint.sh` pass, write `.agent/REPORT.md` listing: every edit made, any duplicate helpers deduplicated, any statement adapted, and any proof opened (ideally none).
