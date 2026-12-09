"""M12-5b: THE SCAFFOLD FLOOR — the accepted buffer must preserve the
file's UNDISPUTED SCAFFOLD (the conflicted buffer's lines outside
every hunk: bytes no side disputed). The sqlite-0103/php-0148 class —
empty or alien buffers that "compiled" through per-file gates and
were ACCEPTED (s29), with the WORKING judge's deleted-line semantics
counting the emptiness as deletion-respect. A STRUCTURAL reason only:
the oracle is never consulted, no similarity threshold runs; the
floor trips at the acceptance write, journals
``semantic_assurance_floor``, restores the conflicted original, and
escalates. The judge is ONE implementation
(capybase.merge_intent.scaffold_presence) — the orchestrator floor
and the live eval's WORKING guard + row stamp all speak its numbers.
Whole-file conflicts have no scaffold to judge (None — vacuous, the
reflowing generated grammars never false-positive)."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.merge_intent import scaffold_presence
from capybase.orchestrator import Orchestrator, StepResult
from tests.conftest import git
from tests.synthetic_cases import ordinary_rename_merge, tall_module_one_hunk

_ROOT = Path(__file__).resolve().parent.parent
_TESTDATA = _ROOT / "extracted-testdata" / "realworld"


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_scaffold",
        _ROOT / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_scaffold"] = mod
    try:
        spec.loader.exec_module(mod)  # type: ignore[arg-type]
    except BaseException:
        # RR57-10: never strand a HALF-INITIALIZED module under the
        # scaffold name (the RR47-19 law's sibling — a failed exec
        # left the broken module cached for every later import).
        sys.modules.pop("live_eval_realworld_scaffold", None)
        raise
    return mod


_R = _load_runner()


def _case(cid: str) -> dict:
    return json.loads((_TESTDATA / f"{cid}.json").read_text())


# -- the judge -----------------------------------------------------------


def test_the_judge_basics():
    # the shape of sqlite-history-0103, a case that left the corpus on
    # 2026-11-26 as one that cannot pass here
    d = ordinary_rename_merge()
    marker = d["marker_original"]
    # an empty/alien buffer shares nothing with the scaffold
    assert scaffold_presence(marker, "") == 0.0
    assert scaffold_presence(marker, "int main(void) { return 0; }\n") < 0.05
    # a side take carries the undisputed scaffold verbatim
    assert scaffold_presence(marker, d["current"]) > 0.95
    # the hunk-collage (the disputed lines only) is not the file
    hunks = "\n".join(
        ln for ln in marker.splitlines()
        if ln.startswith(("<<<<<<<", "=======", ">>>>>>>")))
    assert scaffold_presence(marker, hunks) == 0.0
    # a whole-file conflict has no scaffold to judge — None, vacuous
    whole = "a\n<<<<<<<\nb\n=======\nc\n>>>>>>>\nd\n"
    assert scaffold_presence(whole, "anything") is None


def test_the_php_0148_closure():
    """The WORKING hole's structural counter-evidence: php-0148's
    s29 row scored winner-preservation 0.909 / loser 0.500 from an
    (reconstructed) empty buffer — emptiness reads as deletion-
    respect to the preservation judges. The scaffold share of the
    same emptiness is 0.0: not a resolution of the file."""
    d = _case("php-history-0148")
    assert scaffold_presence(d["marker_original"], "") == 0.0
    assert scaffold_presence(
        d["marker_original"], d["current"]) > 0.95


def test_the_duckdb_grammar_class_never_false_positives():
    """The reflowing generated grammars: the file is effectively one
    giant hunk (0097's true scaffold is 5 nonblank lines of 5079), so
    the floor is honestly VACUOUS — None, never a trip. The M12-5
    reflow law's production-side complement."""
    d = _case("duckdb-history-0097")
    assert scaffold_presence(
        d["marker_original"], d["expected_resolved"]) is None


def test_the_calibration_side_takes_pass():
    """THE FLOOR'S CALIBRATION WITNESS (S30-243's windowed judge): a
    legitimate side take preserves less than all of the RELEVANT
    region's scaffold, because the other side's clean edits beside the
    hunks are in it. On sqlite-history-0103 (removed from the corpus on
    2026-11-26) the replayed take preserved 0.888 — the lowest legitimate
    shape measured under the window —, its current take 0.9575, the
    oracle 0.973; the synthetic file of its shape scores 0.88, 1.0 and
    1.0. The floor sits at 0.80 — every legitimate shape clears it with
    margin (a restored 0.90 would REJECT the 0.888 witness; the empirical
    step chose the bar), the alien class sits at ~0.0."""
    d = ordinary_rename_merge()
    m = d["marker_original"]
    rp = scaffold_presence(m, d["replayed"])
    assert 0.85 <= rp < 0.92  # the witness: a legitimate take at 0.888
    assert scaffold_presence(m, d["current"]) > rp
    assert scaffold_presence(m, d["expected_resolved"]) > 0.95


# -- the orchestrator floor ---------------------------------------------


ORIGINAL = (
    "import os\n"
    "import sys\n"
    "\n"
    "CONST = 41\n"
    "\n"
    "\n"
    "def helper(x):\n"
    "    return x + CONST\n"
    "\n"
    "\n"
    "def main():\n"
    "    print(helper(1))\n"
    "\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    main()\n")


def _orch(tmp_path, name):
    # RR57-09: the repo lives INSIDE pytest's tmp_path (the old bare
    # mkdtemp minted ~15 initialized git trees per suite run into
    # $TMPDIR with zero cleanup — the scratch-leak class).
    repo = Path(tempfile.mkdtemp(prefix=f"{name}-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_snapshots = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    # S31-C1: these tests pin THE FLOOR's law; the post-stop model round
    # (a policy-world mechanism — it grants under the shipped snapshot)
    # is inert here by intent and pinned in its own tests below.
    orch._v1_snapshot = None
    return orch


def _unit():
    original = ORIGINAL.replace(
        "    return x + CONST\n",
        "<<<<<<<\n    return x + CONST\n=======\n"
        "    return x + CONST + 1\n>>>>>>>\n")
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:8-8", unit_kind="text_marker_block",
        marker_span=(8, 8),
        base=ConflictSide(label="BASE", text="    return x + CONST\n"),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text="    return x + CONST\n"),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE",
            text="    return x + CONST + 1\n"),
        original_worktree_text=original)


