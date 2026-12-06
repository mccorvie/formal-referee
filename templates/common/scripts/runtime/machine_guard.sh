#!/usr/bin/env bash
# Toolchain-wide memory & re-checker watchdog scoped to this project's checkout and worktrees.
#
#   scripts/runtime/machine_guard.sh [MIN_FREE_GB]
#   Stop cleanly with: touch .agent/guard.stop
#
# Monitors ALL Lean toolchain binaries that can load the library (`lean`, `leanchecker`,
# `leanchecker-paranoid`, `lean4lean`, `nanoda_bin`). Never selects by global process name
# outside this project's paths; always stops by explicit PID.
set -uo pipefail

main() {
  local root wt min checker_max family checkers
  root=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null || echo "$PWD/.git")")
  wt="$(dirname "$root")/$(basename "$root")-wt"
  min=${1:-${GUARD_MIN_FREE_GB:-40}}
  checker_max=${CHECKER_MAX_GB:-8}
  family='^(lean|leanchecker|leanchecker-paranoid|lean4lean|nanoda_bin)$'
  checkers='^(leanchecker|leanchecker-paranoid|lean4lean|nanoda_bin)$'
  mkdir -p "$root/.agent"
  rm -f "$root/.agent/guard.stop"

  ours() {
    local pat=$1 pid rss comm args cwd
    ps -u "$(id -u)" -o pid=,rss=,comm=,args= | while read -r pid rss comm args; do
      [[ "$comm" =~ $pat ]] || continue
      cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null || true)
      case "$cwd $args" in
        *"$root"*|*"$wt"*) echo "$rss $pid $comm" ;;
      esac
    done
  }

  echo "$(date -Is) machine_guard started (min_free=${min}GB, checker_max=${checker_max}GB, root=$root)"
  while [ ! -e "$root/.agent/guard.stop" ]; do
    ours "$checkers" | while read -r rss pid comm; do
      if [ "$rss" -gt $((checker_max * 1048576)) ]; then
        echo "$(date -Is) stopping $comm pid=$pid at $((rss / 1048576))GB (re-checker ceiling)"
        kill "$pid" 2>/dev/null || true
      fi
    done
    local avail rss victim comm
    avail=$(awk '/MemAvailable/ { print int($2 / 1048576) }' /proc/meminfo 2>/dev/null || echo 999)
    if [ "$avail" -lt "$min" ]; then
      read -r rss victim comm < <(ours "$family" | sort -rn | head -n 1 || true)
      if [ -n "${victim:-}" ]; then
        echo "$(date -Is) ${avail}GB free: stopping $comm pid=$victim ($((rss / 1048576))GB)"
        kill "$victim" 2>/dev/null || true
        sleep 3
        continue
      fi
    fi
    sleep 10
  done
  echo "$(date -Is) machine_guard stopped"
}

main "$@"
