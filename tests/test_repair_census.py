"""CX4 (S29-313e): the durable repair census — the Gate B/C analyses
as a command. The funnel over synthetic journals (every counted event
exercised), the tolerance rails, the directory expansion, and the CLI
surface.
"""

from __future__ import annotations

import json

from capybase.repair_census import census, iter_events, render


def _write_journal(path, session_id, events):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, (et, payload) in enumerate(events):
        lines.append(json.dumps({
            "seq": i + 1,
            "timestamp": "2026-10-07T00:00:00",
            "session_id": session_id,
            "event_type": et,
            "payload": payload,
        }))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


S1 = [
    ("regressions_detected", {"roots": 3, "keys": []}),
    ("diagnostic_families", {"count": 2, "sizes": [2, 1]}),
    ("repair_clusters", {"roots": 2, "files": 3, "edits": 4,
                         "symbols": 2, "coalesced": True}),
    ("causal_repair_round", {"round": 1, "origin": "deterministic",
                             "applications": [{"file": "a.py"}]}),
    ("repair_authority", {"operations": [
        {"mechanism": "edit_rename_propagation"},
        {"mechanism": "model_operations", "evidence": [
            "promoted registry rule (support 3, consistency 1.00, "
            "mechanism model_operations): 'compute($v2, $v4)' -> "
            "'compute($v2)'"]}]}),
    ("root_lineage", {"eliminated": 2, "unmasked": 0,
                      "persistent": 1, "unrelated_introduced": 0}),
    ("obligations_accounting", {"preserved": 5, "regressed": 0}),
    ("causal_repair_succeeded", {"rounds": 1}),
    ("causal_repair_experience", {"provenance":
                                  "DETERMINISTIC_PROVEN"}),
    ("repair_registry_load", {"entries": 1, "error": ""}),
    ("registry_rule_stage", {"entries": 1, "hypotheses": 1}),
    ("registry_rule_applied", {"file": "caller.py",
                               "mechanism": "model_operations",
                               "support": 3, "sites": 1}),
    ("repair_rules_promoted", {"records": 3, "candidates": 1,
                               "promoted": 1, "declined": 0}),
]

S2 = [
    ("causal_repair_round", {"round": 1, "origin": "model",
                             "applications": [{"file": "b.py"},
                                              {"file": "c.py"}]}),
    ("causal_repair_declined", {"reason": "no repair application "
                                          "(obligation guard)"}),
    ("causal_repair_plan_rejected", {"reasons": ["scope"]}),
    ("causal_repair_stalled", {"verdict": "no_progress"}),
    ("causal_repair_model_rung", {"rung": 2, "name": "template_fill",
                                  "accepted": True}),
    ("causal_repair_model_rung", {"rung": 4, "name": "replace_region",
                                  "accepted": True}),
    ("causal_repair_model_rung", {"rung": 5, "name": "freeform",
                                  "accepted": True}),
    ("causal_repair_model_error", {"prompt_chars": 23800}),
    ("causal_repair_model_declined", {"reason": "no plan"}),
    ("repair_rung_error", {"rung": 3}),
    ("causal_repair_rolled_back", {"round": 2}),
    ("causal_repair_obligation_guard", {"file": "b.py"}),
    ("causal_repair_deferred", {"file": "c.py"}),
    ("root_lineage", {"eliminated": 0, "unmasked": 1,
                      "persistent": 2, "unrelated_introduced": 1}),
    ("obligations_accounting", {"preserved": 2, "regressed": 1}),
]


def _corrupt(path):
    with path.open("a", encoding="utf-8") as fh:
        fh.write("this line is corrupt, the census skips it\n")


