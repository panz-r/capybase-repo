#!/usr/bin/env bash
# A TRIAL IS A FRESH RUN (2026-11-25). Every trial gets a directory of its
# own holding that trial's results, flights, worktrees, scratch, probe memo
# and log, and reads nothing from any earlier trial. Rows of one trial were
# once resumed into a later one, and a probe memo shared through the home
# directory let a later trial classify a case from an earlier trial's record
# instead of running it. The trial program now refuses those mixes itself
# (every results row carries its trial and the verdict rule it was graded
# under); this wrapper makes the clean launch the easy one.
#
# Usage:
#   scripts/launch_trial.sh <provider> [harness args...]      a NEW trial
#   scripts/launch_trial.sh --resume <trial-dir>              continue one
#   DRY_RUN=1 scripts/launch_trial.sh <provider> [...]        print only
#   PREFLIGHT=<stub.py> scripts/launch_trial.sh ...           the pin seam
#   TRIAL_ROOT=<dir>   where trial directories live (/var/tmp/capybase-trials)
#   TRIAL_ID=<id>      name the trial (default: a timestamp id)
#
# A trial is defined once, at launch: its provider, selection and flags are
# recorded in its directory (launch.json), and --resume replays exactly that
# with --skip-existing. Nothing is retyped, so a resumed trial cannot acquire
# another selection. --out, --preserve-flights, --skip-existing and
# --trial-id are the launcher's; passing them is refused.
#
# Scratch (TMPDIR, CAPYBASE_WORKTREE_DIR) lives in the trial directory: /tmp
# is RAM on this box. The directory stays after the trial; its results and
# flights are the trial's record.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ROOT="${TRIAL_ROOT:-/var/tmp/capybase-trials}"
PREFLIGHT="${PREFLIGHT:-$REPO/scripts/harvest_preflight.py}"
PYTHON="${PYTHON:-$REPO/.venv/bin/python}"

usage() {
    echo "usage: $0 <provider> [harness args...]        start a new trial" >&2
    echo "       $0 --resume <trial-dir>                 continue a trial" >&2
    exit 2
}

owned() {
    case "$1" in
        --out|--out=*|--preserve-flights|--preserve-flights=*|\
        --skip-existing|--trial-id|--trial-id=*) return 0 ;;
    esac
    return 1
}

RESUME=0
if [[ "${1:-}" == "--resume" ]]; then
    if [[ $# -ne 2 || -z "${2:-}" ]]; then
        echo "REFUSED: --resume takes exactly one argument, the trial's" >&2
        echo "         directory; its recorded launch is replayed as it was." >&2
        usage
    fi
    if [[ ! -f "$2/launch.json" ]]; then
        echo "REFUSED: $2 is not a trial directory (no launch.json)." >&2
        exit 2
    fi
    RESUME=1
    TRIAL="$(cd "$2" && pwd)"
    # The trial's own launch, exactly as recorded: provider, id, arguments.
    mapfile -d '' -t FIELDS < <("$PYTHON" -c '
import json, sys
d = json.load(open(sys.argv[1]))
sys.stdout.write(d["provider"] + "\0" + d["trial_id"] + "\0"
                 + "\0".join(d["argv"]) + "\0")' "$TRIAL/launch.json")
    if (( ${#FIELDS[@]} < 2 )); then
        echo "REFUSED: $TRIAL/launch.json cannot be read; the trial's own" >&2
        echo "         launch is unknown, so nothing is resumed." >&2
        exit 2
    fi
    PROVIDER="${FIELDS[0]}"
    TRIAL_ID="${FIELDS[1]}"
    set -- "${FIELDS[@]:2}"
else
    if [[ $# -lt 1 || "${1:-}" == --* ]]; then
        usage
    fi
    PROVIDER="$1"; shift
    for a in "$@"; do
        if owned "$a"; then
            echo "REFUSED: $a is the launcher's. A trial's results, flights," >&2
            echo "         id and resume flag live in its directory; --resume" >&2
            echo "         <trial-dir> continues a trial." >&2
            exit 2
        fi
    done
    TRIAL_ID="${TRIAL_ID:-$(date +%Y%m%d-%H%M%S)-$(od -An -N2 -tx1 /dev/urandom | tr -d ' \n')}"
    TRIAL="$ROOT/$TRIAL_ID"
fi

CMD=("$PYTHON" "$REPO/scripts/live_eval_realworld.py"
     --provider "$PROVIDER"
     --trial-id "$TRIAL_ID"
     --out "$TRIAL/results.json"
     --preserve-flights "$TRIAL/flights")
if [[ $RESUME -eq 1 ]]; then
    CMD+=(--skip-existing)
fi
CMD+=("$@")

if [[ "${DRY_RUN:-0}" == "1" ]]; then
    echo "== DRY_RUN: trial $TRIAL_ID in $TRIAL =="
    echo "   TMPDIR=$TRIAL/tmp CAPYBASE_WORKTREE_DIR=$TRIAL/worktrees"
    printf '   %q' "${CMD[@]}"; echo
    exit 0
fi

# The launch conditions first; any refusal stops the launch before a trial
# directory exists. Checked against the trials root: a new trial's directory
# is created only after the preflight passes.
mkdir -p "$ROOT"
echo "== the preflight (the launch conditions) =="
set +e
CHECKS="$(python3 "$PREFLIGHT" --provider "$PROVIDER" \
              --out "$ROOT/results.json")"
CHECKS_RC=$?
set -e
printf '%s\n' "$CHECKS"
if (( CHECKS_RC != 0 )); then
    exit "$CHECKS_RC"
fi

if [[ $RESUME -eq 0 ]]; then
    if [[ -e "$TRIAL" ]]; then
        echo "REFUSED: $TRIAL already exists. A new trial needs a new directory." >&2
        exit 2
    fi
    mkdir "$TRIAL"
    "$PYTHON" - "$REPO" "$TRIAL/launch.json" "$TRIAL_ID" "$PROVIDER" "$@" <<'PY'
import json, subprocess, sys, time
repo, path, trial_id, provider, *argv = sys.argv[1:]


def git(*args):
    return subprocess.run(["git", "-C", repo, *args],
                          capture_output=True, text=True).stdout.strip()


with open(path, "w") as fh:
    json.dump({
        "trial_id": trial_id,
        "provider": provider,
        "argv": argv,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
        # the tree the trial runs on: its results mean nothing without it
        "commit": git("rev-parse", "HEAD"),
        "tree_dirty": bool(git("status", "--porcelain",
                               "--untracked-files=no")),
    }, fh, indent=1)
    fh.write("\n")
PY
    : > "$TRIAL/log.txt"
fi
mkdir -p "$TRIAL/tmp" "$TRIAL/worktrees" "$TRIAL/flights"
printf '%s\n' "$CHECKS" >> "$TRIAL/preflight.txt"

echo "== trial $TRIAL_ID: $TRIAL =="
echo "   log: $TRIAL/log.txt"
export TMPDIR="$TRIAL/tmp"
export CAPYBASE_WORKTREE_DIR="$TRIAL/worktrees"
set +e
"${CMD[@]}" >> "$TRIAL/log.txt" 2>&1
RC=$?
set -e
echo "== trial $TRIAL_ID exited rc=$RC =="
echo "   results: $TRIAL/results.json"
echo "   resume:  scripts/launch_trial.sh --resume $TRIAL"
exit "$RC"
