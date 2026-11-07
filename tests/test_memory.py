"""Tests for the memory flywheel: experience store, retrieval, and integration.

These exercise the RAG seam: storing labeled outcomes, retrieving similar past
merges by BM25, injecting them into the context bundle, and rendering them as
few-shot in the prompt. The store is pure JSONL (no database), so tests use
temp files.
"""

from __future__ import annotations

import tempfile

import pytest

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
    HistoricalExample,
)
from capybase.context_builder import ResolveContextBuilder
from capybase.memory.retriever import LexicalRetriever, tokenize
from capybase.memory.store import Experience, ExperienceStore
from capybase.resolution_engine import build_resolve_prompt


# ---------------------------------------------------------------------------
# ExperienceStore
# ---------------------------------------------------------------------------


@pytest.fixture()
def store(tmp_path):
    return ExperienceStore(tmp_path / "exp.jsonl")


def _exp(summary, outcome="accepted", language="python", resolved="ok"):
    return Experience(
        example=HistoricalExample(
            summary=summary,
            base="greet return hi",
            current="greet return hi",
            replayed="greet return howdy",
            resolved=resolved,
        ),
        outcome=outcome,
        language=language,
        path="app.py",
    )


def test_store_append_and_iterate(store):
    store.append(_exp("a"))
    store.append(_exp("b"))
    all_exp = list(store)
    assert len(all_exp) == 2
    assert all_exp[0].example.summary == "a"


def test_store_len(store):
    store.append(_exp("a"))
    store.append(_exp("b"))
    assert len(store) == 2


def test_store_accepted_rejected_partition(store):
    store.append(_exp("good", "accepted"))
    store.append(_exp("bad", "rejected"))
    store.append(_exp("ugly", "escalated"))
    assert len(store.accepted()) == 1
    assert len(store.rejected()) == 2


def test_store_roundtrip_preserves_fields(store):
    e = Experience(
        example=HistoricalExample(summary="x", base="b", current="c", replayed="r", resolved="s"),
        outcome="accepted",
        language="rust",
        path="src/main.rs",
        session_id="sess1",
        unit_id="u1",
        validator_features={"syntax_passed": True, "lsp_error_count": 0},
        risk_score=0.1,
        retry_count=2,
    )
    store.append(e)
    loaded = list(store)[0]
    assert loaded.outcome == "accepted"
    assert loaded.language == "rust"
    assert loaded.path == "src/main.rs"
    assert loaded.validator_features["syntax_passed"] is True
    assert loaded.risk_score == 0.1
    assert loaded.retry_count == 2


def test_store_for_repo_resolves_relative(tmp_path):
    s = ExperienceStore.for_repo(str(tmp_path), ".rebase-agent/memory/x.jsonl")
    assert s.path == tmp_path / ".rebase-agent" / "memory" / "x.jsonl"


def test_store_skips_corrupt_lines(store, tmp_path):
    store.append(_exp("good"))
    # Append a corrupt line manually.
    with open(store.path, "a", encoding="utf-8") as fh:
        fh.write("not valid json\n")
    store.append(_exp("good2"))
    all_exp = list(store)
    assert len(all_exp) == 2  # corrupt line skipped


# ---------------------------------------------------------------------------
# Tokenization
# ---------------------------------------------------------------------------


def test_tokenize_splits_camel_case():
    assert tokenize("getUserName") == ["get", "user", "name"]


def test_tokenize_splits_snake_case():
    assert "max" in tokenize("max_retries")
    assert "retries" in tokenize("max_retries")


def test_tokenize_drops_stopwords():
    toks = tokenize("def return self class")
    assert toks == []  # all stopwords


def test_tokenize_handles_empty():
    assert tokenize("") == []


# ---------------------------------------------------------------------------
# LexicalRetriever
# ---------------------------------------------------------------------------


@pytest.fixture()
def populated_store(store):
    store.append(
        Experience(
            example=HistoricalExample(
                summary="greet", base="greet return hi", current="greet return hi",
                replayed="greet return howdy", resolved="return ('hi','howdy')",
            ),
            outcome="accepted", language="python", path="app.py",
        )
    )
    store.append(
        Experience(
            example=HistoricalExample(
                summary="config", base="retries=3", current="retries=5",
                replayed="timeout=10", resolved="retries=5 timeout=10",
            ),
            outcome="accepted", language="python", path="cfg.py",
        )
    )
    store.append(
        Experience(
            example=HistoricalExample(
                summary="farewell", base="farewell return bye", current="farewell return bye",
                replayed="farewell return adieu", resolved="return ('bye','adieu')",
            ),
            outcome="accepted", language="python", path="app.py",
        )
    )
    # A rejected one — must be excluded from retrieval.
    store.append(_exp("rejected", outcome="rejected"))
    return store


def test_retriever_ranks_relevant_first(populated_store):
    ret = LexicalRetriever(populated_store)
    results = ret.retrieve("return howdy greeting", k=2)
    assert len(results) >= 1
    assert results[0].summary == "greet"
    assert all(isinstance(r, HistoricalExample) for r in results)