def _accepted(text):
    return [(_unit(), CandidateResolution(
        candidate_id="c1", unit_id="m.py:8-8", model_name="m",
        prompt_version="v", resolved_text=text))]


def _events(orch, kind):
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == kind]


def _legit_buffer(unit):
    return unit.original_worktree_text.replace(
        "<<<<<<<\n    return x + CONST\n=======\n"
        "    return x + CONST + 1\n>>>>>>>\n",
        "    return x + CONST + 1\n")


def test_the_floor_blocks_the_alien_write(tmp_path):
    orch = _orch(tmp_path, "sf-block")
    unit = _unit()
    result = StepResult(step_index=1)
    alien = "print('not the file')\n"
    orch._write_and_stage(
        "m.py", alien, result, accepted=_accepted(alien))
    assert result.escalated is True
    assert "scaffold floor" in result.reason
    ev = _events(orch, "semantic_assurance_floor")
    assert len(ev) == 1 and ev[0]["check"] == "scaffold_floor"
    assert ev[0]["share"] == 0.0
    # the write is BLOCKED: the conflicted original is restored (the
    # terminal state carries the markers, not a gutted file) and no
    # file_written was journaled
    assert _events(orch, "file_written") == []
    on_disk = (Path(orch.git.repo) / "m.py").read_text()
    assert on_disk == unit.original_worktree_text
    assert "<<<<<<<" in on_disk


def test_the_floor_passes_a_legitimate_resolution(tmp_path):
    orch = _orch(tmp_path, "sf-pass")
    unit = _unit()
    buffer = _legit_buffer(unit)
    result = StepResult(step_index=1)
    orch._write_and_stage(
        "m.py", buffer, result, accepted=_accepted(buffer))
    assert result.escalated is not True
    assert len(_events(orch, "semantic_assurance_floor")) == 0
    assert len(_events(orch, "file_written")) == 1
    assert (Path(orch.git.repo) / "m.py").read_text() == buffer
