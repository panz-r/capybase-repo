"""M9 / SA22 (S29-313h's registration): the GATED
enforcement-flip consideration — decide whether the semantic gate
enforces (reject on counterexample) ONLY at a measured
silent-wrong-merge rate over a real shadow corpus (SA17's rows);
the decision is RECORDED, not presumed. NOT NOW is a first-class
outcome; an ENFORCE names the rungs the catching evidence
exercised and enables nothing by itself; SHADOW-ONLY is the
honest answer when a real corpus shows zero catches.
"""

from __future__ import annotations

import json
from pathlib import Path

from capybase.semantic_enforcement import (
    ENFORCE,
    MIN_SHADOWED,
    NOT_NOW,
    RATE_BAR,
    SHADOW_ONLY,
    EnforcementDecision,
    consider_enforcement,
    consider_from_roots,
    record_enforcement_decision,
)
from capybase.semantic_shadow import ShadowVerdict


def _row(subject: str, *, swm: bool, levels=(0, 1, 2)) \
        -> ShadowVerdict:
    """One consistent shadow row (the fields must hold among
    themselves: the counterfactual is one decision, the
    disagreement flag is its product)."""
    return ShadowVerdict(
        subject=subject,
        normal_accepted=True,
        would_accept=not swm,
        would_reject=swm,
        silent_wrong_merge=swm,
        counterexample_ids=("cx-1",) if swm else (),
        levels_run=tuple(levels),
        stop_reason="counterexample_found" if swm
        else "sufficiently_evidenced")


def test_nothing_shadowed_is_not_now():
    d = consider_enforcement([])
    assert d.decision == NOT_NOW
    assert d.swm_rate is None
    assert "has not measured any flow" in d.rationale[0]
    assert d.enforcement_levels == ()


def test_the_corpus_bar():
    # four agreeing rows are an anecdote, not a corpus
    d = consider_enforcement([_row(f"s{i}", swm=False)
                              for i in range(4)])
    assert d.decision == NOT_NOW
    assert "not a corpus yet" in d.rationale[0]
    assert d.min_shadowed == MIN_SHADOWED
    # the bar is parameterizable (a smoke corpus lowers it) and
    # the record carries the bar used
    ok = consider_enforcement([_row(f"s{i}", swm=False)
                               for i in range(4)],
                              min_shadowed=4)
    assert ok.decision == SHADOW_ONLY


def test_a_garbage_bar_is_the_documented_default():
    """The two bars cross the numeric intake readers: a bar that is not
    a finite number, a bool, a non-positive one or an unreadable string
    becomes the documented default, and the gate decides as it does
    with the default — never through a comparison no number can fail
    (a NaN bar let the flip open on a mistyped flag)."""
    rows = [_row(f"s{i}", swm=(i == 0)) for i in range(MIN_SHADOWED)]
    default = consider_enforcement(rows)
    assert default.decision == ENFORCE      # one catch crosses the 0 bar
    for bar in (float("nan"), float("inf"), float("-inf"), -1.0,
                "garbage", "nan", True, None):
        d = consider_enforcement(rows, rate_bar=bar)
        assert d.decision == default.decision, (bar, d.decision)
        assert d.rate_bar == RATE_BAR, (bar, d.rate_bar)
    for bar in (float("nan"), float("inf"), -1, 0, 1.5, "garbage",
                True, None):
        d = consider_enforcement(rows, min_shadowed=bar)
        assert d.decision == default.decision, (bar, d.decision)
        assert d.min_shadowed == MIN_SHADOWED, (bar, d.min_shadowed)
    # a bar below the corpus lowers it; an integral float loads
    low = consider_enforcement(rows, min_shadowed=10, rate_bar=0.5)
    assert low.decision == SHADOW_ONLY
    assert low.min_shadowed == 10
    assert consider_enforcement(rows, min_shadowed=20.0).min_shadowed == 20
    assert consider_enforcement(rows, rate_bar="0.05").rate_bar == 0.05