def test_retriever_excludes_rejected(populated_store):
    ret = LexicalRetriever(populated_store)
    results = ret.retrieve("rejected", k=5)
    assert all(r.summary != "rejected" for r in results)


def test_retriever_language_filter(populated_store):
    ret = LexicalRetriever(populated_store)
    results = ret.retrieve("return greeting", k=3, language="rust")
    assert results == []  # all examples are python


def test_retriever_empty_query(populated_store):
    ret = LexicalRetriever(populated_store)
    assert ret.retrieve("", k=3) == []


def test_retriever_empty_store(store):
    ret = LexicalRetriever(store)
    assert ret.retrieve("anything", k=3) == []


def test_retriever_refresh_picks_up_new_experiences(populated_store):
    ret = LexicalRetriever(populated_store)
    ret.retrieve("test", k=1)  # build index
    populated_store.append(
        Experience(
            example=HistoricalExample(
                summary="newtopic", base="newtopic foo", current="newtopic foo",
                replayed="newtopic bar", resolved="foo bar",
            ),
            outcome="accepted", language="python", path="x.py",
        )
    )
    ret.refresh()
    results = ret.retrieve("newtopic foo", k=1)
    assert any(r.summary == "newtopic" for r in results)


# ---------------------------------------------------------------------------
# Context builder integration
# ---------------------------------------------------------------------------


def _unit(base, current, replayed, worktree, span=(1, 5)):
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=worktree, marker_span=span,
    )


def test_context_builder_injects_retrieved_examples(populated_store):
    ret = LexicalRetriever(populated_store)
    cb = ResolveContextBuilder(context_lines=5, retriever=ret, retriever_k=2, min_examples=0)
    worktree = "def greet():\n<<<<<<< H\n    return 'hi'\n=======\n    return 'howdy'\n>>>>>>> b\n"
    unit = _unit("def greet():\n    pass", "    return 'hi'", "    return 'howdy'", worktree)
    ctx = cb.build(unit)
    assert len(ctx.retrieved_examples) >= 1
    # The greet example should be retrieved.
    assert any(e.summary == "greet" for e in ctx.retrieved_examples)


def test_context_builder_no_retriever_leaves_examples_empty():
    cb = ResolveContextBuilder(context_lines=5)
    worktree = "def f():\n<<<<<<< H\n1\n=======\n2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "1", "2", worktree)
    ctx = cb.build(unit)
    assert ctx.retrieved_examples == []


def test_resolve_prompt_renders_few_shot(populated_store):
    ret = LexicalRetriever(populated_store)
    cb = ResolveContextBuilder(context_lines=5, retriever=ret, retriever_k=2, min_examples=0)
    worktree = "def greet():\n<<<<<<< H\n    return 'hi'\n=======\n    return 'howdy'\n>>>>>>> b\n"
    unit = _unit("def greet():\n    pass", "    return 'hi'", "    return 'howdy'", worktree)
    ctx = cb.build(unit)
    prompt = build_resolve_prompt(unit, ctx)
    assert "Similar past merges" in prompt
    assert "RESOLVED" in prompt


def test_resolve_prompt_no_few_shot_when_empty():
    cb = ResolveContextBuilder(context_lines=5)
    worktree = "def f():\n<<<<<<< H\n1\n=======\n2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "1", "2", worktree)
    ctx = cb.build(unit)
    prompt = build_resolve_prompt(unit, ctx)
    assert "Similar past merges" not in prompt


# ---------------------------------------------------------------------------
# Retrieval-score journaling (F4): ResolveContextBuilder surfaces retriever confidence
# ---------------------------------------------------------------------------


def test_context_builder_journals_retrieval_scores(populated_store):
    """The retrieval scores are captured parallel to the retrieved examples —
    the diagnostic data for validating the calibrated min_similarity floor."""
    ret = LexicalRetriever(populated_store)
    cb = ResolveContextBuilder(context_lines=5, retriever=ret, retriever_k=2, min_examples=0)
    worktree = "def greet():\n<<<<<<< H\n    return 'hi'\n=======\n    return 'howdy'\n>>>>>>> b\n"
    unit = _unit("def greet():\n    pass", "    return 'hi'", "    return 'howdy'", worktree)
    ctx = cb.build(unit)

    assert len(ctx.retrieved_examples) >= 1
    # One score per retrieved example, same ordering, all rounded floats.
    assert len(ctx.retrieval_scores) == len(ctx.retrieved_examples)
    assert all(isinstance(s, float) for s in ctx.retrieval_scores)
    # Sorted descending — the top example is the most confident.
    assert ctx.retrieval_scores == sorted(ctx.retrieval_scores, reverse=True)


