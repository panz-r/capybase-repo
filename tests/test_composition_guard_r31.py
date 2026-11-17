"""R30-F1 / R31: THE BOTH-SIDES-LOSSY COMPOSITION GUARD.

The libuv-history-0054 victim (TRIAL-R30, ORACLE_DIVERGENT 0.7849): a
deterministic stack (one wholesale current take + two entity_disjoint
structural resolutions, ZERO model events) assembled a buffer keeping
only 0.49 of the current side's pooled hunk lines and 0.16 of the
replayed side's — BELOW the do-nothing marker file (0.8202) and the
in-hand current-alone wholesale take (0.8309) on the harness's own
metric, with every gate green. The guard replaces such a buffer with
the era vote's wholesale side construction before the floor judges it;
model merges are exempt by construction (a synthesis dropping both
sides' exact lines is the model's call). The floor's bar taxonomy
moved VERBATIM to capybase.composition_guard (the 2MB cap) — the m12
freeze pin follows it there."""

import json
import subprocess
from pathlib import Path

from capybase.composition_guard import (
    composition_fallback, scaffold_floor_bars)
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import Config
from capybase.orchestrator import CandidateResolution, Orchestrator, StepResult

_ROOT = Path(__file__).resolve().parents[1]


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True,
                   capture_output=True)


def _orch(tmp_path, name):
    # RR48-33: under the test's own tmp_path (pytest-managed teardown)
    # — the old mkdtemp leaked one git repo per call across 11 tests.
    # Idempotent: a second drive in ONE test (the R53 helper calls this
    # twice) reuses the seeded repo instead of colliding at mkdir.
    repo = tmp_path / name / "r"
    if not (repo / ".git").is_dir():
        repo.mkdir(parents=True)
        _git(repo, "init", "-q", "-b", "main")
        (repo / "k.txt").write_text("x\n")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch._v1_snapshot = None
    return orch


def _events(orch, kind):
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == kind]


_LABELS = dict(base="BASE", current="CURRENT_UPSTREAM_SIDE",
               replayed="REPLAYED_COMMIT_SIDE")


def _libuv_units(tmp_path):
    """The REAL case's three units: sides via git merge-file --diff3
    (the extractor's own refinement source), spans over the marker
    file — the same reconstruction the R30 forensics probe used.
    RR48-33: under tmp_path (pytest-managed) — the old mkdtemp leaked
    one scratch dir per call."""
    d = json.loads(
        (_ROOT / "extracted-testdata" / "realworld"
         / "libuv-history-0054.json").read_text())
    tmp = tmp_path / "libuv-sides"
    tmp.mkdir()
    (tmp / "base").write_text(d["base"])
    (tmp / "cur").write_text(d["current"])
    (tmp / "rep").write_text(d["replayed"])
    r = subprocess.run(
        ["git", "merge-file", "-p", "--diff3",
         "-L", "current", "-L", "base", "-L", "replayed",
         str(tmp / "cur"), str(tmp / "base"), str(tmp / "rep")],
        capture_output=True, text=True)
    assert r.stdout, "merge-file produced no output"
    mo = r.stdout.splitlines()
    units, i, n = [], 0, 0
    while i < len(mo):
        if mo[i].startswith("<<<<<<<"):
            span_lo = i
            cur, j = [], i + 1
            while not mo[j].startswith("|||||||"):
                cur.append(mo[j]); j += 1
            base, j = [], j + 1
            while not mo[j].startswith("======="):
                base.append(mo[j]); j += 1
            rep, k = [], j + 1
            while not mo[k].startswith(">>>>>>>"):
                rep.append(mo[k]); k += 1
            units.append(ConflictUnit(
                session_id="s", step_index=1,
                path="src/unix/darwin-proctitle.c", language="c",
                unit_id=f"src/unix/darwin-proctitle.c:1:{n}",
                marker_span=(span_lo, k),
                base=ConflictSide(
                    label=_LABELS["base"], text="\n".join(base) + "\n"),
                current=ConflictSide(
                    label=_LABELS["current"], text="\n".join(cur) + "\n"),
                replayed=ConflictSide(
                    label=_LABELS["replayed"], text="\n".join(rep) + "\n"),
                original_worktree_text=d["marker_original"]))
            n += 1
            i = k + 1
        else:
            i += 1
    # RR37-57 fixture repair: the spans above index the MERGE OUTPUT
    # (whose --diff3 base sections inflate every later block); the
    # units splice into d["marker_original"], whose own blocks sit
    # elsewhere ((170,225) cannot exist in a 220-line file). The old
    # wholesale loop's silent slice-clamping hid the mismatch — the
    # canonical splice's range check exposed it. Re-anchor in order
    # against the file the spans apply to.
    mo2 = d["marker_original"].split("\n")
    file_spans, i = [], 0
    while i < len(mo2):
        if mo2[i].startswith("<<<<<<<"):
            lo = i
            while not mo2[i].startswith(">>>>>>>"):
                i += 1
            file_spans.append((lo, i))
        i += 1
    assert len(file_spans) == len(units), (file_spans, len(units))
    units = [u.model_copy(update={"marker_span": file_spans[n]})
             for n, u in enumerate(units)]
    return d, units


