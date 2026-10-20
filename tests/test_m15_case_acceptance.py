"""S30-238 (T6) — THE FOUR CASE ACCEPTANCE FIXTURES.

The external assessment's acceptance set, case-driven: real conflict
sides from extracted-testdata/realworld, one-file worktrees carrying
the case's own current-side content, recording transports standing in
for the endpoint. All offline — no network, no model calls, no
materialization cost (the provenance pins in
test_materialization_provenance.py own the pre-merge states).

The four fixtures:
1. cython-0127  — RELEVANCE: EmptySlot extracts correctly and NO
   MOVED_TO question is issued without evolution evidence.
2. duckdb-0039  — ROLES: `for` cannot become an entity seed; the
   constructor declaration seeds its TYPE.
3. duckdb-0002  — SEEDLESS START: the member access and the qualified
   reference on the real residual shapes open anchored investigations
   (or resolve deterministically), never no_seed-by-blindness.
4. corroboration — a picked candidate without new probe evidence is
   retained UNVERIFIED, never force-confirmed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capybase.config import SystemOneConfig
from capybase.decisions import SystemOneClient
from capybase.investigation import CentralInvestigator

_TESTDATA = (Path(__file__).resolve().parents[1]
             / "extracted-testdata" / "realworld")

pytestmark = pytest.mark.skipif(
    not _TESTDATA.is_dir(), reason="realworld case data not present")


def _case(cid: str) -> dict:
    return json.loads((_TESTDATA / f"{cid}.json").read_text())


class _NS:
    def __init__(self, text: str) -> None:
        self.text = text


class _Rec:
    """The recording transport: captures every wire body verbatim."""

    def __init__(self) -> None:
        self.bodies: list[dict] = []

    def __call__(self, url, body, headers, timeout):
        self.bodies.append(json.loads(body.decode()))
        q1 = self.bodies[-1]["questions"]["q"]
        if "retrieval action" in q1["instructions"]:
            for o in q1["criteria"]:
                if o not in ("STOP_INVESTIGATING",
                             "INSUFFICIENT_EVIDENCE"):
                    return {"choice": o}
            return {"choice": "STOP_INVESTIGATING"}
        if "evolved form" in q1["instructions"]:
            for o in q1["criteria"]:
                if o not in ("NONE_OF_THE_ABOVE",
                             "INSUFFICIENT_EVIDENCE"):
                    return {"choice": o}
            return {"choice": "NONE_OF_THE_ABOVE"}
        if "supported by the evidence" in q1["instructions"]:
            return {"choice": "INSUFFICIENT_EVIDENCE"}
        return {"choice": "STOP_INVESTIGATING"}


def _inv(root, rec):
    return CentralInvestigator(
        str(root),
        SystemOneClient(SystemOneConfig(
            base_url="http://accept:1/v1", model="decision",
            retry_attempts=1), transport=rec))


def _marker_blocks(marker: str):
    lines = marker.split("\n")
    out, i = [], 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            j = next(x for x in range(i + 1, len(lines))
                     if lines[x].startswith("======="))
            k = next(x for x in range(j + 1, len(lines))
                     if lines[x].startswith(">>>>>>>"))
            out.append((lines[i + 1:j], lines[j + 1:k]))
            i = k + 1
        else:
            i += 1
    return out


def _unit(case, cur, rep, base=None, uid="acc"):
    class U:
        path = case["conflict_path"]
        unit_id = uid
        language = case["language"]
        enclosing_symbol = ""
        structural_metadata: dict = {}
        marker_span = (0, 4)
        replayed = _NS("\n".join(rep))
        current = _NS("\n".join(cur))
    # class bodies do not close over parameters — assign after creation
    U.base = _NS(case["base"] if base is None else base)
    return U


# --- fixture 1: cython-0127 — relevance ---------------------------------------

def test_cython0127_no_moved_to_without_evolution_evidence(tmp_path):
    """The assessment's fixture 1: the extractor recognizes EmptySlot
    correctly (the trial's split symbol, fixed) — and the machinery
    must NOT issue a MOVED_TO question for it: the class definition
    exists unchanged in the base, so the identity gate closes the
    question with zero asks."""
    case = _case("cython-history-0127")
    cur, rep = _marker_blocks(case["marker_original"])[0]
    # a one-file worktree carrying the case's own current side
    p = tmp_path / case["conflict_path"]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(case["current"], encoding="utf-8")
    rec = _Rec()
    inv = _inv(tmp_path, rec)
    brief = inv.brief_for(_unit(case, cur, rep, uid="c127"))
    assert rec.bodies == [], [b for b in rec.bodies]   # ZERO asks
    assert "unchanged" in brief and "not an evolution" in brief
    moved = [c for h in inv.graph.hypotheses for c in h.claims
             if c.claim.predicate == "MOVED_TO"]
    assert not moved                                    # none manufactured
    assert inv.registry.get("EmptySlot") is None


# --- fixture 2: duckdb-0039 — roles --------------------------------------------

def test_duckdb0039_for_is_never_a_seed_and_the_type_seeds(tmp_path):
    """The assessment's fixture 2 (the `for` exhibit): the loop line
    cannot become an entity seed; the region's constructor
    declaration seeds its TYPE; nothing from the block can surface a
    vendored candidate without a supported relationship."""
    from capybase.investigation import (
        ROLE_CONSTRUCTOR_INIT, _unit_seed, classify_line)
    assert classify_line(
        "for (const auto &entry : registry) {") is None
    case = _case("duckdb-history-0039")
    blocks = _marker_blocks(case["marker_original"])
    seed = _unit_seed(_unit(case, *blocks[0], uid="d39"))
    assert seed is not None
    assert (seed.spelling, seed.syntactic_role) == (
        "NotNullExpressionAnalyzer", ROLE_CONSTRUCTOR_INIT)


# --- fixture 3: duckdb-0002 — the seedless start -------------------------------

def test_duckdb0002_qualified_reference_resolves_deterministically(tmp_path):
    """The assessment's fixture 3 (the priority case): the qualified
    reference on the real residual shape (`MatchMode::
    BUILD_PARSE_RESULT`) opens an investigation grounded in the
    residual — and when the qualifier's declaration exists with the
    member, it resolves with ZERO asks (never no_seed)."""
    case = _case("duckdb-history-0002")
    blocks = _marker_blocks(case["marker_original"])
    qual_block = next((c, r) for c, r in blocks
                      if any("MatchMode::" in ln for ln in r))
    # the worktree carries the target-side declaration
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "parser_options.hpp").write_text(
        "enum class MatchMode {\n"
        "  BUILD_PARSE_RESULT,\n"
        "  STANDARD,\n"
        "};\n", encoding="utf-8")
    rec = _Rec()
    inv = _inv(tmp_path, rec)
    u = _unit(case, *qual_block, uid="d002q")
    brief = inv.brief_for(u)
    assert rec.bodies == [], [b for b in rec.bodies]   # deterministic
    assert "MatchMode" in brief and "unchanged" in brief


def test_duckdb0002_member_access_asks_acquisition(tmp_path):
    """The member-access shape (`transformer.options.
    heap_based_parser`) opens with the acquisition question — the
    role's retrieval actions offered, the member named — and the
    chosen action's findings become the relationship evidence."""
    case = _case("duckdb-history-0002")
    blocks = _marker_blocks(case["marker_original"])
    mem_block = next((c, r) for c, r in blocks
                     if any("heap_based_parser" in ln for ln in r))
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "parser_options.hpp").write_text(
        "struct ParserOptions {\n"
        "  bool heap_based_parser = false;\n"
        "};\n", encoding="utf-8")
    rec = _Rec()
    inv = _inv(tmp_path, rec)
    inv.brief_for(_unit(case, *mem_block, uid="d002m"))
    assert rec.bodies, "no investigation started (the no_seed regression)"
    first = rec.bodies[0]["questions"]["q"]["instructions"]
    assert "retrieval action" in first
    assert "heap_based_parser" in first


