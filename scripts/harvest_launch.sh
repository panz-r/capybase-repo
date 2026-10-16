#!/usr/bin/env bash
# S30-129: THE HARVEST LAUNCH WRAPPER (M11-8's one-command call —
# the S30-9 launch conditions encoded in ONE auditable place):
#   1. THE PREFLIGHT FIRST — any refusal (tmp inodes, a corrupt
#      corpus, an unresolvable provider) stops the launch, named;
#   2. THE FULL-CORPUS ENV — CAPYBASE_SKIP_SIZE_GUARD=1 set
#      deliberately and visibly (the shard-4 incident: 80/167
#      cases ran, exit 0, looked complete);
#   3. exec the live harness with the passthrough args.
#
# Usage:
#   scripts/harvest_launch.sh <provider> [harness args...]
#   DRY_RUN=1 scripts/harvest_launch.sh <provider> [...]  # print only
#   PREFLIGHT=<stub.py> ...                # the pin seam (a PYTHON stub)
set -euo pipefail

if [[ $# -lt 1 ]]; then
    echo "usage: $0 <provider> [harness args...]" >&2
    exit 2
fi
PROVIDER="$1"; shift || true
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFLIGHT="${PREFLIGHT:-$REPO/scripts/harvest_preflight.py}"

# S30-129b: forward the run's OWN --out to the preflight (both
# argument forms) — the writability check must see where the run
# will actually write, not the default path. Scanning a COPY:
# the passthrough args reach the harness untouched.
OUT_FOR_PREFLIGHT=()
_args=("$@")
for ((i = 0; i < ${#_args[@]}; i++)); do
    a="${_args[$i]}"
    if [[ "$a" == "--out" ]] && (( i + 1 < ${#_args[@]} )); then
        OUT_FOR_PREFLIGHT=(--out "${_args[$((i + 1))]}")
    elif [[ "$a" == --out=* ]]; then
        OUT_FOR_PREFLIGHT=(--out "${a#--out=}")
    fi
done

echo "== the harvest preflight (the launch conditions) =="
if [[ ${#OUT_FOR_PREFLIGHT[@]} -gt 0 ]]; then
    python3 "$PREFLIGHT" --provider "$PROVIDER" \
        "${OUT_FOR_PREFLIGHT[@]}"
else
    python3 "$PREFLIGHT" --provider "$PROVIDER"
fi

# The FULL-corpus env: the size guard must be skipped deliberately
# and VISIBLY — never silently (the shard-4 incident class).
export CAPYBASE_SKIP_SIZE_GUARD=1

if [[ "${DRY_RUN:-0}" == "1" ]]; then
    echo "== DRY_RUN: would exec =="
    echo "env CAPYBASE_SKIP_SIZE_GUARD=1 python3" \
         "$REPO/scripts/live_eval_realworld.py --provider" \
         "$PROVIDER $*"
    exit 0
fi

echo "== launching the harvest: provider=$PROVIDER =="
exec python3 "$REPO/scripts/live_eval_realworld.py" \
    --provider "$PROVIDER" "$@"