def _compose(d, units, texts):
    """The machinery's assembly shape: the marker file with each unit's
    block replaced by its resolution text."""
    lines = d["marker_original"].splitlines()
    out, prev = [], 0
    for u, text in zip(units, texts):
        lo, hi = u.marker_span
        out.extend(lines[prev:lo])
        out.extend(text.splitlines())
        prev = hi + 1
    out.extend(lines[prev:])
    return "\n".join(out) + "\n"


def _victim_accepted(d, units, structural_model="structural"):
    """Unit 0: the wholesale current take (the portfolio's); units 1-2:
    SYNTHETIC stand-ins for entity_disjoint's fragmentary outputs — the
    R30 probe's shape (a declaration re-landed twice under different
    indentation, a statement cut mid-block, both sides' real lines
    dropped), in new text: no line of the case is carried here."""
    frag1 = (
        "  sample_queue_t backlog;\n"
        "    int ticks;\n"
        "    gain = defaults.level;\n"
        "  int ticks;\n"
        "    channel_t left =\n"
        "      open_channel(bus, \"aux\");\n")
    frag2 = (
        "  prime_done:\n"
        "    /* vendor-specific scaling */\n"
        "    reading = scale(reading, gain);\n"
        "    backlog.head =\n"
        "      ring_reserve(\n"
        "          RING_TAG(\"telemetry.aux\"));\n"
        "    /* Prime the sample clock before the first read. */\n")
    texts = [units[0].current.text, frag1, frag2]
    cands = [
        CandidateResolution(
            candidate_id=f"c{i}", unit_id=u.unit_id,
            model_name=("take" if i == 0 else structural_model),
            prompt_version="v", resolved_text=t)
        for i, (u, t) in enumerate(zip(units, texts))]
    return list(zip(units, cands)), texts


def _era(vote):
    return {"vote": vote, "cur_hits": 1, "rep_hits": 0,
            "cur_churn": 102.0, "rep_churn": 85.0}


def test_r31_the_libuv_victim_falls_back_to_the_era_wholesale_take(tmp_path):
    """THE VICTIM, real case data: the composed buffer keeps <0.5 of
    BOTH sides; the era vote (current — the file-era machinery's own
    choice, which the portfolio's era decline also deferred to) names
    the fallback side. The wholesale construction lands on disk, the
    fallback event is journaled, and the scaffold floor stays silent
    (the wholesale take preserves the clean regions verbatim).
    Pre-fix: the lossy buffer lands and no event exists."""
    d, units = _libuv_units(tmp_path)
    accepted, texts = _victim_accepted(d, units)
    buffer = _compose(d, units, texts)
    fb = composition_fallback(buffer, accepted, _era("current"))
    assert fb is not None, "the victim shape must fire"
    replacement, evname, payload = fb
    assert evname == "composition_lossy_wholesale_fallback"
    assert payload["era_vote"] == "current"
    assert payload["current_keep"] < 0.5 and payload["replayed_keep"] < 0.5
    # the replacement IS the wholesale current construction: every unit's
    # block carrying the current side verbatim
    expected = _compose(d, units, [u.current.text for u in units])
    assert replacement == expected
    # and it is the NEAR_MATCH-class conversion: current-alone scores
    # 0.8309 vs the oracle on the harness's token metric
    ta = lambda a, b: len(set(a.split()) & set(b.split())) / len(
        set(a.split()) | set(b.split()))  # noqa: E731
    assert ta(replacement, d["expected_resolved"]) > \
        ta(buffer, d["expected_resolved"])
    assert ta(replacement, d["expected_resolved"]) >= 0.80

    # the wiring: _write_and_stage writes the fallback, not the splice
    orch = _orch(tmp_path, "r31-victim")
    orch._step_file_era = {"src/unix/darwin-proctitle.c": _era("current")}
    result = StepResult(step_index=1)
    orch._write_and_stage(
        "src/unix/darwin-proctitle.c", buffer, result, accepted=accepted)
    # RR48-33: `is False`, not `is not True` — StepResult.escalated
    # defaults False, and the old shape also passed for never-set truthy
    assert result.escalated is False
    evs = _events(orch, "composition_lossy_wholesale_fallback")
    assert len(evs) == 1 and evs[0]["era_vote"] == "current"
    assert _events(orch, "semantic_assurance_floor") == []
    on_disk = (Path(orch.git.repo) / "src/unix/darwin-proctitle.c"
               ).read_text()
    assert on_disk == expected
    assert _events(orch, "file_written")