def _row(**kw):
    r = _R.CaseResult(id="c1", language="c", dataset="d")
    r.escalated = False
    r.marker_free = True
    r.compiles = True
    r.matches_oracle = 0.5
    r.loser_preservation = 0.9
    r.winner_preservation = 0.9
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def test_the_working_guard_requires_the_scaffold():
    """php-0148's s29 shape: preservation floors cleared by literal
    emptiness — the guard demands the structural counter-evidence."""
    assert _R._is_working(_row(scaffold_share=0.0)) is False
    # a whole-file conflict has none to judge — None passes
    assert _R._is_working(_row(scaffold_share=None)) is True
    # the calibration witness: a legitimate side take at 0.9458 passes
    assert _R._is_working(_row(scaffold_share=0.9458)) is True


def test_the_recovered_write_supersedes_the_trip(tmp_path):
    """S30-38b: a floor trip blocks ONE acceptance attempt, not the
    file's fate — the m12-5b trial fired candidate_accepted AFTER the
    floor event (the unit loop recovered). A subsequent successful
    write+stage of the tripped path clears the trip's OWN escalation
    (never another error's); a sibling path's success cannot."""
    orch = _orch(tmp_path, "sf-recover")
    unit = _unit()
    result = StepResult(step_index=1)
    # the alien attempt trips
    alien = "print('not the file')\n"
    orch._write_and_stage("m.py", alien, result, accepted=_accepted(alien))
    assert result.escalated is True
    assert len(_events(orch, "semantic_assurance_floor")) == 1
    # the loop recovers: a real buffer re-reaches the write
    good = _legit_buffer(unit)
    orch._write_and_stage("m.py", good, result, accepted=_accepted(good))
    assert result.escalated is False
    assert result.reason == ""
    assert (Path(orch.git.repo) / "m.py").read_text() == good
    assert len(_events(orch, "file_written")) == 1


def test_the_recovery_clear_never_touches_other_errors(tmp_path):
    """The clear is scoped to the floor's own reason: an escalated
    result from ANOTHER error keeps its flag through a sibling or
    later write."""
    orch = _orch(tmp_path, "sf-scope")
    unit = _unit()
    result = StepResult(step_index=1)
    alien = "x\n"
    orch._write_and_stage("m.py", alien, result, accepted=_accepted(alien))
    result.reason = "some unrelated terminal error"
    good = _legit_buffer(unit)
    orch._write_and_stage("m.py", good, result, accepted=_accepted(good))
    assert result.escalated is True  # the unrelated error stands
    assert result.reason == "some unrelated terminal error"


# ---------------------------------------------------------------------------
# S30-142 (the 50-case trial, axum-0017): the DELETION-RESPECT EXEMPTION.
# A deletion_respect_swap/prune buffer is one-sided BY CONSTRUCTION and
# honors the dropped side exactly (deletions pruned, deleted lines
# resurrected, whole-file verified) — the floor's premise (a SILENT alien
# buffer) doesn't apply, mirroring the side-collapse guard's EXTEND-95
# rule. axum-0017's Cargo.lock swap (101 regions, share 0.7445 on a
# mostly-conflicted lockfile's tiny scaffold) tripped the 0.90 bar and
# discarded a legitimate resolution.
# ---------------------------------------------------------------------------

def _accepted_model(text, model_name):
    return [(_unit(), CandidateResolution(
        candidate_id="c1", unit_id="m.py:8-8", model_name=model_name,
        prompt_version="v", resolved_text=text))]


def test_deletion_respect_swap_exempt_from_the_floor(tmp_path):
    orch = _orch(tmp_path, "sf-drs")
    alien = "def totally_alien():\n    pass\n"  # share ~0.0
    accepted = _accepted_model(alien, "deletion_respect_swap")
    result = StepResult(step_index=1)
    orch._write_and_stage("m.py", alien, result, accepted=accepted)
    assert result.escalated is not True
    assert _events(orch, "semantic_assurance_floor") == []
    assert (Path(orch.git.repo) / "m.py").read_text() == alien


def test_deletion_respect_prune_exempt_from_the_floor(tmp_path):
    orch = _orch(tmp_path, "sf-drp")
    alien = "def totally_alien():\n    pass\n"
    accepted = _accepted_model(alien, "deletion_respect_prune")
    result = StepResult(step_index=1)
    orch._write_and_stage("m.py", alien, result, accepted=accepted)
    assert result.escalated is not True
    assert _events(orch, "semantic_assurance_floor") == []


