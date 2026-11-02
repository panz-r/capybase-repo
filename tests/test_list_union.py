"""List-union (S27-48): name-list conflicts resolve to the current
side's lines + the replayed side's additions (target dedups respected).
Offline policy across all libuv list blocks: 104/141 exact, the rest
within ~1 line; zero blocks drop a replayed addition.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.list_union import (  # noqa: E402
    propose_list_union, is_list_file_path,
)


BASE = "Ann A <a@example.com>\nBob B <b@example.com>\nCara C <c@example.com>\n"


def test_path_gate():
    assert is_list_file_path("AUTHORS")
    assert is_list_file_path("doc/AUTHORS.txt")
    assert is_list_file_path(".mailmap")
    assert is_list_file_path("Mailmap.md")
    assert is_list_file_path("CONTRIBUTORS")
    assert not is_list_file_path("README.md")        # prose, not a list
    assert not is_list_file_path("src/main.rs")
    assert not is_list_file_path("AUTHORS.old.txt")  # unknown extension


def test_fires_and_takes_replayed_additions():
    cur = BASE + "Dee D <d@example.com>\n"
    rep = BASE + "Eli E <e@example.com>\n"
    r = propose_list_union("AUTHORS", BASE, cur, rep)
    assert r.resolved, r.reason
    lines = r.text.splitlines()
    assert "Dee D <d@example.com>" in lines
    assert "Eli E <e@example.com>" in lines
    # sorted sides → sorted output
    keys = [l.casefold() for l in lines]
    assert keys == sorted(keys)


def test_current_removals_are_respected_not_unioned_back():
    # The target deduped Cara out; the replayed side never saw that edit.
    cur = "Ann A <a@example.com>\nBob B <b@example.com>\nDee D <d@example.com>\n"
    rep = BASE + "Eli E <e@example.com>\n"
    r = propose_list_union("AUTHORS", BASE, cur, rep)
    assert r.resolved
    assert "Cara" not in r.text  # the target's removal survives
    assert "Eli E <e@example.com>" in r.text


def test_declines_when_replayed_adds_nothing():
    cur = BASE + "Dee D <d@example.com>\n"
    r = propose_list_union("AUTHORS", BASE, cur, BASE)
    assert not r.resolved
    assert "adds nothing" in r.reason


def test_declines_non_list_path():
    r = propose_list_union("README.md", BASE, BASE + "x <x@x>\n", BASE + "y <y@y>\n")
    assert not r.resolved
    assert r.reason == "path is not a list file"


def test_unsorted_sides_keep_current_order_and_append():
    cur = "Zed Z <z@example.com>\nAnn A <a@example.com>\n"
    rep = "Bob B <b@example.com>\nNew N <n@example.com>\n"
    base = "Bob B <b@example.com>\n"
    r = propose_list_union(".mailmap", base, cur, rep)
    assert r.resolved
    lines = r.text.splitlines()
    # current order preserved; the replayed addition appended (not sorted)
    assert lines[0].startswith("Zed")
    assert lines[-1] == "New N <n@example.com>"


def test_duplicate_additions_collapse():
    # Both sides added the same name (differing whitespace) — one entry.
    cur = BASE + "Dee  D <d@example.com>\n"
    rep = BASE + "Dee D <d@example.com>\n"
    r = propose_list_union("AUTHORS", BASE, cur, rep)
    # replayed's add duplicates current's → nothing new to union → decline
    assert not r.resolved


def test_rr11_50_additions_join_their_run_by_key():
    """RR11-50 (fails pre-fix): the sorted-merge flushed each run of
    cur_lines BEFORE the additions were ever seen (cur + adds
    concatenation) — every replayed addition landed in the LAST run:
    Aaron sorted against Zach at the file's bottom, out of order, and
    the global sort invariant broke on any file with a blank line.
    Each addition now joins the FIRST run whose max key is >= its key
    (the first run that could hold it in sorted position); past every
    run's max, the last run."""
    from capybase.list_union import propose_list_union as P
    out = P("AUTHORS", "", "Alice\nBob\nCharlie\n\nZach\n",
            "Aaron\nZach\n")
    assert out.text == "Aaron\nAlice\nBob\nCharlie\n\nZach\n"
    out2 = P("AUTHORS", "", "Alice\nBob\nCharlie\n\nZach\n", "Zelda\n")
    assert out2.text == "Alice\nBob\nCharlie\n\nZach\nZelda\n"
    out3 = P("AUTHORS", "", "Alice\nBob\n", "Aardvark\n")
    assert out3.text == "Aardvark\nAlice\nBob\n"