def test_zero_catches_over_a_corpus_is_shadow_only():
    # a real corpus with zero disagreements: enforcement would
    # add blockage risk with no demonstrated catch
    d = consider_enforcement([_row(f"s{i}", swm=False)
                              for i in range(MIN_SHADOWED)])
    assert d.decision == SHADOW_ONLY
    assert d.swm_rate == 0.0
    assert "no demonstrated catch" in d.rationale[0]


def test_enforce_names_its_levels_and_enables_nothing():
    # 3 catches in 30: the rate is measurable and above the bar
    rows = [_row(f"s{i}", swm=(i % 10 == 0),
                 levels=(0, 1, 2) if i % 10 == 0 else (0, 1))
            for i in range(MIN_SHADOWED)]
    d = consider_enforcement(rows)
    assert d.decision == ENFORCE
    assert d.silent_wrong_merge == 3
    assert d.shadowed == MIN_SHADOWED
    assert abs(d.swm_rate - 0.1) < 1e-9
    # the rungs the CATCHING walks exercised — not the clean
    # walks' rungs, not rungs nobody ran
    assert d.enforcement_levels == (0, 1, 2)
    assert "enables nothing by itself" in d.rationale[0]
    # the strict-above semantics at the default bar: one catch
    # in a corpus crosses it; zero does not (the bar carries)
    one = consider_enforcement(
        [_row(f"s{i}", swm=(i == 0)) for i in range(MIN_SHADOWED)],
        rate_bar=0.0)
    assert one.decision == ENFORCE


def test_the_record_round_trip(tmp_path):
    rows = [_row(f"s{i}", swm=(i % 10 == 0))
            for i in range(MIN_SHADOWED)]
    d = consider_enforcement(rows)
    path = tmp_path / "sub" / "enforcement_decision.json"
    record_enforcement_decision(d, path)
    back = EnforcementDecision.from_dict(json.loads(
        path.read_text(encoding="utf-8")))
    assert back == d
    assert back.decision == ENFORCE
    assert back.rationale == d.rationale
    assert EnforcementDecision.from_dict(
        {"decision": "maybe"}) is None
    # the record's load-bearing consistency: an ENFORCE names the
    # rungs it earned, and ONLY an enforce does
    bad = dict(d.to_dict())
    bad["decision"] = ENFORCE
    bad["enforcement_levels"] = []
    assert EnforcementDecision.from_dict(bad) is None
    bad2 = dict(consider_enforcement(
        [_row(f"s{i}", swm=False) for i in range(MIN_SHADOWED)]
    ).to_dict())
    bad2["enforcement_levels"] = [2]
    assert EnforcementDecision.from_dict(bad2) is None


def _write_shadow_journal(path: Path, rows: list[dict],
                          extra_lines=()):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({
        "seq": i + 1, "session_id": "s",
        "timestamp": "2026-10-09T12:00:00+00:00",
        "event_type": "semantic_assurance_shadow",
        "payload": r})
        for i, r in enumerate(rows)]
    lines.extend(extra_lines)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _payload(subject: str, *, swm: bool, levels=(0, 1, 2)) -> dict:
    return _row(subject, swm=swm, levels=levels).to_dict()


def test_from_roots_over_shadow_journals(tmp_path):
    # 40 rows, 4 catches: over both bars -> ENFORCE
    rows = [_payload(f"a{i}", swm=(i % 10 == 0))
            for i in range(40)]
    _write_shadow_journal(tmp_path / "s1" / "journal.jsonl", rows)
    d = consider_from_roots([tmp_path], min_shadowed=30)
    assert d.decision == ENFORCE
    assert d.shadowed == 40
    assert d.unreadable == 0
    # the SAME rows in a second journal copy: still one corpus
    # (the journal-copies fold), plus a garbled payload and a
    # torn line — both NAMED, neither counted toward the corpus
    garbled = json.dumps({
        "event_type": "semantic_assurance_shadow",
        "payload": {"subject": "", "normal_accepted": "yes"}})
    _write_shadow_journal(tmp_path / "s2" / "journal.jsonl",
                          rows, extra_lines=[garbled,
                                             "{torn json"])
    d2 = consider_from_roots([tmp_path], min_shadowed=30)
    assert d2.shadowed == 40
    assert d2.unreadable == 2
    assert d2.decision == ENFORCE
    # nothing shadowed at all: the gate's own answer
    empty = tmp_path / "empty"
    empty.mkdir()
    d3 = consider_from_roots([empty])
    assert d3.decision == NOT_NOW
    assert d3.swm_rate is None