def test_mixed_accept_still_floors(tmp_path):
    """The exemption is per-mechanism, not per-deterministic-class: a
    mixed accept (one deletion-respect + one ordinary candidate) keeps
    the floor — sqlite-0103's tree_absent_deletion class stays protected."""
    orch = _orch(tmp_path, "sf-mix")
    alien = "def totally_alien():\n    pass\n"
    accepted = _accepted_model(alien, "deletion_respect_swap")
    accepted += _accepted(alien)
    result = StepResult(step_index=1)
    orch._write_and_stage("m.py", alien, result, accepted=accepted)
    assert result.escalated is True
    assert "scaffold floor" in (result.reason or "")
    # the trip restores the conflicted original, not the alien buffer
    assert "<<<<<<<" in (Path(orch.git.repo) / "m.py").read_text()


# ---------------------------------------------------------------------------
# S30-142 (axum-0017, second half): the staging-completeness check must
# not clobber an earlier escalation's root-cause reason.
# ---------------------------------------------------------------------------

def test_completeness_preserves_the_root_reason(tmp_path, monkeypatch):
    orch = _orch(tmp_path, "sf-tail")
    result = StepResult(step_index=1)
    result.escalated = True
    result.reason = "scaffold floor: the resolved buffer kept only 74% ..."
    monkeypatch.setattr(
        orch.git, "has_unmerged_paths", lambda: True)
    got = orch._finalize_staging_completeness(result)
    assert got is None
    assert result.escalated is True
    assert result.reason.startswith("scaffold floor")
    residue = _events(orch, "staging_incomplete_after_escalation")
    assert residue and residue[0]["root_reason"].startswith("scaffold floor")


def test_completeness_sets_reason_when_none(tmp_path, monkeypatch):
    """Without an earlier escalation the generic message stands (the
    historical behavior for a genuinely unstaged path)."""
    orch = _orch(tmp_path, "sf-tail2")
    result = StepResult(step_index=1)
    monkeypatch.setattr(
        orch.git, "has_unmerged_paths", lambda: True)
    orch._finalize_staging_completeness(result)
    assert result.escalated is True
    assert result.reason == "unmerged paths remain after staging"


# ---------------------------------------------------------------------------
# S30-144 (the second 15-case trial, duckdb-0032): THE ALIEN BAR for
# designed one-side takes. The midband takeover fired its gates, the S30-42
# both-rewrite adjudication ENDORSED the take — and the 0.90 floor vetoed
# it at 0.7432, because the loser side's CLEAN-MERGED edits are part of
# the floor's baseline by construction (any takeover on such a file scores
# below 0.90). Designed takes (deterministic_source* provenance) now floor
# at the ALIEN bar (0.20 — the founding gutted-buffer class); everything
# else keeps 0.90.
# ---------------------------------------------------------------------------

def _accepted_prov(text, provenance):
    return [(_unit(), CandidateResolution(
        candidate_id="c1", unit_id="m.py:8-8", model_name="m",
        prompt_version="v", resolved_text=text,
        provenance=provenance))]


def test_designed_take_below_090_no_longer_floors(tmp_path):
    """The duckdb-0032 shape: an endorsed takeover buffer at share ~0.74
    (the loser's clean edits in the baseline) stages cleanly."""
    orch = _orch(tmp_path, "sf-take")
    unit = _unit()
    buffer = unit.original_worktree_text.replace(  # drops clean lines
        "import os\n", "")
    accepted = _accepted_prov(buffer, "deterministic_source_current_only")
    result = StepResult(step_index=1)
    orch._write_and_stage("m.py", buffer, result, accepted=accepted)
    assert result.escalated is not True
    assert _events(orch, "semantic_assurance_floor") == []
    assert (Path(orch.git.repo) / "m.py").read_text() == buffer


def test_designed_take_gutted_still_floors(tmp_path):
    """The alien bar: a designed-take buffer that is NOT a resolution of
    the file (share ~0.0) still trips — the floor's founding class."""
    orch = _orch(tmp_path, "sf-take2")
    alien = "def totally_alien():\n    pass\n"
    accepted = _accepted_prov(alien, "deterministic_source_current_only")
    result = StepResult(step_index=1)
    orch._write_and_stage("m.py", alien, result, accepted=accepted)
    assert result.escalated is True
    assert "scaffold floor" in (result.reason or "")
    assert "<<<<<<<" in (Path(orch.git.repo) / "m.py").read_text()


