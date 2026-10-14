"""M12-5c: THE FRAGMENT GUARD at the whole-file side-candidates
family — a span-None candidate IS the file verbatim
(``_resolved_buffer``'s whole-file path), so a fragment side text must
never enter that seat. The live m12-5b trial's two gutters (php-0148:
``current_only_wf``, 2 lines of 1060; sqlite-0103: ``replayed_only_wf``,
2 of 4319 — both VALIDATED by file-level verify, then collapsed the
buffer to the 2-line file the scaffold floor caught) consumed
rebuilt/synthetic whole-file units whose side texts were fragments.
The guard declines the pair at the family — every consumer (the
portfolio, the side-picks, the tree-absent deletion rung) is covered at
once — and the decline rides the journal (``whole_file_side_declined``),
never silence. Empty sides pass (the whole-file delete path); span
units pass untouched (their fragments are by-design); the write-side
scaffold floor remains the belt-and-braces for every other source."""

from __future__ import annotations

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import (
    _resolved_buffer,
    _whole_file_side_candidates,
)

# A real-file shape: enough scaffold to judge (>= 8 nonblank lines
# outside the hunk), one conflict hunk.
FILE = (
    "import os\n"
    "import sys\n"
    "\n"
    "CONST = 41\n"
    "\n"
    "\n"
    "def helper(x):\n"
    "<<<<<<<\n"
    "    return x + CONST\n"
    "=======\n"
    "    return x + CONST + 1\n"
    ">>>>>>>\n"
    "\n"
    "\n"
    "def main():\n"
    "    print(helper(1))\n"
    "\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    main()\n")


def _wf_unit(cur_text: str, rep_text: str):
    """A synthetic whole-file unit — the rebuilt/derived shape the two
    live gutters consumed (span None: its resolved text IS the file)."""
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:1:0", unit_kind="whole_file", marker_span=None,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_text),
        original_worktree_text=FILE)


FULL_CURRENT = FILE.replace(
    "<<<<<<<\n    return x + CONST\n=======\n"
    "    return x + CONST + 1\n>>>>>>>\n",
    "    return x + CONST\n")
FULL_REPLAYED = FILE.replace(
    "<<<<<<<\n    return x + CONST\n=======\n"
    "    return x + CONST + 1\n>>>>>>>\n",
    "    return x + CONST + 1\n")


def test_a_fragment_span_none_side_is_declined():
    """The sqlite-0103/php-0148 live shape: a whole-file unit whose
    side text is a 2-line fragment. Without the guard the candidate
    becomes THE FILE verbatim (a 2-line 'resolution' of a 20-line
    file — the trial's 2-of-4319 shape) and file-level verify passes
    it (a fragment compiles)."""
    unit = _wf_unit(FULL_CURRENT, "int x;\n")
    out = dict(_whole_file_side_candidates([unit]))
    assert "replayed" not in out  # the fragment side declined entirely
    assert "current" in out  # the full side still offered


def test_the_decline_is_observable():
    unit = _wf_unit("int x;\n", FULL_REPLAYED)
    seen = []
    out = _whole_file_side_candidates(
        [unit], on_decline=lambda s, u, sh: seen.append((s, u.unit_id, sh)))
    assert seen and seen[0][0] == "current"
    assert seen[0][1] == "m.py:1:0"
    assert seen[0][2] < 0.10
    assert dict(out).get("replayed")  # the good side untouched


def test_full_sides_and_span_units_and_empty_sides_pass():
    # both sides whole-file-shaped: both offered
    unit = _wf_unit(FULL_CURRENT, FULL_REPLAYED)
    out = dict(_whole_file_side_candidates([unit]))
    assert set(out) == {"current", "replayed"}
    # empty side text: s27-72/73's own law — a side whose EVERY unit
    # text is empty is withheld entirely (git-rm's vacuous-verify
    # hazard); the fragment guard's empty-text pass only matters
    # within multi-unit files (a single empty side = a within-file
    # block deletion, offered by design).
    unit2 = _wf_unit(FULL_CURRENT, "")
    out2 = dict(_whole_file_side_candidates([unit2]))
    assert set(out2) == {"current"}
    # a span unit's fragment is by-design (consumers splice it)
    span_unit = ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:8-8", unit_kind="text_marker_block",
        marker_span=(8, 8),
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="    return x + CONST\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text="    return x + CONST + 1\n"),
        original_worktree_text=FILE)
    out3 = dict(_whole_file_side_candidates([span_unit]))
    assert set(out3) == {"current", "replayed"}