def test_the_session_scope_law(tmp_path):
    """THE S29-315x LESSON AT THE CORPUS LAYER (probed live on
    the first review): SA21's subject (step-{N}) is unique only
    WITHIN a journal, and witness ids are content-derived — two
    DIFFERENT cases sharing a step index and a witness shape
    used to fold to one corpus row, both sides halving together
    (the rate hid it; the corpus bar crossed on half the
    evidence). The reader namespaces rows by the event's
    session_id: different cases cannot fold, journal copies
    still do."""
    from capybase.semantic_enforcement import (
        shadow_rows_from_roots)

    def line(session, subject, swm, levels=(2,)):
        return json.dumps({
            "seq": 1, "session_id": session,
            "timestamp": "2026-10-09T12:00:00+00:00",
            "event_type": "semantic_assurance_shadow",
            "payload": _payload(subject, swm=swm,
                                levels=levels)})

    def write_lines(path, lines):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n",
                        encoding="utf-8")

    # two DIFFERENT cases, the SAME step subjects, the SAME
    # content-derived witness ids: 80 real shadow flows
    for session in ("case-alpha", "case-beta"):
        rows = [line(session, f"step-{i}", swm=(i == 3))
                for i in range(40)]
        write_lines(tmp_path / session / "journal.jsonl", rows)
    d = consider_from_roots([tmp_path])
    assert d.shadowed == 80          # NOT 40 — no cross-case fold
    assert d.silent_wrong_merge == 2  # both catches survive
    assert d.decision == ENFORCE
    # journal COPIES still fold: the same session_id in both
    copies = tmp_path / "copies"
    rows = [line("one-case", f"step-{i}", swm=(i == 3))
            for i in range(40)]
    write_lines(copies / "a" / "journal.jsonl", rows)
    write_lines(copies / "b" / "journal.jsonl", rows)
    d2 = consider_from_roots([copies])
    assert d2.shadowed == 40         # the copy is one corpus
    assert d2.silent_wrong_merge == 1
    # the reader exposes the namespaced subjects
    got, _ = shadow_rows_from_roots([tmp_path])
    assert any(v.subject.startswith("case-alpha/step-")
               for v in got)
    # a line without a session_id keeps its own subject
    (tmp_path / "bare").mkdir()
    (tmp_path / "bare" / "journal.jsonl").write_text(
        json.dumps({"event_type": "semantic_assurance_shadow",
                    "payload": _payload("step-9", swm=False)})
        + "\n", encoding="utf-8")
    bare, _ = shadow_rows_from_roots([tmp_path / "bare"])
    assert bare[0].subject == "step-9"


def test_a_directory_named_journal_is_not_a_journal(tmp_path):
    """The root seam got this guard in S29-339; the glob seam
    had the same hole (probed live on the first review: a
    directory named journal.jsonl anywhere in the tree crashed
    the reader with IsADirectoryError). The funnel's own guard,
    mirrored: a non-file journal is not a journal."""
    rows = [_payload(f"a{i}", swm=False) for i in range(4)]
    _write_shadow_journal(tmp_path / "s1" / "journal.jsonl",
                          rows)
    (tmp_path / "s1" / "weird").mkdir()
    (tmp_path / "s1" / "weird" / "journal.jsonl").mkdir()
    d = consider_from_roots([tmp_path], min_shadowed=4)
    assert d.shadowed == 4           # the real journal only
    assert d.unreadable == 0
    assert d.decision == SHADOW_ONLY


