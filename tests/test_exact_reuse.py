"""Tests for exact history reuse (#9 step 4).

The conservative rerere++ exact mechanism: replay a prior accepted resolution
verbatim when the conflict shape + language + region kind + outcome + validation
evidence ALL match. Always on; safety = full re-validation (a stale reuse fails
and falls through). Covers the pure finder + the orchestrator dispatch.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    HistoricalExample,
)
from capybase.exact_reuse import ReuseCandidate, find_exact_reuse
from capybase.memory.shape import conflict_shape_hash
from capybase.memory.store import Experience, ExperienceStore


def _unit(base, current, replayed, *, language="python", path="cfg.py"):
    return ConflictUnit(
        session_id="s", step_index=0, path=path, language=language,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


def _exp(base, current, replayed, resolved, *, region_kind="function",
         conflict_shape=None, language="python", outcome="accepted",
         validator_features=None, path="cfg.py"):
    if conflict_shape is None:
        conflict_shape = conflict_shape_hash(
            base=base, current=current, replayed=replayed
        )
    return Experience(
        example=HistoricalExample(
            summary=f"{path}:u1", base=base, current=current,
            replayed=replayed, resolved=resolved, source="s1",
        ),
        outcome=outcome, language=language, path=path,
        region_kind=region_kind, conflict_shape=conflict_shape,
        validator_features=validator_features or {},
    )


def _store(tmp_path, exps):
    store = ExperienceStore(tmp_path / "exp.jsonl")
    for e in exps:
        store.append(e)
    return store


# ---------------------------------------------------------------------------
# the pure finder
# ---------------------------------------------------------------------------


def test_no_store_returns_none():
    unit = _unit("a", "b", "c")
    assert find_exact_reuse(unit=unit, store=None, language="python",
                            region_kind="function") is None


def test_exact_match_returns_reuse_candidate(tmp_path):
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    resolved = "def load():\n    return 4"
    store = _store(tmp_path, [_exp(base, cur, rep, resolved)])
    unit = _unit(base, cur, rep)
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is not None
    assert reuse.resolved_text == resolved
    assert reuse.source_summary == "cfg.py:u1"


def test_different_shape_does_not_match(tmp_path):
    """A conflict with a different edit structure is never reused.

    The shape is content-agnostic (same per-side edit counts hash equal), so a
    genuine structural difference is required: an append-only conflict vs a
    modify-both-sides conflict.
    """
    # Stored: both sides APPEND a distinct line (shape: cur added=1, rep added=1).
    store = _store(tmp_path, [
        _exp("def load():\n    return 1",
             "def load():\n    return 1\n# added by current",
             "def load():\n    return 1\n# added by replayed",
             "merged"),
    ])
    # Query: both sides MODIFY the return line (shape: cur changed=1, rep changed=1).
    unit = _unit("def load():\n    return 1",
                 "def load():\n    return 99",
                 "def load():\n    return 100")
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is None


def test_different_language_does_not_match(tmp_path):
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    store = _store(tmp_path, [_exp(base, cur, rep, "merged", language="rust")])
    unit = _unit(base, cur, rep, language="python")
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    # Same shape, wrong language → a near-miss skip sentinel (#idea 8), not None.
    assert reuse is None or reuse.skip_reason
    if reuse is not None:
        assert any("wrong language" in nm for nm in reuse.near_misses)


def test_different_region_kind_does_not_match(tmp_path):
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    store = _store(tmp_path, [_exp(base, cur, rep, "merged", region_kind="class")])
    unit = _unit(base, cur, rep)
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is None or reuse.skip_reason
    if reuse is not None:
        assert any("wrong region kind" in nm for nm in reuse.near_misses)


def test_escalated_outcome_never_reused(tmp_path):
    """An escalated (non-accepted) prior is never reused."""
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    store = _store(tmp_path, [
        _exp(base, cur, rep, "bad", outcome="escalated"),
    ])
    unit = _unit(base, cur, rep)
    # store.accepted() excludes escalated, so the scan finds nothing.
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is None


def test_prior_with_failed_diagnostics_not_reused(tmp_path):
    """Condition 5: a prior that introduced diagnostics isn't trusted."""
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    store = _store(tmp_path, [
        _exp(base, cur, rep, "merged",
             validator_features={"introduced_diagnostics": 3}),
    ])
    unit = _unit(base, cur, rep)
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    # Same shape, failed diagnostics → a near-miss skip sentinel.
    assert reuse is None or reuse.skip_reason
    if reuse is not None:
        assert any("no validation evidence" in nm for nm in reuse.near_misses)


