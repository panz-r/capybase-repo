"""FU-PH15-1a/1b: the two sqlite-0117 doctrines.

1b — the pre-continue gate's attribution SEES THROUGH the generated
amalgamation: the gate command regenerates sqlite3.c from src/*.c and
compiles the amalgamation, so the errors naming the dropped both-sides
lines all read `sqlite3.c:NNNN`; stem attribution matched nothing, no
compiler indictment fired, and the advisory-tolerance doctrine shipped
a buffer the gate had positively caught. Localization through
`/* Begin file <name> */` markers attributes those errors to the merged
source — the repair ladder runs and the honest compiler-authority stop
replaces the silent ship.

1a — the both-sides-line invariant: a line VALUE present in BOTH
parents (multiset-min, whitespace-normalized) must survive the merge;
the transport's drops journal `both_sides_line_loss` (advisory).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.orchestrator import Orchestrator, _lost_both_sides_lines
from capybase.verification import (
    amalgamation_sections,
    amalgamation_section_stem,
)


class _Journal:
    def __init__(self) -> None:
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Git:
    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.stage_blobs: dict = {}
        self.unmerged: list = []

    def unmerged_paths(self):
        return list(self.unmerged)

    def read_stage_blob(self, path, stage):
        blob = self.stage_blobs.get((path, stage))
        if blob is None:
            raise RuntimeError(f"no stage {stage} for {path}")
        return blob

    def read_worktree_file(self, path):
        return (self.repo / path).read_bytes()


class _FakeOrch:
    step = 1
    # NOT dead: production's _step_merged_paths reaches it through
    # self (an Attribute load — RR57-84's scan-class lesson)
    _step_merged_paths = Orchestrator._step_merged_paths

    def __init__(self, repo: Path) -> None:
        self.journal = _Journal()
        self.git = _Git(repo)


for _name in ("_localize_through_amalgamation",
              "_attribute_gate_errors",
              "_capture_both_sides_for_step",
              "_both_sides_line_check",
              "_line_repair_gate"):
    setattr(_FakeOrch, _name, Orchestrator.__dict__[_name])


# The REAL amalgamation shape (verified against the reconstructed
# sqlite-history-0117 tree): top-level Begin/End pairs, and INLINED
# headers nested inside an includer's section (`Include X in the middle
# of Y`, X's own Begin, X's `End of`) — the includer's code CONTINUES
# after the nested End. The first live rerun caught the flat
# last-Begin-wins lookup mis-owning vdbe.c's own errors as `hwtime`.
_AMALGAMATION = (
    "/* the amalgamation's own preamble — belongs to no source */\n"
    "/************** Begin file main.c ***************************************/\n"
    "int main_c_line(void) { return 0; }\n"
    "/************** End of main.c ********************************************/\n"
    "/************** Begin file vdbe.c *********/\n"
    "int vdbe_top(void) { return 0; }\n"
    "/************** Include hwtime.h in the middle of vdbe.c *********************/\n"
    "/************** Begin file hwtime.h ******************************************/\n"
    "int hwtime_line(void) { return 0; }\n"
    "/************** End of hwtime.h **********************************************/\n"
    "int vdbe_after_include(void) { return 0; }\n"
    "/************** End of vdbe.c ************************************************/\n"
    "/* trailing amalgamation comment */\n"
)


def _repo_with_amalgamation(tmp_path: Path) -> Path:
    (tmp_path / "sqlite3.c").write_text(_AMALGAMATION, encoding="utf-8")
    return tmp_path


# ---------------------------------------------------------------------------
# the pure section helpers (verification.py)
# ---------------------------------------------------------------------------


def test_sections_parse_and_localize(tmp_path):
    secs = amalgamation_sections(_repo_with_amalgamation(tmp_path) / "sqlite3.c")
    # inclusion-stack ownership: the transition series carries pushes
    # AND pops; the lookup stays last-transition-wins
    assert (2, "main") in secs and (5, "vdbe") in secs
    assert amalgamation_section_stem(secs, 3) == "main"
    assert amalgamation_section_stem(secs, 1) is None       # preamble
    assert amalgamation_section_stem(secs, 4) is None       # End of main.c
    assert amalgamation_section_stem(secs, 6) == "vdbe"
    assert amalgamation_section_stem(secs, 9) == "hwtime"   # nested header
    # THE LIVE-FAILURE CLASS: after the nested End, vdbe.c OWNS again
    assert amalgamation_section_stem(secs, 11) == "vdbe"
    assert amalgamation_section_stem(secs, 12) is None      # End of vdbe.c
    assert amalgamation_section_stem(secs, 10_000) is None  # past EOF


def test_sections_decline_non_amalgamations(tmp_path):
    plain = tmp_path / "plain.c"
    plain.write_text("int x;\n", encoding="utf-8")
    assert amalgamation_sections(plain) is None          # no markers
    assert amalgamation_sections(tmp_path / "nope.c") is None  # absent


# ---------------------------------------------------------------------------
# 1b: the orchestrator's localization + two-stage attribution
# ---------------------------------------------------------------------------


def test_localize_through_amalgamation_attributes_merged_section(tmp_path):
    orch = _FakeOrch(_repo_with_amalgamation(tmp_path))
    merged_by_stem = {"vdbe": "src/vdbe.c"}
    cache: dict = {}
    # vdbe.c's OWN code, AFTER the nested hwtime.h block ended — the
    # exact line class the flat lookup mis-owned as hwtime
    err = ("sqlite3.c:11:30: error: 'iMeta' undeclared "
           "(first use in this function)")
    got = orch._localize_through_amalgamation(err, 11, merged_by_stem,
                                              cache, None)
    assert got == "src/vdbe.c"
    assert cache["sqlite3.c"]            # parsed once, cached for the leg


def test_localize_declines_non_merged_sections_and_preamble(tmp_path):
    orch = _FakeOrch(_repo_with_amalgamation(tmp_path))
    merged_by_stem = {"vdbe": "src/vdbe.c"}
    cache: dict = {}
    # inside main.c's section — a sibling, not a merged file
    assert orch._localize_through_amalgamation(
        "sqlite3.c:3:1: error: x", 3, merged_by_stem, cache, None) is None
    # inside the NESTED hwtime.h block — not a merged file either
    assert orch._localize_through_amalgamation(
        "sqlite3.c:9:1: error: x", 9, merged_by_stem, cache, None) is None
    # the amalgamation's own preamble
    assert orch._localize_through_amalgamation(
        "sqlite3.c:1:1: error: x", 1, merged_by_stem, cache, None) is None
    # past EOF
    assert orch._localize_through_amalgamation(
        "sqlite3.c:9999:1: error: x", 9999, merged_by_stem, cache,
        None) is None
    # the named file does not exist at all
    assert orch._localize_through_amalgamation(
        "other.c:5:1: error: x", 5, merged_by_stem, cache, None) is None


def test_attribute_gate_errors_amalgamation_indictment(tmp_path):
    """The sqlite-0117 shape: every error names the AMALGAMATION; the
    gate's content catch must reach the merged file (the indictment
    feeds off the non-empty attributed list) — while a sibling
    section's error stays unattributed."""
    orch = _FakeOrch(_repo_with_amalgamation(tmp_path))
    result = SimpleNamespace(units_by_path={"src/vdbe.c": object()})
    errors = [
        "make: *** [Makefile:648: sqlite3.lo] Error 1",      # driver line
        "sqlite3.c:11:60: error: 'iMeta' undeclared (first use in this function)",
        "sqlite3.c:11:5: error: 'iGen' undeclared (first use in this function)",
        "sqlite3.c:3:11: error: 'sqlite3' has no member named 'xPreUpdateCallback'",  # main.c section: not ours
    ]
    lines, paths, localized, declines = orch._attribute_gate_errors(
        errors, result, None)
    assert paths == ["src/vdbe.c", "src/vdbe.c"], (lines, paths)
    assert "'iMeta'" in lines[0] and "'iGen'" in lines[1]
    assert localized == {"sqlite3": "src/vdbe.c"}
    # the sibling-section error declines with its owner named — the
    # census class, not a silent []
    assert declines.get("owner_not_merged") == {"main": 1}, declines