def test_a_line_that_parses_but_is_not_an_event_is_named(tmp_path):
    """THE SECOND REVIEW'S FIND (probed live): a JSON line that
    PARSES but is not an event object — an array, a scalar —
    crashed the reader with AttributeError, breaking the
    module's own contract (a garbled row is counted and named,
    never a crash). The funnel shares the looser shape; this
    reader's contract is the strict one."""
    from capybase.semantic_enforcement import (
        shadow_rows_from_roots)

    good = json.dumps({
        "event_type": "semantic_assurance_shadow",
        "payload": _payload("step-1", swm=False)})
    lines = ["[1, 2, 3]",        # an array
             '"just a string"',  # a scalar
             good]
    _write_shadow_journal(tmp_path / "j" / "journal.jsonl",
                          [], extra_lines=lines)
    rows, unreadable = shadow_rows_from_roots([tmp_path])
    assert len(rows) == 1 and unreadable == 2
    # a numeric session_id namespaces through the CANONICAL reader's
    # str-coercion (RR31-30: the funnel projects from
    # iter_journal_events like every other consumer — the old local
    # isinstance-guard skipped the prefix; the shared reader's
    # normalized view namespaces it, same as the rest of the family)
    numeric = json.dumps({
        "event_type": "semantic_assurance_shadow",
        "session_id": 123,
        "payload": _payload("step-2", swm=False)})
    _write_shadow_journal(tmp_path / "n" / "journal.jsonl",
                          [], extra_lines=[numeric])
    rows2, unreadable2 = shadow_rows_from_roots(
        [tmp_path / "n"])
    assert len(rows2) == 1 and unreadable2 == 0
    assert rows2[0].subject == "123/step-2"


def test_the_session_scope_folds_symlinked_dirs(tmp_path):
    """Probed live on the second review: the same journal
    reachable through two paths (a symlinked session dir) —
    the reader's lexical seen-set would count it twice, and
    the session-id fold collapses it back to one row (the
    namespacing cured a latent double-count the funnel still
    carries)."""
    import os

    from capybase.semantic_enforcement import (
        shadow_rows_from_roots)

    real = tmp_path / "real"
    good = json.dumps({
        "event_type": "semantic_assurance_shadow",
        "session_id": "s1",
        "payload": _payload("step-1", swm=False)})
    _write_shadow_journal(real / "journal.jsonl", [],
                          extra_lines=[good])
    os.symlink(real, tmp_path / "link")
    rows, unreadable = shadow_rows_from_roots([tmp_path])
    assert len(rows) == 1 and unreadable == 0


def test_the_cli_dispatch(tmp_path, capsys):
    from capybase.cli import main

    rows = [_payload(f"s{i}", swm=(i == 0), levels=(2,))
            for i in range(4)]
    _write_shadow_journal(tmp_path / "journal.jsonl", rows)
    out = tmp_path / "decision.json"
    rc = main(["semantic-enforcement", str(tmp_path),
               "--min-shadowed", "4", "--record", str(out)])
    assert rc == 0
    text = capsys.readouterr().out
    assert "SEMANTIC ENFORCEMENT: FLIP EARNED" in text
    assert "recorded:" in text
    back = EnforcementDecision.from_dict(json.loads(
        out.read_text(encoding="utf-8")))
    assert back is not None and back.decision == ENFORCE
    assert back.min_shadowed == 4   # the bar used rides the record
    assert back.enforcement_levels == (2,)
    # zero catches over the same-size corpus: shadow-only
    clean = [_payload(f"c{i}", swm=False) for i in range(4)]
    _write_shadow_journal(tmp_path / "clean" / "journal.jsonl",
                          clean)
    rc2 = main(["semantic-enforcement", str(tmp_path / "clean"),
                "--min-shadowed", "4"])
    assert rc2 == 0
    assert "SEMANTIC ENFORCEMENT: SHADOW-ONLY" \
        in capsys.readouterr().out