def test_prior_with_tests_passed_is_trusted(tmp_path):
    """Condition 5: tests_passed=True is strong validation evidence."""
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    store = _store(tmp_path, [
        _exp(base, cur, rep, "merged",
             validator_features={"tests_passed": True, "introduced_diagnostics": 1}),
    ])
    unit = _unit(base, cur, rep)
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is not None


def test_empty_resolved_text_not_reused(tmp_path):
    """RR24-65 EVOLVED (the pin froze the falsy-check era): an
    EMPTY resolution is an intentional DELETION — a first-class
    resolution that replays verbatim (the old falsy gate
    near-missed every deletion as 'empty resolved text' and forced
    the LLM ladder, which could resurrect the deleted block).
    Only a MISSING (None) resolution is defective; the store's
    str-typed field makes that unreachable through construction,
    so the None leg stays the near-miss namesake in code."""
    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    store = _store(tmp_path, [_exp(base, cur, rep, "")])
    unit = _unit(base, cur, rep)
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is not None and reuse.skip_reason == ""
    assert reuse.resolved_text == ""


# ---------------------------------------------------------------------------
# orchestrator dispatch: the reused candidate is re-validated
# ---------------------------------------------------------------------------


def test_orchestrator_reuses_when_match_exists(repo, tmp_path, monkeypatch):
    """A matching prior accepted resolution is replayed and accepted."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)

    base, cur, rep = "def load():\n    return 1", "def load():\n    return 2", "def load():\n    return 3"
    resolved = "def load():\n    return 2\n"
    store = ExperienceStore(tmp_path / "mem.jsonl")
    shape = conflict_shape_hash(base=base, current=cur, replayed=rep)
    store.append(Experience(
        example=HistoricalExample(summary="cfg.py:prior", base=base, current=cur,
                                  replayed=rep, resolved=resolved, source="old"),
        outcome="accepted", language="python", path="cfg.py",
        region_kind="function", conflict_shape=shape, validator_features={},
    ))
    orch.memory_store = store

    unit = _unit(base, cur, rep)
    unit.structural_metadata["enclosing_node_type"] = "function_definition"
    outcome = orch._try_exact_reuse(unit)
    assert outcome is not None
    assert outcome.accepted is not None
    assert outcome.accepted.provenance == "exact_history_reuse"
    assert outcome.accepted.resolved_text == resolved


def test_orchestrator_falls_through_when_no_match(repo, tmp_path):
    """No match → _try_exact_reuse returns None (falls through to structural)."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    orch.memory_store = ExperienceStore(tmp_path / "mem.jsonl")
    unit = _unit("def load():\n    return 1",
                 "def load():\n    return 2",
                 "def load():\n    return 3")
    assert orch._try_exact_reuse(unit) is None


# ---------------------------------------------------------------------------
# Cross-file contamination guard (live-eval regression): the conflict-shape
# hash is content-independent, so two different files with the same edit
# structure hash equal. Without a path check, a resolution from one file can
# be verbatim-replayed into another. The live eval showed rust_port_test's
# resolution (containing ``port: 9090``) replayed into rust_impl's
# src/config.rs hunk because both had shape e3f8d0f45f7c.
# ---------------------------------------------------------------------------


def test_same_shape_different_path_does_not_match(tmp_path):
    """A prior from a DIFFERENT file with the same conflict shape must NOT be
    reused — the path condition blocks cross-file contamination. The prior's
    resolved text belongs to a structurally-unrelated file."""
    # Two conflicts with identical edit structure (both sides change one line)
    # but in different files. Same shape hash, different paths.
    base = "def f():\n    return 1"
    cur = "def f():\n    return 2"
    rep = "def f():\n    return 3"
    shape = conflict_shape_hash(base=base, current=cur, replayed=rep)
    # Stored experience from src/lib.rs.
    other_resolved = "def f():\n    return PORT_9090\n"  # чужой контент
    store = _store(tmp_path, [
        _exp(base, cur, rep, other_resolved, path="src/lib.rs",
             conflict_shape=shape),
    ])
    # Querying for src/config.rs — same shape, different file.
    unit = _unit(base, cur, rep, path="src/config.rs")
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function", path="src/config.rs")
    assert reuse is None or reuse.skip_reason  # no full match


def test_same_shape_same_path_does_match(tmp_path):
    """A prior from the SAME file with the same shape IS reused — the path
    condition is the discriminator that makes cross-file reuse safe while
    preserving legitimate same-file replay across rebases."""
    base = "def f():\n    return 1"
    cur = "def f():\n    return 2"
    rep = "def f():\n    return 3"
    resolved = "def f():\n    return 4"
    store = _store(tmp_path, [_exp(base, cur, rep, resolved, path="src/config.rs")])
    unit = _unit(base, cur, rep, path="src/config.rs")
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function", path="src/config.rs")
    assert reuse is not None and not reuse.skip_reason
    assert reuse.resolved_text == resolved


