"""M12-1 (S30-23): THE MICRO-REPAIR CORPUS MINER — the M12-2 corpus's
builder, pinned.

Every entry carries the registered schema: source identifiers, the
localized editable unit (unit-scoped) or the honest scope=file (the
beam family — no sibling unit's span may be borrowed), the read-only
repair context (bounded heads + hashes — the entry is an INDEX), the
root diagnostic, ALL attempts with decline reasons, the successful
repair if any, and the toolchain fingerprint. Non-converting entries
are the gold regression fixtures (both directions pinned)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path


def _load_miner():
    spec = importlib.util.spec_from_file_location(
        "micro_repair_corpus",
        Path(__file__).resolve().parent.parent
        / "scripts" / "micro_repair_corpus.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["micro_repair_corpus"] = mod
    try:
        spec.loader.exec_module(mod)  # type: ignore[arg-type]
    finally:
        # RR47-19 (RR46-85's leg): the entry was inserted and left —
        # sys.modules pollution across the suite (11+ sibling files
        # share the pattern; this file now models the restored shape);
        # the module object survives via _m, the registry entry does not
        sys.modules.pop("micro_repair_corpus", None)
    return mod


_m = _load_miner()


def _session(tmp_path: Path, case: str, session: str,
             events: list[dict], debug: dict | None = None) -> Path:
    """Materialize a synthetic flight session dir."""
    sd = tmp_path / case / session
    sd.mkdir(parents=True)
    lines = []
    for i, e in enumerate(events):
        e = dict(e)
        e.setdefault("seq", i)
        lines.append(json.dumps(e))
    (sd / "journal.jsonl").write_text("\n".join(lines) + "\n")
    if debug is not None:
        dd = sd / "final" / "debug" / debug.get("dir_name", "u")
        dd.mkdir(parents=True)
        (dd / "metadata.json").write_text(json.dumps(
            debug.get("meta", {})))
        for name, text in debug.get("texts", {}).items():
            (dd / f"{name}.txt").write_text(text)
    return tmp_path


UNIT_EVENTS = [
    {"event_type": "policy_v1_load", "payload": {"path": "/p/v1.json"}},
    {"event_type": "session_started",
     "payload": {"capybase_version": "0.1.0"}},
    {"event_type": "candidate_validated", "path": "a.py",
     "unit_id": "a.py:1:0",
     "payload": {"passed": False,
                 "hard_failures": ["mismatched closer at line 2"]}},
    {"event_type": "unit_variant_freeze_declined", "path": "a.py",
     "unit_id": "a.py:1:0",
     "payload": {"family": "closer", "changed_lines": [5],
                 "region": [1, 1]}},
    {"event_type": "typed_plan_declined", "path": "a.py",
     "unit_id": "a.py:1:0",
     "payload": {"reason": "no_fresh_candidate", "empty_returns": 0,
                 "reroll_returns": 1}},
]


def test_unit_scoped_declined_entry_shape(tmp_path):
    root = _session(
        tmp_path, "synthetic-0001", "s1", UNIT_EVENTS,
        debug={"dir_name": "a.py_1_0",
               "meta": {"unit_id": "a.py:1:0", "path": "a.py",
                        "language": "python", "marker_span": [1, 1],
                        "escalated": True, "reason": "stalled"},
               "texts": {"base": "b0\nb1\n",
                         "last_attempt": "x = [1,\n"}})
    entries = _m.build_corpus([root])
    assert len(entries) == 1
    e = entries[0]
    assert e["scope"] == "unit"
    assert e["case_id"] == "synthetic-0001" and e["session"] == "s1"
    assert e["unit_id"] == "a.py:1:0" and e["language"] == "python"
    assert e["outcome"] == "declined"
    assert e["successful_repair"] is None
    assert e["editable_unit"] == {
        "marker_span": [1, 1], "escalated": True,
        "escalation_reason": "stalled"}
    assert e["root_diagnostic"] == "mismatched closer at line 2"
    # the repair context: bounded heads + hashes, both directions
    ctx = e["repair_context"]
    # heads are split-based (the trailing newline keeps an empty final
    # element — the convention pinned as-is)
    assert ctx["base"]["head"] == ["b0", "b1", ""]
    assert ctx["base"]["n_lines"] == 3 and len(ctx["base"]["sha"]) == 16
    assert e["candidate_before_repair"]["head"] == ["x = [1,", ""]
    # ALL attempts with their reasons
    atts = {(a["rung"], a["outcome"]): a for a in e["attempts"]}
    assert atts[("unit_variant", "declined")]["family"] == "closer"
    assert atts[("unit_variant", "declined")]["changed_lines"] == [5]
    assert (atts[("typed_plan", "declined")]["reroll_returns"] == 1)
    assert e["fingerprint"] == {"policy_head": "/p/v1.json",
                                "capybase_version": "0.1.0"}
    assert "a.py" in e["entry_id"]  # RR46-85: the subsumed endswith arm dropped


def test_file_scoped_converted_entry_shape(tmp_path):
    """The beam family (no unit_id): scope=file, NO borrowed unit
    metadata (an arbitrary sibling unit's span would misdescribe the
    edit scope), the rescue recorded as the successful repair."""
    events = [
        {"event_type": "terminal_beam_engaged", "path": "a.py",
         "payload": {"substrate_units": 3}},
        {"event_type": "terminal_beam_rescued", "path": "a.py",
         "payload": {"path": "a.py"}},
    ]
    root = _session(
        tmp_path, "synthetic-0002", "s2", events,
        # a debug dir EXISTS for a sibling unit — it must NOT leak in
        debug={"dir_name": "a.py_1_0",
               "meta": {"unit_id": "a.py:1:0", "path": "a.py",
                        "language": "python", "marker_span": [1, 1]},
               "texts": {"base": "b\n"}})
    entries = _m.build_corpus([root])
    assert len(entries) == 1
    e = entries[0]
    assert e["scope"] == "file" and e["unit_id"] is None
    assert e["editable_unit"] == {"scope": "file"}
    assert e["repair_context"] is None
    assert e["outcome"] == "converted"
    assert e["successful_repair"] == {
        "seq": 1, "rung": "terminal_beam", "outcome": "applied"}


def test_both_flight_layouts_discover(tmp_path):
    """The harness layout and the --preserve-flights doubled
    flights/flights layout (the S30-20+ trial shape) both discover,
    with the right case_id."""
    for layout in ("direct", "doubled"):
        base = tmp_path / layout
        (base / "flights").mkdir(parents=True)
        sd = (base / "flights" / "c1" / "sess")
        if layout == "doubled":
            sd = (base / "flights" / "flights" / "c1" / "sess")
        sd.mkdir(parents=True)
        (sd / "journal.jsonl").write_text(json.dumps(
            {"seq": 0, "event_type": "terminal_beam_declined",
             "path": "a.py", "payload": {"reason": "no_rung_applied"}})
            + "\n")
        entries = _m.build_corpus([base])
        assert len(entries) == 1, layout
        assert entries[0]["case_id"] == "c1", layout
        assert entries[0]["attempts"][0]["reason"] == "no_rung_applied"


def _freeze_flight(tmp_path, *, tamper=None, drop_debug=False,
                   single_record=False):
    """A synthetic flight reproducing the sklearn freeze shape: the
    defect (')' closing while '[' pends) sits OUTSIDE the unit's region
    — the rung's repair lands on line 5 and THE FREEZE declines it."""
    original = ("def f():\n"          # 0
                "<<<<<<<\n"           # 1  region start (span [2,2] 1-based)
                "=======\n"           # 2
                ">>>>>>>\n"           # 3
                "    y = [g(1),\n"    # 4  '[' opens (the original's text)
                "    z = h(2))\n")    # 5  ')' vs pending '[' — line 6 1-based
    events = [
        {"event_type": "candidate_validated", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"passed": False, "hard_failures": [
             "SyntaxError: closing parenthesis ')' does not match "
             "opening parenthesis '[' (at line 6)"]}},
        # the rung declines BOTH cross-line variants (the insert and
        # the flip) — the record carries the two events (the live
        # journals show the same x2)
        {"event_type": "unit_variant_freeze_declined", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"family": "closer",
                     # the rung's true accounting under the RR4-16
                     # context law: the candidate's trailing newline
                     # renders NO artifact line — the region is exactly
                     # the resolved lines ([2,2], no S30-16-era [2,3]
                     # inflation) and the defect line keeps its true
                     # index (no artifact shift)
                     "changed_lines": tamper or [5],
                     "region": [2, 2]}},
        {"event_type": "unit_variant_freeze_declined", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"family": "closer",
                     "changed_lines": tamper or [5],
                     "region": [2, 2]}},
    ]
    if single_record:
        # keep the validation + exactly ONE freeze decline (drop the
        # rung's second — the count drift under test)
        events[:] = events[:2]
    debug = None if drop_debug else {
        "dir_name": "a.py_1_0",
        "meta": {"unit_id": "a.py:1:0", "path": "a.py",
                 "language": "python", "marker_span": [2, 2],
                 "escalated": True, "reason": "stalled"},
        "texts": {"base": "", "current": "ok\n", "replayed": "ok\n",
                  "last_attempt": "ok\n"},
    }
    root = _session(tmp_path, "synthetic-freeze", "s1", events,
                    debug=debug)
    final_dir = root / "synthetic-freeze" / "s1" / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    (final_dir / "resolved-a.py").write_text(original)
    return root