def test_r31_model_merges_are_exempt(tmp_path):
    """A synthesis that drops both sides' exact lines is the model's
    judgment call — the same lossy shape from model candidates keeps
    today's behavior (no event, the buffer lands as given)."""
    d, units = _libuv_units(tmp_path)
    accepted, texts = _victim_accepted(d, units, structural_model="llm-x")
    buffer = _compose(d, units, texts)
    assert composition_fallback(buffer, accepted, _era("current")) is None
    orch = _orch(tmp_path, "r31-model")
    orch._step_file_era = {"src/unix/darwin-proctitle.c": _era("current")}
    orch._write_and_stage(
        "src/unix/darwin-proctitle.c", buffer,
        StepResult(step_index=1), accepted=accepted)
    assert _events(orch, "composition_lossy_wholesale_fallback") == []
    on_disk = (Path(orch.git.repo) / "src/unix/darwin-proctitle.c"
               ).read_text()
    assert on_disk == buffer


def test_r31_a_union_keeps_both_sides_and_does_not_fire(tmp_path):
    """entity_disjoint's DESIGNED case — compose both sides' distinct
    entities — keeps both sides high; a mixed-take file keeps its taken
    side whole. Neither trips the 0.5/0.5 bar."""
    d, units = _libuv_units(tmp_path)
    accepted, _ = _victim_accepted(d, units)
    union = _compose(d, units, [
        units[0].current.text,
        units[1].current.text + units[1].replayed.text,
        units[2].current.text + units[2].replayed.text])
    assert composition_fallback(union, accepted, _era("current")) is None


def test_r31_no_era_vote_means_no_replacement_and_a_journaled_note(tmp_path):
    """Without the era vote there is no designed chooser for the
    wholesale side — the buffer stands and the outcome is journaled
    for the census (an exemption is never silent)."""
    d, units = _libuv_units(tmp_path)
    accepted, texts = _victim_accepted(d, units)
    buffer = _compose(d, units, texts)
    fb = composition_fallback(buffer, accepted, {"vote": None})
    assert fb is not None and fb[0] is None
    assert fb[1] == "composition_lossy_no_era_vote"
    orch = _orch(tmp_path, "r31-noera")
    orch._write_and_stage(
        "src/unix/darwin-proctitle.c", buffer,
        StepResult(step_index=1), accepted=accepted)
    assert len(_events(orch, "composition_lossy_no_era_vote")) == 1
    on_disk = (Path(orch.git.repo) / "src/unix/darwin-proctitle.c"
               ).read_text()
    assert on_disk == buffer


def test_r31_the_moved_bar_taxonomy_is_behavior_identical():
    """The extraction pin: scaffold_floor_bars reproduces the taxonomy
    the orchestrator block computed — None for drs/context-merge, 0.20
    for designed takes and R28-F1's whole-file deterministic class, 0.70
    otherwise (the m12/rr28f1 suites exercise it through the floor)."""
    from tests.test_scaffold_floor_m12 import (
        _r28f1_cand, _r28f1_shapes, _r28f1_unit)

    marked, take = _r28f1_shapes()
    unit_wf = _r28f1_unit("whole_file", None, marked)
    unit_h = _r28f1_unit("text_marker_block", (25, 29), marked)
    # deterministic whole-file take -> 0.20
    bar, cm = scaffold_floor_bars(
        [(unit_wf, _r28f1_cand("deterministic", "deterministic_structural", take))])
    assert bar == 0.20 and cm is False
    # designed source take -> 0.20
    bar, _ = scaffold_floor_bars(
        [(unit_h, _r28f1_cand("m", "deterministic_source_take", take))])
    assert bar == 0.20
    # a model candidate -> 0.70
    bar, _ = scaffold_floor_bars(
        [(unit_h, _r28f1_cand("llm", "model", take))])
    assert bar == 0.70
    # context merge -> exempt
    bar, cm = scaffold_floor_bars(
        [(unit_h, _r28f1_cand("m", "model_context_merge", take))])
    assert bar is None and cm is True
    # deletion-respect -> exempt
    bar, _ = scaffold_floor_bars(
        [(unit_h, _r28f1_cand("deletion_respect_swap", "drs", take))])
    assert bar is None