def test_attribute_gate_errors_direct_stem_still_first(tmp_path):
    orch = _FakeOrch(_repo_with_amalgamation(tmp_path))
    result = SimpleNamespace(units_by_path={"src/vdbe.c": object()})
    lines, paths, localized, declines = orch._attribute_gate_errors(
        ["src/vdbe.c:12:1: error: expected ';' before 'x'"],
        result, None)
    assert paths == ["src/vdbe.c"]
    assert localized == {}          # direct match: no localization needed
    assert declines == {}           # and no decline reasons recorded


def test_attribute_gate_errors_empty_units_union_registry(tmp_path):
    """The PH15R3/R4 live diagnoses: a step resolved by the REPLAY-PLAN
    TRANSPORT reaches the pre-continue gate with an EMPTY
    result.units_by_path (a fresh StepResult) AND an empty
    self._units_by_path (the unit loop never ran) — the localization
    matched owner `vdbe` nine times and declined every one as
    not-merged. The attribution unions the step's CONFLICT PATHS
    (captured at step start) as the path-agnostic source."""
    orch = _FakeOrch(_repo_with_amalgamation(tmp_path))
    orch._step_conflict_paths = ["src/vdbe.c"]
    result = SimpleNamespace(units_by_path={})   # the live shape
    lines, paths, localized, declines = orch._attribute_gate_errors(
        ["sqlite3.c:11:60: error: 'iMeta' undeclared (first use in this function)"],
        result, None)
    assert paths == ["src/vdbe.c"], (lines, declines)
    assert localized == {"sqlite3": "src/vdbe.c"}
    assert declines == {}


