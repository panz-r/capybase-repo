"""REVIEW-REPORT-45 / Round 57 — Phase 0, wave 2: the EARLY-RULES
CAMPAIGN (RR57-54/55/56/57/58/82), pinned to the report's probes:

- RR57-54: _accept_deletion's <=2-line relaxation is SPAN-AWARE —
  keeper edits OUTSIDE the deleter's deleted span decline (the
  report's probe: a keeper edit at line 3 beside a 7-13 deletion
  shipped as delete_side with the edit LOST); the in-span
  protobuf-0053 shape still supersedes.
- RR57-55: text_additive_union's retraction law is SYMMETRIC — a
  base line REPLAYED deleted is never re-injected from current's
  in-between stream (the old RR39-11 gate guarded current's
  retractions only; entry-13 was resurrected).
- RR57-56: lint candidacy requires no pure DELETE of substantive
  lines — the head/tail deletion (token-contiguous, read as "lint")
  no longer reverts one rung after delete_side declined to force
  the LLM; the same-axis token-substitution lint still composes.
- RR57-57: the insertion-salvage reference check sees ASSIGNMENT
  bindings (`config = load_settings()`), not six keywords — and the
  insertion's OWN bindings (its def name, its parameters) never
  count as references.
- RR57-58: mechanical_reapply classifies and splices from the RAW
  op table — the equivalence-fold substitutions (NULL->nullptr)
  reapply onto the rewrite instead of silently half-lossing.
- RR57-82: the decl/def alignment rewrite CARRIES the ctor's
  member-initializer list (`) : helper(1) {`), and the
  dropped-param probe covers the list (`) : helper(x) {` with x
  dropped declines)."""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.deterministic_rungs import CandidateResolution
from capybase.structural_resolver import (
    _accept_deletion,
    _try_insertion_within_deletion,
    _try_mechanical_reapply_merge,
    resolve_structurally,
)


def _unit(base, cur, rep, lang="cpp", path="a.cpp"):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language=lang,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=None,
        structural_metadata={})


# ------------------------------------------------------------------
# RR57-54
# ------------------------------------------------------------------

def test_rr57_54_out_of_span_keeper_edits_decline():
    """The report's probe: 15-line base, keeper edits line 3, replayed
    deletes lines 7-13 — the relaxation shipped delete_side with the
    keeper edit silently lost."""
    base = "\n".join(f"line {i}" for i in range(1, 16)) + "\n"
    keeper = base.replace("line 3", "# keeper edit")
    deleter = "\n".join(
        l for l in base.splitlines()
        if l not in {f"line {i}" for i in range(7, 14)}) + "\n"
    assert _accept_deletion(base, keeper, deleter) is None
    assert _accept_deletion(base, deleter, keeper) is None


def test_rr57_54_in_span_calibration_still_supersedes():
    """protobuf-0053: the keeper's rename sits INSIDE the deleted
    block — the dominant deletion still supersedes the collateral."""
    b = "\n".join(f"inc {i}" for i in range(23)) + "\n"
    keeper = b.replace("inc 5", "_MSC_VER")
    assert _accept_deletion(b, keeper, "\n") == "\n"


# ------------------------------------------------------------------
# RR57-55
# ------------------------------------------------------------------

def test_rr57_55_replayed_retraction_not_resurrected():
    """The report's probe: 24-line base, both sides prepend 10,
    replayed deletes entry-13 — the union resurrected it."""
    base = "\n".join(f"entry-{i}" for i in range(1, 25)) + "\n"
    cur = "\n".join([f"cur-new-{i}" for i in range(10)]
                    + [f"entry-{i}" for i in range(1, 25)]) + "\n"
    rep = "\n".join([f"rep-new-{i}" for i in range(10)]
                    + [f"entry-{i}" for i in range(1, 25) if i != 13]) + "\n"
    res = resolve_structurally(
        _unit(base, cur, rep, lang="text", path="NEWS.md"))
    assert res.rule == "text_additive_union"
    assert "entry-13" not in res.text
    assert "cur-new-0" in res.text and "rep-new-0" in res.text


# ------------------------------------------------------------------
# RR57-56
# ------------------------------------------------------------------

def test_rr57_56_head_tail_deletion_is_not_lint():
    """The report's probe: current deletes a contiguous 7-line
    dead-code tail (token-contiguous — the old rule read it as lint
    and took replayed verbatim, reverting the deletion); replayed
    adds one line. The deletion stands and the insertion composes."""
    base = "\n".join([f"work({i});" for i in range(10)]
                     + [f"dead({i});" for i in range(7)]) + "\n"
    cur = "\n".join([f"work({i});" for i in range(10)]) + "\n"
    rep = base + "extra();\n"
    res = resolve_structurally(_unit(base, cur, rep))
    assert "dead(0);" not in res.text
    assert "work(0);" in res.text and "extra();" in res.text