def test_path_condition_defaults_to_unit_path(tmp_path):
    """When ``path`` isn't passed explicitly, find_exact_reuse falls back to
    ``unit.path`` — so existing callers that don't pass it still get the path
    check (the orchestrator passes unit.path explicitly, but the finder is
    defensive)."""
    base = "def f():\n    return 1"
    cur = "def f():\n    return 2"
    rep = "def f():\n    return 3"
    resolved = "def f():\n    return 4"
    store = _store(tmp_path, [_exp(base, cur, rep, resolved, path="cfg.py")])
    # Same path via unit.path (no explicit path arg).
    unit = _unit(base, cur, rep, path="cfg.py")
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function")
    assert reuse is not None and not reuse.skip_reason
    # Different path via unit.path → no match.
    unit2 = _unit(base, cur, rep, path="other.py")
    reuse2 = find_exact_reuse(unit=unit2, store=store, language="python",
                              region_kind="function")
    assert reuse2 is None or reuse2.skip_reason


def test_orchestrator_no_store_returns_none(repo):
    """No memory store configured → no reuse."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    orch.memory_store = None
    unit = _unit("a", "b", "c")
    assert orch._try_exact_reuse(unit) is None


def test_rr_f35_same_shape_same_path_different_content_never_matches(
        tmp_path):
    """RR-F-35: the shape hash is content-free (line counts only), so an
    UNRELATED conflict in the same file with the same edit structure
    collided on every condition — the stored resolution for def add was
    spliced into def multiply's region (in-span, syntactically valid;
    the token-set drop is only a soft warning, so the downstream
    validators passed and it shipped). The preimage must match: exact
    reuse is for the SAME conflict seen again, not same-shaped
    strangers."""
    # Stored: def add resolved by keeping both sides' 1-line additions.
    add_base = "def add(a, b):\n    return a + b"
    add_cur = add_base + "\n# current note"
    add_rep = add_base + "\n# replayed note"
    store = _store(tmp_path, [
        _exp(add_base, add_cur, add_rep, "merged-add", path="src/utils.py"),
    ])
    # Query: def multiply — the SAME file, the SAME region kind, and the
    # SAME shape (both sides +1 line) — but different code entirely.
    mul_base = "def multiply(x, y):\n    return x * y"
    mul_cur = mul_base + "\n# current note"
    mul_rep = mul_base + "\n# replayed note"
    assert conflict_shape_hash(
        base=add_base, current=add_cur, replayed=add_rep) == \
        conflict_shape_hash(
            base=mul_base, current=mul_cur, replayed=mul_rep), \
        "the fixture must collide on shape (the bug's precondition)"
    unit = _unit(mul_base, mul_cur, mul_rep, path="src/utils.py")
    reuse = find_exact_reuse(unit=unit, store=store, language="python",
                             region_kind="function", path="src/utils.py")
    # No full match — and the near-miss NAMES the content difference.
    assert reuse is None or reuse.skip_reason
    if reuse is not None:
        assert any("different conflict content" in nm
                   for nm in reuse.near_misses)
    if reuse is not None and not reuse.skip_reason:
        raise AssertionError("different code must never be reused")


def test_rr17_32_blank_lines_are_lines_in_the_shape():
    """RR17-32 (fails pre-fix): _normalize filtered blank lines,
    contradicting its own docstring ('NEWLINES must be preserved') —
    an edit consisting of deleting a blank separator read shape
    (0,0,0), and differently-spaced conflicts hash-identical (a
    false shape-cache collision). Blank lines now count: a
    whitespace-only line normalizes to '' (cosmetic), and the line
    COUNT carries the structure."""
    from capybase.memory.shape import (_normalize, _side_shape,
                                       conflict_shape_hash)
    base = "def a(): pass\n\ndef b(): pass"
    tight = "def a(): pass\ndef b(): pass"
    assert _normalize(base) == "def a(): pass\n\ndef b(): pass"
    assert _normalize(tight) == "def a(): pass\ndef b(): pass"
    # deleting the blank separator is a REMOVED line, not nothing
    assert _side_shape(_normalize(base), _normalize(tight)) == \
        (0, 1, 0)                                    # pre-fix: (0,0,0)
    # distinct spacing no longer hash-collides
    assert conflict_shape_hash(base=base, current=base,
                               replayed=tight) != \
        conflict_shape_hash(base=base, current=base, replayed=base)
    # cosmetic control: extra spaces inside a line still vanish
    assert _normalize("a  b\n  \nc") == "a b\n\nc"


def test_rr18_43_indentation_levels_never_collide_in_preimage(tmp_path):
    """RR18-43 (fails pre-fix): condition 1b compared preimages
    through the shape module's _normalize, which STRIPS leading
    whitespace — a conflict at indent 4 and the same text at
    indent 8 normalized identically, and the stored 4-space
    resolution replayed VERBATIM into the 8-space site (probe
    pre-fix: the indent-8 query returned res4, an
    IndentationError waiting to happen)."""
    base4 = "def handle():\n    x = compute(v)"
    cur4 = "def handle():\n    x = compute_fast(v)"
    rep4 = "def handle():\n    x = compute_v2(v)"
    res4 = "def handle():\n    x = compute_fast(v)  # fast wins"
    store = _store(tmp_path, [_exp(base4, cur4, rep4, res4)])
    bump = lambda t: t.replace("    x", "        x")
    unit = _unit(bump(base4), bump(cur4), bump(rep4))
    r = find_exact_reuse(unit=unit, store=store, language="python",
                         region_kind="function")
    assert r.skip_reason == "no full match"
    assert any("different conflict content" in nm for nm in r.near_misses)
    # the exact same conflict (same indentation) still reuses
    r2 = find_exact_reuse(unit=_unit(base4, cur4, rep4), store=store,
                          language="python", region_kind="function")
    assert r2.resolved_text == res4
    # cosmetic INTERNAL whitespace drift still tolerates (the old
    # normalization's promise, kept)
    r3 = find_exact_reuse(
        unit=_unit(base4, "def handle():\n    x  =  compute_fast(v)",
                   rep4),
        store=store, language="python", region_kind="function")
    assert r3.resolved_text == res4


def test_rr20_26_contraction_conflicts_keep_their_exact_reuse(tmp_path):
    """RR20-26 (fails pre-fix: near-miss 'whole-file-on-region record'
    — the accepted 25-line resolution over a 45-line base with 3/4-line
    sides exceeded 3*max(3,4)+10=22): a contraction conflict's
    resolution legitimately spans BASE scale — the bound includes base
    now, and the exact history reuse survives instead of falling to
    LLM re-synthesis. The guard itself stays: a record far beyond even
    base scale still declines."""
    base = "\n".join(f"base line {i} of the old error block" for i in range(45)) + "\n"
    cur = "    return helper_a(errors)\n" * 3
    rep = "    return helper_b(errors)\n" * 4
    resolved = "\n".join(f"consolidated line {i}" for i in range(25)) + "\n"
    unit = _unit(base, cur, rep)
    exp = _exp(base, cur, rep, resolved)
    store = _store(tmp_path, [exp])
    cand = find_exact_reuse(
        unit=unit, store=store, language="python",
        region_kind="function")
    assert cand is not None                    # pre-fix: None (near-miss)
    assert cand.resolved_text == resolved
    # the guard still refuses a record FAR beyond every side incl. base
    huge = "\n".join(f"line {i}" for i in range(400)) + "\n"
    exp2 = _exp(base, cur, rep, huge)
    store2 = _store(tmp_path / "s2", [exp2])
    declined = find_exact_reuse(
        unit=unit, store=store2, language="python",
        region_kind="function")
    assert declined.resolved_text == ""           # no full match
    assert any("whole-file-on-region" in nm for nm in declined.near_misses)


def test_rr24_01_trailing_newline_asymmetry_is_not_structure():
    """RR24-01 (fails pre-fix; the report's headline victim CALIBRATED:
    the SYMMETRIC case — every side carrying the trailing newline —
    did NOT diverge, the phantoms matched each other; the real
    victims are the ASYMMETRIC shapes). split("\\n") manufactured a
    phantom trailing "" for every POSIX-terminated buffer: an
    extraction pathway whose slice carried the trailing newline
    against one that didn't (marker hunks vs diff3-refined slices)
    counted a phantom +/-1 line edit and the SAME structural edit
    hashed apart — breaking same-shape memory retrieval; an empty
    file "\\n" read as TWO lines. splitlines() on both _normalize
    and _side_shape: the trailing artifact collapses, interior
    blank lines stay LINES (RR17-32's law)."""
    from capybase.memory.shape import (_normalize, _side_shape,
                                       conflict_shape_hash)
    # victim 1: the asymmetric extraction pair hashes IDENTICALLY
    # (pre-fix: divergent — the phantom removal on each side)
    h_asym = conflict_shape_hash(base="def f():\n    return 1\n",
                                 current="def f():\n    return 2",
                                 replayed="def f():\n    return 3")
    h_sym = conflict_shape_hash(base="def f():\n    return 1",
                                current="def f():\n    return 2",
                                replayed="def f():\n    return 3")
    assert h_asym == h_sym                # pre-fix: !=
    # a side missing ONLY the trailing newline vs base: no phantom
    assert _side_shape(_normalize("a\n"), _normalize("a")) == (0, 0, 0)
    # victim 2: the empty file is not 2 lines (a lone-empty-line
    # buffer normalizes to empty — the degenerate single blank
    # reads as no structure; pre-fix: "\\n" carried TWO)
    assert _normalize("\n") == ""
    # the RR17-32 law rides unchanged: interior blanks are lines
    base = "def a(): pass\n\ndef b(): pass"
    tight = "def a(): pass\ndef b(): pass"
    assert _side_shape(_normalize(base), _normalize(tight)) == (0, 1, 0)
    assert conflict_shape_hash(base=base, current=base,
                               replayed=tight) != \
        conflict_shape_hash(base=base, current=base, replayed=base)
    # an interior blank ADD is still an added line
    assert _side_shape(_normalize("a\nb"),
                       _normalize("a\n\nb")) == (1, 0, 0)
    # cosmetic control
    assert _normalize("a  b\n  \nc") == "a b\n\nc"


def test_rr24_54_the_snapshot_learns_the_reuse_match(repo, tmp_path):
    """RR24-54 (fails pre-fix): _history_snapshot_for builds and
    freezes the snapshot BEFORE reuse runs, and _try_exact_reuse
    never updated it — the audit ledger's
    history_decision_snapshot carried exact_reuse_matched: False
    for every successful reuse, contradicting the sibling
    exact_reuse_attempted event and reading a 0% reuse rate. The
    match now records on the cached snapshot (re-emitted), and a
    FIRST build after the match folds it in."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    base, cur, rep = ("def load():\n    return 1",
                      "def load():\n    return 2",
                      "def load():\n    return 3")
    resolved = "def load():\n    return 2\n"
    store = ExperienceStore(tmp_path / "mem.jsonl")
    store.append(_exp(base, cur, rep, resolved))
    orch.memory_store = store
    unit = _unit(base, cur, rep)
    unit.structural_metadata["enclosing_node_type"] = "function_definition"

    # order 1: the snapshot freezes first (the real pipeline order)
    snap = orch._history_snapshot_for(unit)
    assert snap.to_journal_payload()["exact_reuse_matched"] is False
    outcome = orch._try_exact_reuse(unit)
    assert outcome is not None and outcome.accepted is not None
    updated = orch._history_snapshots[unit.unit_id]
    payload = updated.to_journal_payload()
    assert payload["exact_reuse_matched"] is True
    assert payload["reuse_match_reason"] == "cfg.py:u1"
    # the journal carries the corrected record (last event wins)
    events = [e for e in orch.journal.read_events()
              if e.event_type == "history_decision_snapshot"]
    assert events[-1].payload["exact_reuse_matched"] is True

    # order 2 (defensive): reuse ran before ANY snapshot build —
    # the first build folds the recorded match in
    orch2 = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    orch2.memory_store = store
    unit2 = _unit(base, cur, rep)
    unit2.structural_metadata["enclosing_node_type"] = "function_definition"
    assert orch2._try_exact_reuse(unit2) is not None
    fresh = orch2._history_snapshot_for(unit2)
    assert fresh.to_journal_payload()["exact_reuse_matched"] is True


def test_rr24_65_deletion_resolutions_replay_not_near_miss(tmp_path):
    """RR24-65 (fails pre-fix): the reuse gate read
    exp.example.resolved or "" then tested truthiness — an
    intentional DELETION resolution (resolved == '') was
    near-missed as 'empty resolved text', forcing the LLM ladder
    (which may resurrect the deleted block) for a conflict the
    corpus had already settled. Only a MISSING (None) resolution
    is defective."""
    from capybase.exact_reuse import find_exact_reuse

    base, cur, rep = ("def load():\n    return 1",
                      "def load():\n    return 2",
                      "def load():\n    return 3")
    store = _store(tmp_path, [_exp(base, cur, rep, "")])
    unit = _unit(base, cur, rep)
    unit.structural_metadata["enclosing_node_type"] = "function_definition"
    r = find_exact_reuse(unit=unit, store=store, language="python",
                         region_kind="function", path="cfg.py")
    assert r is not None, r.near_misses if r else None
    assert r.skip_reason == ""
    assert r.resolved_text == ""      # the deletion, replayed verbatim
