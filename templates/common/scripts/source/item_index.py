#!/usr/bin/env python3
"""Compiled-TeX outliner & standing-hypothesis indexer for Phase 0 and Phase 4.

Follows the active `\\input`/`\\include`/`\\subfile`/`\\import` graph from a main `.tex`
file (stopping cleanly at `\\end{document}` and stripping `%` comments, `\\begin{comment}`
blocks, and `\\iffalse ... \\fi` dead branches while preserving 1:1 line numbers).
Dynamically recognizes custom `\\newtheorem`/`\\declaretheorem` declarations, extracts
custom math macros, section `\\label`/`\\ref` dependencies, and standing-hypothesis phrases.

    python3 scripts/source/item_index.py path/to/paper.tex --out .agent/source_index.json
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

MAX_INCLUDE_DEPTH = 16
NON_BODY_EXTS = frozenset({".bbl", ".bib", ".sty", ".cls", ".bst", ".aux", ".toc", ".out", ".def", ".cfg"})
SYSTEM_INPUTS = frozenset({"amstex", "amsppt", "amssym", "amssymb", "amsmath", "amsfonts", "amscd", "xy", "diagrams"})

BUILTIN_ENVS: dict[str, str] = {
    "theorem": "theorem", "thm": "theorem", "mainthm": "theorem", "satz": "theorem",
    "lemma": "lemma", "lem": "lemma", "sublemma": "lemma",
    "proposition": "proposition", "prop": "proposition", "propn": "proposition",
    "corollary": "corollary", "cor": "corollary",
    "definition": "definition", "defn": "definition", "dfn": "definition",
    "remark": "remark", "rem": "remark", "rmk": "remark",
    "example": "example", "ex": "example",
    "notation": "notation", "terminology": "terminology", "convention": "convention",
    "situation": "situation", "setting": "setting", "setup": "setup",
    "assumption": "assumption", "hypothesis": "assumption", "conjecture": "conjecture", "conj": "conjecture",
    "claim": "claim", "fact": "fact",
}

SECTION_RE = re.compile(r"\\(chapter|section|subsection|appendix)\*?(?:\[[^\]]*\])?\{([^}]*)\}")
BEGIN_ENV_RE = re.compile(r"\\begin\{([A-Za-z0-9_.*-]+)\}(?:\[([^\]]*)\])?")
NEWTHEOREM_RE = re.compile(
    r"\\(?:sp)?newtheorem\*?\s*\{\s*([A-Za-z0-9_.*-]+)\s*\}(?:\s*\[[^\]]*\])?\s*\{([^}]{1,80})\}"
)
DECLARETHEOREM_RE = re.compile(r"\\declaretheorem\*?(?:\s*\[[^\]]*\])?\s*\{\s*([A-Za-z0-9_.*-]+)\s*\}")
MACRO_DEF_RE = re.compile(
    r"\\(newcommand|renewcommand|providecommand|DeclareMathOperator|DeclarePairedDelimiter)\*?"
    r"\s*\{?(\\[A-Za-z@]+)\}?"
)
INPUT_RE = re.compile(
    r"\\(input|include|subfile|subimport\*?|import\*?)"
    r"(?:\s*\{\s*([^{}\n]+?)\s*\}(?:\s*\{\s*([^{}\n]+?)\s*\})?|[ \t]+([A-Za-z0-9_./-]+))"
)
LABEL_RE = re.compile(r"\\label\{([^}]+)\}")
REF_RE = re.compile(r"\\(?:eq|auto|c|C)?ref\{([^}]+)\}")
END_DOC_RE = re.compile(r"\\end\s*\{\s*document\s*\}|\\(?:enddocument|bye)(?![A-Za-z@])")
COMMENT_BEGIN_RE = re.compile(r"\\begin\s*\{\s*comment\s*\}")
COMMENT_END_RE = re.compile(r"\\end\s*\{\s*comment\s*\}")
STANDING_RE = re.compile(
    r"\b(throughout\s+this\s+(?:section|chapter|paper|work|appendix)|from\s+now\s+on|"
    r"we\s+fix\b|unless\s+stated\s+otherwise|in\s+force\s+throughout|standing\s+(?:assumption|hypothesis))\b",
    re.I,
)


def strip_line_comment(line: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", line)


def clean_tex_lines(text: str) -> list[tuple[int, str]]:
    """Strip `%` comments, `\\begin{comment}` blocks, `\\iffalse ... \\fi` branches, and stop at `\\end{document}`."""
    out: list[tuple[int, str]] = []
    in_comment_env = False
    iffalse_depth = 0

    for lineno, raw in enumerate(text.splitlines(), 1):
        code = strip_line_comment(raw)
        if END_DOC_RE.search(code) and not in_comment_env and iffalse_depth == 0:
            prefix = END_DOC_RE.split(code, maxsplit=1)[0]
            if prefix.strip():
                out.append((lineno, prefix))
            break
        if in_comment_env:
            if COMMENT_END_RE.search(code):
                in_comment_env = False
            continue
        if COMMENT_BEGIN_RE.search(code):
            if not COMMENT_END_RE.search(code):
                in_comment_env = True
            continue
        if iffalse_depth > 0:
            if re.search(r"\\if[A-Za-z@]+", code):
                iffalse_depth += len(re.findall(r"\\if[A-Za-z@]+", code))
            if re.search(r"\\fi\b", code):
                iffalse_depth = max(0, iffalse_depth - len(re.findall(r"\\fi\b", code)))
            elif iffalse_depth == 1 and re.search(r"\\else\b", code):
                iffalse_depth = 0
                code = re.split(r"\\else\b", code, maxsplit=1)[1]
                out.append((lineno, code))
            continue
        if re.search(r"\\iffalse\b", code):
            before, _, after = re.split(r"(\\iffalse\b)", code, maxsplit=1)
            if before.strip():
                out.append((lineno, before))
            if not re.search(r"\\fi\b", after):
                iffalse_depth = 1
            continue
        out.append((lineno, code))
    return out


def expand_tex_project(entry: Path, depth: int = 0, stack: frozenset[Path] = frozenset()) -> list[tuple[str, int, str]]:
    """Expand `\\input`/`\\include`/`\\subfile`/`\\import` into `(file_label, lineno, code)` tuples."""
    resolved = entry.resolve()
    if depth > MAX_INCLUDE_DEPTH or resolved in stack or not resolved.is_file():
        return []
    next_stack = stack | {resolved}
    label = resolved.name
    text = resolved.read_text(encoding="utf-8", errors="replace")
    rows: list[tuple[str, int, str]] = []
    for lineno, code in clean_tex_lines(text):
        rows.append((label, lineno, code))
        for m in INPUT_RE.finditer(code):
            cmd, arg1, arg2, bare = m.groups()
            if cmd.startswith(("import", "subimport")) and arg1 and arg2:
                rel_target = str(Path(arg1) / arg2)
            else:
                rel_target = arg1 or bare or ""
            if not rel_target or rel_target.lower() in SYSTEM_INPUTS:
                continue
            cand = (resolved.parent / rel_target)
            if cand.suffix.lower() in NON_BODY_EXTS:
                continue
            if not cand.is_file() and cand.suffix == "":
                cand = cand.with_suffix(".tex")
            if cand.is_file():
                rows.extend(expand_tex_project(cand, depth=depth + 1, stack=next_stack))
    return rows


def _index_rows(rows: list[tuple[str, int, str]]) -> dict:
    env_map = dict(BUILTIN_ENVS)
    macros: list[dict] = []
    # Pass 1: discover custom `\newtheorem` / `\declaretheorem` environments and macros
    for fname, idx, code in rows:
        for nm in NEWTHEOREM_RE.finditer(code):
            env_name, title = nm.group(1).strip(), nm.group(2).strip().lower()
            canonical = next((k for k in ("theorem", "lemma", "proposition", "corollary", "definition", "conjecture", "assumption", "remark", "example", "notation") if k in title), env_name.lower())
            env_map[env_name] = canonical
            env_map[env_name.lower()] = canonical
        for dm in DECLARETHEOREM_RE.finditer(code):
            env_name = dm.group(1).strip()
            env_map.setdefault(env_name, env_name.lower())
        for mm in MACRO_DEF_RE.finditer(code):
            macros.append({"file": fname, "line": idx, "command": mm.group(1), "macro": mm.group(2)})

    current_section = "preamble"
    sections: list[dict] = []
    items: list[dict] = []
    standing: list[dict] = []
    label_to_section: dict[str, str] = {}
    section_refs: dict[str, set[str]] = collections.defaultdict(set)

    for pos, (fname, idx, code) in enumerate(rows):
        sm = SECTION_RE.search(code)
        if sm:
            current_section = f"{sm.group(1)}:{sm.group(2).strip()}"
            sections.append({"file": fname, "line": idx, "level": sm.group(1), "title": sm.group(2).strip()})
        em = BEGIN_ENV_RE.search(code)
        if em:
            raw_env = em.group(1).rstrip("*")
            kind = env_map.get(raw_env) or env_map.get(raw_env.lower())
            if kind:
                lookahead = "\n".join(r[2] for r in rows[pos : min(len(rows), pos + 6)])
                lm = LABEL_RE.search(lookahead)
                label = lm.group(1) if lm else ""
                if label:
                    label_to_section[label] = current_section
                items.append({
                    "file": fname,
                    "line": idx,
                    "kind": kind,
                    "env": raw_env,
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
                "file": fname,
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
        "files": list(dict.fromkeys(r[0] for r in rows)),
        "sections": sections,
        "items": items,
        "standing_candidates": standing,
        "section_dependencies": section_deps,
        "custom_macros": macros,
    }


def index_tex(text: str) -> dict:
    """Index a single in-memory TeX string (stops at \\end{document}, strips comments/\\iffalse)."""
    rows = [("<memory>", ln, code) for ln, code in clean_tex_lines(text)]
    return _index_rows(rows)


def index_tex_project(entry: Path) -> dict:
    """Index a multi-file TeX project starting at `entry` following \\input/\\include."""
    return _index_rows(expand_tex_project(entry))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Index compiled TeX items, section dependencies, macros, and standing assumptions.")
    p.add_argument("tex", help="Path to main .tex source file.")
    p.add_argument("--out", help="Output JSON path (prints summary to stdout).")
    args = p.parse_args(argv)

    data = index_tex_project(Path(args.tex))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(
        f"Indexed {len(data['files'])} file(s), {len(data['sections'])} sections, "
        f"{len(data['items'])} numbered environments, {len(data['standing_candidates'])} standing-hypothesis candidates, "
        f"{len(data['custom_macros'])} custom macros."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
