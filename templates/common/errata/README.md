# Errata as Data (`errata/entries/*.json`)

Never edit `ERRATA.md` directly. Single monolithic tables cause merge conflicts across parallel
PRs and let prose statuses ("remains open") drift out of sync once proofs land.

Instead:
1. Add or update one JSON file per finding under `errata/entries/<id>.json` (matching `_schema.json`).
2. Never renumber existing entry IDs. Include a `chapter` key so withdrawing or filtering a chapter is mechanical.
3. Run `python3 scripts/errata_render.py --apply` to regenerate `ERRATA.md` with each entry's status
   **computed directly from the compiled Lean declarations** (and cross-checked against `Deviation:` docstrings).

Remember: be careful about asserting error, provide concrete evidence, include
`settlement_wording` ("a wording that would settle it"), and **never rank gaps by size**.