# ---------------------------------------------------------------------------
# 1a: the both-sides-line invariant
# ---------------------------------------------------------------------------

_SIDES = (
    b"int f(void) {\n"
    b"  int iMeta; int iGen;\n"
    b"  res = 0;\n"
    b"  res = 0;\n"
    b"  return res;\n"
    b"}\n"
)


def test_lost_both_sides_lines_the_sqlite_0117_shape():
    # the transport dropped the declaration line, one `res = 0;`, and
    # the closing brace — every one present in BOTH sides
    buf = (
        b"int f(void) {\n"
        b"  res = 0;\n"
        b"  return res;\n"
    )
    lost = _lost_both_sides_lines(_SIDES, _SIDES, buf)
    got = {ln: (want, have) for ln, want, have in lost}
    assert got["int iMeta; int iGen;"] == (1, 0)
    assert got["res = 0;"] == (2, 1)
    assert got["}"] == (1, 0)


def test_lost_both_sides_lines_clean_merges_report_nothing():
    # taking current's text wholesale: every both-sides line survives
    assert _lost_both_sides_lines(_SIDES, _SIDES, _SIDES) == []
    # a legitimate single-side deletion is not the invariant's business
    cur = b"int f(void) {\n  int iMeta; int iGen;\n  return 0;\n}\n"
    rep = b"int f(void) {\n  return 0;\n}\n"
    buf = b"int f(void) {\n  return 0;\n}\n"
    assert _lost_both_sides_lines(cur, rep, buf) == []
    # whitespace-normalized identity: reindenting is not dropping
    buf_ws = _SIDES.replace(b"  int iMeta", b"      int iMeta")
    assert _lost_both_sides_lines(_SIDES, _SIDES, buf_ws) == []


def test_capture_and_check_journal_the_loss(tmp_path):
    orch = _FakeOrch(tmp_path)
    orch.git.unmerged = ["src/vdbe.c"]
    orch.git.stage_blobs[("src/vdbe.c", 2)] = _SIDES
    orch.git.stage_blobs[("src/vdbe.c", 3)] = _SIDES
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "vdbe.c").write_bytes(
        b"int f(void) {\n  res = 0;\n  return res;\n")

    capture = orch._capture_both_sides_for_step()
    assert capture == {"src/vdbe.c": (_SIDES, _SIDES)}
    # FU-PH15-1b's sibling fact: the capture also stashes the step's
    # conflict paths — the attribution's path-agnostic merged source
    assert orch._step_conflict_paths == ["src/vdbe.c"]

    orch._both_sides_line_check(capture)
    losses = [p for n, p in orch.journal.events
              if n == "both_sides_line_loss"]
    assert len(losses) == 1
    payload = losses[0]
    assert payload["path"] == "src/vdbe.c"
    lines = {d["line"]: (d["expected"], d["actual"])
             for d in payload["lost_lines"]}
    assert "int iMeta; int iGen;" in lines
    assert payload["lost_count"] == 3


def test_capture_skips_missing_stages_and_check_stays_silent_when_whole(tmp_path):
    orch = _FakeOrch(tmp_path)
    orch.git.unmerged = ["src/vdbe.c", "gone.txt"]
    orch.git.stage_blobs[("src/vdbe.c", 2)] = _SIDES
    orch.git.stage_blobs[("src/vdbe.c", 3)] = _SIDES
    # gone.txt has no stages: delete/delete is not the invariant's class
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "vdbe.c").write_bytes(_SIDES)   # nothing lost

    capture = orch._capture_both_sides_for_step()
    assert set(capture) == {"src/vdbe.c"}
    orch._both_sides_line_check(capture)
    assert not [n for n, _ in orch.journal.events
                if n == "both_sides_line_loss"]


