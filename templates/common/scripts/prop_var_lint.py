#!/usr/bin/env python3
"""Flag proposition-typed `variable` binders in Lean library files.

Lean includes a `variable (h : P)` hypothesis in a theorem ONLY if the theorem's statement
mentions it. Standing assumptions placed in `variable` lines are silently dropped from theorems
that need them, or can fail to elaborate and become `sorry` with no error message.

Encode standing assumptions as explicit theorem arguments or as a named `Situation` structure
argument instead. Annotate a rare legitimate exception with `-- lint:allow-prop-var`.

    python3 scripts/prop_var_lint.py <dir-or-file> [...]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

PROP_OPS = re.compile(r"(=|≠|<|≤|>|≥|∈|∉|⊆|⊂|↔|∧|∨|¬|∀|∃|\bProp\b|\bNe\b|\bEq\b|\bContinuous\b|\bIsClosed\b|\bIsOpen\b|\bMeasurable\b|\bIntegrable\b|\bDifferentiable\b)")
HYP_NAME = re.compile(r"^h([A-Z0-9_α-ωΑ-Ω]|$)")
TYPE_SORT = re.compile(r"^\s*(Type|Sort)\b")
VAR_LINE = re.compile(r"^[ \t]*variable\b(.*)$")


def strip_comments(text: str) -> list[tuple[int, str]]:
    """Return (1-based line, code_without_comments) preserving line numbers."""
    out: list[tuple[int, str]] = []
    in_block = 0
    for lineno, raw in enumerate(text.splitlines(), 1):
        if "lint:allow-prop-var" in raw:
            out.append((lineno, ""))
            continue
        buf: list[str] = []
        i, n = 0, len(raw)
        while i < n:
            if in_block:
                if raw.startswith("-/", i):
                    in_block -= 1
                    i += 2
                elif raw.startswith("/-", i):
                    in_block += 1
                    i += 2
                else:
                    i += 1
            else:
                if raw.startswith("--", i):
                    break
                if raw.startswith("/-", i):
                    in_block += 1
                    i += 2
                else:
                    buf.append(raw[i])
                    i += 1
        out.append((lineno, "".join(buf)))
    return out


def extract_paren_groups(rest: str) -> list[str]:
    groups: list[str] = []
    depth = 0
    start = -1
    for i, ch in enumerate(rest):
        if ch == "(":
            if depth == 0:
                start = i + 1
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and start >= 0:
                groups.append(rest[start:i])
                start = -1
    return groups


def scan_file(path: Path) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for lineno, line in strip_comments(path.read_text(encoding="utf-8", errors="replace")):
        m = VAR_LINE.match(line)
        if not m:
            continue
        for grp in extract_paren_groups(m.group(1)):
            if ":" not in grp:
                continue
            lhs, rhs = grp.split(":", 1)
            if TYPE_SORT.match(rhs):
                continue
            names = [tok for tok in lhs.split() if tok]
            if not names:
                continue
            if PROP_OPS.search(rhs) or any(HYP_NAME.match(nm) for nm in names):
                hits.append((lineno, f"({grp.strip()})"))
    return hits


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: prop_var_lint.py <dir-or-file> [...]", file=sys.stderr)
        return 2
    files: list[Path] = []
    for arg in argv:
        p = Path(arg)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for f in sorted(p.rglob("*.lean")):
                if "External" in f.parts or "Meta" in f.parts or f.name.endswith("_Printed.lean"):
                    continue
                files.append(f)
    bad = 0
    for f in files:
        for lineno, binder in scan_file(f):
            print(
                f"{f}:{lineno}: proposition-like `variable` binder {binder} "
                "(pass explicitly or bundle into a named Situation structure; see AGENTS.md)",
                file=sys.stderr,
            )
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
