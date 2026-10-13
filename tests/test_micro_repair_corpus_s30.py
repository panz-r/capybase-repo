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
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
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
    assert e["entry_id"].endswith("a.py:1:0") or "a.py" in e["entry_id"]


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
                     # the rung's true accounting: 0-based lines, the
                     # candidate's trailing newline extending the
                     # splice region (the S30-16 lesson — [2,3] not
                     # [2,2])
                     "changed_lines": tamper or [6],
                     "region": [2, 3]}},
        {"event_type": "unit_variant_freeze_declined", "path": "a.py",
         "unit_id": "a.py:1:0",
         "payload": {"family": "closer",
                     "changed_lines": tamper or [6],
                     "region": [2, 3]}},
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
    _expect = [{"changed_lines": [6], "region": [2, 3]}] * 2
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
                              "region": [2, 3]}] * 2
    assert r["observed"] == [{"changed_lines": [6],
                              "region": [2, 3]}] * 2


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
    # a file-scoped entry (the beam family) is honestly out of scope
    file_root = _session(tmp_path / "c", "synthetic-file", "s2", [
        {"event_type": "terminal_beam_declined", "path": "a.py",
         "payload": {"reason": "no_rung_applied"}}])
    fe = _m.build_corpus([file_root])[0]
    assert fe["scope"] == "file"
    assert _m.replay_entry(
        fe, file_root / "synthetic-file" / "s2")["verdict"] == (
        "unreplayable_family")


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