def test_replay_reproduces_the_recorded_freeze_decline(tmp_path):
    """THE REGRESSION CONTRACT, end to end: the corpus entry built from
    the journal, the flight's own materials, and the REAL rung — the
    replay must reproduce the recorded decline exactly (changed_lines
    AND region)."""
    entries = _m.build_corpus([_freeze_flight(tmp_path)])
    assert len(entries) == 1
    sd = tmp_path / "synthetic-freeze" / "s1"
    r = _m.replay_entry(entries[0], sd)
    assert r["verdict"] == "reproduced", r
    _expect = [{"changed_lines": [5], "region": [2, 2]}] * 2
    assert r["observed"] == _expect
    assert r["recorded"] == r["observed"]


def test_replay_detects_divergence(tmp_path):
    """A tampered record (changed_lines [9]) diverges — the verifier
    must catch a corpus entry that no longer matches the rung's
    behavior (the regression suite's whole point)."""
    entries = _m.build_corpus(
        [_freeze_flight(tmp_path, tamper=[9])])
    r = _m.replay_entry(entries[0],
                        tmp_path / "synthetic-freeze" / "s1")
    assert r["verdict"] == "diverged"
    assert r["recorded"] == [{"changed_lines": [9],
                              "region": [2, 2]}] * 2
    assert r["observed"] == [{"changed_lines": [5],
                              "region": [2, 2]}] * 2