# ---------------------------------------------------------------------------
# FU-PH15-6: the plan-rescue continue_failed decline restores
# ---------------------------------------------------------------------------


class _RestoreGit:
    def __init__(self, repo: Path, restore_ok: bool = True) -> None:
        self.repo = repo
        self.restore_ok = restore_ok
        self.restored_with = []
        self.checkouts = []

    def restore_unmerged(self, snap):
        self.restored_with.append(snap)
        return self.restore_ok

    def _run_ok(self, args, what=""):
        if args[:2] == ["checkout", "HEAD"]:
            self.checkouts.append(args[-1])
            return "ok"
        raise AssertionError(f"unexpected git call: {args}")


for _name in ("_restore_plan_rescue_landing",):
    setattr(_FakeOrch, _name, Orchestrator.__dict__[_name])


def test_restore_plan_rescue_landing_restores_and_cleans(tmp_path):
    orch = _FakeOrch(tmp_path)
    orch.git = _RestoreGit(tmp_path)
    snap = {"src/vdbe.c": (b"<<<<<<<\n", ["rec1", "rec2"])}

    ok = orch._restore_plan_rescue_landing(
        snap, ["src/vdbe.c", "generated.c"])
    assert ok is True
    # the conflicted path: the SNAPSHOT owns it (stages replayed),
    # never a HEAD checkout
    assert orch.git.restored_with == [snap]
    assert orch.git.checkouts == ["generated.c"]


def test_restore_plan_rescue_landing_fails_open_on_mismatch(tmp_path):
    orch = _FakeOrch(tmp_path)
    orch.git = _RestoreGit(tmp_path, restore_ok=False)
    ok = orch._restore_plan_rescue_landing(
        {"src/vdbe.c": (b"markers", ["rec"])}, ["src/vdbe.c"])
    assert ok is False
    # RR57-84: the "journals loudly" half was unasserted doctrine —
    # pinned at the source grain: the failed restore is EMITTED
    # (plan_rescue_restore carries restored:False), never silent.
    import inspect
    from capybase import orchestrator as _orch_src
    _src = inspect.getsource(_orch_src)
    assert '"plan_rescue_restore"' in _src
    assert '"restored": _ok_restore' in _src


def test_restore_plan_rescue_landing_without_snapshot_cleans_writes(tmp_path):
    orch = _FakeOrch(tmp_path)
    orch.git = _RestoreGit(tmp_path)
    ok = orch._restore_plan_rescue_landing(None, ["new_file.c"])
    assert ok is True
    assert orch.git.checkouts == ["new_file.c"]


def test_rr5_29_stem_collisions_attribute_by_basename(tmp_path):
    """RR5-29 (fails pre-fix): a stem claimed by TWO merged paths
    (include/parser.h + src/parser.c) made attribution an
    order-dependent coin flip — the stem dict kept the LAST path, the
    micro scan returned the FIRST, and a header's error could splice a
    repair into the implementation. The diagnostic's own basename (the
    regex always carries the extension) now attributes exactly; a stem
    still claimed by two paths names NEITHER."""
    orch = _FakeOrch(_repo_with_amalgamation(tmp_path))
    # the header FIRST: pre-fix the last-write-wins stem dict kept
    # src/parser.c — the header's error attributed to the implementation
    result = SimpleNamespace(units_by_path={
        "include/parser.h": object(), "src/parser.c": object()})
    lines, paths, localized, declines = orch._attribute_gate_errors(
        ["include/parser.h:12:1: error: unknown type name 'T'"],
        result, None)
    assert paths == ["include/parser.h"], (lines, paths, declines)


def test_rr5_29_micro_path_ambiguous_stem_declines(tmp_path):
    """The micro-repair seam: an ambiguous stem returns None (no
    wrong-file splice) under BOTH list orders; a unique stem keeps
    today's match."""
    f = Orchestrator._micro_path_for_stem   # unbound: uses no self state
    assert f(object(), ["src/parser.c", "include/parser.h"], "parser") is None
    assert f(object(), ["include/parser.h", "src/parser.c"], "parser") is None
    assert f(object(), ["src/parser.c", "include/other.h"], "parser") == "src/parser.c"