def test_the_funnel_over_two_sessions(tmp_path):
    sessions = tmp_path / "flights"
    _write_journal(sessions / "case-a" / "s1" / "journal.jsonl",
                   "s1", S1)
    _write_journal(sessions / "case-b" / "s2" / "journal.jsonl",
                   "s2", S2)
    _corrupt(sessions / "case-b" / "s2" / "journal.jsonl")

    report = census(sessions)
    h = report["headline"]
    f = report["funnel"]
    assert h["journals"] == 2
    assert h["sessions"] == 2
    assert h["sessions_with_repairs"] == 2
    assert h["repair_success_rate"] == 0.5     # s1 only
    assert h["deterministic_rounds"] == 1
    assert h["model_rounds"] == 1
    assert h["registry_hit_rate"] == 1.0
    # the registry repair rides the RULE's mechanism in the authority
    # record — the evidence marker is the authority-level count
    assert h["registry_authoritative_repairs"] == 1
    assert f["registry"]["authoritative_applications"] == 1
    assert h["obligation_regressions"] == 1
    assert h["whole_file_fallbacks"] == 1      # the rung-5 freeform
    # the funnel's stages
    assert f["regressions_detected"]["roots"] == 3
    assert f["diagnostic_families"]["families"] == 2
    assert f["repair_clusters"]["coalesced"] == 1
    assert f["repair_clusters"]["files"] == 3
    assert f["rounds"]["applications"] == 3
    assert f["authority_mechanisms"] == {
        "edit_rename_propagation": 1, "model_operations": 1}
    d = f["declines"]
    assert d["obligation_guard"] == 1 and d["deferred"] == 1
    assert d["declined"] == 1 and d["plan_rejected"] == 1
    assert d["stalled"] == 1 and d["model_declined"] == 1
    assert d["rung_error"] == 1 and d["rolled_back"] == 1
    assert d["by_reason"]["no repair application"] == 1
    assert f["outcomes"]["rounds_histogram"] == {"1": 1}
    assert f["lineage"]["persistent"] == 3
    assert f["obligations"] == {"preserved": 7, "regressed": 1}
    assert f["experience"]["recorded"] == 1
    reg = f["registry"]
    assert reg["entries_last"] == 1
    assert reg["stages"] == 1 and reg["applied"] == 1
    assert reg["applied_by_mechanism"] == {"model_operations": 1}
    assert reg["promotions"] == 1 and reg["promoted"] == 1
    assert reg["records_mined"] == 3 and reg["candidates"] == 1
    m = f["model"]
    assert m["rungs"]["2:template_fill"] == 1
    assert m["rungs"]["4:replace_region"] == 1
    assert m["rungs"]["5:freeform"] == 1
    assert m["freeform_rungs"] == 1
    assert m["errors"] == 1 and m["prompt_chars_max"] == 23800
    # the render carries the headline
    text = render(report)
    assert "repair census" in text
    assert "registry hit rate" in text
    assert "100.0%" in text
    assert "the flywheel" in text


def test_missing_paths_are_the_empty_census(tmp_path):
    """Partial states are first-class: a missing path never raises."""
    report = census([tmp_path / "nowhere"])
    assert report["headline"]["journals"] == 0
    assert report["headline"]["sessions_with_repairs"] == 0
    assert report["headline"]["repair_success_rate"] is None
    assert "repair census" in render(report)


def test_directory_expansion_and_dedupe(tmp_path):
    _write_journal(tmp_path / "a" / "journal.jsonl", "s1",
                   [("causal_repair_succeeded", {"rounds": 2})])
    # the same file passed twice (a dir AND the file) counts once
    report = census([tmp_path / "a", tmp_path / "a" / "journal.jsonl"])
    assert report["headline"]["journals"] == 1
    assert report["funnel"]["outcomes"]["rounds_histogram"] == {"2": 1}
    assert list(iter_events([tmp_path / "a"]))[0][0] == "s1"