def test_replay_count_drift_diverges(tmp_path):
    """S30-24b: the COUNT is part of the contract — a record with ONE
    freeze decline against the rung's TWO (the insert and the flip)
    diverges; zip alone would have matched pairwise and reported
    reproduced."""
    entries = _m.build_corpus(
        [_freeze_flight(tmp_path, single_record=True)])
    r = _m.replay_entry(entries[0],
                        tmp_path / "synthetic-freeze" / "s1")
    assert r["verdict"] == "diverged"
    assert len(r["recorded"]) == 1 and len(r["observed"]) == 2


def test_replay_missing_material_and_unreplayable(tmp_path):
    root = _freeze_flight(tmp_path, drop_debug=True)
    entries = _m.build_corpus([root])
    r = _m.replay_entry(entries[0],
                        tmp_path / "synthetic-freeze" / "s1")
    assert r["verdict"] == "missing_material"
    # and the resolved file missing entirely is the same honest class
    root2 = _freeze_flight(tmp_path / "b", drop_debug=True)
    (root2 / "synthetic-freeze" / "s1" / "final").mkdir(
        parents=True, exist_ok=True)
    entries2 = _m.build_corpus([root2])
    assert _m.replay_entry(
        entries2[0], root2 / "synthetic-freeze" / "s1")["verdict"] == (
        "missing_material")
    # a file-scoped BEAM entry WITHOUT a snapshot is the new honest
    # class (S30-25: the beam family replays from the snapshot); an
    # arms-only entry remains unreplayable_family
    file_root = _session(tmp_path / "c", "synthetic-file", "s2", [
        {"event_type": "terminal_beam_declined", "path": "a.py",
         "payload": {"reason": "no_rung_applied"}}])
    fe = _m.build_corpus([file_root])[0]
    assert fe["scope"] == "file"
    assert _m.replay_entry(
        fe, file_root / "synthetic-file" / "s2")["verdict"] == (
        "missing_material")
    arms_root = _session(tmp_path / "d", "synthetic-arms", "s3", [
        {"event_type": "terminal_arms_declined", "path": "a.py",
         "payload": {"arm": "pystring", "reason": "not_string_failure"}}])
    ae = _m.build_corpus([arms_root])[0]
    assert _m.replay_entry(
        ae, arms_root / "synthetic-arms" / "s3")["verdict"] == (
        "unreplayable_family")


