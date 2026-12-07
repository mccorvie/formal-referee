#!/usr/bin/env python3
"""Read Lean 4 files with theorem/lemma proof bodies folded and exact 1-indexed line numbers.

Adapted from google-deepmind/formal-papers `scripts/read_lean.py` (Apache-2.0).
Lets agents inspect project modules and upstream libraries (`Mathlib`, `TauCeti`,
`PaperLib`, `Cslib`) without wasting context window on long tactic proofs:
  - Preserves 100% of `def`, `abbrev`, `structure`, `class`, `inductive`, `instance`,
    `opaque`, `axiom`, `standard_result`, `megatheorem`, imports, `namespace`/`section`/
    `open`/`variable`, and docstrings (pass `--no-comments` to omit comments too).
  - Folds multi-line `theorem`/`lemma` proof bodies (`>= --min-proof-lines`, default 2)
    into `-- [N lines omitted: Lstart-Lend]` while preserving exact 1-indexed line numbers.
  - Uses fresh compiled `.ilean` JSON declaration boundaries (~2 ms) when available to clamp
    declaration end lines with compiler precision, falling back cleanly to source scanning.
  - On sliced reads (`File.lean:1-80,200-260`) or `--decl PATTERN`, prepends active enclosing
    `namespace`/`section`/`open`/`universe`/`variable` scope headers from earlier lines.
  - Caps combined output at `--max-bytes` (default 15000) / `--max-lines` (default 320) with
    continuation hints (pass `0` for unlimited).

Usage:
    python3 scripts/read_lean.py MyLib/Sec1.lean
    python3 scripts/read_lean.py Mathlib.Topology.Basic:1-120
    python3 scripts/read_lean.py MyLib/Sec1.lean --decl sec1_comm --with-proofs
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from source_hygiene import strip_comments_and_strings  # noqa: E402

IDENT_SEG = r"(?:«[^»\n]+»|(?:[^\W\d]|_)[\w'!?]*)"
QUAL_IDENT = rf"{IDENT_SEG}(?:\.{IDENT_SEG})*"
THEOREM_RE = re.compile(
    rf"(?m)^(?P<indent>[ \t]*)(?:@\[[^\]\n]*\][ \t]*)*"
    rf"(?:(?:private|protected|public|noncomputable|scoped|local|partial|unsafe|meta|nonrec)[ \t]+)*"
    rf"(?P<kind>theorem|lemma)\b[ \t\n]+(?P<name>{QUAL_IDENT})"
    rf"(?:\.\{{[^}}\n]*\}})?(?=$|[\s(\[{{⦃:])"
)
ANY_DECL_RE = re.compile(
    rf"(?m)^(?P<indent>[ \t]*)(?:@\[[^\]\n]*\][ \t]*)*"
    rf"(?:(?:private|protected|public|noncomputable|scoped|local|partial|unsafe|meta|nonrec)[ \t]+)*"
    rf"(?P<kind>standard_result|megatheorem|theorem|lemma|def|abbrev|structure|class|"
    rf"inductive|coinductive|opaque|axiom|instance)\b[ \t\n]+(?P<name>{QUAL_IDENT})"
)
CMD_START_RE = re.compile(
    r"^(?:@\[|#|/--|/-!|(?:module|import|public|private|protected|noncomputable|scoped|local|"
    r"partial|unsafe|meta|nonrec|standard_result|megatheorem|theorem|lemma|def|abbrev|"
    r"structure|class|inductive|coinductive|instance|example|opaque|axiom|namespace|section|"
    r"end|mutual|variable|variables|universe|universes|open|export|include|omit|attribute|"
    r"notation|infix|infixl|infixr|prefix|postfix|syntax|macro|macro_rules|elab|elab_rules|"
    r"deriving|alias|set_option|initialize|builtin_initialize)\b)"
)
SCOPE_RE = re.compile(
    rf"^(?P<indent>[ \t]*)(?:"
    rf"(?P<ns>namespace)[ \t]+(?P<ns_name>{QUAL_IDENT})\s*$"
    rf"|(?P<sec>(?:(?:public|private|noncomputable|meta)[ \t]+)*section)(?:[ \t]+(?P<sec_name>{QUAL_IDENT}))?\s*$"
    rf"|(?P<end>end)(?:[ \t]+(?P<end_name>{QUAL_IDENT}))?\s*$"
    rf"|(?P<ctx>(?:(?:scoped|local)[ \t]+)*(?:open|variable|variables|universe|universes))\b.*"
    rf")"
)
INLINE_RANGE_RE = re.compile(r"^(?P<target>.+?):(?P<ranges>\d+(?:-\d*)?(?:,\d+(?:-\d*)?)*)$")

UPSTREAM_PKGS = {
    "mathlib": ("mathlib", "Mathlib"),
    "tauceti": ("TauCeti", "TauCeti"),
    "paperlib": ("PaperLib", "PaperLib"),
    "cslib": ("cslib", "Cslib"),
    "batteries": ("batteries", "Batteries"),
}


@dataclass(frozen=True)
class IleanDecl:
    fqn: str
    short_name: str
    start_line: int
    end_line: int
    sel_line: int


@dataclass(frozen=True)
class FoldSpan:
    name: str
    decl_line: int
    proof_start_line: int  # 1-indexed inclusive
    proof_end_line: int    # 1-indexed inclusive


def resolve_target(spec: str, root: Path) -> tuple[Path, list[tuple[int, int | None]]]:
    ranges: list[tuple[int, int | None]] = []
    target = spec
    m = INLINE_RANGE_RE.match(spec)
    if m and not Path(spec).exists():
        target = m.group("target")
        for part in m.group("ranges").split(","):
            if "-" in part:
                a, b = part.split("-", 1)
                ranges.append((max(1, int(a)), int(b) if b else None))
            else:
                v = max(1, int(part))
                ranges.append((v, v))

    p = Path(target)
    if p.is_file():
        return p.resolve(), ranges
    if (root / target).is_file():
        return (root / target).resolve(), ranges

    # Module name resolution (local or .lake/packages/<pkg>)
    segs = [s.strip("«»") for s in target.split(".") if s]
    if segs:
        local_rel = Path(*segs).with_suffix(".lean")
        if (root / local_rel).is_file():
            return (root / local_rel).resolve(), ranges
        head = segs[0].lower()
        if head in UPSTREAM_PKGS:
            pkg_dir, top = UPSTREAM_PKGS[head]
            cand = root / ".lake" / "packages" / pkg_dir / Path(top, *segs[1:]).with_suffix(".lean")
            if cand.is_file():
                return cand.resolve(), ranges
            # Also try PaperLib under formal-papers dir name
            if head == "paperlib":
                alt = root / ".lake" / "packages" / "formal-papers" / Path(top, *segs[1:]).with_suffix(".lean")
                if alt.is_file():
                    return alt.resolve(), ranges
    raise FileNotFoundError(f"cannot resolve Lean file or module: {target}")


def find_ilean(lean_path: Path, root: Path) -> Path | None:
    resolved = lean_path.resolve()
    cur = resolved.parent
    for _ in range(12):
        lib_dir = cur / ".lake" / "build" / "lib" / "lean"
        if lib_dir.is_dir():
            try:
                cand = lib_dir / resolved.relative_to(cur).with_suffix(".ilean")
                if cand.is_file():
                    return cand
            except ValueError:
                pass
        if cur.parent == cur:
            break
        cur = cur.parent
    try:
        cand = root.resolve() / ".lake" / "build" / "lib" / "lean" / resolved.relative_to(root.resolve()).with_suffix(".ilean")
        if cand.is_file():
            return cand
    except ValueError:
        pass
    return None


def load_fresh_ilean(lean_path: Path, root: Path) -> dict[int, list[IleanDecl]]:
    ilean = find_ilean(lean_path, root)
    if ilean is None:
        return {}
    try:
        if ilean.stat().st_mtime_ns < lean_path.stat().st_mtime_ns:
            return {}
        data = json.loads(ilean.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}

    by_sel: dict[int, list[IleanDecl]] = {}
    decls = data.get("decls")
    if isinstance(decls, dict):
        for fqn, coords in decls.items():
            if isinstance(fqn, str) and isinstance(coords, list) and len(coords) >= 6:
                try:
                    s1, e1, sel1 = int(coords[0]) + 1, int(coords[2]) + 1, int(coords[4]) + 1
                except (TypeError, ValueError):
                    continue
                if 1 <= s1 <= e1 and sel1 >= 1:
                    short = fqn.rsplit(".", 1)[-1].strip("«»")
                    by_sel.setdefault(sel1, []).append(IleanDecl(fqn, short, s1, e1, sel1))
    # Lean 4 `.ilean` v2+ also stores definitions inside `references`
    refs = data.get("references")
    if not by_sel and isinstance(refs, dict):
        for ref_key, info in refs.items():
            if not isinstance(info, dict):
                continue
            defn = info.get("definition")
            if isinstance(defn, list) and len(defn) >= 4:
                try:
                    s1, e1 = int(defn[0]) + 1, int(defn[2]) + 1
                except (TypeError, ValueError):
                    continue
                if 1 <= s1 <= e1:
                    m = re.search(r'"c"\s*:\s*"([^"]+)"', ref_key)
                    fqn = m.group(1) if m else ref_key
                    short = fqn.rsplit(".", 1)[-1].strip("«»")
                    by_sel.setdefault(s1, []).append(IleanDecl(fqn, short, s1, e1, s1))
    return by_sel


def find_assign_offset(masked: str, start: int) -> int:
    """Find top-level `:=` of a theorem/lemma starting at `start`, skipping `let`/`have`."""
    depth = 0
    pending_let = 0
    i, n = start, len(masked)
    while i < n:
        c = masked[i]
        if c in "([{⟨⦃":
            depth += 1
        elif c in ")]}⟩⦄":
            depth = max(0, depth - 1)
        elif depth == 0:
            if masked.startswith(":=", i):
                if pending_let > 0:
                    pending_let -= 1
                    i += 2
                    continue
                return i
            if (i == 0 or not (masked[i - 1].isalnum() or masked[i - 1] == "_")) and (
                masked.startswith("let", i) or masked.startswith("have", i)
            ):
                kw_len = 3 if masked.startswith("let", i) else 4
                if i + kw_len < n and not (masked[i + kw_len].isalnum() or masked[i + kw_len] == "_"):
                    pending_let += 1
                    i += kw_len
                    continue
        i += 1
    return -1


def compute_folds(
    source: str,
    ilean_by_sel: dict[int, list[IleanDecl]],
    min_proof_lines: int = 2,
) -> list[FoldSpan]:
    lines = source.splitlines()
    n_lines = len(lines)
    masked, _ = strip_comments_and_strings(source, mask_strings=True)
    masked_lines = masked.splitlines()

    folds: list[FoldSpan] = []
    matches = list(THEOREM_RE.finditer(masked))
    for idx, m in enumerate(matches):
        decl_line = masked.count("\n", 0, m.start()) + 1
        name_line = masked.count("\n", 0, m.start("name")) + 1
        short_name = m.group("name").rsplit(".", 1)[-1].strip("«»")
        indent = len(m.group("indent"))

        assign_pos = find_assign_offset(masked, m.end())
        if assign_pos < 0:
            continue
        assign_line = masked.count("\n", 0, assign_pos) + 1

        # Determine declaration end line: prefer `.ilean` clamp when matching
        end_line = 0
        for cand_line in (name_line, decl_line):
            for entry in ilean_by_sel.get(cand_line, ()):
                if entry.short_name == short_name and entry.end_line >= assign_line:
                    end_line = max(end_line, entry.end_line)
        if end_line == 0:
            next_limit = (
                masked.count("\n", 0, matches[idx + 1].start())
                if idx + 1 < len(matches)
                else n_lines
            )
            end_line = assign_line
            for ln in range(assign_line + 1, next_limit + 1):
                raw_m = masked_lines[ln - 1] if ln - 1 < len(masked_lines) else ""
                stripped = raw_m.lstrip(" \t")
                cur_indent = len(raw_m) - len(stripped)
                if stripped and cur_indent <= indent and CMD_START_RE.match(stripped):
                    break
                if stripped:
                    end_line = ln
            # Trim trailing blank lines
            while end_line > assign_line and not lines[end_line - 1].strip():
                end_line -= 1

        proof_start = assign_line + 1
        if end_line >= proof_start and (end_line - proof_start + 1) >= min_proof_lines:
            folds.append(FoldSpan(short_name, decl_line, proof_start, end_line))
    return folds


def active_scope_before(source: str, target_line: int) -> list[tuple[int, str]]:
    """Return active enclosing namespace/section/open/variable lines strictly before `target_line`."""
    masked, _ = strip_comments_and_strings(source, mask_strings=True)
    raw_lines = source.splitlines()
    masked_lines = masked.splitlines()
    frames: list[tuple[str, list[tuple[int, str]]]] = [("", [])]

    for ln in range(1, min(target_line, len(raw_lines) + 1)):
        m = SCOPE_RE.match(masked_lines[ln - 1])
        if not m:
            continue
        if m.group("ns"):
            frames.append((m.group("ns_name"), [(ln, raw_lines[ln - 1])]))
        elif m.group("sec"):
            frames.append((m.group("sec_name") or "", [(ln, raw_lines[ln - 1])]))
        elif m.group("end"):
            if len(frames) > 1:
                frames.pop()
        elif m.group("ctx"):
            frames[-1][1].append((ln, raw_lines[ln - 1]))

    out: list[tuple[int, str]] = []
    for _name, items in frames:
        out.extend(items)
    return out


def render_file(
    lean_path: Path,
    root: Path,
    ranges: list[tuple[int, int | None]] | None = None,
    decl_pat: str = "",
    with_proofs: bool = False,
    no_comments: bool = False,
    min_proof_lines: int = 2,
    max_lines: int = 320,
    max_bytes: int = 15000,
) -> tuple[str, bool]:
    source = lean_path.read_text(encoding="utf-8", errors="replace")
    lines = source.splitlines()
    n_lines = len(lines)
    ilean = load_fresh_ilean(lean_path, root)
    used_ilean = bool(ilean)
    folds = [] if with_proofs else compute_folds(source, ilean, min_proof_lines=min_proof_lines)

    masked_for_decl, _ = strip_comments_and_strings(source, mask_strings=True)
    effective_ranges = list(ranges or [])
    if decl_pat:
        pat = re.compile(decl_pat, re.I)
        for m in ANY_DECL_RE.finditer(masked_for_decl):
            if pat.search(m.group("name")):
                start_ln = masked_for_decl.count("\n", 0, m.start()) + 1
                # Include preceding docstring if present
                doc_start = start_ln
                if doc_start > 1 and lines[doc_start - 2].rstrip().endswith("-/"):
                    k = doc_start - 2
                    while k >= 0 and "/--" not in lines[k]:
                        k -= 1
                    if k >= 0 and "/--" in lines[k]:
                        doc_start = k + 1
                effective_ranges.append((doc_start, min(n_lines, start_ln + 40)))
        if not effective_ranges:
            return f"=== {lean_path} ===\n(no declarations matching {decl_pat!r})\n", used_ilean

    if not effective_ranges:
        effective_ranges = [(1, n_lines)]

    fold_by_start = {f.proof_start_line: f for f in folds}
    width = max(3, len(str(n_lines)))
    try:
        disp_path = str(lean_path.relative_to(root))
    except ValueError:
        disp_path = str(lean_path)

    out_lines: list[str] = [
        f"=== {disp_path} ({n_lines} lines, {'ilean' if used_ilean else 'scan'}, "
        f"{'full' if with_proofs else f'{len(folds)} proof(s) folded'}) ==="
    ]
    total_bytes = len(out_lines[0].encode("utf-8")) + 1
    emitted_count = 0
    truncated_at = 0

    def emit(line_str: str) -> bool:
        nonlocal total_bytes, emitted_count
        if max_lines > 0 and emitted_count >= max_lines:
            return False
        b = len(line_str.encode("utf-8")) + 1
        if max_bytes > 0 and total_bytes + b > max_bytes - 120:
            return False
        out_lines.append(line_str)
        total_bytes += b
        emitted_count += 1
        return True

    first_start = min(a for a, _ in effective_ranges)
    if first_start > 1:
        scope = active_scope_before(source, first_start)
        if scope:
            emit("-- [active enclosing scope]")
            for sln, stxt in scope:
                if not emit(f"{sln:>{width}} | {stxt}"):
                    break
            emit("-- [slice]")

    masked_no_comments = masked_for_decl.splitlines() if no_comments else []

    for r_idx, (a, b_opt) in enumerate(effective_ranges):
        b = n_lines if b_opt is None else min(n_lines, b_opt)
        if r_idx > 0:
            emit("-- ...")
        ln = max(1, a)
        while ln <= b:
            fold = fold_by_start.get(ln)
            if fold is not None:
                omitted = fold.proof_end_line - fold.proof_start_line + 1
                if not emit(f"{'':>{width}} |   -- [{omitted} lines omitted: L{fold.proof_start_line}-L{fold.proof_end_line}]"):
                    truncated_at = ln
                    break
                ln = fold.proof_end_line + 1
                continue
            txt = lines[ln - 1]
            if no_comments and ln - 1 < len(masked_no_comments) and not masked_no_comments[ln - 1].strip():
                ln += 1
                continue
            if not emit(f"{ln:>{width}} | {txt}"):
                truncated_at = ln
                break
            ln += 1
        if truncated_at:
            break

    if truncated_at:
        out_lines.append(f"... [truncated at L{truncated_at}; continue with: read_lean.py {disp_path}:{truncated_at}-{n_lines}]")
    return "\n".join(out_lines) + "\n", used_ilean


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Read Lean 4 files with proof bodies folded and exact line numbers.")
    p.add_argument("targets", nargs="+", help="File paths or Lean module names, optionally with :START-END[,...].")
    p.add_argument("--root", default=".", help="Project root directory.")
    p.add_argument("--decl", default="", help="Regex matching declaration names to extract.")
    p.add_argument("--with-proofs", action="store_true", help="Do not fold proof bodies.")
    p.add_argument("--no-comments", action="store_true", help="Omit comment-only lines.")
    p.add_argument("--min-proof-lines", type=int, default=2, help="Fold proofs with at least N lines (default: 2).")
    p.add_argument("--max-lines", type=int, default=320, help="Max output lines per file (0 = unlimited).")
    p.add_argument("--max-bytes", type=int, default=15000, help="Max total output bytes (0 = unlimited).")
    args = p.parse_args(argv)

    root = Path(args.root).resolve()
    per_file_bytes = max(1200, args.max_bytes // len(args.targets)) if args.max_bytes > 0 else 0
    for spec in args.targets:
        try:
            path, ranges = resolve_target(spec, root)
        except FileNotFoundError as exc:
            print(f"read_lean: {exc}", file=sys.stderr)
            return 1
        out, _ = render_file(
            path, root, ranges=ranges, decl_pat=args.decl,
            with_proofs=args.with_proofs, no_comments=args.no_comments,
            min_proof_lines=args.min_proof_lines, max_lines=args.max_lines,
            max_bytes=per_file_bytes,
        )
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