def test_rr14_20_empty_current_forms_its_own_runs():
    """RR14-20 (fails pre-fix with IndexError): an empty (or
    blank-only) current side has no run to join — nonempty[-1]
    crashed the codec and the resolution step. The additions form
    the file's own runs, rendered sorted."""
    from capybase.list_union import propose_list_union as P
    r = P("AUTHORS", "", "", "Mallory Knox\nZed Aorta\n")
    # RR22-06 pin evolution (explicit finding rationale): replayed's
    # POSIX trailing newline is no longer dropped on empty current —
    # the old render was internally inconsistent (the blank-only
    # current case below KEPT it, the empty case dropped it).
    assert r.text == "Mallory Knox\nZed Aorta\n"
    r2 = P("AUTHORS", "", "\n\n", "Mallory Knox\nZed Aorta\n")
    assert r2.text == "Mallory Knox\nZed Aorta\n"
    # control: the normal one-run merge is unchanged
    r3 = P("AUTHORS", "Aaron Aardvark\n", "Aaron Aardvark\n",
           "Zed Aorta\n")
    assert r3.text == "Aaron Aardvark\nZed Aorta\n"


def test_rr16_11_blank_current_additions_render_sorted():
    """RR16-11 — BOTH LEGS UNREACHABLE, frozen with hardening: leg 2's
    singleton-run rendering ([[add] for add in rep_adds]) is provably
    byte-identical to one sorted run — the branch's gate (_is_sorted)
    keys by casefold, the SAME key the runs sort by, and rep_adds is a
    subsequence of the sorted replayed side, so singleton arrival order
    IS casefold order (no input reaches a divergence). Leg 1's
    multi-section A-Z file (Zach then Bob) fails _is_sorted and never
    reaches the run machinery at all — additions append verbatim,
    sections intact. The singleton list is now one sorted run (the
    clearer invariant, robust if the gate's key ever diverges from the
    render key); behavior frozen on both shapes."""
    # the reachable victim: both sides sorted, current blank
    r = propose_list_union("AUTHORS", "", "", "Alice\nZach\n")
    # RR22-06 pin evolution: replayed's trailing newline preserved
    assert r.text == "Alice\nZach\n"
    # casefold ordering within the single run
    r2 = propose_list_union("AUTHORS", "", "", "Alice\nbob\nZach\n")
    assert r2.text == "Alice\nbob\nZach\n"
    # control: the normal single-run join is unchanged
    r3 = propose_list_union("AUTHORS", "Alice\nZach\n", "Alice\nZach\n",
                            "Alice\nBob\nZach\n")
    assert r3.text == "Alice\nBob\nZach\n"  # trailing newline preserved
    # leg-1 control: a NON-jointly-sorted multi-section file bypasses
    # the run machinery entirely — additions append, sections intact
    cur = "Authors:\nAlice\nZach\n\nContributors:\nBob\n"
    rep = cur + "Charlie\n"
    r4 = propose_list_union("AUTHORS", cur, cur, rep)
    assert r4.text.endswith("Charlie\n")
    assert r4.text.count("Contributors:") == 1