# ---------------------------------------------------------------------------
# S30-25: the substrate snapshot + the file-scoped (beam) replay
# ---------------------------------------------------------------------------

# RR39-03 moved-law carry: the fixtures' duplicate is a FUNCTION
# duplicate now — the whole-file gate no longer declines VARIABLE
# duplicates (severity routes at the Phase-B boundary; the landed law
# "even NEW variable duplicates won't block a correct merge"), and the
# gate-decline -> S30-21b wiring -> S30-22 eradication chain these
# tests replay needs the still-declining class.
_DUP_ORIGINAL = ("import numpy as np\n"
                 "def _fit(X):\n"
                 "    return np.asarray(X)\n"
                 "\n"
                 "def predict(m):\n"
                 "    return m\n")
_DUP_ASSEMBLY = ("import numpy as np\n"
                 "def _fit(X):\n"
                 "    return np.asarray(X)\n"
                 "def _fit(X):\n"
                 "    return np.asarray(X, dtype=float)\n"
                 "\n"
                 "def predict(m):\n"
                 "    return m\n")


def test_beam_engagement_persists_the_substrate_snapshot(tmp_path):
    """The snapshot lands through the _dump_conflict_bundles channel
    (best-effort instrumentation): the (unit, candidate-text) pairs,
    the original worktree text, the escalated failures, and the stage
    sides — the exact material the file-scoped replay needs."""
    import json as _json
    orch = _m._replay_orch()
    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF
    unit = _CU(
        session_id="replay", step_index=1, path="a.py",
        language="python", unit_id="a.py:1:0", unit_kind="whole_file",
        marker_span=None,
        base=_CS(label="BASE", text=""),
        current=_CS(label="CURRENT_UPSTREAM_SIDE", text=_DUP_ASSEMBLY),
        replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=_DUP_ASSEMBLY),
        original_worktree_text=_DUP_ORIGINAL)
    cand = _CR(candidate_id="c", unit_id=unit.unit_id, model_name="m",
               prompt_version="v", resolved_text=_DUP_ASSEMBLY)
    orch._terminal_beam_rescue(
        "a.py", [(unit, cand)],
        [_VF(validator="syntax", severity="error",
             message="SyntaxError: invalid syntax (at line 2)",
             detail={})])
    snap_path = (orch.paths.final / "debug" / "beam_a.py"
                 / "substrate.json")
    assert snap_path.exists(), "the snapshot must persist at engagement"
    snap = _json.loads(snap_path.read_text())
    assert snap["path"] == "a.py" and snap["language"] == "python"
    assert snap["original_worktree_text"] == _DUP_ORIGINAL
    assert snap["substrate"][0]["candidate_text"] == _DUP_ASSEMBLY
    assert snap["substrate"][0]["unit_id"] == "a.py:1:0"
    assert snap["escalated_failures"][0]["validator"] == "syntax"
    assert "micro_stage_sides" in snap


def test_assembly_pass_rescue_also_persists_the_snapshot(tmp_path):
    """S30-25b: the snapshot write originally sat AFTER the
    assembly-pass pre-check — whose `return substrate` skipped it
    entirely, so exactly the assembly-pass-rescued sessions (the
    mechanism's own success shape) lost their replay material. The
    write now precedes the pre-check; pinned on the rescue path."""
    import json as _json
    orch = _m._replay_orch()
    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF
    clean = "def f(x):\n    return [g(x)]\n"
    unit = _CU(
        session_id="replay", step_index=1, path="a.py",
        language="python", unit_id="a.py:1:0", unit_kind="whole_file",
        marker_span=None,
        base=_CS(label="BASE", text=""),
        current=_CS(label="CURRENT_UPSTREAM_SIDE", text=clean),
        replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=clean),
        original_worktree_text=clean)
    cand = _CR(candidate_id="c", unit_id=unit.unit_id, model_name="m",
               prompt_version="v", resolved_text=clean)
    out = orch._terminal_beam_rescue(
        "a.py", [(unit, cand)],
        [_VF(validator="syntax", severity="error",
             message="SyntaxError: invalid syntax (at line 2)",
             detail={})])
    assert out is not None, "the assembly-pass rescue must fire"
    snap_path = (orch.paths.final / "debug" / "beam_a.py"
                 / "substrate.json")
    assert snap_path.exists(), (
        "the rescue path must persist the snapshot too")
    snap = _json.loads(snap_path.read_text())
    assert snap["substrate"][0]["candidate_text"] == clean