def test_context_builder_scores_are_rounded(populated_store):
    """Scores are rounded to 4dp so the journal payload is compact/stable."""
    ret = LexicalRetriever(populated_store)
    cb = ResolveContextBuilder(context_lines=5, retriever=ret, retriever_k=3, min_examples=0)
    worktree = "greet\n<<<<<<< H\nhi\n=======\nhowdy\n>>>>>>> b\n"
    unit = _unit("greet pass", "hi", "howdy", worktree)
    ctx = cb.build(unit)
    for s in ctx.retrieval_scores:
        assert round(s, 4) == s


def test_context_builder_no_retriever_leaves_scores_empty():
    """Without a retriever, the scores list is empty (parallel to no examples)."""
    cb = ResolveContextBuilder(context_lines=5)
    worktree = "def f():\n<<<<<<< H\n1\n=======\n2\n>>>>>>> b\n"
    unit = _unit("def f():\n    pass", "1", "2", worktree)
    ctx = cb.build(unit)
    assert ctx.retrieval_scores == []
    assert ctx.retrieved_examples == []


def test_context_builder_scores_empty_when_nothing_retrieved(populated_store):
    """When the retriever finds no matches (e.g. a query that tokenizes to
    nothing), both examples and scores stay empty — the gate short-circuits."""
    ret = LexicalRetriever(populated_store)
    cb = ResolveContextBuilder(context_lines=5, retriever=ret, retriever_k=3, min_examples=0)
    worktree = "def f():\n<<<<<<< H\n1\n=======\n2\n>>>>>>> b\n"
    # All-stopword sides → the query tokenizes to [] → no BM25 matches.
    unit = _unit("def return self", "def", "return", worktree)
    ctx = cb.build(unit)
    assert ctx.retrieved_examples == []
    assert ctx.retrieval_scores == []


def test_rr19_19_len_agrees_with_iteration_on_corrupt_lines(store):
    """RR19-19 REJECTED (cold path + contract-breaking blueprint): the
    deserialization cost claim is real but the hot loop is fabricated —
    NO production caller invokes len(store) (the report's orchestrator
    gate 'len(store) >= min_experiences' does not exist in the codebase;
    the only callers are these tests), so the LOW-severity perf trade has
    no buyer. The blueprint (raw non-empty line count) would break the
    Sized/Iterable agreement on exactly the pathology __iter__ tolerates:
    a corrupt JSONL line is SKIPPED by iteration but would be COUNTED by
    the raw count — len(store) == 3 while list(store) has 2 items. This
    pin freezes the agreement the current implementation guarantees."""
    import json as _json
    store.append(_exp("a"))
    store.append(_exp("b"))
    with open(store.path, "a", encoding="utf-8") as fh:
        fh.write("{not valid json\n")  # the tolerated pathology
    assert len(list(store)) == 2
    assert len(store) == 2


def test_rr24_02_non_dict_and_non_finite_lines_never_kill_iteration():
    """RR24-02 (fails pre-fix): the tolerant-reader barrier caught
    only (JSONDecodeError, KeyError, ValueError) — a line of VALID
    JSON that is not a dict ([1,2,3], a bare string, 123, null)
    reached Experience.from_dict and raised TypeError OUTSIDE the
    barrier (probe pre-fix: 'list indices must be integers...'),
    and a numeric field of 1e400 parsed to inf where int(inf)
    raised OverflowError (ArithmeticError, not ValueError; probe
    pre-fix: 'cannot convert float infinity to integer') — either
    killed the whole corpus iteration and every few-shot retrieval
    after the bad line. A non-dict line skips; the barrier carries
    TypeError/OverflowError/AttributeError; the VALID records
    around the garbage survive. The blueprint's from_dict clamps
    were REJECTED as redundant — from_dict stays strict, the store
    layer's skip IS the tolerance (a record whose telemetry is inf
    is corrupt, same class as any other skipped line)."""
    import tempfile
    from pathlib import Path

    from capybase.memory.store import ExperienceStore
    good = ('{"example": {"summary": "s", "base": "b",'
            ' "current": "c", "replayed": "r", "resolved": "d"},'
            ' "outcome": "accepted"}')
    p = Path(tempfile.mkdtemp()) / "mem.jsonl"
    p.write_text("\n".join([
        "[1, 2, 3]",            # valid JSON, not a record (TypeError)
        '"a bare string"',      # same
        "123",                  # same
        "null",                 # same
        good,                   # VALID — must survive
        '{"retry_count": 1e500, "example": {"summary": "s"}}',
            # MOVED-LAW (RR38-50/RF-767): the outcome vocab is
            # CLOSED — the old "accepted2" row proved
            # survival-of-neighbors but is itself a drifted
            # label today; "rejected" serves the same proof.
            good.replace('"accepted"', '"rejected"'),
    ]) + "\n", encoding="utf-8")
    rows = list(ExperienceStore(p))          # pre-fix: raises on line 1
    assert [r.outcome for r in rows] == ["accepted", "rejected"]
    assert len(ExperienceStore(p)) == 2      # the RR19-19 len/iter law
