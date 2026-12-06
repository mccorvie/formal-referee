#!/usr/bin/env bash
# Wrapper for `lean` installed into a per-worktree overlay when LAKE_OVERRIDE_LEAN=true.
set -euo pipefail
real_lean="${FR_REAL_LEAN:?FR_REAL_LEAN must point to the real lean binary}"
gate="$(cd "$(dirname "$0")" && pwd)/lean_pressure_gate.py"
exec python3 "$gate" "$real_lean" "$@"