def test_rr22_06_sections_sort_per_run_and_newline_follows_either_side():
    """RR22-06 (both legs fail pre-fix): _is_sorted demanded GLOBAL
    monotonicity, so a sectioned list file (every section internally
    sorted, sections not globally ordered — Maintainers then
    Contributors) fell to raw concatenation and replayed's additions
    landed at the file bottom outside their sections; and the trailing
    newline keyed on current alone — an empty current dropped
    replayed's POSIX ending."""
    cur = "# Maintainers\nAlice\nZach\n\n# Contributors\nCharlie\nDavid\n"
    rep = "# Maintainers\nAlice\nBob\nZach\n\n# Contributors\nCharlie\nDavid\n"
    base = cur
    r = propose_list_union("AUTHORS", base, cur, rep)
    lines = r.text.splitlines()
    # Bob joins the Maintainers run, sorted inside it — not the bottom
    assert lines[:4] == ["# Maintainers", "Alice", "Bob", "Zach"]
    assert "Charlie" in lines and "David" in lines
    assert lines[-1] == "David"  # no bottom-of-file appendage
    assert r.text.endswith("\n")
    # a properly-sorted replayed addition (Dan inside Contributors)
    # takes the run-join path: it lands in the FIRST run whose max
    # key can hold it (the run heuristic's known section imprecision —
    # Maintainers' Zach precedes Dan alphabetically), sorted within
    # its run, never dumped at the file bottom
    rep2 = ("# Maintainers\nAlice\nZach\n\n"
            "# Contributors\nCharlie\nDan\nDavid\n")
    r2 = propose_list_union("AUTHORS", base, cur, rep2)
    lines2 = r2.text.splitlines()
    assert lines2[:4] == ["# Maintainers", "Alice", "Dan", "Zach"]
    assert lines2[-3:] == ["# Contributors", "Charlie", "David"]
    # within-run sortedness holds everywhere post-fix
    runs, cur_run = [], []
    for ln in r2.text.splitlines():
        if ln.strip():
            cur_run.append(ln.casefold())
        elif cur_run:
            runs.append(cur_run)
            cur_run = []
    if cur_run:
        runs.append(cur_run)
    assert all(run == sorted(run) for run in runs)
    # the newline leg: empty current keeps replayed's ending; neither
    # side asking for one keeps it off (the pinned bare renders)
    assert propose_list_union(
        "AUTHORS", "", "", "Alice\nBob\n").text == "Alice\nBob\n"
    assert propose_list_union(
        "AUTHORS", "", "", "Alice\nBob").text == "Alice\nBob"
    # a genuinely UNSORTED run still bypasses the run machinery
    cur3 = "Authors:\nAlice\nZach\n\nContributors:\nBob\n"
    r3 = propose_list_union("AUTHORS", cur3, cur3, cur3 + "Charlie\n")
    assert r3.text.endswith("Charlie\n")


def test_rr24_41_crlf_convention_survives_the_union():
    """RR24-41 (fails pre-fix): splitlines strips BOTH endings and
    the join hardcoded bare "\\n" — one added author rewrote every
    CRLF line of the file to LF (whole-file churn, safecrlf
    rejections). Either side speaking CRLF sets the convention."""
    from capybase.list_union import propose_list_union

    res = propose_list_union(
        "AUTHORS", "Alice\r\nCharlie\r\n",
        "Alice\r\nCharlie\r\nDavid\r\n", "Alice\r\nBob\r\nCharlie\r\n")
    assert res.text == "Alice\r\nBob\r\nCharlie\r\nDavid\r\n"

    # LF inputs byte-identical to today's renders
    res2 = propose_list_union(
        "AUTHORS", "Alice\nCharlie\n",
        "Alice\nCharlie\nDavid\n", "Alice\nBob\nCharlie\n")
    assert res2.text == "Alice\nBob\nCharlie\nDavid\n"

    # neither side asks for a trailing newline (RR14-20/RR16-11)
    res3 = propose_list_union(
        "AUTHORS", "Alice\nCharlie",
        "Alice\nCharlie\nDavid", "Alice\nBob\nCharlie")
    assert res3.text == "Alice\nBob\nCharlie\nDavid"