def _beam_flight(tmp_path, *, assembly, original, recorded_rescued,
                 tamper_reason=None):
    """A synthetic flight with a HAND-BUILT substrate snapshot (the
    writer is pinned separately) plus the journal record of the beam's
    own verdict, for the replay to reproduce or diverge against."""
    import json as _json
    # the record must carry the FULL real event set the chain emits
    # (the gate decline, the seam decline on the parsing assembly, the
    # dup verdict, the terminal outcome) — the replay compares multisets
    events = [
        {"event_type": "beam_assembly_gate_declined",
         "path": "a.py",
         "payload": {"failures": [
             ["duplicate_definition",
              "line 3: function '_fit' defined more than "
              "once"]]}},
        {"event_type": "seam_delimiter_declined", "path": "a.py",
         "payload": {"reason": "assembly_parses"}},
    ]
    if recorded_rescued:
        events.append(
            {"event_type": "terminal_beam_rescued", "path": "a.py",
             "payload": {}})
    else:
        events.append(
            {"event_type": "dup_eradication_declined", "path": "a.py",
             "payload": {"reason": tamper_reason
                         or "semantic_divergence"}})
        events.append(
            {"event_type": "terminal_beam_declined", "path": "a.py",
             "payload": {"reason": tamper_reason or "no_rung_applied"}})
    root = _session(tmp_path, "synthetic-beam", "s1", events)
    snap_dir = (root / "synthetic-beam" / "s1" / "final" / "debug"
                / "beam_a.py")
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_dir.joinpath("substrate.json").write_text(_json.dumps({
        "path": "a.py", "language": "python",
        "original_worktree_text": original,
        "substrate": [{"unit_id": "a.py:1:0", "marker_span": None,
                       "candidate_text": assembly,
                       "model_name": "m", "provenance": "plain_llm"}],
        "escalated_failures": [
            {"validator": "syntax",
             "message": "SyntaxError: invalid syntax (at line 2)"}],
        "micro_stage_sides": {"current": "", "replayed": "",
                              "base": ""},
    }))
    return root


def test_beam_replay_reproduces_the_dup_rescue(tmp_path):
    """The POSITIVE direction: the kept-base duplicate assembly — the
    replay's real beam (assembly-pass gate decline -> the S30-21b
    wiring -> the S30-22 eradication) RESCUES, reproducing the
    record."""
    root = _beam_flight(tmp_path, assembly=_DUP_ASSEMBLY,
                        original=_DUP_ORIGINAL, recorded_rescued=True)
    entries = _m.build_corpus([root])
    assert any(a["rung"] == "terminal_beam" for a in entries[0]["attempts"])
    r = _m.replay_entry(entries[0], root / "synthetic-beam" / "s1")
    assert r["verdict"] == "reproduced", r
    assert r["observed_rescued"] is True and r["recorded_rescued"] is True


def test_beam_replay_reproduces_the_divergence_decline(tmp_path):
    """The NEGATIVE direction (the gold): the two fresh-and-different
    copies — the replay's dup rung declines semantic_divergence and the
    beam declines no_rung_applied, both matching the record; a tampered
    final reason diverges."""
    diverged = _DUP_ORIGINAL.replace(
        "def _fit(X):\n    return np.asarray(X)\n",
        "def _fit(X):\n    return asarray(X)\n"
        "def _fit(X):\n    return csr_matrix(X)\n")
    root = _beam_flight(tmp_path, assembly=diverged,
                        original=_DUP_ORIGINAL, recorded_rescued=False)
    entries = _m.build_corpus([root])
    r = _m.replay_entry(entries[0], root / "synthetic-beam" / "s1")
    assert r["verdict"] == "reproduced", r
    assert r["observed_final"] == "no_rung_applied"
    assert r["rung_reasons_match"] is True
    # the tampered record diverges
    root2 = _beam_flight(tmp_path / "b", assembly=diverged,
                         original=_DUP_ORIGINAL, recorded_rescued=False,
                         tamper_reason="gate_rejects")
    entries2 = _m.build_corpus([root2])
    r2 = _m.replay_entry(entries2[0], root2 / "synthetic-beam" / "s1")
    assert r2["verdict"] == "diverged"
    assert r2["recorded_final"] == "gate_rejects"
    assert r2["observed_final"] == "no_rung_applied"