# -- R32-F2: the intent-contradiction consult ------------------------------

from types import SimpleNamespace  # noqa: E402

from capybase.composition_guard import (  # noqa: E402
    intent_contradiction_due)


def _r32f2_world():
    """A duckdb-0143-shaped file: filler base, one hunk whose current
    side is a 40-line rewrite block and whose replayed side is a 5-line
    touch; the era evidence names the LOW side; the buffer is the
    low-side take."""
    cur_block = "\n".join(f"  rewrite_line_{i}();" for i in range(40))
    rep_block = "\n".join(f"  touch_{i};" for i in range(5))
    filler = "\n".join(f"filler {i}" for i in range(60))
    original = (filler + "\n<<<<<<<\n" + cur_block
                + "\n=======\n" + rep_block + "\n>>>>>>>\n")
    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.cpp", language="cpp",
        unit_id="m.cpp:1:0", marker_span=(60, 107),
        base=ConflictSide(label="BASE", text="old\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=cur_block + "\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=rep_block + "\n"),
        original_worktree_text=original)
    take = original.replace(
        "<<<<<<<\n" + cur_block + "\n=======\n" + rep_block
        + "\n>>>>>>>\n", rep_block + "\n")
    cand = CandidateResolution(
        candidate_id="c0", unit_id="m.cpp:1:0", model_name="structural",
        prompt_version="v", resolved_text=rep_block + "\n")
    era = {"vote": "replayed", "cur_hits": 0, "rep_hits": 12,
           "cur_churn": 40.0, "rep_churn": 5.0}
    return unit, cand, era, original, take, cur_block


def test_r32f2_the_due_law_fires_on_the_contradiction():
    unit, cand, era, original, take, _ = _r32f2_world()
    facts = intent_contradiction_due(
        [(unit, cand)], take, era, model_id="fake")
    assert facts is not None
    assert facts["high_side"] == "current"
    assert facts["vote"] == "replayed"
    assert facts["union_share"] < 0.5


def test_r32f2_neither_leg_fires_alone():
    unit, cand, era, original, take, cur_block = _r32f2_world()
    union = original.replace(
        "<<<<<<<\n" + cur_block + "\n=======\n"
        + "\n".join(f"  touch_{i};" for i in range(5)) + "\n>>>>>>>\n",
        cur_block + "\n" + "\n".join(
            f"  touch_{i};" for i in range(5)) + "\n")
    # union >= 0.5: the census's right-9-of-10 class, never fires
    assert intent_contradiction_due(
        [(unit, cand)], union, era, model_id="fake") is None
    # era vote names the HIGH side: never fires
    assert intent_contradiction_due(
        [(unit, cand)], take,
        {**era, "vote": "current"}, model_id="fake") is None
    # a model candidate means the model seat was already consulted
    llm = CandidateResolution(
        candidate_id="c1", unit_id="m.cpp:1:0", model_name="fake",
        prompt_version="v", resolved_text=take)
    assert intent_contradiction_due(
        [(unit, llm)], take, era, model_id="fake") is None
    # a non-dominant rewrite is not the contradiction class
    assert intent_contradiction_due(
        [(unit, cand)], take,
        {**era, "cur_churn": 10.0}, model_id="fake") is None


def test_r32f2_the_wiring_victim_takes_the_rewrite(tmp_path, monkeypatch):
    """A confident take_rewrite replaces the landed low-side take with
    the deterministic wholesale HIGH-side construction (duckdb-0143's
    answer was the rewrite, in hand the whole time). Fails pre-fix."""
    unit, cand, era, original, take, cur_block = _r32f2_world()
    orch = _orch(tmp_path, "r32f2-victim")
    orch.config.features.intent_contradiction_consult = True
    orch._step_file_era = {"m.cpp": era}

    def _fake_ask(client, question, unit_key=None):
        return SimpleNamespace(
            ok=True,
            answer=SimpleNamespace(
                choice="take_rewrite_current", probabilities=None))
    import capybase.decisions as _dec
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "m.cpp", take, StepResult(step_index=1), accepted=[(unit, cand)])
    evs = _events(orch, "intent_contradiction_rewrite_taken")
    assert len(evs) == 1 and evs[0]["action"] == "wholesale_rewrite"
    on_disk = (Path(orch.git.repo) / "m.cpp").read_text()
    assert cur_block in on_disk
    assert on_disk == original.replace(
        "<<<<<<<\n" + cur_block + "\n=======\n"
        + "\n".join(f"  touch_{i};" for i in range(5)) + "\n>>>>>>>\n",
        cur_block + "\n")
    assert _events(orch, "file_written")


