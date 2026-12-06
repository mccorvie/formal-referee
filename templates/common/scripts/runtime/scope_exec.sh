#!/usr/bin/env bash
# Run a worker command inside a memory-capped systemd user scope (if available) with an
# external wall-clock timeout, falling back gracefully to a dedicated process group.
#
#   scripts/runtime/scope_exec.sh --unit NAME --mem-gb 32 --timeout 7200 -- CMD [ARGS...]
set -euo pipefail
unit="fr-worker-$$"
mem_gb="${FR_WORKER_MEM_GB:-32}"
timeout_s="${FR_WORKER_TIMEOUT_S:-7200}"
while [ $# -gt 0 ]; do
  case "$1" in
    --unit) unit=$2; shift 2 ;;
    --mem-gb) mem_gb=$2; shift 2 ;;
    --timeout) timeout_s=$2; shift 2 ;;
    --) shift; break ;;
    *) echo "scope_exec: unknown option $1" >&2; exit 2 ;;
  esac
done
[ $# -gt 0 ] || { echo "scope_exec: missing command" >&2; exit 2; }

cmd=("$@")
if [ "$timeout_s" -gt 0 ] 2>/dev/null; then
  cmd=(timeout --kill-after=30s "${timeout_s}s" "${cmd[@]}")
fi

if command -v systemd-run >/dev/null 2>&1 && systemd-run --user --scope --quiet true 2>/dev/null; then
  exec systemd-run --user --scope --quiet \
    --unit="$unit" \
    -p "MemoryMax=${mem_gb}G" \
    -p "MemorySwapMax=4G" \
    -p "OOMPolicy=kill" \
    -- "${cmd[@]}"
fi

exec "${cmd[@]}"