# ---------------------------------------------------------------------------
# S30-26: the minimizer (self-contained fixtures)
# ---------------------------------------------------------------------------

def _padded_freeze_flight(tmp_path):
    """The freeze shape embedded in a LARGE padded original (40 filler
    lines above, 30 below) — the minimizer's shrink target."""
    filler_top = "\n".join(f"# filler line {i}" for i in range(40))
    filler_bot = "\n".join(f"# tail filler {i}" for i in range(30))
    original = (
        filler_top + "\n"
        "def f():\n"          # line 40 (0-based)
        "<<<<<<<\n"           # 41 — region start
        "=======\n"           # 42
        ">>>>>>>\n"           # 43 — region end
        "    y = [g(1),\n"    # 44 — '[' opens
        "    z = h(2))\n"     # 45 — ')' vs pending '['
        + filler_bot + "\n")
    events = [
        {"event_type": "candidate_validated", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"passed": False, "hard_failures": [
             "SyntaxError: closing parenthesis ')' does not match "
             "opening parenthesis '[' (at line 46)"]}},
        {"event_type": "unit_variant_freeze_declined", "path": "a.py",
         "unit_id": "a.py:1:0",
         # the rung's true accounting under the RR4-16 context law
         # (derived by running it): no artifact line — the 3-line span
         # collapses to ONE rendered line, the defect (')' closing
         # while '[' pends, 0-based 45) lands at 43, region [41, 41]
         "payload": {"family": "closer", "changed_lines": [43],
                     "region": [41, 41]}},
        {"event_type": "unit_variant_freeze_declined", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"family": "closer", "changed_lines": [43],
                     "region": [41, 41]}},
    ]
    root = _session(
        tmp_path, "synthetic-pad", "s1", events,
        debug={"dir_name": "a.py_1_0",
               "meta": {"unit_id": "a.py:1:0", "path": "a.py",
                        "language": "python", "marker_span": [41, 43],
                        "escalated": True, "reason": "stalled"},
               "texts": {"base": "", "current": "ok\n",
                         "replayed": "ok\n",
                         "last_attempt": "ok\n"}})
    final_dir = root / "synthetic-pad" / "s1" / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    (final_dir / "resolved-a.py").write_text(original)
    return root


def test_minimizer_shrinks_to_a_self_contained_fixture(tmp_path):
    """The padded original (77 lines) minimizes to a small window that
    still reproduces; the fixture is SELF-CONTAINED — its own original,
    span, candidate, diagnostic, and the REMAPPED expectation replay
    through the core WITHOUT the flight."""
    root = _padded_freeze_flight(tmp_path)
    sd = root / "synthetic-pad" / "s1"
    entries = _m.build_corpus([root])
    # the full-material replay reproduces first
    assert _m.replay_entry(entries[0], sd)["verdict"] == "reproduced"
    r = _m.minimize_uv_entry(entries[0], sd)
    assert r["verdict"] == "minimized", r
    assert r["original_lines"] == 77 and r["fixture_lines"] < 20
    fx = r["fixture"]
    # the fixture replays standalone (offset 0 — the expectation is
    # already in the fixture's frame)
    v = _m._replay_uv_core(
        entries[0]["entry_id"], fx["path"], fx["language"],
        fx["unit_id"], fx["original"], tuple(fx["marker_span"]),
        fx["candidate_text"], fx["diagnostic"],
        [{"changed_lines": e["changed_lines"], "region": e["region"]}
         for e in fx["expected_freeze_declines"]])
    assert v["verdict"] == "reproduced", v
    # the expectation is REMAPPED (the region shifted to the window)
    assert fx["expected_freeze_declines"][0]["region"][0] == (
        fx["marker_span"][0])


def test_minimizer_declines_not_reproducing_entries(tmp_path):
    """An entry whose full-material replay diverges is not minimizable
    (the minimizer only shrinks REPRODUCING fixtures)."""
    root = _freeze_flight(tmp_path, tamper=[9])
    sd = tmp_path / "synthetic-freeze" / "s1"
    entries = _m.build_corpus([root])
    r = _m.minimize_uv_entry(entries[0], sd)
    assert r["verdict"] == "not_reproducing"
    assert r["replay"] == "diverged"


# ---------------------------------------------------------------------------
# S30-27: the typed-plan decline replay + the family aggregation
# ---------------------------------------------------------------------------

