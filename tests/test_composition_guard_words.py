"""What the both-sides-lossy composition guard counts as kept.

The guard replaces a structural composition that carries under half of
what BOTH sides added with the era vote's wholesale side. It used to
count whole lines: a side's hunk line kept only if the buffer held it
verbatim. On a conflict that is one line both sides edited at different
tokens — the target adding a qualifier, the series changing a type —
the right merge is a line in neither side, so the count read a third of
each side on a two-unit file and the wholesale side replaced a
composition that was the human's own. The count is in words now, of what
each side added. These tests drive the shapes in new text.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from capybase.composition_guard import (
    _side_keep_ratios, composition_fallback)
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import Config
from capybase.orchestrator import CandidateResolution, Orchestrator, StepResult

_LABELS = dict(base="BASE", current="CURRENT_UPSTREAM_SIDE",
               replayed="REPLAYED_COMMIT_SIDE")
_PATH = "src/lookup.c"

#: A small C file with two conflict blocks. Block 0 is one line both sides
#: edited at different tokens; block 1 is two lines, each side another one.
_HEAD = "/* lookup */\n#include \"lookup.h\"\n\n"
_TAIL = "\n/* end */\n"
_BASE_0 = "int tally(const row *r)\n"
_CUR_0 = "long tally(const row *r)\n"                  # the target: another type
_REP_0 = "int tally(const row *r, int deep)\n"         # the series: a parameter
_BOTH_0 = "long tally(const row *r, int deep)\n"       # the human's line
_BASE_1 = "node *find(const tree *t,\n       int key)\n"
_CUR_1 = "node *find(const tree *t, void *ctx,\n       int key)\n"
_REP_1 = "node *find(const tree *t,\n       long key)\n"
_BOTH_1 = "node *find(const tree *t, void *ctx,\n       long key)\n"


def _marker(after_include: str = "") -> str:
    def block(cur, base, rep):
        return (f"<<<<<<< HEAD\n{cur}||||||| base\n{base}=======\n{rep}"
                f">>>>>>> topic\n")
    return (_HEAD + after_include + block(_CUR_0, _BASE_0, _REP_0) + "\n"
            + block(_CUR_1, _BASE_1, _REP_1) + _TAIL)


def _units(marker: str | None = None) -> "list[ConflictUnit]":
    marker = marker or _marker()
    lines = marker.split("\n")
    spans, i = [], 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            lo = i
            while not lines[i].startswith(">>>>>>>"):
                i += 1
            spans.append((lo, i))
        i += 1
    sides = [(_BASE_0, _CUR_0, _REP_0), (_BASE_1, _CUR_1, _REP_1)]
    return [ConflictUnit(
        session_id="s", step_index=1, path=_PATH, language="c",
        unit_id=f"{_PATH}:1:{n}", marker_span=spans[n],
        base=ConflictSide(label=_LABELS["base"], text=b),
        current=ConflictSide(label=_LABELS["current"], text=c),
        replayed=ConflictSide(label=_LABELS["replayed"], text=r),
        original_worktree_text=marker)
        for n, (b, c, r) in enumerate(sides)]


def _accepted(units, texts, model="structural"):
    return [(u, CandidateResolution(
        candidate_id=f"{u.unit_id}:c", unit_id=u.unit_id, model_name=model,
        prompt_version="v", resolved_text=text))
        for u, text in zip(units, texts)]


def _splice(marker: str, units, texts) -> str:
    """The marker file with each unit's block replaced by its text."""
    lines = marker.split("\n")
    out, prev = [], 0
    for u, text in zip(units, texts):
        lo, hi = u.marker_span
        out.extend(lines[prev:lo])
        out.extend(text.splitlines())
        prev = hi + 1
    out.extend(lines[prev:])
    return "\n".join(out)


def _compose(texts) -> str:
    return _splice(_marker(), _units(), texts)


_ERA = {"vote": "current", "cur_hits": 3, "rep_hits": 1,
        "cur_churn": 40.0, "rep_churn": 6.0}


def test_the_merge_of_both_sides_edits_on_one_line_is_carried():
    """Each unit composed as the human did: block 0 carries the target's
    type and the series' parameter, block 1 each side's line. The count
    is whole for both sides and the guard stands back. Whole-line
    membership read 0.3333 / 0.3333 here — under the 0.5 bar."""
    accepted = _accepted(_units(), [_BOTH_0, _BOTH_1])
    buffer = _compose([_BOTH_0, _BOTH_1])
    assert _side_keep_ratios(buffer, accepted) == (1.0, 1.0)
    assert composition_fallback(buffer, accepted, _ERA) is None


def test_one_side_dropped_whole_is_no_loss_the_guard_judges():
    """The bar is both sides: a composition that carries the target's
    every addition and none of the series' stands (the era vote and the
    other gates have their own say on it)."""
    accepted = _accepted(_units(), [_CUR_0, _CUR_1])
    buffer = _compose([_CUR_0, _CUR_1])
    keep = _side_keep_ratios(buffer, accepted)
    assert keep[0] == 1.0 and keep[1] == 0.0
    assert composition_fallback(buffer, accepted, _ERA) is None


def test_a_word_counted_where_the_unit_lands_not_elsewhere_in_the_file():
    """Both units composed as fragments that carry neither side's
    additions — but the file's other lines happen to hold the very words
    (declarations of both functions in the head). The words are counted
    in the unit's own text, so the additions read as dropped on both
    sides and the guard replaces the buffer with the era side."""
    marker = _marker(after_include=(
        "long tally(const row *r, int deep);\n"
        "node *find(const tree *t, void *ctx, long key);\n"))
    units = _units(marker)
    frag = ["/* gone */\n", "/* gone too */\n"]
    accepted = _accepted(units, frag)
    buffer = _splice(marker, units, frag)
    for word in ("long", "deep", "ctx"):
        assert word in buffer            # elsewhere: in the head's declarations
    keep = _side_keep_ratios(buffer, accepted)
    assert keep == (0.0, 0.0)
    fb = composition_fallback(buffer, accepted, _ERA)
    assert fb is not None
    replacement, event, payload = fb
    assert event == "composition_lossy_wholesale_fallback"
    assert payload["current_keep"] < 0.5 and payload["replayed_keep"] < 0.5
    assert replacement == _splice(marker, units, [u.current.text for u in units])