def test_r32f2_declines_keep_the_deterministic_answer(tmp_path, monkeypatch):
    unit, cand, era, original, take, _ = _r32f2_world()
    orch = _orch(tmp_path, "r32f2-keep")
    orch.config.features.intent_contradiction_consult = True
    orch._step_file_era = {"m.cpp": era}

    def _fake_ask(client, question, unit_key=None):
        return SimpleNamespace(ok=True, answer=None)
    import capybase.decisions as _dec
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "m.cpp", take, StepResult(step_index=1), accepted=[(unit, cand)])
    assert len(_events(orch, "intent_contradiction_declined")) == 1
    assert (Path(orch.git.repo) / "m.cpp").read_text() == take


def test_r32f2_wire_failure_never_touches_the_write(tmp_path, monkeypatch):
    unit, cand, era, original, take, _ = _r32f2_world()
    orch = _orch(tmp_path, "r32f2-wire")
    orch.config.features.intent_contradiction_consult = True
    orch._step_file_era = {"m.cpp": era}

    def _boom(client, question, unit_key=None):
        raise RuntimeError("endpoint down")
    import capybase.decisions as _dec
    monkeypatch.setattr(_dec, "ask_question", _boom)
    orch._write_and_stage(
        "m.cpp", take, StepResult(step_index=1), accepted=[(unit, cand)])
    evs = _events(orch, "intent_contradiction_declined")
    assert len(evs) == 1 and evs[0]["asked"] is False
    assert (Path(orch.git.repo) / "m.cpp").read_text() == take


def test_r32f2_the_flag_gates_the_seam(tmp_path):
    unit, cand, era, original, take, _ = _r32f2_world()
    orch = _orch(tmp_path, "r32f2-off")
    # graduated 2026-11-17: the flag-off control arm is explicit
    orch.config.features.intent_contradiction_consult = False
    orch._step_file_era = {"m.cpp": era}
    orch._write_and_stage(
        "m.cpp", take, StepResult(step_index=1), accepted=[(unit, cand)])
    assert _events(orch, "intent_contradiction_declined") == []
    assert _events(orch, "intent_contradiction_rewrite_taken") == []
    assert (Path(orch.git.repo) / "m.cpp").read_text() == take


def test_r32f2_the_stage_sides_fallback(tmp_path, monkeypatch):
    """R33-CERT (0143's first live run): the decision seat endorsed the
    rewrite (take_rewrite_current 0.735) but the landed units were the
    take's whole-file constructions carrying only the TAKEN side — the
    unit-based construction read None and the endorsed rewrite was
    silently kept. The consult must fall back to the stage sides (a
    wholesale take IS that side's file)."""
    unit, cand, era, original, take, cur_block = _r32f2_world()
    bare = SimpleNamespace(text=None)  # the taken-side-only unit shape
    unit.current = bare
    orch = _orch(tmp_path, "r33-fallback")
    orch.config.features.intent_contradiction_consult = True
    orch._step_file_era = {"m.cpp": era}
    filler = "\n".join(f"filler {i}" for i in range(60))
    orch._step_file_sides = {  # the extraction-time stash (first source)
        "m.cpp": {"current": filler + "\n" + cur_block + "\n",
                  "replayed": filler + "\ntouch\n"}}
    monkeypatch.setattr(
        orch, "_micro_stage_sides",
        lambda path: ({}, "old\n"),  # stages consumed at write time
        raising=False)

    def _fake_ask(client, question, unit_key=None):
        return SimpleNamespace(
            ok=True, answer=SimpleNamespace(
                choice="take_rewrite_current", probabilities=None))
    import capybase.decisions as _dec
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    orch._write_and_stage(
        "m.cpp", take, StepResult(step_index=1), accepted=[(unit, cand)])
    assert len(_events(orch, "intent_contradiction_rewrite_taken")) == 1
    on_disk = (Path(orch.git.repo) / "m.cpp").read_text()
    assert on_disk == filler + "\n" + cur_block + "\n"
    assert _events(orch, "semantic_assurance_floor") == []
