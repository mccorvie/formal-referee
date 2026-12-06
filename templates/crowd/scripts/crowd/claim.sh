#!/usr/bin/env bash
# Atomic compare-and-swap cooperative task leases stored in git refs (`refs/claims/<key>`).
# Inspired by TauCetiProject/TauCetiWorker `scripts/claim.sh` (Apache-2.0).
#
#   scripts/crowd/claim.sh acquire <key> [--ttl 7200] [--owner ID] [--remote origin]
#   scripts/crowd/claim.sh renew   <key> [--ttl 7200] [--owner ID] [--remote origin]
#   scripts/crowd/claim.sh release <key> [--owner ID] [--remote origin]
#   scripts/crowd/claim.sh inspect <key> [--remote origin]
#
# Exit codes: 0 = succeeded, 1 = held by another live owner, 2 = usage/transport error.
set -euo pipefail

action=${1:?usage: claim.sh <acquire|renew|release|inspect> <key> [--ttl SEC] [--owner ID] [--remote R]}
key=${2:?missing claim key}
shift 2
ttl=7200
owner="${FR_WORKER_ID:-$(hostname)-$$}"
remote="origin"
while [ $# -gt 0 ]; do
  case "$1" in
    --ttl) ttl=$2; shift 2 ;;
    --owner) owner=$2; shift 2 ;;
    --remote) remote=$2; shift 2 ;;
    *) echo "claim.sh: unknown option $1" >&2; exit 2 ;;
  esac
done

ref="refs/claims/$key"
now=$(date -u +%s)

fetch_current() {
  local line oid msg
  line=$(git ls-remote "$remote" "$ref" 2>/dev/null | head -n 1 || true)
  [ -n "$line" ] || { echo ""; return 0; }
  oid=$(awk '{print $1}' <<<"$line")
  git fetch -q --no-tags "$remote" "$ref:refs/tmp/claim-inspect" 2>/dev/null || return 2
  msg=$(git log -1 --format=%B refs/tmp/claim-inspect 2>/dev/null || true)
  git update-ref -d refs/tmp/claim-inspect 2>/dev/null || true
  printf '%s\t%s\n' "$oid" "$msg"
}

make_lease_commit() {
  local exp=$((now + ttl))
  local empty_tree payload
  empty_tree=$(git hash-object -t tree -w /dev/null)
  payload=$(python3 -c 'import json, sys; print(json.dumps({"schema":"fr-claim/v1","owner":sys.argv[1],"resource":sys.argv[2],"acquired_at":int(sys.argv[3]),"expires_at":int(sys.argv[4])}))' "$owner" "$key" "$now" "$exp")
  git commit-tree "$empty_tree" -m "$payload"
}

cur=$(fetch_current) || exit 2
cur_oid=$(cut -f1 <<<"$cur")
cur_msg=$(cut -f2- <<<"$cur")

if [ "$action" = inspect ]; then
  if [ -z "$cur_oid" ]; then echo "unclaimed"; exit 0; fi
  echo "$cur_msg"
  exit 0
fi

cur_owner=""
cur_exp=0
if [ -n "$cur_msg" ]; then
  cur_owner=$(python3 -c 'import json, sys; d=json.loads(sys.argv[1]); print(d.get("owner",""))' "$cur_msg" 2>/dev/null || true)
  cur_exp=$(python3 -c 'import json, sys; d=json.loads(sys.argv[1]); print(int(d.get("expires_at",0)))' "$cur_msg" 2>/dev/null || echo 0)
fi

case "$action" in
  acquire)
    if [ -n "$cur_oid" ] && [ "$cur_exp" -gt $((now + 30)) ] && [ "$cur_owner" != "$owner" ]; then
      echo "claim.sh: held by $cur_owner until $cur_exp" >&2
      exit 1
    fi
    new_oid=$(make_lease_commit)
    if git push -q --force-with-lease="$ref:$cur_oid" "$remote" "$new_oid:$ref" 2>/dev/null; then
      echo "acquired $key (owner=$owner, expires=$((now + ttl)))"
      exit 0
    fi
    echo "claim.sh: CAS contention on $key" >&2
    exit 1
    ;;
  renew)
    if [ -z "$cur_oid" ] || [ "$cur_owner" != "$owner" ]; then
      echo "claim.sh: cannot renew; current owner is '${cur_owner:-none}'" >&2
      exit 1
    fi
    new_oid=$(make_lease_commit)
    if git push -q --force-with-lease="$ref:$cur_oid" "$remote" "$new_oid:$ref" 2>/dev/null; then
      echo "renewed $key (expires=$((now + ttl)))"
      exit 0
    fi
    exit 1
    ;;
  release)
    [ -n "$cur_oid" ] || exit 0
    if [ "$cur_owner" != "$owner" ] && [ "$cur_exp" -gt "$now" ]; then
      echo "claim.sh: cannot release; held by $cur_owner" >&2
      exit 1
    fi
    if git push -q --force-with-lease="$ref:$cur_oid" "$remote" ":$ref" 2>/dev/null; then
      echo "released $key"
      exit 0
    fi
    exit 1
    ;;
  *)
    echo "claim.sh: unknown action $action" >&2
    exit 2
    ;;
esac
