#!/bin/sh
# Bootstrap the commit-message guardrail. core.hooksPath is clone-local
# git configuration — re-run this after every fresh clone.
set -e
git config core.hooksPath hooks

if command -v python3 >/dev/null 2>&1 || command -v python >/dev/null 2>&1; then
    echo "hooks installed (core.hooksPath=hooks); commit-msg validator ready."
else
    echo "hooks installed, but no python3/python found on PATH:"
    echo "format validation will be SKIPPED until a Python 3 interpreter"
    echo "is available. The hook fails open (warn, never blocks)."
fi
echo
echo "Boundary: passing the commit-msg hook certifies FORMATTING only."
echo "It does not certify that the message accurately describes the diff,"
echo "that the commit is causally coherent, or that verification claims"
echo "are true. Those are the author's responsibility (AGENTS.md)."
