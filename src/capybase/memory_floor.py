"""The memory floor a step of a run waits for.

A case may take a few gigabytes, and the rest of the machine needs room
(2026-11-25, the user's law, after an OOM kill took a trial and the desktop
session down with it). The floor is not a launch condition: a long run
shares the machine with work that comes and goes, so the launch records the
reading and goes on, and the run waits at each step until the floor is met
(2026-12-15, the user's direction). The floor is 7 GB since the cases that
needed more have left the corpus.
"""

from __future__ import annotations

import os

#: Available memory a step needs before it starts, in GiB. Swap is not
#: counted: a step may use none.
MEM_MIN_AVAILABLE_GB = 7.0

#: The setting that moves the floor for a seat that must not depend on the
#: host's load (a test's). A live launch sets nothing and keeps the law's.
FLOOR_SETTING = "CAPYBASE_MEM_MIN_AVAILABLE_GB"


def memory_floor_gb() -> float:
    """The floor: the setting's value when it is set, the law's otherwise.
    A value that is not a number raises ValueError."""
    setting = os.environ.get(FLOOR_SETTING)
    return float(setting) if setting else MEM_MIN_AVAILABLE_GB


def available_memory_gb(meminfo: str = "/proc/meminfo") -> float:
    """MemAvailable in GiB — not MemFree: the file cache is reclaimable.
    Raises OSError when the file cannot be read, StopIteration when it
    carries no MemAvailable line."""
    with open(meminfo, encoding="utf-8") as fh:
        kb = next(int(line.split()[1]) for line in fh
                  if line.startswith("MemAvailable:"))
    return kb / (1 << 20)
