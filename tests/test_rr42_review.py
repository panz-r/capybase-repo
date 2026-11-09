"""Round 42 REVIEW-PASS pins (the inspection of the REVIEW-REPORT-30
fixes, 3100a75b..23248c92). Each pin is RED at HEAD 23248c92
(stash-verified) and green after; test-tier repairs are sabotage-verified
instead."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------------------
# Review 1: the RR42-26 masker reads only the file's own comment syntax
# ---------------------------------------------------------------------------

def test_review1_floor_division_is_code_not_a_comment():
    # the RR42-26 regression: the language-agnostic `//` mask read
    # Python's floor division as a comment, hid `per_page`, and the
    # loser's line read ADOPTED (pre-RR42-26 it read absent)
    from capybase.subsumption_evidence import classify_loser_delta
    d = classify_loser_delta(
        "def f():\n    ratio = total_count\n    return 0\n",
        "def f():\n    ratio = total_count // per_page\n    return 0\n",
        "def f():\n    return 0\n", language="python", path="m.py")
    assert d.adopted == [] and len(d.absent) == 1, d
    # Lua's `//` is floor division too (its comments are `--`)
    d = classify_loser_delta(
        "function f()\n  ratio = total_count\nend\n",
        "function f()\n  ratio = total_count // per_page\nend\n",
        "function f()\nend\n", language="lua", path="m.lua")
    assert d.adopted == [] and len(d.absent) == 1, d


def test_review1_each_language_masks_its_own_comments():
    from capybase.subsumption_evidence import classify_loser_delta
    # a Python `#` comment mention never adopts (RR42-26's law, kept)
    d = classify_loser_delta(
        "def f():\n    tick()\n    # TODO: wire scheduler_state later\n",
        "def f():\n    tick()\n    scheduler_state = True\n",
        "def f():\n    tick()\n", language="python", path="m.py")
    assert d.adopted == [] and len(d.absent) == 1, d
    # neither does a Lua `--` comment mention (the `--` leads now mask)
    d = classify_loser_delta(
        "function run()\n  tick()\n  -- TODO: wire scheduler_state later\nend\n",
        "function run()\n  tick()\n  scheduler_state = true\nend\n",
        "function run()\n  tick()\nend\n", language="lua", path="r.lua")
    assert d.adopted == [] and len(d.absent) == 1, d
    # control: a real Python use in the winner still adopts
    d = classify_loser_delta(
        "def f():\n    tick()\n    use(scheduler_state)\n",
        "def f():\n    tick()\n    scheduler_state = True\n",
        "def f():\n    tick()\n", language="python", path="m.py")
    assert len(d.adopted) == 1, d


def test_review1_block_comments_span_lines_and_lex_before_quotes():
    from capybase.subsumption_evidence import classify_loser_delta
    base = "void run() {\n    tick();\n}\n"
    loser = "void run() {\n    tick();\n    if (scheduler_state) {\n}\n"
    # the winner mentions the identifier only inside a MULTI-LINE doc
    # comment — the per-line masker left the inner line as code and the
    # loser's real use read ADOPTED
    winner = ("void run() {\n    tick();\n    /*\n"
              "     * TODO: wire scheduler_state in later\n     */\n}\n")
    d = classify_loser_delta(winner, loser, base, language="c", path="r.c")
    assert d.adopted == [] and len(d.absent) == 1, d
    # an apostrophe inside a block comment paired with the line's later
    # quote when strings were stripped first: `scheduler_state` vanished
    # and the leftover comment words "adopted" the line
    d = classify_loser_delta(
        "void g() {\n    wouldn(xyzw);\n}\n",
        "void g() {\n    /* wouldn't */ scheduler_state = 'xyzw';\n}\n",
        "void g() {\n}\n", language="c", path="g.c")
    assert d.adopted == [] and len(d.absent) == 1, d


# ---------------------------------------------------------------------------
# Review 2: the SBCR skeleton filler reads git's labeled markers (RF-871)
# ---------------------------------------------------------------------------

_FORGED_BASE = "keep1\n<<<<<<< example\nkeep2\nkeep3\n"


def _forged_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="doc.txt", unit_id="doc.txt:1:0",
        language=None, original_worktree_text=_FORGED_BASE,
        base=ConflictSide(label="BASE", text=_FORGED_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=_FORGED_BASE.replace(
                                 "keep3", "OURS line\nkeep3")),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=_FORGED_BASE.replace(
                                  "keep3", "THEIRS line\nkeep3")),
        structural_metadata={})


def test_review2_marker_shaped_content_survives_the_combination_search():
    # RR42-02's labeled parser reads this add/add block correctly; the
    # filler's SHAPE walk then opened a region at the content line
    # `<<<<<<< example` and swallowed `keep2` up to git's real closer —
    # HEAD returned 'keep1\nOURS line\nTHEIRS line\nkeep3\n' (pre-RR42-02
    # the same input declined)
    from capybase.sbcr import resolve_by_combination_search
    r = resolve_by_combination_search(_forged_unit(), seed=1)
    assert r.text is not None, r
    lines = r.text.split("\n")
    assert lines[:3] == ["keep1", "<<<<<<< example", "keep2"], r.text
    assert lines[-2:] == ["keep3", ""], r.text
    assert sorted(lines[3:5]) == ["OURS line", "THEIRS line"], r.text


def test_review2_labeled_fill_contract():
    from capybase.sbcr import _fill_skeleton
    labels = ("capy-ours-n", "capy-base-n", "capy-theirs-n")
    block = ("<<<<<<< capy-ours-n\no\n||||||| capy-base-n\n=======\n"
             "t\n>>>>>>> capy-theirs-n\n")
    skel = "a\n<<<<<<< example\nb\n" + block + "c\n"
    # git's own block is filled; the forged opener and `b` are content
    assert _fill_skeleton(skel, ["F"], labels) == \
        "a\n<<<<<<< example\nb\nF\nc\n"
    # RR16-30's leak law, by label: an unfilled git block still declines
    assert _fill_skeleton(skel + block, ["F"], labels) is None
    # and a surplus fill still declines
    assert _fill_skeleton(skel, ["F", "G"], labels) is None
