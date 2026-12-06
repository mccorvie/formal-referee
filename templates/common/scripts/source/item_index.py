#!/usr/bin/env python3
"""Index numbered items, \\label/\\ref section dependencies, and standing-hypothesis phrases in TeX.

Used in Phase 0 (before Wave 1 digest) and Phase 4 (edition comparison).

    python3 scripts/source/item_index.py path/to/paper.tex --out .agent/source_index.json
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

SECTION_RE = re.compile(r"\\(chapter|section|subsection)\*?\{([^}]*)\}")
ENV_START_RE = re.compile(
    r"\\begin\{(theorem|lemma|proposition|corollary|definition|remark|example|notation|terminology|situation|assumption|conjecture)\}(?:\[([^\]]*)\])?"
)
LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
REF_RE = re.compile(r"\\(?:eq|auto|c|C)?ref\{([^}]+)\}")
STANDING_RE = re.compile(
    r"\b(throughout\s+this\s+(?:section|chapter|paper|work|appendix)|from\s+now\s+on|"
    r"we\s+fix\b|unless\s+stated\s+otherwise|in\s+force\s+throughout|standing\s+(?:assumption|hypothesis))\b",
    re.I,
)


def index_tex(text: str) -> dict:
    lines = text.splitlines()
    current_section = "preamble"
    sections: list[dict] = []
    items: list[dict] = []
    standing: list[dict] = []
    label_to_section: dict[str, str] = {}
    section_refs: dict[str, set[str]] = collections.defaultdict(set)

    for idx, line in enumerate(lines, 1):
        code = re.sub(r"(?<!\\)%.*", "", line)
        sm = SECTION_RE.search(code)
        if sm:
            current_section = f"{sm.group(1)}:{sm.group(2).strip()}"
            sections.append({"line": idx, "level": sm.group(1), "title": sm.group(2).strip()})
        em = ENV_START_RE.search(code)
        if em:
            lookahead = "\n".join(lines[idx - 1 : min(len(lines), idx + 5)])
            lm = LABEL_RE.search(lookahead)
            label = lm.group(1) if lm else ""
            if label:
                label_to_section[label] = current_section
            items.append({
                "line": idx,
                "kind": em.group(1),
                "title": (em.group(2) or "").strip(),
                "label": label,
                "section": current_section,
            })
        for lm in LABEL_RE.finditer(code):
            label_to_section.setdefault(lm.group(1), current_section)
        for rm in REF_RE.finditer(code):
            section_refs[current_section].add(rm.group(1))
        if STANDING_RE.search(code):
            standing.append({
                "line": idx,
                "section": current_section,
                "snippet": code.strip()[:200],
            })

    section_deps: dict[str, list[str]] = {}
    for sec, refs in section_refs.items():
        deps = sorted({label_to_section[r] for r in refs if r in label_to_section and label_to_section[r] != sec})
        if deps:
            section_deps[sec] = deps

    return {
        "sections": sections,
        "items": items,
        "standing_candidates": standing,
        "section_dependencies": section_deps,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Index TeX items, section dependencies, and standing assumptions.")
    p.add_argument("tex", help="Path to main .tex source file.")
    p.add_argument("--out", help="Output JSON path (prints summary to stdout).")
    args = p.parse_args(argv)

    data = index_tex(Path(args.tex).read_text(encoding="utf-8", errors="replace"))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(
        f"Indexed {len(data['sections'])} sections, {len(data['items'])} numbered environments, "
        f"{len(data['standing_candidates'])} standing-hypothesis candidates."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