def test_ordinary_candidate_bar_unchanged(tmp_path):
    """A model candidate below the 0.80 bar keeps the general floor —
    the exemption is for DESIGNED takes only (S30-243: the buffer
    drops enough conflict-adjacent scaffold to sit under the windowed
    bar; the small synthetic file's window covers it whole)."""
    orch = _orch(tmp_path, "sf-ord")
    unit = _unit()
    buffer = unit.original_worktree_text.replace(
        "import os\nimport sys\n\nCONST = 41\n", "")
    accepted = _accepted(buffer)  # ordinary provenance
    result = StepResult(step_index=1)
    orch._write_and_stage("m.py", buffer, result, accepted=accepted)
    assert result.escalated is True
    assert "scaffold floor" in (result.reason or "")


def test_s30243_the_windowed_law_and_bulk_invariance():
    """S30-243: the buffer-kept threshold is 0.80 at every seat, the
    judge is the WINDOWED one (the relevant region = each hunk +- 25
    lines, hunks excluded, windows merged), and the metric is
    BULK-INVARIANT: doubling every distant non-conflict line moves
    the number zero, while gutting the conflict-adjacent scaffold
    trips at any file size."""
    import re
    from pathlib import Path
    from capybase.merge_intent import _scaffold_presence_fullfile
    root = Path(__file__).resolve().parents[1]
    h = (root / "scripts" / "live_eval_realworld.py").read_text()
    # RF-811 moved-law carry: the seats live in the class files AND
    # the extracted side/outcome concern modules (the portfolio's
    # share gates moved with them in stages 3-4).
    o = "".join(
        (root / "src" / "capybase" / f"{m}.py").read_text()
        for m in ("orchestrator", "test_execution", "reporting",
                  "interactive", "whole_file_sides",
                  "whole_file_outcomes"))
    # R31: the bar-taxonomy block moved VERBATIM to composition_guard
    # (the 2MB cap) — the freeze follows the law's home.
    g = (root / "src" / "capybase" / "composition_guard.py").read_text()
    assert re.search(
        r"scaffold_share.*is None\n\s*or r\.scaffold_share "
        r">= FRAGMENT_GUARD_FLOOR",
        h), "the harness guard is not on the fragment floor constant"
    assert o.count("_share < FRAGMENT_GUARD_FLOOR:") == 2, (
        "the extracted seats are not on the fragment floor constant")
    # The two class-file seats inside the orchestrator still spell the
    # bar literally — they take FRAGMENT_GUARD_FLOOR when their file's
    # swap lands; counted here so a drift breaks a test either way.
    assert o.count("_share < 0.70:") == 2, (
        "the orchestrator seats moved without their swap landing")
    from capybase.whole_file_sides import FRAGMENT_GUARD_FLOOR
    assert FRAGMENT_GUARD_FLOOR == 0.70, "the fragment floor moved"
    assert re.search(r"else 0\.70\)", g), "the acceptance floor is not 0.70"

    # the redis shape: the oracle keeps everything windowed AND whole
    # (redis-history-0003 left the corpus on 2026-11-28, as one whose suite
    # fails here; the specimen carries the shape it was pinned on)
    d = tall_module_one_hunk()
    m = d["marker_original"]
    assert scaffold_presence(m, d["expected_resolved"]) == 1.0

    # BULK-INVARIANCE: a distant-content bomb changes the whole-file
    # number and leaves the windowed number untouched. The bomb lands
    # FAR from every window (the whole bomb, not just its head — a
    # filler block adjacent to a hunk is windowed scaffold by design)
    lines = m.splitlines()
    hunk_ends = [i for i, l in enumerate(lines)
                 if l.startswith(">>>>>>>")]
    # one hunk near the top of ten thousand lines — the tail is the far
    # region; place the bomb deep in it
    insert_at = hunk_ends[-1] + 3000
    assert insert_at + 500 < len(lines), "the fixture needs tail room"
    far = [f"// unrelated filler line {i} unique {i * 7919}"
           for i in range(500)]
    bombed = "\n".join(lines[:insert_at] + far + lines[insert_at:])
    share_plain = scaffold_presence(m, d["expected_resolved"])
    share_bombed = scaffold_presence(bombed, d["expected_resolved"])
    full_plain = _scaffold_presence_fullfile(m, d["expected_resolved"])
    full_bombed = _scaffold_presence_fullfile(bombed,
                                              d["expected_resolved"])
    assert share_bombed == share_plain          # invariant by design
    assert full_bombed < full_plain             # the old metric dilutes

    # LOCAL SENSITIVITY: gutting the conflict-adjacent scaffold on a
    # large file trips hard — the window sees it, the file size cannot
    # hide it
    gutted = "\n".join(
        l for l in d["expected_resolved"].splitlines()
        if l.strip() and not _in_window(m, l))
    assert scaffold_presence(m, gutted) < 0.70


