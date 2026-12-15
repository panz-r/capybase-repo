"""No script takes a path under /tmp by default.

`/tmp` is RAM on the machine this project runs on: its content counts
against the memory and leaves with a reboot. Every scratch root lives under
`/var/tmp`. Twelve defaults still named `/tmp` — a results file, a census, a
memory directory, a scenario's scratch — so a script run by hand without the
option wrote to RAM.

A path spelled as a value in code is a default. A mention in prose is not:
a comment, a docstring or a message that talks about `/tmp` stays. One seat
names the old root as a value on purpose, and stands named here.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

#: A /tmp path spelled as a value: a quote, then /tmp, then a slash or the
#: closing quote.
VALUE = re.compile(r"""["']/tmp(?:/|["'])""")

#: (file, a part of the line) that may spell such a value, with its reason.
#: A part that is gone fails the pin, so the list says what the tree holds.
ALLOWED = {
    ("run_scenario_batch.py", '_roots = {"/tmp"'):
        "the sweep of orphaned worktrees covers both eras' roots: runs "
        "before the law planted their trees under /tmp",
}

FOLDERS = (("scripts", "*.py"), ("scripts", "*.sh"), ("corpus", "*.py"))


def test_no_script_takes_a_tmp_path_by_default():
    offenders = []
    used = set()
    for folder, pattern in FOLDERS:
        for path in sorted((REPO / folder).glob(pattern)):
            lines = path.read_text(encoding="utf-8").split("\n")
            for number, line in enumerate(lines, 1):
                if not VALUE.search(line):
                    continue
                named = next((key for key in ALLOWED
                              if key[0] == path.name and key[1] in line), None)
                if named is None:
                    offenders.append(f"{path.relative_to(REPO)}:{number}: "
                                     f"{line.strip()[:70]}")
                else:
                    used.add(named)
    assert not offenders, offenders
    assert used == set(ALLOWED), sorted(set(ALLOWED) - used)
