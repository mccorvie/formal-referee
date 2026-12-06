#!/usr/bin/env bash
# Read manuscript pages from config/project.toml (transcription, raw pdftotext, or PNG images).
#
#   scripts/paper.sh <first> [last]            pages as text (transcription if available, else pdftotext)
#   scripts/paper.sh --png <first> [last]      render 130 dpi PNG page images and print their paths
#   scripts/paper.sh --raw <first> [last]      raw pdftotext -layout extraction (drops accents/bars!)
#   scripts/paper.sh --pdf PATH [--png] A [B]  explicit PDF path (e.g., an edition under corrections/)
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
pdf=""
mode="text"
while [ $# -gt 0 ]; do
  case "$1" in
    --pdf) pdf=$2; shift 2 ;;
    --png) mode=png; shift ;;
    --raw) mode=raw; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) break ;;
  esac
done
first=${1:?usage: paper.sh [--pdf PATH] [--png|--raw] FIRST [LAST]}
last=${2:-$first}

if [ -z "$pdf" ]; then
  pdf=$(python3 - "$root/config/project.toml" <<'PY'
import sys, tomllib
from pathlib import Path
p = Path(sys.argv[1])
if p.is_file():
    d = tomllib.loads(p.read_text(encoding="utf-8"))
    print(d.get("source", {}).get("pdf_path", "paper/manuscript.pdf"))
else:
    print("paper/manuscript.pdf")
PY
)
  case "$pdf" in /*) ;; *) pdf="$root/$pdf" ;; esac
fi

if [ "$mode" = png ]; then
  [ -f "$pdf" ] || { echo "paper.sh: PDF not found at $pdf" >&2; exit 2; }
  command -v pdftoppm >/dev/null || { echo "paper.sh: pdftoppm (poppler-utils) is required" >&2; exit 2; }
  tag=$(basename "$pdf" .pdf | tr -cs 'A-Za-z0-9._-' '_')
  outdir="$root/.agent/pages/$tag"
  mkdir -p "$outdir"
  pdftoppm -png -r 130 -f "$first" -l "$last" "$pdf" "$outdir/p"
  ls "$outdir"/p-*.png | awk -F'p-|[.]png' -v a="$first" -v b="$last" '$(NF-1)+0>=a && $(NF-1)+0<=b'
  exit 0
fi

if [ "$mode" = text ] && ls "$root"/transcription/chapters/*.md >/dev/null 2>&1; then
  awk -v a="$first" -v b="$last" '
    /^## PDF page [0-9]+[ \t]*$/ { page = $4 + 0 }
    page >= a && page <= b { text[page] = text[page] $0 "\n" }
    END {
      for (p = a; p <= b; p++)
        if (p in text) printf "%s", text[p]
        else printf "## PDF page %d\n\n(not in transcription; use --raw or --png)\n\n", p
    }
  ' "$root"/transcription/chapters/*.md
  exit 0
fi

[ -f "$pdf" ] || { echo "paper.sh: PDF not found at $pdf" >&2; exit 2; }
command -v pdftotext >/dev/null || { echo "paper.sh: pdftotext (poppler-utils) is required" >&2; exit 2; }
pdftotext -layout -f "$first" -l "$last" "$pdf" -
