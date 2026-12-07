#!/usr/bin/env python3
"""Static anti-spoofing and source hygiene check for Lean 4 library files.

Adapted from google-deepmind/formal-papers `scripts/check_source_options.py` (Apache-2.0).
Rejects:
  1. Control characters and Trojan Source Unicode bidi / zero-width / BOM characters
     (checked across raw source, including inside comments and strings).
  2. Unbalanced block comments (`/- ... -/`) or string literals.
  3. Notations shadowing core Lean logical symbols (`True`, `False`, `=`, `∀`, `∃`, etc.).
  4. Direct compiler imports (`import Lean`, `import Lake`, `import Mathlib.Lean`) outside `Meta/`.
  5. Leftover interactive `#` commands (`#check`, `#print`, `#reduce`, `#whnf`, `#synth`,
     `#guard_msgs`, `#guard`, `#time`, `#where`, `#find`, `#exit`, `#lint`) outside comments.

    python3 scripts/source_hygiene.py <dir-or-file> [...]
Exit status: 0 if clean, 1 if violations found.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
# Trojan Source bidi overrides/isolates/marks + HFS+-ignorable zero-width/BOM code points
BIDI_OR_IGNORABLE_RE = re.compile(r"[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff]")
LOGICAL_SHADOW_NOTATION_RE = re.compile(
    r'\b(?:notation|infixl|infixr|infix|prefix|postfix)\b[^\n]*"\s*'
    r'(?:True|False|Eq|Ne|Not|And|Or|Iff|Exists|Prop|Type|Sort|=|≠|¬|∧|∨|↔|∀|∃)\s*"'
)
DIRECT_COMPILER_IMPORT_RE = re.compile(
    r"^\s*(?:public\s+)?(?:meta\s+)?import\s+(?:all\s+)?(?:Lean|Lake|Mathlib\.Lean)(?:\.|\s|$)",
    re.M,
)
LEFTOVER_HASH_COMMANDS = (
    "#print", "#check_tactic", "#check_failure", "#check_simp", "#check",
    "#reduce", "#whnf", "#synth", "#redundant_imports", "#minimize_imports",
    "#lint", "#guard_msgs", "#guard", "#time", "#where", "#find_home", "#find", "#exit",
)
LEFTOVER_HASH_RE = re.compile(
    r"(?<![#A-Za-z0-9_'])(?:" + "|".join(re.escape(c) for c in LEFTOVER_HASH_COMMANDS) + r")[!?]?(?![A-Za-z0-9_'])"
)


def strip_comments_and_strings(source: str, *, mask_strings: bool = True) -> tuple[str, bool]:
    """Return `(masked_source, is_balanced)` preserving newlines and character offsets."""
    out: list[str] = []
    i, n = 0, len(source)
    block_depth = 0
    in_string = False

    while i < n:
        ch = source[i]
        if block_depth > 0:
            if source.startswith("/-", i):
                block_depth += 1
                out.append("  ")
                i += 2
            elif source.startswith("-/", i):
                block_depth -= 1
                out.append("  ")
                i += 2
            else:
                out.append("\n" if ch == "\n" else " ")
                i += 1
            continue

        if in_string:
            if ch == "\\" and i + 1 < n:
                nxt = source[i + 1]
                out.append("  " if mask_strings else ch + nxt)
                i += 2
                continue
            if ch == '"':
                in_string = False
                out.append('"' if not mask_strings else " ")
                i += 1
                continue
            if ch == "\n":
                out.append("\n")
            else:
                out.append(" " if mask_strings else ch)
            i += 1
            continue

        if source.startswith("--", i):
            nl = source.find("\n", i + 2)
            end = n if nl < 0 else nl
            out.append(" " * (end - i))
            i = end
            continue
        if source.startswith("/-", i):
            block_depth = 1
            out.append("  ")
            i += 2
            continue
        if ch == '"':
            in_string = True
            out.append('"' if not mask_strings else " ")
            i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out), (block_depth == 0 and not in_string)


def scan_text(path_label: str, source: str, *, allow_compiler_import: bool = False) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []

    def line_of(pos: int) -> int:
        return source.count("\n", 0, pos) + 1

    # 1. Raw source checks (Trojan Source bidi/zero-width/control chars even in comments/strings)
    for m in CONTROL_CHAR_RE.finditer(source):
        hits.append((line_of(m.start()), f"disallowed control character U+{ord(m.group(0)):04X}"))
    for m in BIDI_OR_IGNORABLE_RE.finditer(source):
        hits.append((line_of(m.start()), f"Trojan Source / invisible Unicode character U+{ord(m.group(0)):04X}"))

    # 2. Balanced comments/strings
    code_no_strings, balanced = strip_comments_and_strings(source, mask_strings=True)
    if not balanced:
        hits.append((1, "unbalanced block comment (`/- ... -/`) or string literal"))

    # Keep string contents only for logical-shadow notation matching (still comment-stripped)
    code_with_strings, _ = strip_comments_and_strings(source, mask_strings=False)

    # 3. Logical-shadow notations
    for m in LOGICAL_SHADOW_NOTATION_RE.finditer(code_with_strings):
        hits.append((line_of(m.start()), f"logical-shadow notation: {m.group(0).strip()[:80]}"))

    # 4. Direct compiler imports (forbidden outside Meta/)
    if not allow_compiler_import:
        for m in DIRECT_COMPILER_IMPORT_RE.finditer(code_no_strings):
            hits.append((line_of(m.start()), f"direct compiler import forbidden outside Meta/: {m.group(0).strip()}"))

    # 5. Leftover interactive `#` commands
    for m in LEFTOVER_HASH_RE.finditer(code_no_strings):
        hits.append((line_of(m.start()), f"leftover interactive command `{m.group(0)}`"))

    return hits


def collect_files(args: list[str]) -> list[Path]:
    files: list[Path] = []
    for arg in args:
        p = Path(arg)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for f in sorted(p.rglob("*.lean")):
                if "External" in f.parts or "Meta" in f.parts:
                    continue
                files.append(f)
    return files


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: source_hygiene.py <dir-or-file> [...]", file=sys.stderr)
        return 2
    bad = 0
    for f in collect_files(argv):
        in_meta = "Meta" in f.parts
        source = f.read_text(encoding="utf-8", errors="replace")
        for ln, msg in scan_text(str(f), source, allow_compiler_import=in_meta):
            print(f"{f}:{ln}: {msg}", file=sys.stderr)
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
