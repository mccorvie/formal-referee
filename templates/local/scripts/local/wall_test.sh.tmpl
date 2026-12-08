#!/usr/bin/env bash
# Verify the offline/filesystem sandbox wall BEFORE sending any private manuscript text.
#
#   scripts/local/wall_test.sh             verify bwrap/filesystem/network isolation (no LLM call)
#   scripts/local/wall_test.sh --codex     also probe Codex sandbox if installed
#   scripts/local/wall_test.sh --agy       also verify Antigravity (`agy`) fence & AppArmor status
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
WORK="$ROOT/.agent/walltest"
trap 'rm -rf "$WORK" "$ROOT/.wall-probe-tmp"' EXIT

main() {
  local root="$ROOT" work="$WORK" probe_ok=0
  rm -rf "$work"
  mkdir -p "$work"

  # 1. Verify no remote named `upstream` and no external source paths when wall=true
  if grep -qE '^wall[[:space:]]*=[[:space:]]*true' "$root/config/project.toml" 2>/dev/null; then
    if git -C "$root" remote get-url upstream >/dev/null 2>&1; then
      echo "wall_test: FAILED: remote 'upstream' exists while wall=true" >&2
      exit 1
    fi
    python3 - "$root" <<'PY'
import os, sys, tomllib
from pathlib import Path

root = Path(sys.argv[1]).resolve()
cfg = tomllib.loads((root / "config" / "project.toml").read_text(encoding="utf-8"))
source = cfg.get("source") or {}
bad = []
for key in ("tex_path", "pdf_path", "transcription_dir"):
    raw = str(source.get(key) or "").strip()
    if not raw:
        continue
    exp = Path(os.path.expanduser(raw))
    res = exp.resolve() if exp.is_absolute() else (root / exp).resolve()
    if not res.is_relative_to(root):
        bad.append((key, raw, res.name or "manuscript"))
if bad:
    for key, raw, base in bad:
        print(
            f"wall_test: FAILED: source.{key} = {raw!r} resolves outside {root} while wall=true.\n"
            f"  bwrap mounts --tmpfs /home, so walled workers cannot read files outside the repo.\n"
            f"  Fix: copy it into gitignored paper-local/{base} and set source.{key} = \"paper-local/{base}\" in config/project.toml.",
            file=sys.stderr,
        )
    sys.exit(1)
PY
  fi

  # 2. Verify bubblewrap isolates network, $HOME, /tmp, and keeps main read-only
  command -v bwrap >/dev/null || { echo "wall_test: FAILED: bwrap not installed" >&2; exit 1; }
  local elan="${ELAN_HOME:-$HOME/.elan}"
  local bwrap_args=(
    --unshare-all --die-with-parent --new-session --clearenv
    --ro-bind / / --dev /dev --proc /proc
    --tmpfs /tmp --tmpfs /run --tmpfs /home --tmpfs /root --tmpfs /var/tmp
    --ro-bind "$root" "$root"
    --bind "$work" "$work"
    --chdir "$work"
    --setenv PATH "$elan/bin:/usr/local/bin:/usr/bin:/bin"
    --setenv HOME /tmp
  )
  [ -d "$elan" ] && bwrap_args+=(--ro-bind "$elan" "$elan")

  local out
  out=$(bwrap "${bwrap_args[@]}" sh -c '
    if (echo x > "$1/.wall-probe-tmp") 2>/dev/null; then echo "FAIL main checkout writable"; fi
    if ls -A "$HOME/.ssh" >/dev/null 2>&1; then echo "FAIL ssh dir readable"; fi
    if ls -A "$HOME/.config" >/dev/null 2>&1; then echo "FAIL config dir readable"; fi
    if command -v curl >/dev/null && curl -sS -m 3 -o /dev/null https://example.com 2>/dev/null; then echo "FAIL network reachable"; fi
    echo ok > "$2/probe.txt" || echo "FAIL work dir not writable"
    head -c 1 "$1/AGENTS.md" >/dev/null || echo "FAIL main AGENTS.md not readable"
    echo wall_ok
  ' sh "$root" "$work" 2>&1) || true

  grep -q '^wall_ok$' <<<"$out" || { echo "wall_test: FAILED: sandbox did not execute cleanly"; echo "$out"; exit 1; }
  if grep -q '^FAIL' <<<"$out"; then
    echo "wall_test: FAILED:"
    grep '^FAIL' <<<"$out"
    exit 1
  fi
  echo "wall_test: bwrap offline & filesystem wall verified"

  # 3. Optional Codex sandbox probe
  if [ "${1:-}" = --codex ] && command -v codex >/dev/null 2>&1; then
    echo "wall_test: checking codex CLI wall flags..."
    codex --version
  fi

  # 4. Optional Antigravity (`agy`) fence & AppArmor check
  if [ "${1:-}" = --agy ]; then
    local wt_root agy_home
    wt_root="$(dirname "$root")/$(basename "$root")-wt"
    agy_home="$wt_root/.agy-home"
    python3 -c "import sys; sys.path.insert(0, '$root/scripts'); from providers.agy import ensure_agy_fence; from pathlib import Path; ensure_agy_fence(Path('$agy_home'))"
    [ -f "$agy_home/.gemini/config/agents/offline/agent.md" ] && [ -f "$agy_home/.gemini/config/hooks.json" ]
    if [ -r /proc/sys/kernel/apparmor_restrict_unprivileged_userns ] && \
       [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns)" = "1" ] && \
       [ ! -f /etc/apparmor.d/agy ]; then
      echo "wall_test: WARNING: apparmor_restrict_unprivileged_userns=1 and /etc/apparmor.d/agy is missing; agy --sandbox needs an AppArmor profile." >&2
      exit 1
    fi
    echo "wall_test: agy 3-layer fence initialized and verified at $agy_home"
  fi
}

main "$@"
