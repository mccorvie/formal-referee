#!/usr/bin/env bash
# Guarded `lake` wrapper for worker worktrees.
set -euo pipefail
real_lake="${FR_REAL_LAKE:?FR_REAL_LAKE must point to the real lake binary}"
wrapper_dir="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$wrapper_dir/lake_guard.py" "$real_lake" "$wrapper_dir" "$@"