def _in_window(marker_text: str, line: str, context_lines: int = 25) -> bool:
    """Test helper: does the (stripped) line appear in the windowed
    scaffold (True = the guard counts it)?"""
    from capybase.merge_intent import _relevant_scaffold_lines
    return line.strip() in {l.strip() for l in
                            _relevant_scaffold_lines(marker_text,
                                                     context_lines)
                            if l.strip()}


# ---------------------------------------------------------------------------
# S31-C1: the post-stop model round (0124's sighting — solve-rate gated)
# ---------------------------------------------------------------------------

class _Boom:
    def complete(self, *a, **k):
        raise AssertionError("the spend gate declined — no model call")


def test_s31_c1_spend_gate_reads_the_composition_class(tmp_path):
    """The gate: composition-reliable (>=0.80 with n>=5) declines; thin
    evidence (n<5) declines; unreliable composition grants; no snapshot
    grants. The per-language context entry is preferred."""
    from capybase.orchestrator import Orchestrator
    orch = object.__new__(Orchestrator)
    orch._v1_snapshot = {"mechanisms": {"source_candidate_portfolio": {
        "solve_rate": 0.58, "n": 1029,
        "contexts": {"cpp": {"solve_rate": 0.56, "n": 217,
                             "backoff": None},
                     "h": {"solve_rate": 0.85, "n": 39}}}}}
    grant, evd = orch._post_stop_spend_gate("src/x.cpp")
    assert grant and evd["gate_reason"] == "composition_unreliable"
    assert evd["solve_rate"] == 0.56 and evd["n"] == 217  # the CONTEXT won
    grant2, evd2 = orch._post_stop_spend_gate("src/x.h")
    assert not grant2 and evd2["gate_reason"] == "composition_reliable"
    thin = object.__new__(Orchestrator)
    thin._v1_snapshot = {"mechanisms": {"source_candidate_portfolio": {
        "solve_rate": 0.5, "n": 3, "contexts": {}}}}
    grant3, evd3 = thin._post_stop_spend_gate("a.rs")
    assert not grant3 and evd3["gate_reason"] == "thin_evidence"
    nosnap = object.__new__(Orchestrator)
    grant4, evd4 = nosnap._post_stop_spend_gate("a.rs")
    assert not grant4 and evd4["gate_reason"] == "no_snapshot"


def test_s31_c1_the_round_is_latched_and_gated(tmp_path):
    """The round: latch once per path; a declined gate journals and
    never calls the model; a granted gate runs the whole-file repair
    exactly once."""
    from capybase.orchestrator import Orchestrator
    from tests.test_micro_cegis import _RecJournal

    calls = []

    class _Rec:
        def __init__(self, *, outcome):
            self._outcome = outcome

        def __call__(self, *a, **k):
            calls.append(a)
            return self._outcome

    def _orch(outcome, snapshot):
        orch = object.__new__(Orchestrator)
        orch.journal = _RecJournal()
        orch.step = 1
        orch._v1_snapshot = snapshot
        orch._whole_file_repair = _Rec(outcome=outcome)
        return orch

    accepted, original = [("u", "c")], "orig"
    snap_reliable = {"mechanisms": {"source_candidate_portfolio": {
        "solve_rate": 0.9, "n": 100, "contexts": {}}}}
    o1 = _orch(None, snap_reliable)
    assert o1._try_post_stop_model_round("f.cpp", accepted, original) is None
    assert not calls                                   # the gate declined
    kinds = [e[0] for e in o1.journal.events]
    assert "post_stop_model_round_declined" in kinds
    assert "post_stop_model_round" not in kinds

    snap_low = {"mechanisms": {"source_candidate_portfolio": {
        "solve_rate": 0.5, "n": 100, "contexts": {}}}}
    o2 = _orch(None, snap_low)
    assert o2._try_post_stop_model_round("f.cpp", accepted, original) is None
    assert len(calls) == 1                             # the repair ran
    kinds2 = [e[0] for e in o2.journal.events]
    assert "post_stop_model_round" in kinds2
    assert "post_stop_model_round_declined" in kinds2  # repair declined
    # the latch: a second call on the same path does nothing
    assert o2._try_post_stop_model_round("f.cpp", accepted, original) is None
    assert len(calls) == 1

    o3 = _orch(["accepted2"], snap_low)
    got = o3._try_post_stop_model_round("g.cpp", accepted, original)
    assert got == ["accepted2"]  # the rescue returns the accepted list