# --- fixture 4: independent corroboration --------------------------------------

def test_unverified_retention_never_force_confirms(tmp_path):
    """The assessment's fixture 4: a picked candidate whose
    confirmation comes back INSUFFICIENT is retained UNVERIFIED — the
    claim composes INSUFFICIENT_EVIDENCE with the doubt recorded;
    nothing is force-confirmed by a second vote."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "new").mkdir()
    (tmp_path / "src" / "old").mkdir()
    (tmp_path / "src" / "old" / "factory.cpp").write_text(
        "void Transform(Token &t) {\n  old(t);\n}\n", encoding="utf-8")
    (tmp_path / "src" / "new" / "passes.cpp").write_text(
        "void OptimizerPass::Transform(Token &t, int depth) {\n"
        "  evolve(t, depth);\n}\n", encoding="utf-8")
    (tmp_path / "src" / "caller.cpp").write_text(
        "void run(OptimizerPass &f, Token &t) {\n  f.Transform(t);\n}\n",
        encoding="utf-8")
    rec = _Rec()
    inv = _inv(tmp_path, rec)
    u = _unit({"conflict_path": "src/old/factory.cpp", "language": "cpp",
               "base": "void Transform(Token &t) {\n  old(t);\n}\n"},
              ["old body"], ["void OptimizerPass::Transform(Token &t) {"
                             "\n  evolve(t);\n}\n"],
              base="void TransformerFactory::Transform(Token &t) {\n"
                   "  old(t);\n}\n",
              uid="corr")
    brief = inv.brief_for(u)
    # the claim confirmation fired (callers exist = new probe
    # evidence) and answered INSUFFICIENT — the claim is retained
    # unverified: INSUFFICIENT_EVIDENCE, never SUPPORTED
    claims = [c for h in inv.graph.hypotheses for c in h.claims
              if c.claim.predicate == "MOVED_TO"]
    assert claims
    assert all(c.verdict == "INSUFFICIENT_EVIDENCE" for c in claims)
    assert all(not getattr(c, "source", "").startswith(
        "decision:claim_confirmation") for c in claims)