def _typed_plan_flight(tmp_path, *, reason="no_fresh_candidate",
                       empty=0, reroll=1):
    own_defect = "def f(x):\n    return [g(x))\n"
    original = ("def f():\n"
                "<<<<<<<\n"
                "=======\n"
                ">>>>>>>\n"
                "    y = [g(1),\n"
                "    z = h(2))\n")
    events = [
        {"event_type": "candidate_validated", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"passed": False, "hard_failures": [
             "SyntaxError: closing parenthesis ')' does not match "
             "opening parenthesis '[' (at line 5)"]}},
        {"event_type": "typed_plan_engaged", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"family": "mismatched_closer", "own_line": 2,
                     "retry_count": 2}},
        {"event_type": "typed_plan_declined", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"reason": reason, "empty_returns": empty,
                     "reroll_returns": reroll}},
    ]
    root = _session(
        tmp_path, "synthetic-tp", "s1", events,
        debug={"dir_name": "a.py_1_0",
               "meta": {"unit_id": "a.py:1:0", "path": "a.py",
                        "language": "python", "marker_span": [1, 3],
                        "escalated": True, "reason": "stalled"},
               "texts": {"base": "", "current": "ok\n",
                         "replayed": "ok\n",
                         "last_attempt": own_defect}})
    final_dir = root / "synthetic-tp" / "s1" / "final"
    final_dir.mkdir(parents=True, exist_ok=True)
    (final_dir / "resolved-a.py").write_text(original)
    return root


def test_typed_plan_no_fresh_candidate_replays(tmp_path):
    """The decline-side replay: the probe guilt and the engaged family
    RE-DERIVE from the candidate's own text, and the scripted engine
    returns the recorded reroll — the replay reproduces the engaged
    family and the no_fresh_candidate decline."""
    root = _typed_plan_flight(tmp_path)
    entries = _m.build_corpus([root])
    assert any(a["rung"] == "typed_plan" for a in entries[0]["attempts"])
    r = _m.replay_entry(entries[0], root / "synthetic-tp" / "s1")
    assert r["verdict"] == "reproduced", r
    assert r["sub_verdicts"] == ["reproduced"]


def test_typed_plan_verify_failed_is_honestly_unreplayable(tmp_path):
    """verify_failed depends on the fresh candidate's text, which the
    record does not carry — the honest not_replayable (the aggregate
    still reports the unit_variant sub-verdict)."""
    root = _typed_plan_flight(tmp_path, reason="verify_failed")
    entries = _m.build_corpus([root])
    r = _m.replay_typed_plan_entry(entries[0],
                                   root / "synthetic-tp" / "s1")
    assert r["verdict"] == "not_replayable"
    assert "unrecorded" in r["why"]


def test_arms_engagement_persists_its_own_snapshot(tmp_path):
    """S30-27: the arms share the substrate writer — their engagement
    persists arms_<path>/substrate.json (the beam's own snapshot is a
    distinct record)."""
    import json as _json
    orch = _m._replay_orch()
    from capybase.conflict_model import (
        CandidateResolution as _CR,
        ConflictSide as _CS,
        ConflictUnit as _CU,
    )
    from capybase.verification import VerificationFailure as _VF
    clean = "def f(x):\n    return 1\n"
    unit = _CU(
        session_id="replay", step_index=1, path="a.py",
        language="python", unit_id="a.py:1:0", unit_kind="whole_file",
        marker_span=None,
        base=_CS(label="BASE", text=""),
        current=_CS(label="CURRENT_UPSTREAM_SIDE", text=clean),
        replayed=_CS(label="REPLAYED_COMMIT_SIDE", text=clean),
        original_worktree_text=clean)
    cand = _CR(candidate_id="c", unit_id=unit.unit_id, model_name="m",
               prompt_version="v", resolved_text=clean)
    orch._terminal_path_arms(
        "a.py", [(unit, cand)],
        [_VF(validator="syntax", severity="error",
             message="SyntaxError: invalid syntax (at line 2)",
             detail={})])
    snap = (orch.paths.final / "debug" / "arms_a.py" / "substrate.json")
    assert snap.exists()
    assert _json.loads(snap.read_text())["substrate"][0][
        "candidate_text"] == clean


# ---------------------------------------------------------------------------
# S30-28: the arms engine + the beam minimizer
# ---------------------------------------------------------------------------