def test_rr57_56_same_axis_lint_still_routes():
    """A REPLACE-shaped lint (the token substitution lint exists to
    certify) beside a rewrite still composes both intents."""
    base = "int f() { return old_name() and 1; }\n"
    cur = "int f() { return old_name() && 1; }\n"   # the lint (and->&&)
    rep = "int f() { return new_api(2); }\n"        # the rewrite
    res = resolve_structurally(_unit(base, cur, rep))
    assert res.resolved
    assert "new_api(2)" in res.text


# ------------------------------------------------------------------
# RR57-57
# ------------------------------------------------------------------

def test_rr57_57_assignment_bound_reference_declines():
    """The report's direct probe: the deleted block binds by
    ASSIGNMENT (`config = load_settings()`); the insertion's
    `print(config.api_key)` references it — the salvage declines."""
    # RR58-23: the deleted block is >= 5 lines (min_deletion_lines)
    # — the old 2-line block declined BEFORE the binding law ran, so
    # the pin was green at parent too (vacuous).
    _deleted = ["config = load_settings()", "use(config);",
                "value = config.value", "apply(value);", "close(config);"]
    base = "\n".join([f"keep_{i}();" for i in range(3)]
                     + _deleted
                     + [f"tail_{i}();" for i in range(4)]) + "\n"
    deleter = "\n".join([f"keep_{i}();" for i in range(3)]
                        + [f"tail_{i}();" for i in range(4)]) + "\n"
    inserter = "\n".join([f"keep_{i}();" for i in range(3)]
                         + ["print(config.api_key)"]
                         + [f"tail_{i}();" for i in range(4)]) + "\n"
    assert _try_insertion_within_deletion(base, inserter, deleter) is None


# ------------------------------------------------------------------
# RR57-58
# ------------------------------------------------------------------

def test_rr57_58_equivalence_fold_substitutions_reapply():
    """NULL->nullptr folds to equal under _TOKEN_EQUIV — the old
    normalized ops never carried it, so the migration silently
    half-lost. The raw table reapplies it onto the rewrite."""
    base = ("void f() {\n    int* p = NULL;\n"
            "    if (p) { evaluate(p); }\n    return;\n}\n")
    mech = base.replace("NULL", "nullptr")
    sem = base.replace("evaluate(p)", "check(p); audit(p)")
    out = _try_mechanical_reapply_merge(base, mech, sem)
    assert out is not None
    assert "nullptr" in out          # the folded substitution applied
    assert "check(p); audit(p)" in out  # the rewrite kept


# ------------------------------------------------------------------
# RR57-82
# ------------------------------------------------------------------

def _ctor_unit():
    s = lambda label, t: ConflictSide(label=label, text=t)
    return ConflictUnit(
        session_id="s", step_index=1, path="src/g.cpp",
        unit_id="g.cpp:1:0", language="cpp",
        base=s("BASE", "b"), current=s("CURRENT_UPSTREAM_SIDE", "c"),
        replayed=s("REPLAYED_COMMIT_SIDE", "r"),
        original_worktree_text="", marker_span=None)


def _ctor_cand(text):
    return CandidateResolution(
        candidate_id="g.cpp:1:0:cand", unit_id="g.cpp:1:0",
        model_name="deterministic", resolved_text=text,
        prompt_version="x", provenance="deterministic_source_current_only")


def _reader(files):
    def read(path):
        for k, v in files.items():
            if path.endswith(k):
                return v.encode()  # the rung decodes bytes
        return None
    return read


_CTOR_ERR = ("src/g.cpp:2:1: error: no declaration matches "
             "\u2018G::G(int)\u2019")

_CTOR_HDR = "class G {\npublic:\n\tG(int y) noexcept;\n};\n"


def _drive_ctor(buf):
    from capybase.deterministic_rungs import _try_decldef_mismatch_repair
    why = []
    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(message=_CTOR_ERR)], buf,
        [(_ctor_unit(), _ctor_cand(buf))], 0,
        read_file=_reader({"src/g.hpp": _CTOR_HDR}), decline=why)
    return det, why


def test_rr57_82_initializer_list_rides_through_the_rewrite():
    """The report's mechanism: the rung engaged on a ctor with a
    member-initializer list (`) : helper(1) {`) and the rewrite
    rebuilt `params + quals + {` — the list silently ERASED, shipping
    semantics neither side carried. The list rides now (the quals
    still align to the declaration — noexcept restored)."""
    buf = ("#include \"g.hpp\"\n"
           "G::G(int y) : helper(1) {\n"
           "\tbody(y);\n"
           "}\n")
    det, why = _drive_ctor(buf)
    assert det is not None, why
    txt = det[0][1].resolved_text
    assert "G::G(int y) noexcept : helper(1) {" in txt
    assert "body(y);" in txt
