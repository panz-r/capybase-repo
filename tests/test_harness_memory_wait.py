"""A run waits for the machine's memory at each step (2026-12-15).

The floor used to be a launch condition: the preflight refused a start on a
machine with less available, so a long run on a shared machine could not
start at all while other work held its memory. The user's direction: the
preflight records the reading and goes on, and the run waits, at each step,
until the floor is met. The floor is 7 GB since the cases that needed more
have left the corpus.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import live_eval_realworld as lev  # noqa: E402

from capybase import memory_floor  # noqa: E402


def _clock(monkeypatch, readings: list[float]) -> list[float]:
    """A step's world: the available memory is read from ``readings`` in
    order, a sleep moves the clock by its argument, and the sleeps are
    returned."""
    left = iter(readings)
    slept: list[float] = []
    clock = {"t": 0.0}

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        clock["t"] += seconds

    monkeypatch.setattr(lev, "available_memory_gb", lambda: next(left))
    monkeypatch.setattr(lev.time, "sleep", sleep)
    monkeypatch.setattr(lev.time, "monotonic", lambda: clock["t"])
    monkeypatch.delenv(memory_floor.FLOOR_SETTING, raising=False)
    return slept


def test_the_floor_is_seven_gigabytes(monkeypatch):
    monkeypatch.delenv(memory_floor.FLOOR_SETTING, raising=False)
    assert memory_floor.MEM_MIN_AVAILABLE_GB == 7.0
    assert memory_floor.memory_floor_gb() == 7.0


def test_the_floor_reads_its_setting(monkeypatch):
    monkeypatch.setenv(memory_floor.FLOOR_SETTING, "12.5")
    assert memory_floor.memory_floor_gb() == 12.5
    with pytest.raises(ValueError):
        monkeypatch.setenv(memory_floor.FLOOR_SETTING, "soon")
        memory_floor.memory_floor_gb()


def test_the_reading_is_what_is_available_not_what_is_free(tmp_path):
    sample = tmp_path / "meminfo"
    sample.write_text("MemTotal:       10000000 kB\n"
                      "MemFree:          100000 kB\n"
                      "MemAvailable:    7000000 kB\n")
    assert memory_floor.available_memory_gb(str(sample)) == 7000000 / (1 << 20)
    bare = tmp_path / "bare"
    bare.write_text("MemTotal:       10000000 kB\n")
    with pytest.raises(StopIteration):
        memory_floor.available_memory_gb(str(bare))
    with pytest.raises(OSError):
        memory_floor.available_memory_gb(str(tmp_path / "absent"))


def test_a_step_under_the_floor_waits_until_it_is_met(monkeypatch, capsys):
    slept = _clock(monkeypatch, [4.0, 6.9, 7.0])
    waited = lev._wait_for_available_memory("[1/3] case-x")
    assert slept == [lev._MEMORY_WAIT_POLL_S] * 2
    assert waited == 2 * lev._MEMORY_WAIT_POLL_S
    out = capsys.readouterr().out
    assert "case-x: 4.0 GB available, under the 7.0 GB floor — waiting" in out
    assert "case-x: 7.0 GB available after 30s" in out


def test_a_long_wait_says_so(monkeypatch, capsys):
    note = lev._MEMORY_WAIT_NOTE_S
    polls = note // lev._MEMORY_WAIT_POLL_S
    slept = _clock(monkeypatch, [4.0] + [4.0] * polls + [9.5])
    lev._wait_for_available_memory("case-y")
    assert len(slept) == polls + 1
    out = capsys.readouterr().out
    assert out.count("still waiting") == 1, out
    assert f"case-y: still waiting, 4.0 GB available after {note // 60} min" in out
    assert f"case-y: 9.5 GB available after {note + lev._MEMORY_WAIT_POLL_S}s" in out


def test_a_step_over_the_floor_does_not_wait(monkeypatch, capsys):
    slept = _clock(monkeypatch, [20.0])
    assert lev._wait_for_available_memory("case-z") == 0.0
    assert slept == [] and capsys.readouterr().out == ""


def test_a_reading_that_cannot_be_taken_is_named_and_not_waited_on(
        monkeypatch, capsys):
    def unreadable() -> float:
        raise OSError("gone")

    monkeypatch.setattr(lev, "available_memory_gb", unreadable)
    monkeypatch.setattr(lev.time, "sleep",
                        lambda s: pytest.fail("nothing was read; nothing is waited on"))
    assert lev._wait_for_available_memory("case-w") == 0.0
    assert "case-w: the available memory cannot be read (OSError)" in capsys.readouterr().out


def test_the_case_loop_waits_before_each_case():
    """The wait stands at the top of the case loop, before the case's line
    is printed. A child of the per-case isolation skips it: its parent
    waited, and the parent's wall on the child is already running."""
    source = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    loop = re.search(r"^    for i, case in enumerate\(cases, 1\):\n", source, re.M)
    assert loop is not None
    wait = source.index("_wait_for_available_memory(", loop.start())
    first_line = source.index('print(f"[{i}/{len(cases)}] {case.id}', loop.start())
    assert loop.start() < wait < first_line
    between = source[loop.start():wait]
    assert 'os.environ.get("CAPYBASE_CASE_CHILD") != "1"' in between
    assert source.count("_wait_for_available_memory(") == 2   # the seat and its own definition