def _arms_flight(tmp_path):
    """A pure-arms entry with its OWN snapshot: the assembly parses
    clean (both arms decline: pystring not_string_failure, glue
    no_compiling_variant)."""
    import json as _json
    clean = "def f(x):\n    return [g(x)]\n"
    events = [
        {"event_type": "terminal_arms_declined", "path": "a.py",
         "payload": {"arm": "pystring",
                     "reason": "not_string_failure"}},
        {"event_type": "terminal_arms_declined", "path": "a.py",
         "payload": {"arm": "boundary_glue",
                     "reason": "no_compiling_variant"}},
    ]
    root = _session(tmp_path, "synthetic-arms2", "s1", events)
    snap_dir = (root / "synthetic-arms2" / "s1" / "final" / "debug"
                / "arms_a.py")
    snap_dir.mkdir(parents=True, exist_ok=True)
    snap_dir.joinpath("substrate.json").write_text(_json.dumps({
        "path": "a.py", "language": "python",
        "original_worktree_text": clean,
        "substrate": [{"unit_id": "a.py:1:0", "marker_span": None,
                       "candidate_text": clean,
                       "model_name": "m", "provenance": "plain_llm"}],
        "escalated_failures": [
            {"validator": "syntax",
             "message": "SyntaxError: invalid syntax (at line 2)"}],
        "micro_stage_sides": {"current": "", "replayed": "",
                              "base": ""},
    }))
    return root


def test_arms_engine_replays_the_declines(tmp_path):
    root = _arms_flight(tmp_path)
    entries = _m.build_corpus([root])
    assert entries[0]["scope"] == "file"
    r = _m.replay_entry(entries[0], root / "synthetic-arms2" / "s1")
    assert r["verdict"] == "reproduced", r
    assert sorted(r["observed"]) == [
        "boundary_glue:no_compiling_variant",
        "pystring:not_string_failure"]


def test_beam_minimizer_shrinks_the_divergence_shape(tmp_path):
    """The beam entry (from its snapshot) minimizes: the window keeps
    the duplicate's lines, the replay reproduces the divergence
    decline, and the fixture replays STANDALONE."""
    diverged = _DUP_ORIGINAL.replace(
        "def _fit(X):\n    return np.asarray(X)\n",
        "def _fit(X):\n    return asarray(X)\n"
        "def _fit(X):\n    return csr_matrix(X)\n")
    root = _beam_flight(tmp_path, assembly=diverged,
                        original=_DUP_ORIGINAL, recorded_rescued=False)
    sd = root / "synthetic-beam" / "s1"
    entries = _m.build_corpus([root])
    r = _m.minimize_beam_entry(entries[0], sd)
    assert r["verdict"] == "minimized", r
    assert r["standalone"] == "reproduced"
    # RR46-85: `<=` admitted a NO-SHRINK minimizer (fixture ==
    # original); the minimizer's contract is a STRICT shrink on this
    # fixture (probed: the beam drops the unrelated lines)
    assert r["fixture_lines"] < r["original_lines"], r
    fx = r["fixture"]
    # the standalone replay needs no flight
    assert _m.replay_beam_fixture(fx)["verdict"] == "reproduced"
    assert fx["expected"] == {"rescued": False,
                              "final_reason": "no_rung_applied"}


def test_beam_minimizer_declines_non_reproducing(tmp_path):
    """A DECLINE record on the kept-base shape (whose replay RESCUES
    via the dup rung) — not_reproducing, honestly."""
    root = _beam_flight(tmp_path, assembly=_DUP_ASSEMBLY,
                        original=_DUP_ORIGINAL, recorded_rescued=False)
    sd = root / "synthetic-beam" / "s1"
    entries = _m.build_corpus([root])
    r = _m.minimize_beam_entry(entries[0], sd)
    assert r["verdict"] == "not_reproducing"
    assert r["replay"] == "diverged"


def test_render_summary_covers_reasons_and_failure_heads(tmp_path):
    root = _session(tmp_path, "synthetic-0003", "s3", [
        {"event_type": "beam_assembly_gate_declined", "path": "a.py",
         "payload": {"failures": [["duplicate_definition",
                                   "variable 't' defined more than once"]]}},
    ])
    entries = _m.build_corpus([root])
    out = _m._render_summary(entries)
    assert "1 declined / 0 converted" in out
    assert "duplicate_definition:variable 't'" in out