def test_a_buffer_changed_after_the_composition_is_read_as_a_whole():
    """The buffer no longer holds a unit's resolution: something changed
    it after the composition, and the unit has no place in it. Its words
    are counted in the whole buffer — the lenient reading."""
    accepted = _accepted(_units(), [_BOTH_0, _BOTH_1])
    elsewhere = ("int tally(const row *r)\n\n" + _BOTH_0 + _BOTH_1 + "\n")
    keep = _side_keep_ratios(elsewhere, accepted)
    assert keep == (1.0, 1.0)
    assert composition_fallback(elsewhere, accepted, _ERA) is None


def test_a_side_that_added_no_word_has_nothing_the_guard_can_weigh():
    """A side whose only change is layout added no word: there is nothing
    of it the count can find dropped, and the guard stands back."""
    base = "int tally(const row *r)\n"
    units = [ConflictUnit(
        session_id="s", step_index=1, path=_PATH, language="c",
        unit_id=f"{_PATH}:1:0", marker_span=(4, 8),
        base=ConflictSide(label=_LABELS["base"], text=base),
        current=ConflictSide(label=_LABELS["current"],
                             text="int  tally( const row *r )\n"),
        replayed=ConflictSide(label=_LABELS["replayed"], text=_REP_0),
        original_worktree_text=_marker())]
    accepted = _accepted(units, [_REP_0])          # the series' line, as is
    buffer = _HEAD + _REP_0 + _TAIL
    assert _side_keep_ratios(buffer, accepted) is None
    assert composition_fallback(buffer, accepted, _ERA) is None


def _orch(repo: Path) -> Orchestrator:
    repo.mkdir(parents=True)
    subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"],
                   check=True, capture_output=True)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch._v1_snapshot = None
    return orch


def test_the_write_seat_lands_the_merge_of_both_sides(tmp_path):
    """WIRING: through the write seat, with the era vote naming the
    target as it did on the recorded cases, the composition of both
    sides' edits is what lands; no fallback event is journaled."""
    orch = _orch(tmp_path / "r")
    target = Path(orch.git.repo) / _PATH
    target.parent.mkdir(parents=True)
    target.write_text(_marker())
    orch._step_file_era = {_PATH: _ERA}
    buffer = _compose([_BOTH_0, _BOTH_1])
    orch._write_and_stage(_PATH, buffer, StepResult(step_index=1),
                          accepted=_accepted(_units(), [_BOTH_0, _BOTH_1]))
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert not [k for k in kinds if k.startswith("composition_lossy_")]
    assert "file_written" in kinds
    assert target.read_text() == buffer
    assert _BOTH_0 in target.read_text() and _BOTH_1 in target.read_text()


def test_marker_unit_uses_hunk_base_not_whole_stage1_blob():
    """Real extracted marker units store the whole stage-1 file in u.base.text
    and the hunk base in marker_base_text (or diff3_refined['base']). Using
    u.base.text hides additions made of words that appear elsewhere in the
    file (like 'int err = 0;')."""
    whole_base = (
        "int helper(void) { int err = 0; int rc = 0; return err + rc; }\n" * 10
        + "void compute(void);\n"
    )
    hunk_base = "void compute(void);\n"
    cur_hunk = "void compute(void);\nint err = 0;\n"
    rep_hunk = "void compute(void);\nint rc = 0;\n"

    u_marker = ConflictUnit(
        session_id="s", step_index=1, path=_PATH, language="c",
        unit_id=f"{_PATH}:1:0", marker_span=(10, 16),
        marker_base_text=hunk_base,
        base=ConflictSide(label="BASE", text=whole_base, blob_oid="a" * 40),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_hunk),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_hunk),
        original_worktree_text=whole_base,
    )
    # Lossy buffer drops BOTH sides' added lines (keeps only base line)
    lossy = _accepted([u_marker], [hunk_base])
    ratios = _side_keep_ratios(hunk_base, lossy)
    assert ratios is not None
    assert ratios == (0.0, 0.0)

    # Same via diff3_refined['base'] when marker_base_text is absent
    u_refined = ConflictUnit(
        session_id="s", step_index=1, path=_PATH, language="c",
        unit_id=f"{_PATH}:1:1", marker_span=(10, 16),
        marker_base_text="",
        base=ConflictSide(label="BASE", text=whole_base, blob_oid="a" * 40),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_hunk),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_hunk),
        original_worktree_text=whole_base,
        structural_metadata={"diff3_refined": {"base": hunk_base}},
    )
    assert _side_keep_ratios(hunk_base, _accepted([u_refined], [hunk_base])) == (0.0, 0.0)

    # Neither marker_base_text nor diff3_refined with a whole-file base -> decline
    u_no_hunk_base = ConflictUnit(
        session_id="s", step_index=1, path=_PATH, language="c",
        unit_id=f"{_PATH}:1:2", marker_span=(10, 16),
        marker_base_text="",
        base=ConflictSide(label="BASE", text=whole_base, blob_oid="a" * 40),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_hunk),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_hunk),
        original_worktree_text=whole_base,
    )
    assert _side_keep_ratios(hunk_base, _accepted([u_no_hunk_base], [hunk_base])) is None