def test_rr18_13_non_enforce_decisions_roundtrip():
    """RR18-13 (fails pre-fix): NOT_NOW and SHADOW_ONLY carried the
    observed levels while from_dict's load-bearing invariant
    ('ONLY an enforce names the rungs it earned') rejects any
    non-ENFORCE record with levels — every recorded NOT_NOW /
    SHADOW_ONLY decision self-invalidated on reload, and the
    nightly harness read 'no recorded enforcement decision',
    masking the captured regressions. The levels belong to the
    ENFORCE decision alone; the counts and rate carry the
    telemetry."""
    import json
    from capybase.semantic_enforcement import (
        EnforcementDecision, consider_enforcement)
    rows = [_row("s0", swm=True), _row("s1", swm=False),
            _row("s2", swm=False)]
    d = consider_enforcement(rows)          # n=3 < 30 -> NOT_NOW
    assert d.decision == "not_now"
    assert d.enforcement_levels == ()       # pre-fix: (0, 1, 2)
    rt = EnforcementDecision.from_dict(
        json.loads(json.dumps(d.to_dict())))
    assert rt is not None                   # pre-fix: None
    assert rt.silent_wrong_merge == 1       # telemetry survives


def test_rr24_55_enforce_never_binds_without_exercised_rungs():
    """RR24-55 (fails pre-fix): consider_enforcement returned
    ENFORCE with enforcement_levels=() when the silent-wrong-merge
    verdicts carried no exercised rungs (level-independent probes,
    legacy rows) — from_dict's own invariant then rejected the
    round-trip (None), and the recorded policy became unreadable:
    later runs read the gate as undecided. Rate-over-bar without
    rungs defers to shadow, the reason naming the missing binding."""
    from capybase.semantic_enforcement import ENFORCE

    rows = [_row(f"s{i}", swm=True, levels=()) for i in range(40)]
    d = consider_enforcement(rows, min_shadowed=30, rate_bar=0.0)
    assert d.decision is SHADOW_ONLY
    assert d.enforcement_levels == ()
    assert "no exercised rungs were recorded" in " ".join(d.rationale)
    # the round-trip now survives
    assert EnforcementDecision.from_dict(d.to_dict()) is not None

    # control: the same corpus WITH rungs still enforces
    rows2 = [_row(f"s{i}", swm=True, levels=(1, 2)) for i in range(40)]
    d2 = consider_enforcement(rows2, min_shadowed=30, rate_bar=0.0)
    assert d2.decision is ENFORCE
    assert d2.enforcement_levels == (1, 2)
    assert EnforcementDecision.from_dict(d2.to_dict()) is not None


def test_a_root_reached_under_two_spellings_is_scanned_once(tmp_path):
    """The scan's dedupe keys the RESOLVED session directory, as the
    cost and contribution folds do: a session reached through a
    symlink alias and a '..'-spelled root is one journal. The decision
    collapses the rows by subject either way; the unreadable census
    is what a double scan lies about."""
    from capybase.semantic_enforcement import shadow_rows_from_roots

    tmp = tmp_path / "spellings"
    rows = [_payload(f"a{i}", swm=(i % 10 == 0)) for i in range(40)]
    garbled = json.dumps({
        "event_type": "semantic_assurance_shadow",
        "payload": {"subject": "", "normal_accepted": "yes"}})
    _write_shadow_journal(tmp / "sub" / "s1" / "journal.jsonl", rows,
                          extra_lines=[garbled, "{torn json"])
    (tmp / "sublink").symlink_to(tmp / "sub")
    got, unreadable = shadow_rows_from_roots(
        [tmp / "sub", tmp / "sublink", tmp / "./sub/../sub"])
    assert unreadable == 2, "one scan's census, not one per spelling"
    assert len(got) == 40
