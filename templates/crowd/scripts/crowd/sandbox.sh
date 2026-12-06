#!/usr/bin/env bash
# Run a command in a Lake worktree under bubblewrap (`bwrap`) with no network, no $HOME,
# empty environment, and read-only filesystem except `<worktree>/.lake/build` and private `/tmp`.
#
#   scripts/crowd/sandbox.sh <worktree> [<read-only dir>...] -- <command> [<arg>...]
set -euo pipefail
work=$(realpath "${1:?usage: sandbox.sh <worktree> [<ro-dir>...] -- <cmd>...}")
shift
readable=()
while [ $# -gt 0 ] && [ "$1" != -- ]; do
  readable+=("$(realpath "$1")")
  shift
done
[ "${1:-}" = -- ] && shift
[ $# -gt 0 ] || { echo "sandbox.sh: no command" >&2; exit 2; }
command -v bwrap >/dev/null || { echo "sandbox.sh: bwrap (bubblewrap) is required" >&2; exit 2; }
elan=$(realpath "${ELAN_HOME:-$HOME/.elan}")
[ -x "$elan/bin/lake" ] || { echo "sandbox.sh: no elan/lake at $elan" >&2; exit 2; }
mkdir -p "$work/.lake/build"

args=(
  --unshare-all --die-with-parent --new-session --clearenv
  --ro-bind / / --dev /dev --proc /proc
  --tmpfs /tmp --tmpfs /run --tmpfs /home --tmpfs /root --tmpfs /mnt --tmpfs /var/tmp
  --ro-bind "$elan" "$elan"
  --ro-bind "$work" "$work"
)
if [ -e "$work/.lake/packages" ]; then
  packages=$(realpath "$work/.lake/packages")
  args+=(--ro-bind "$packages" "$packages")
fi
for dir in "${readable[@]}"; do
  args+=(--ro-bind "$dir" "$dir")
done
args+=(
  --bind "$work/.lake/build" "$work/.lake/build"
  --chdir "$work"
  --setenv PATH "$elan/bin:/usr/local/bin:/usr/bin:/bin"
  --setenv HOME /tmp
  --setenv ELAN_HOME "$elan"
  --setenv LANG C.UTF-8
  --setenv LC_ALL C.UTF-8
)
exec bwrap "${args[@]}" "$@"