def test_s31_d2_conflict_content_metrics():
    """The recorded half of S30-243's registered closer: side-union
    presence (recall over the two sides' contested content) and the
    alien-excess share (non-scaffold output lines from neither side).
    The calibration REFUTED them as gates — legitimate resolutions span
    the full range (designed one-side takes read low presence;
    legitimate rewrites read high excess) — so they ship RECORDED,
    never gating (the user's decision answered by the data)."""
    from capybase.merge_intent import (
        conflict_excess_share, conflict_union_presence)

    mk = ("int a;\n"
          "<<<<<<< A\n"
          "int side_one();\n"
          "=======\n"
          "int side_two();\n"
          ">>>>>>> B\n"
          "int z;\n")
    # a union merge keeps both sides: presence 1.0, no alien excess
    both = "int a;\nint side_one();\nint side_two();\nint z;\n"
    assert conflict_union_presence(mk, both) == 1.0
    assert conflict_excess_share(mk, both) == 0.0
    # a one-side take: the taken side's share, still no alien content
    one = "int a;\nint side_two();\nint z;\n"
    assert 0.0 < conflict_union_presence(mk, one) < 1.0
    assert conflict_excess_share(mk, one) == 0.0
    # a rewritten region: presence low, excess high (alien lines)
    alien = "int a;\nint brand_new();\nint z;\n"
    assert conflict_union_presence(mk, alien) == 0.0
    assert conflict_excess_share(mk, alien) == 1.0
    # degenerate: no side content; an all-scaffold output reads 0.0
    assert conflict_union_presence("x\n", "x\n") is None
    assert conflict_excess_share("x\n", "x\n") == 0.0
    # THE REVIEW CATCH (the concatenation bug): a line BOTH sides carry
    # is ONE union occurrence (per-line MAX, never the sum) — an output
    # holding it once earns FULL credit
    mk_shared = ("<<<<<<< A\n"
                 "shared();\n"
                 "x();\n"
                 "=======\n"
                 "shared();\n"
                 "y();\n"
                 ">>>>>>> B\n")
    assert conflict_union_presence(
        mk_shared, "shared();\nx();\ny();\n") == 1.0


def _r28f1_shapes():
    """R28-F1's probe fixtures: 25 blanks, one hunk, 9 unique scaffold
    lines in-window, 25 blanks — a take dropping three of the nine
    measures exactly 0.6667 (sqlite-0091's shape; the min-lines law
    forbids smaller denominators)."""
    lines = [f"L{i} = {i}" for i in range(1, 10)]
    marked = ("\n" * 25 + "<<<<<<<\nside a\n=======\nside b\n>>>>>>>\n"
              + "\n".join(lines) + "\n" + "\n" * 25)
    take = marked.replace(
        "<<<<<<<\nside a\n=======\nside b\n>>>>>>>\n", "side b\n") \
        .replace("L2 = 2\n", "").replace("L5 = 5\n", "") \
        .replace("L8 = 8\n", "")
    assert scaffold_presence(marked, take) == 0.6666666666666666
    return marked, take


def _r28f1_unit(kind, span, marked):
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:x", unit_kind=kind, marker_span=span,
        base=ConflictSide(label="BASE", text="side a"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="side a"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="side b"),
        original_worktree_text=marked)


def _r28f1_cand(model, prov, text):
    return CandidateResolution(
        candidate_id="c1", unit_id="m.py:x", model_name=model,
        prompt_version="deterministic_near_one_sided",
        resolved_text=text, provenance=prov)