def test_the_cli_surface(tmp_path, capsys):
    from capybase.cli import main

    _write_journal(tmp_path / "s1" / "journal.jsonl", "s1", S1)
    rc = main(["repair-census", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "repair census" in out
    assert "flywheel" in out
    rc = main(["repair-census", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["headline"]["sessions_with_repairs"] == 1
    assert payload["funnel"]["registry"]["applied"] == 1


def test_a_wrong_shaped_payload_skips_never_crashes(tmp_path):
    """A JSON-VALID line with a non-dict payload is a malformed event
    — the tolerance doctrine covers structure, not just syntax (the
    census must never crash over a journal it is asked to count)."""
    j = tmp_path / "journal.jsonl"
    j.parent.mkdir(parents=True, exist_ok=True)
    j.write_text(
        json.dumps({"seq": 1, "timestamp": "2026-10-07T00:00:00",
                    "session_id": "s", "event_type": "repair_clusters",
                    "payload": [1, 2]})
        + "\n"
        + json.dumps({"seq": 2, "timestamp": "2026-10-07T00:00:01",
                      "session_id": "s", "event_type":
                      "repair_clusters",
                      "payload": {"roots": 1, "files": 1, "edits": 0,
                                  "symbols": 1, "coalesced": False}})
        + "\n", encoding="utf-8")
    report = census(j)
    assert report["funnel"]["repair_clusters"]["events"] == 1
    assert report["funnel"]["repair_clusters"]["roots"] == 1


def test_the_canonical_iterator_is_the_one_parser():
    """EF-M: journal.iter_journal_events is THE tolerant parser —
    the five consumers project from it; this pin is the shape
    contract (session/type/payload, wrong-json and wrong-shape
    skips, missing files empty)."""
    from capybase.journal import iter_journal_events
    import json as _json
    import pathlib
    import tempfile

    d = pathlib.Path(tempfile.mkdtemp())
    j = d / "journal.jsonl"
    j.write_text(
        _json.dumps({"seq": 1, "timestamp": "t",
                     "session_id": "s1", "event_type": "x",
                     "payload": {"a": 1}})
        + "\nnot json\n"
        + _json.dumps({"seq": 2, "timestamp": "t",
                       "session_id": "s1", "event_type": "y",
                       "payload": [1]})
        + "\n" + _json.dumps({"seq": 3, "timestamp": "t",
                              "session_id": "s2",
                              "event_type": "z"}) + "\n",
        encoding="utf-8")
    assert list(iter_journal_events(j)) == [("s1", "x", {"a": 1})]
    assert list(iter_journal_events(d / "nowhere")) == []


def test_rr16_62_generator_paths_do_not_census_to_zero(tmp_path):
    """RR16-62: census() consumed the paths iterable TWICE —
    _journal_files on the first pass, iter_events (which re-expands
    via _journal_files) on the second — so a generator input
    (rglob/glob/iglob, the natural CI-analysis shape) exhausted on
    the first pass and the event walk saw NOTHING: a valid journal
    tree census'd to zero events (probe pre-fix: generator -> 0
    events, list -> 1). Paths materialize once; every input shape
    (generator, list, single str, single Path) reads the same
    journal set."""
    import json
    from pathlib import Path
    from capybase.repair_census import census

    sess = tmp_path / "session_a"
    sess.mkdir()
    (sess / "journal.jsonl").write_text(json.dumps(
        {"event_type": "regressions_detected",
         "payload": {"n": 1}}) + "\n")

    assert census(p for p in [str(tmp_path)])["headline"]["events"] == 1
    assert census([str(tmp_path)])["headline"]["events"] == 1
    assert census(str(tmp_path))["headline"]["events"] == 1
    assert census(tmp_path)["headline"]["events"] == 1


def test_rr25_19_bounded_rate_and_tolerant_payloads(tmp_path):
    """RR25-19 (probes verbatim: a journal with succeeded events
    but only ONE round session read repair_success_rate 3.0
    (rendered '300.0%') — succeeded_sessions never entered the
    denominator; a succeeded event without 'rounds' recorded the
    literal key 'None' in the histogram; render sorted rounds
    lexicographically ('10' before '2'); and a payload with
    roots='invalid' CRASHED the whole census with ValueError —
    the module's own contract says 'a corrupt line skips'). The
    denominator is the UNION of round and succeeded sessions, the
    histogram falls back to '?', the sort is numeric-first, and
    every payload cast is tolerant (_safe_int + shape guards)."""
    import json

    from capybase.repair_census import census, render

    j = tmp_path / "journal.jsonl"
    j.write_text("\n".join(json.dumps(e) for e in [
        {"session_id": "s1", "event_type": "causal_repair_round",
         "payload": {"origin": "deterministic"}},
        {"session_id": "s1", "event_type": "causal_repair_succeeded",
         "payload": {"rounds": 2}},
        {"session_id": "s2", "event_type": "causal_repair_succeeded",
         "payload": {"rounds": 10}},
        {"session_id": "s3", "event_type": "causal_repair_succeeded",
         "payload": {}},
    ]) + "\n")
    rep = census(j)
    h = rep["headline"]
    assert h["sessions_with_repairs"] == 3   # the union
    assert h["repair_success_rate"] == 1.0   # bounded at last
    hist = rep["funnel"]["outcomes"]["rounds_histogram"]
    assert hist == {"2": 1, "10": 1, "?": 1}
    line = next(ln for ln in render(rep).splitlines()
                if "rounds at success" in ln)
    # numeric ascending, the '?' bucket after the numbers
    assert line.index("'2'") < line.index("'10'") < line.index("'?'")

    # corrupt payloads skip, never crash the census
    j2 = tmp_path / "j2.jsonl"
    j2.write_text("\n".join([
        json.dumps({"session_id": "s1",
                    "event_type": "regressions_detected",
                    "payload": {"roots": "invalid"}}),
        json.dumps({"session_id": "s2",
                    "event_type": "causal_repair_round",
                    "payload": {"applications": 5}}),
        json.dumps({"session_id": "s3",
                    "event_type": "repair_authority",
                    "payload": {"operations": ["x", 7]}}),
        json.dumps({"session_id": "s4",
                    "event_type": "registry_rule_stage",
                    "payload": {"hypotheses": [1, 2]}}),
        json.dumps({"session_id": "s5",
                    "event_type": "root_lineage",
                    "payload": {"eliminated": True}}),
        "bare string",
    ]) + "\n")
    rep2 = census(j2)   # never raises
    assert rep2["funnel"]["regressions_detected"]["roots"] == 0
    assert rep2["funnel"]["rounds"]["applications"] == 0
    assert rep2["funnel"]["authority_mechanisms"] == {}
    assert rep2["funnel"]["registry"]["hypotheses"] == 0
    assert rep2["funnel"]["lineage"]["eliminated"] == 0
