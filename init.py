#!/usr/bin/env python3
"""Scaffold a standalone formal-referee project in `local` or `crowd` mode.

Usage:
    python3 init.py --dest PATH --mode local|crowd --lib LibName \
        --title "Author, Paper Title" [--repo owner/name] \
        [--lean-version v4.36.0] [--wall] [--force] [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "templates"
LIB_RE = re.compile(r"^[A-Z][A-Za-z0-9_]*$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
PLACEHOLDER_RE = re.compile(r"\{\{[A-Z0-9_]+\}\}")
TEXT_EXTS = {
    ".md", ".txt", ".toml", ".json", ".yml", ".yaml", ".lean", ".sh", ".py",
    ".html", ".css", ".js", ".gitignore", ".tmpl", "",
}


def render_text(text: str, mapping: dict[str, str], source_hint: str) -> str:
    out = text
    for k, v in mapping.items():
        out = out.replace("{{" + k + "}}", v)
    leftover = sorted(set(PLACEHOLDER_RE.findall(out)))
    if leftover:
        raise ValueError(f"Unresolved placeholder(s) in {source_hint}: {', '.join(leftover)}")
    return out


def render_relpath(rel: Path, mapping: dict[str, str]) -> Path:
    parts = []
    for part in rel.parts:
        rendered = render_text(part, mapping, str(rel))
        if rendered.endswith(".tmpl"):
            rendered = rendered[:-5]
        parts.append(rendered)
    return Path(*parts)


def is_text_file(path: Path) -> bool:
    if path.suffix in TEXT_EXTS or path.name.endswith(".tmpl"):
        return True
    try:
        data = path.read_bytes()[:4096]
        return b"\x00" not in data
    except OSError:
        return False


def copy_tree(src_root: Path, dest_root: Path, mapping: dict[str, str], dry_run: bool) -> list[Path]:
    written: list[Path] = []
    for src in sorted(src_root.rglob("*")):
        rel = src.relative_to(src_root)
        if "__pycache__" in rel.parts or src.suffix in (".pyc", ".pyo"):
            continue
        target_rel = render_relpath(rel, mapping)
        target = dest_root / target_rel
        if src.is_dir():
            if not dry_run:
                target.mkdir(parents=True, exist_ok=True)
            continue
        written.append(target_rel)
        if dry_run:
            if is_text_file(src):
                render_text(src.read_text(encoding="utf-8"), mapping, str(src))
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = src.stat().st_mode
        if is_text_file(src):
            content = render_text(src.read_text(encoding="utf-8"), mapping, str(src))
            target.write_text(content, encoding="utf-8")
        else:
            shutil.copy2(src, target)
        os.chmod(target, stat.S_IMODE(mode))
    return written


def init_git_and_db(dest: Path, mode: str, wall: bool, initial_commit: bool = True) -> None:
    if not (dest / ".git").exists():
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=dest, check=True)
    hooks_src = dest / "scripts" / "hooks"
    if hooks_src.is_dir():
        hooks_dst = dest / ".git" / "hooks"
        hooks_dst.mkdir(parents=True, exist_ok=True)
        for hook in hooks_src.iterdir():
            if hook.is_file():
                dst = hooks_dst / hook.name
                shutil.copy2(hook, dst)
                os.chmod(dst, 0o755)
    if mode == "local":
        db_script = dest / "scripts" / "local" / "db.py"
        if db_script.is_file():
            subprocess.run([sys.executable, str(db_script), "init"], cwd=dest, check=True)
    if initial_commit:
        has_head = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=dest, capture_output=True
        ).returncode == 0
        if not has_head:
            subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
            has_name = subprocess.run(["git", "config", "user.name"], cwd=dest, capture_output=True, text=True).stdout.strip()
            has_email = subprocess.run(["git", "config", "user.email"], cwd=dest, capture_output=True, text=True).stdout.strip()
            cmd = ["git"]
            if not has_name:
                cmd.extend(["-c", "user.name=formal-referee"])
            if not has_email:
                cmd.extend(["-c", "user.email=formal-referee@local"])
            cmd.extend(["commit", "-q", "-m", "Initial formal-referee scaffold"])
            subprocess.run(cmd, cwd=dest, check=True)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Scaffold a standalone formal-referee project.")
    p.add_argument("--dest", required=True, help="Target directory for the new project.")
    p.add_argument("--mode", required=True, choices=("local", "crowd"),
                   help="Coordination backend: `local` (SQLite + local git) or `crowd` (GitHub Actions Tier 1).")
    p.add_argument("--lib", required=True, help="Lean library root module name (CamelCase, e.g. MyPaper).")
    p.add_argument("--title", required=True, help="Manuscript title / citation (e.g. 'Author, Paper Title').")
    p.add_argument("--repo", default="", help="GitHub owner/name (required for crowd; optional for local).")
    p.add_argument("--lean-version", default="v4.36.0", help="Lean 4 toolchain tag (default: v4.36.0).")
    p.add_argument("--wall", action="store_true",
                   help="Enable strict privacy/offline wall defaults (local mode; private manuscripts).")
    p.add_argument("--no-git", action="store_true", help="Skip `git init` and hook installation.")
    p.add_argument("--no-initial-commit", action="store_true", help="Initialize git without creating an initial commit.")
    p.add_argument("--force", action="store_true", help="Allow writing into an existing non-empty directory.")
    p.add_argument("--dry-run", action="store_true", help="Validate templates and print planned files without writing.")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not LIB_RE.match(args.lib):
        sys.exit(f"error: --lib must be a valid UpperCamelCase Lean identifier (got {args.lib!r})")
    if args.mode == "crowd" and not args.repo:
        sys.exit("error: --repo owner/name is required in --mode crowd")
    if args.repo and not REPO_RE.match(args.repo):
        sys.exit(f"error: --repo must match owner/name (got {args.repo!r})")
    if args.wall and args.mode != "local":
        sys.exit("error: --wall is only supported in --mode local")

    dest = Path(args.dest).expanduser().resolve()
    if not args.dry_run and dest.exists() and any(dest.iterdir()) and not args.force:
        sys.exit(f"error: destination {dest} is not empty (pass --force to overwrite)")

    repo_slug = args.repo or f"local/{args.lib.lower()}"
    lean_ver = args.lean_version if args.lean_version.startswith("v") else f"v{args.lean_version}"
    mapping = {
        "LIB": args.lib,
        "LIB_LOWER": args.lib.lower(),
        "PAPER_TITLE": args.title,
        "REPO": repo_slug,
        "LEAN_VERSION": lean_ver,
        "MODE": args.mode,
        "WALL_ENABLED": "true" if args.wall else "false",
        "WALL_FLAG": "--wall" if args.wall else "",
    }

    common_dir = TEMPLATES / "common"
    mode_dir = TEMPLATES / args.mode
    if not common_dir.is_dir() or not mode_dir.is_dir():
        sys.exit(f"error: missing template directories under {TEMPLATES}")

    files = copy_tree(common_dir, dest, mapping, args.dry_run)
    files += copy_tree(mode_dir, dest, mapping, args.dry_run)

    if args.dry_run:
        print(f"dry-run ok: {len(files)} files planned for {dest} (mode={args.mode}, lib={args.lib})")
        return 0

    # Create standard empty project directories with .gitkeep
    for sub in (
        f"{args.lib}/ForMathlib",
        f"{args.lib}/External/licenses",
        "errata/entries",
        "attribution/entries",
        "paper",
        "telemetry",
    ):
        d = dest / sub
        d.mkdir(parents=True, exist_ok=True)
        keep = d / ".gitkeep"
        if not any(d.iterdir()):
            keep.write_text("", encoding="utf-8")

    # Verify zero leftover placeholders across the entire rendered tree
    for rel in files:
        p = dest / rel
        if p.is_file() and is_text_file(p):
            leftover = PLACEHOLDER_RE.findall(p.read_text(encoding="utf-8", errors="ignore"))
            if leftover:
                sys.exit(f"error: unresolved placeholders in rendered {rel}: {sorted(set(leftover))}")

    if not args.no_git:
        init_git_and_db(dest, args.mode, args.wall, initial_commit=not args.no_initial_commit)

    print(f"Scaffolded formal-referee project at {dest}")
    print(f"  mode:  {args.mode}" + (" (wall enabled)" if args.wall else ""))
    print(f"  lib:   {args.lib}")
    print(f"  files: {len(files)}")
    if args.mode == "local":
        print(f"Next: cd {dest} && scripts/fr status")
    else:
        print(f"Next: cd {dest} && review config/project.toml and .github/workflows/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
