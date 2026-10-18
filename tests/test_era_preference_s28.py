"""S28-312b/316 era-preference arm — the vote, the election, the note.

The era-MIXED class (0056: ngx_queue x29 AND QUEUE x28 coexisting; the
per-unit resolutions alternated sides — locally plausible everywhere, a
mixed-era file) gets a pre-draw consistency signal: each accepted
candidate votes which side's DISTINCTIVE vocabulary it matches, and the
file's running election (UNIT PLURALITY — the S28-316 critical
resolution; the token-mass election picked the WRONG era on the
fixture) rides a short note into later units' prompts. Advisory only:
the model may override, and the normal gates judge the result.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import (
    _era_consistency_note,
    _era_election,
    _era_vote,
)
from capybase.resolution_engine import _resolve_prompt_parts
from capybase.conflict_model import ContextBundle


def _unit_era():
    # the 0056 shape: each side carries a distinctive API vocabulary
    return ConflictUnit(
        session_id="s", step_index=0, path="src/queue.c", language="c",
        conflict_type="UU", unit_id="u1", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="void init(void);\n"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE",
            text="QUEUE q; QUEUE_init(&q); QUEUE_push(&q, node);\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE",
            text="ngx_queue_t q; ngx_queue_init(&q); ngx_queue_insert(&q, n);\n"),
        original_worktree_text="void init(void);\n", marker_span=(0, 0),
    )


def _cand(text):
    return SimpleNamespace(resolved_text=text)


# ---------------------------------------------------------------------------
# the vote: distinctive-token matching
# ---------------------------------------------------------------------------

def test_vote_current_when_candidate_matches_current_vocab():
    assert _era_vote(_unit_era(), _cand(
        "QUEUE q; QUEUE_init(&q); QUEUE_push(&q, node);\n")) == "current"


def test_vote_replayed_when_candidate_matches_replayed_vocab():
    assert _era_vote(_unit_era(), _cand(
        "ngx_queue_t q; ngx_queue_init(&q);\n")) == "replayed"


def test_tie_votes_nothing():
    # one distinctive token from each side -> tie -> None
    assert _era_vote(_unit_era(), _cand("QUEUE_init; ngx_queue_init;\n")) \
        is None


def test_shared_vocabulary_only_votes_nothing():
    u = ConflictUnit(
        session_id="s", step_index=0, path="f.c", language="c",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x;\n"),
        original_worktree_text="int x;\n", marker_span=(0, 0),
    )
    assert _era_vote(u, _cand("int x;\n")) is None


# ---------------------------------------------------------------------------
# the election: unit plurality, never token mass
# ---------------------------------------------------------------------------

def test_election_by_unit_plurality():
    assert _era_election(["current", "current", "replayed"]) == "current"
    assert _era_election(["replayed", "replayed", "current"]) == "replayed"


def test_tie_and_thin_evict():
    assert _era_election(["current", "replayed"]) is None
    assert _era_election(["current"]) is None
    assert _era_election([]) is None
    assert _era_election([None, "current", None, "replayed"]) is None


# ---------------------------------------------------------------------------
# the note + the prompt render
# ---------------------------------------------------------------------------

def test_note_names_the_side_and_the_margin():
    note = _era_consistency_note(
        ["replayed", "replayed", "current"], "replayed")
    assert "REPLAYED_COMMIT_SIDE" in note
    assert "2 of the 3" in note
    assert "vote 1-2" in note


def test_prompt_renders_the_note_when_stashed():
    u = _unit_era()
    u.structural_metadata["era_election"] = {
        "side": "replayed",
        "votes": ["replayed", "replayed", "current"],
        "note": _era_consistency_note(
            ["replayed", "replayed", "current"], "replayed"),
    }
    prompt = build = None
    from capybase.resolution_engine import build_resolve_prompt
    build = build_resolve_prompt(
        u, ContextBundle(primary_text="void init(void);\n"))
    assert "ERA CONSISTENCY" in build
    assert "REPLAYED_COMMIT_SIDE" in build


def test_prompt_byte_identical_without_the_stash():
    u = _unit_era()
    from capybase.resolution_engine import build_resolve_prompt
    p1 = build_resolve_prompt(u, ContextBundle(primary_text="x\n"))
    u2 = _unit_era()
    u2.structural_metadata["era_election"] = {
        "side": "current", "votes": ["current", "current"],
        "note": _era_consistency_note(["current", "current"], "current")}
    p2 = build_resolve_prompt(u2, ContextBundle(primary_text="x\n"))
    assert "ERA CONSISTENCY" in p2
    assert "ERA CONSISTENCY" not in p1


# ---------------------------------------------------------------------------
# S30-165a: the FILE-ERA line — every prompt, any file (the single-unit gap)
# ---------------------------------------------------------------------------

def _fev(vote="replayed", c=0, r=3):
    return {"vote": vote, "cur_hits": c, "rep_hits": r,
            "cur_churn": 4, "rep_churn": 21}


def test_file_era_note_names_the_side_and_the_counts():
    from capybase.orchestrator import _file_era_note
    note = _file_era_note(_fev())
    assert "FILE ERA" in note
    assert "REPLAYED_COMMIT_SIDE" in note
    assert "3 vs 0" in note          # the evidence counts ride along
    cur_note = _file_era_note(_fev(vote="current", c=51, r=2))
    assert "CURRENT_UPSTREAM_SIDE" in cur_note
    assert "51 vs 2" in cur_note


def test_file_era_note_renders_in_the_resolve_prompt_single_unit():
    """The duckdb-0127 shape: NO era_election (single unit, no votes) —
    the file-era line is the only era guidance, and it renders."""
    u = _unit_era()
    from capybase.orchestrator import _file_era_note
    u.structural_metadata["era_file_note"] = _file_era_note(_fev())
    from capybase.resolution_engine import build_resolve_prompt
    build = build_resolve_prompt(
        u, ContextBundle(primary_text="void init(void);\n"))
    assert "FILE ERA" in build
    assert "ERA CONSISTENCY" not in build   # no election — no double note


def test_file_era_note_renders_in_the_repair_prompt():
    """THE 0127 GAP: build_repair_prompt never rendered era context — the
    repair leg was where the model had no evidence for a wrong-era
    buffer."""
    from capybase.conflict_model import VerificationFailure
    from capybase.orchestrator import _file_era_note
    from capybase.resolution_engine import build_repair_prompt
    u = _unit_era()
    u.structural_metadata["era_file_note"] = _file_era_note(_fev())
    cand = SimpleNamespace(
        resolved_text="QUEUE q; QUEUE_init(&q);\n", candidate_id="u1:x")
    fails = [VerificationFailure(validator="c_build", severity="error",
                                 message="no matching function")]
    rep = build_repair_prompt(
        u, ContextBundle(primary_text="void init(void);\n"),
        cand, fails, attempt=0)
    assert "FILE ERA" in rep
    assert "REPLAYED_COMMIT_SIDE" in rep


def test_file_era_note_renders_in_the_retry_prompt():
    from capybase.conflict_model import VerificationFailure
    from capybase.orchestrator import _file_era_note
    from capybase.resolution_engine import retry_prompt_with_trims
    u = _unit_era()
    u.structural_metadata["era_file_note"] = _file_era_note(_fev())
    fails = [VerificationFailure(validator="c_build", severity="error",
                                 message="no matching function")]
    prompt, _trims = retry_prompt_with_trims(
        u, ContextBundle(primary_text="void init(void);\n"), fails)
    assert "FILE ERA" in prompt


def test_prompts_byte_identical_without_the_file_era_stash():
    from capybase.resolution_engine import build_resolve_prompt
    p1 = build_resolve_prompt(_unit_era(), ContextBundle(primary_text="x\n"))
    u2 = _unit_era()
    from capybase.orchestrator import _file_era_note
    u2.structural_metadata["era_file_note"] = _file_era_note(_fev())
    p2 = build_resolve_prompt(u2, ContextBundle(primary_text="x\n"))
    assert "FILE ERA" in p2
    assert "FILE ERA" not in p1


def test_stash_file_era_note_from_the_step_evidence():
    from capybase.orchestrator import Orchestrator, _file_era_note
    orch = object.__new__(Orchestrator)
    orch._step_file_era = {"src/queue.c": _fev()}
    u = _unit_era()
    orch._stash_file_era_note("src/queue.c", u)
    assert u.structural_metadata["era_file_note"] == \
        _file_era_note(_fev())
    # idempotent: the first stash wins
    u.structural_metadata["era_file_note"] = "FIRST"
    orch._stash_file_era_note("src/queue.c", u)
    assert u.structural_metadata["era_file_note"] == "FIRST"
    # no vote for the path -> no stash
    u3 = _unit_era()
    orch._stash_file_era_note("other.c", u3)
    assert "era_file_note" not in u3.structural_metadata