def test_the_guarded_family_cannot_gut_the_buffer():
    """End-to-end at the seam: whatever the family offers, splicing it
    (the consumers' very next step) yields a whole-file-shaped buffer
    — the 2-line-buffer emission is unreachable through the family."""
    unit = _wf_unit(FULL_CURRENT, "int x;\n")
    for side, cands in _whole_file_side_candidates([unit]):
        buf = _resolved_buffer(FILE, cands)
        assert len(buf.splitlines()) > len(FILE.splitlines()) * 0.5, side


def test_the_repair_side_fallback_declines_fragment_material():
    """Emitter #3 (the live m12-5c trial's catch): the fallback builds
    {side}_only_fallback candidates from the units' side texts
    DIRECTLY, outside the guarded family — and its provenances sit in
    the collapse tripwire's allowlist, so the alarm never fired (only
    the write-floor blocked it). Corrupt material now declines the
    rescue entirely (None — the caller escalates, the honest
    terminal); clean material still swaps."""
    from capybase.conflict_model import CandidateResolution
    from capybase.orchestrator import _empty_repair_side_fallback

    def _cand(prov):
        return CandidateResolution(
            candidate_id="c", unit_id="m.py:1:0", model_name="m",
            prompt_version="v", resolved_text="junk\n",
            provenance=prov)

    # corrupt: a span-None unit with a fragment side text
    unit = _wf_unit("int x;\n", "int x;\n")
    assert _empty_repair_side_fallback(
        [(unit, _cand("model_x"))]) is None
    # clean: whole-file-shaped sides — the swap proceeds
    unit2 = _wf_unit(FULL_CURRENT, FULL_REPLAYED)
    out = _empty_repair_side_fallback([(unit2, _cand("model_x"))])
    assert out is not None and out[0][1].model_name == \
        "repair_side_fallback"
    # span units never trip the guard (fragments are by-design there)
    span_unit = ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:8-8", unit_kind="text_marker_block",
        marker_span=(8, 8),
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="    return x + CONST\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text="    return x + CONST + 1\n"),
        original_worktree_text=FILE)
    assert _empty_repair_side_fallback(
        [(span_unit, _cand("model_x"))]) is not None


def test_the_p2_wholeside_seat_guards_the_stage_side(tmp_path):
    """S30-39b: the deterministic_structural seat (php-0148's live
    collapse provenance) — the p2_wholeside fallback seats a STAGE side
    as the file, and verify_file passes a fragment whole_text (the
    vacuous-verify class). The stage side must carry the file's
    undisputed scaffold first; the decline is observable."""
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from tests.conftest import git

    repo = Path(tempfile.mkdtemp(prefix="p2seat-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_validations = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)

    failed = SimpleNamespace()
    _ver = SimpleNamespace(
        verify=lambda u, c: SimpleNamespace(
            passed=True, warnings=[], hard_failures=[]),
        verify_file=lambda *a, **k: SimpleNamespace(
            passed=True, warnings=[], hard_failures=[]))

    # fragment sides EVERYWHERE (the unit's own sides and the stage
    # sides — all four seats decline): None, the caller continues the
    # normal retry policy — the honest path
    frag_unit = _wf_unit("int x;\n", "int y;\n")
    orch._micro_stage_sides = lambda p: (
        {"current": "int x;\n", "replayed": "int y;\n"}, "base")
    orch.verification = _ver
    assert orch._empty_fast_fail_recovery(frag_unit, failed) is None
    evs = [e.payload for e in orch.journal.read_events()
           if e.event_type == "whole_file_side_declined"]
    assert len(evs) == 4 and evs[0]["check"] == "fragment_side_text"

    # clean material: the unit-side fallback accepts (the first seat)
    unit = _wf_unit(FULL_CURRENT, FULL_REPLAYED)
    out = orch._empty_fast_fail_recovery(unit, failed)
    assert out is not None and out.accepted is not None