def test_rr28_f1_whole_side_takeover_joins_the_designed_take_bar(tmp_path):
    """R28-F1 (fails pre-fix): the floor's bar class follows the
    LANDING'S SHAPE, not the provenance string — a DETERMINISTIC
    candidate on a WHOLE-FILE unit (marker_span None, the exact unit
    the f1 takeover constructs) is a whole-side take whose scaffold
    drops are the SIDE'S OWN EDITS. sqlite-0091 (TRIAL-R28): the f1
    replayed take — proven building by the machinery's own whole-side
    probe — ate the 0.70 MODEL bar via its deterministic_structural
    stamp, lost at 0.6667 on a windowed-line sliver, and the case
    died markers-left with the winning shape in hand. The take at
    0.6667 now passes the 0.20 designed-take bar and the write lands.
    deterministic_structural is ALSO stamped by unit-level mechanisms
    (structural_resolve, step_shape/pattern reuse) whose scaffold
    drops ARE suspicious — only the whole-file landing joins."""
    marked, take = _r28f1_shapes()
    import tempfile
    orch = _orch(tmp_path, "r28f1-victim")
    result = StepResult(step_index=1)
    orch._write_and_stage(
        "m.py", take, result,
        accepted=[(_r28f1_unit("whole_file", None, marked),
                   _r28f1_cand("deterministic",
                               "deterministic_structural", take))])
    # the take LANDS: no floor event, the file written (pre-fix: the
    # floor fired at share 0.6667 and the escalated original restored)
    assert result.escalated is not True
    assert _events(orch, "semantic_assurance_floor") == []
    assert len(_events(orch, "file_written")) == 1
    assert (Path(orch.git.repo) / "m.py").read_text() == take


def test_rr28_f1_the_alien_take_still_refuses_at_the_take_bar(tmp_path):
    """R28-F1 control: the 0.20 take bar still catches the wrong-file
    shape — a whole-file deterministic take at share ~0.0 refuses and
    the conflicted original is restored (the floor's founding class,
    protected for takes too)."""
    marked, _take = _r28f1_shapes()
    alien = "x = 1\n"
    import tempfile
    orch = _orch(tmp_path, "r28f1-alien")
    result = StepResult(step_index=1)
    orch._write_and_stage(
        "m.py", alien, result,
        accepted=[(_r28f1_unit("whole_file", None, marked),
                   _r28f1_cand("deterministic",
                               "deterministic_structural", alien))])
    assert result.escalated is True
    ev = _events(orch, "semantic_assurance_floor")
    assert len(ev) == 1 and ev[0]["share"] == 0.0
    assert _events(orch, "file_written") == []
    assert (Path(orch.git.repo) / "m.py").read_text() == marked


def test_rr28_f1_model_merges_and_unit_level_structural_keep_070(tmp_path):
    """R28-F1 controls (green both sides): a MODEL merge at 0.6667 on
    a whole-file unit still refuses at the 0.70 bar, and a
    deterministic STRUCTURAL candidate at 0.6667 on a UNIT-LEVEL unit
    (marker_span set) still refuses — the shape guard's necessity:
    the same provenance string rides unit-level mechanisms whose
    scaffold drops ARE suspicious. And the designed_source family's
    own semantics stand (a source take at 0.0 refuses at 0.20)."""
    marked, take = _r28f1_shapes()
    alien = "x = 1\n"
    import tempfile
    for tag, unit, cand, buf in (
            ("model-merge-whole-file",
             _r28f1_unit("whole_file", None, marked),
             _r28f1_cand("llm", "llm", take), take),
            ("unit-level-structural",
             _r28f1_unit("text_marker_block", (26, 30), marked),
             _r28f1_cand("deterministic",
                         "deterministic_structural", take), take),
            ("source-take-alien",
             _r28f1_unit("whole_file", None, marked),
             _r28f1_cand("deterministic",
                         "deterministic_source_replayed_only", alien),
             alien)):
        orch = _orch(tmp_path, f"r28f1-{tag}")
        result = StepResult(step_index=1)
        orch._write_and_stage("m.py", buf, result,
                              accepted=[(unit, cand)])
        ev = _events(orch, "semantic_assurance_floor")
        assert result.escalated is True, tag
        assert len(ev) == 1 and ev[0]["check"] == "scaffold_floor", tag
        assert _events(orch, "file_written") == [], tag
