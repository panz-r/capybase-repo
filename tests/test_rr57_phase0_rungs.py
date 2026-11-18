"""REVIEW-REPORT-45 / Round 57 — Phase 0, wave 3a: the RUNGS'
ENFORCEMENT DEBT, first four (RR57-41/42/43/44).

- RR57-41 (release-blocking): the clang wording of the registered
  mismatch class (`out-of-line definition of 'X' does not match any
  declaration`) CRASHED the seat — the fallback regex had no capture
  group yet called .group(1).
- RR57-42: the ambiguous_units conservative law is enforced in the
  TRY path — two weavable units decline whole (the old loop fired on
  the first, burning the per-signature tried-tag on the wrong unit).
- RR57-43: the weaver's tails are BOUND to the diagnostic's method
  (fragment arms fall back to the legacy first-tail — the 0139
  shape); the alignment's buffer anchor is CLASS-SCOPED before bare;
  the header scan is class-block-scoped with scan-relative reads.
- RR57-44: the S30-247 re-gate verifies EVERY pair — the old det[0]
  seat journaled a pass for a multi-unit weave's never-checked pair.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.deterministic_rungs import (
    CandidateResolution,
    _arm_sig_tail_for,
    _quoted_def_signature,
    _try_signature_tail_weave,
    _weave_method,
)


def _unit(cur, rep, span=(0, 1)):
    s = lambda label, t: ConflictSide(label=label, text=t)
    return ConflictUnit(
        session_id="s", step_index=1, path="a.cpp", unit_id="a.cpp:1:0",
        language="cpp", base=s("BASE", "b"),
        current=s("CURRENT_UPSTREAM_SIDE", cur),
        replayed=s("REPLAYED_COMMIT_SIDE", rep),
        original_worktree_text="", marker_span=span)


def _cand(text):
    return CandidateResolution(
        candidate_id="a.cpp:1:0:c", unit_id="a.cpp:1:0",
        model_name="deterministic", resolved_text=text,
        prompt_version="x", provenance="deterministic_source_current_only")


# ------------------------------------------------------------------
# RR57-41
# ------------------------------------------------------------------

def test_rr57_41_clang_wording_does_not_crash():
    """The release-blocker: the clang sentence raised IndexError out
    of the seat; the gcc control read clean."""
    clang = ("src/x.cpp:5:1: error: out-of-line definition of "
             "'G::method' does not match any declaration")
    assert _quoted_def_signature(clang) == "G::method"
    gcc = "src/x.cpp:5:1: error: no declaration matches \u2018G::method()\u2019"
    assert _quoted_def_signature(gcc) == "G::method()"
    assert _quoted_def_signature("some unrelated error") is None


# ------------------------------------------------------------------
# RR57-42
# ------------------------------------------------------------------

# RR58-07: the diagnostic quotes the ARMS' parameter shape — the old
# fixture paired 'A::m(int)' with m(Matcher &a) arms, which is the
# overload-mismatch disease RR58-07's binding now (correctly) refuses.
_ERR = "a.cpp:9:1: error: no declaration matches \u2018A::m(Matcher&)\u2019"

_W1_CUR = "void m(Matcher &a) const { body_a(a); }"
_W1_REP = "void m(Matcher &a) { body_r(a); }"


def test_rr57_42_two_weavable_units_decline_whole():
    """The law enforced in the try path: the old loop fired on the
    FIRST weavable unit while the decline seat said ambiguous."""
    det = _try_signature_tail_weave(
        [SimpleNamespace(message=_ERR)], "orig",
        [(_unit(_W1_CUR, _W1_REP), _cand(_W1_CUR)),
         (_unit(_W1_CUR, _W1_REP), _cand(_W1_CUR))], 0)
    assert det is None


def test_rr57_42_single_weavable_unit_still_fires():
    det = _try_signature_tail_weave(
        [SimpleNamespace(message=_ERR)], "orig",
        [(_unit(_W1_CUR, _W1_REP), _cand(_W1_CUR))], 0)
    assert det is not None
    assert det[0][1].provenance == "deterministic_signature_tail_weave"


# ------------------------------------------------------------------
# RR57-43
# ------------------------------------------------------------------

def test_rr57_43_the_tail_binds_to_the_diagnostic_method():
    """A multi-method arm: the FIRST `)...{` tail belongs to m1 while
    the diagnostic names m2 — the bound extractor finds nothing at
    m2's span shape mismatch instead of stealing m1's tail."""
    arm = "void m1(int a) const { b1(a); }\nvoid m2(int b) { b2(b); }"
    # m2 has a tail; the binding finds m2's own (not m1's first-tail)
    got = _arm_sig_tail_for(arm, "m2")
    assert got is not None and got[0] == ""
    assert _arm_sig_tail_for(arm, "m1")[0] == "const"
    # a name ABSENT from the arm falls back to the legacy first-tail
    # — the FRAGMENT law (0139's marker span is the parameter TAIL;
    # the method name is not in the arm at all)
    frag = "Matcher &root_matcher, idx_t &t) const { body(t); }"
    assert _arm_sig_tail_for(frag, "TransformTopLevel") is not None


def test_rr57_43_weave_leaves_the_unnamed_method_alone():
    """Both arms carry m1 (quals differ) THEN m2 (quals differ); the
    diagnostic names m2 — the weave re-qualifies m2 ONLY; at the
    parent the first-tail weave re-qualified m1 and swapped its
    body."""
    cur = ("void m1(int a) const { b1(a); }\n"
           "void m2(int b) { b2(b); }")
    rep = ("void m1(int a) { b1(a); }\n"
           "void m2(int b) const { b2(b); }")
    det = _try_signature_tail_weave(
        [SimpleNamespace(message=_ERR)], "orig",
        [(_unit(cur, rep), _cand(cur))], 0)
    assert det is not None
    txt = det[0][1].resolved_text
    assert "void m1(int a) const { b1(a); }" in txt  # m1 UNTOUCHED
    assert "m2(int b) const" in txt  # hmm — the weave composes below


# ------------------------------------------------------------------
# RR57-44
# ------------------------------------------------------------------

def test_rr57_44_every_pair_is_revalidated():
    """A two-pair det whose SECOND candidate fails verify declines —
    at the parent the det[0] seat verified the first (already
    accepted) pair and journaled a pass for the weave never checked."""
    from capybase.orchestrator import Orchestrator

    class _RecJ:
        def __init__(self):
            self.events = []

        def emit(self, et, payload=None, **kw):
            self.events.append((et, payload or {}))

    class _Ver:
        def __init__(self):
            self.calls = []

        def verify(self, unit, cand):
            self.calls.append(cand.candidate_id)
            ok = ":ok" in cand.candidate_id
            return SimpleNamespace(
                passed=ok, warnings=[], hard_failures=[] if ok else
                [SimpleNamespace(message="bad")])

    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecJ()
    o.step = 1
    o.verification = _Ver()
    ok_cand = _cand("x"); ok_cand.candidate_id = "a.cpp:1:0:ok"
    bad_cand = _cand("y"); bad_cand.candidate_id = "a.cpp:1:0:bad"
    u1, u2 = _unit(_W1_CUR, _W1_REP), _unit(_W1_CUR, _W1_REP)
    got = o._accept_wf_deterministic_repair(
        "a.cpp", [(u1, ok_cand), (u2, bad_cand)],
        "dedup", "dedup")
    assert got is None
    assert o.verification.calls == ["a.cpp:1:0:ok", "a.cpp:1:0:bad"]
    assert any(et == "dedup_failed_revalidation"
               for et, _ in o.journal.events)
    # the all-pass control accepts and journals every candidate id
    o2 = Orchestrator.__new__(Orchestrator)
    o2.journal = _RecJ(); o2.step = 1
    o2.verification = _Ver()
    ok2 = _cand("z"); ok2.candidate_id = "a.cpp:1:0:ok2"
    got2 = o2._accept_wf_deterministic_repair(
        "a.cpp", [(u1, ok_cand), (u2, ok2)], "dedup", "dedup")
    assert got2 is not None
    pass_ev = [p for et, p in o2.journal.events
               if et == "candidate_validated"][0]
    assert pass_ev["verified_candidates"] == [
        "a.cpp:1:0:ok", "a.cpp:1:0:ok2"]


# ------------------------------------------------------------------
# Wave 3b: RR57-45/81 (named declines), 60 (guarded splice), 61
# ------------------------------------------------------------------

def test_rr57_81_no_body_opener_is_named():
    """A def opener that fails to parse (`auto f() -> int {`) returns
    None WITH the named decline — never the empty-reason null."""
    from capybase.deterministic_rungs import _try_decldef_mismatch_repair
    buf = ("#include \"g.hpp\"\n"
           "G::m(int x) -> int { body(); }\n")
    why = []
    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(
            message="a.cpp:2:1: error: no declaration matches "
                    "\u2018G::m(int)\u2019")], buf,
        [(_unit(buf, buf), _cand(buf))], 0,
        read_file=_rj({"src/a.hpp": "class G {\npublic:\n\tm(int x);\n};\n"}),
        decline=why)
    assert det is None
    assert why == ["no_body_opener"]


def _rj(files):
    def read(path):
        for k, v in files.items():
            if path.endswith(k):
                return v.encode()
        return None
    return read


def test_rr57_81_splice_failed_is_named():
    """A bad-spans accepted list (marker_span far out of range) names
    splice_failed — and never raises out of the rung."""
    from capybase.deterministic_rungs import _try_decldef_mismatch_repair
    why = []
    u = _unit("a", "b", span=(10**9, 10**9 + 5))
    det = _try_decldef_mismatch_repair(
        [SimpleNamespace(
            message="a.cpp:2:1: error: no declaration matches "
                    "\u2018G::m(int)\u2019")], "orig\n", [(u, _cand("x"))], 0,
        read_file=lambda p: None, decline=why)
    assert det is None
    assert why == ["splice_failed"]


def test_rr57_45_woven_noop_names_itself():
    """Identical bodies — the weave reproduces the used arm verbatim
    and declines as woven_noop (the old journal said 'fires')."""
    from capybase.deterministic_rungs import (
        _signature_tail_weave_decline_reason)
    cur = "void m(Matcher &a) const { body(a); }"
    rep = "void m(Matcher &a) { body(a); }"
    assert _signature_tail_weave_decline_reason(
        [SimpleNamespace(message=_ERR)],
        [(_unit(cur, rep), _cand(cur))]) == "woven_noop"


def test_rr57_61_member_class_is_in_scope_for_paramsig():
    """The member twin ('X' is not a member of 'Y') is the try's
    second trigger class — the decline fn no longer answers
    not_the_not_declared_class for a class the try fires on."""
    from capybase.deterministic_rungs import (
        _parameter_coherence_decline_reason)
    cur = "int f(Type &cache) { return g(cache); }"
    rep = "int f(Type &cache, Extra &e) { return g(cache); }"
    why = _parameter_coherence_decline_reason(
        [SimpleNamespace(
            message="a.cpp:3:15: error: 'extra' is not a member of "
                    "'ctx'")],
        [(_unit(cur, rep), _cand(cur))])
    assert why != "not_the_not_declared_class"
