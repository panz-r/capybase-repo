"""S31-DESIGN (+R): the empty_side regional-deletion decision fork.

The ambiguous arm (file-level kind=modified, one region side empty,
survivor a light edit of the deleted base) hard-skipped with the
light-edit score computed and unused. The fork asks ONE SystemOne
choice question — honor the deletion / keep the survivor / NONE — and
routes the answer to ``_accept_empty_side_winner``'s existing take
machinery. THE LAW: the decision chooses the arm; every fail-open
shape (flag off, not ready, abstention, error) leaves the arm's honest
skip byte-identical. These pin the routing, the packet's information
contract (the R-review's corrected state), the latch, and the
registered live fixture's shape.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import Config
from capybase.decisions import (
    DecisionAnswer,
    DecisionOutcome,
)
from capybase.orchestrator import Orchestrator

HONOR = Orchestrator._FORK_HONOR
KEEP = Orchestrator._FORK_KEEP


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


def _scikit_shape_unit(deleter_lines: int = 460, changed: int = 8) -> tuple:
    """A regional-deletion unit (the scikit-0003 shape): the replayed
    side deleted the region; the current side kept it with light edits.
    Returns (unit, region_base, region_survivor)."""
    base_lines = []
    for i in range(deleter_lines):
        base_lines.append(f"def test_one_hot_{i}():")
        base_lines.append(f"    assert encoder_{i} == {i}")
        base_lines.append("")
    base = "\n".join(base_lines)
    survivor_lines = list(base_lines)
    for i in range(changed):  # light edits on the first `changed` tests
        survivor_lines[i * 3] = f"def test_one_hot_{i}_renamed():"
    survivor = "\n".join(survivor_lines)
    unit = ConflictUnit(
        session_id="s", step_index=1, path="pkg/tests/test_data.py",
        language="python", conflict_type="UU",
        unit_id="pkg/tests/test_data.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=survivor),          # kept + edited
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=""),               # deleted
        original_worktree_text="", marker_span=(0, 0),
        structural_metadata={},
    )
    return unit, base, survivor


class _Journal:
    def __init__(self) -> None:
        self.events: list[tuple] = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Client:
    """The stubbed chokepoint: one canned outcome per ask."""

    def __init__(self, outcome: DecisionOutcome) -> None:
        self.outcome = outcome
        self.asks: list = []

    def ask(self, question, *, unit_key="session"):
        self.asks.append((question, unit_key))
        return self.outcome


@dataclass
class _Git:
    repo: Path


class _FakeOrch:
    """The minimum self the fork touches (unbound-method driving)."""

    _FORK_HONOR = Orchestrator._FORK_HONOR
    _FORK_KEEP = Orchestrator._FORK_KEEP
    step = 1
    _subject_note = staticmethod(Orchestrator._subject_note)
    # TRIAL-R39 (G): the honor arm consults the deletion-respecting union
    # (the minimum self grew by one method — the real one, unbound)
    _dr_union = Orchestrator._dr_union

    def __init__(self, *, flag: bool = True, era=None,
                 subject: str = "") -> None:
        self.config = Config()
        self.config.features.empty_side_decision = flag
        self.journal = _Journal()
        self._step_file_era = {"pkg/tests/test_data.py": era}
        self.git = _Git(Path(tempfile.mkdtemp(prefix="fork-git-")))
        msg_dir = self.git.repo / ".git" / "rebase-merge"
        msg_dir.mkdir(parents=True)
        (msg_dir / "message").write_text(
            subject + "\n\nthe body\n", encoding="utf-8")
        self._accepts: list = []

    def _future_obligations_for(self, unit):
        return None

    def _accept_empty_side_winner(self, unit, winner, why,
                                  deleting_is_current):
        self._accepts.append((winner, why, deleting_is_current))
        return ("accepted-outcome",)


def _outcome(choice: str | None = None, *, ok: bool = True,
             error: str | None = None) -> DecisionOutcome:
    return DecisionOutcome(
        ok=ok, error=error,
        answer=(DecisionAnswer(choice=choice) if choice else None))


def _drive_full(fake, client, best_j=0.9, **unit_kw):
    unit, base, survivor = _scikit_shape_unit(**unit_kw)
    fake._empty_side_client = client
    return Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, best_j, base, survivor), unit


# ---------------------------------------------------------------------------
# the routing (THE LAW: the decision chooses the arm; the accept
# machinery is the authority)
# ---------------------------------------------------------------------------


def test_flag_off_returns_none_no_wire():
    fake = _FakeOrch(flag=False)
    client = _Client(_outcome(HONOR))
    out, unit = _drive_full(fake, client)
    assert out is None
    assert client.asks == []            # zero packets — flag off is inert
    assert fake.journal.events == []
    # no stash — the arm's skip reason stays byte-identical
    assert "_empty_side_fork_reason" not in unit.structural_metadata


def test_honor_routes_the_empty_splice():
    fake = _FakeOrch()
    client = _Client(_outcome(HONOR))
    out, unit = _drive_full(fake, client)
    assert out == ("accepted-outcome",)
    winner, why, deleting_is_current = fake._accepts[0]
    assert winner == ""                 # the region resolves to EMPTY
    assert "decision fork" in why
    assert deleting_is_current is False
    (name, payload), = fake.journal.events
    assert name == "empty_side_decision"
    assert payload["outcome"] == "honor"
    assert payload["deleting_side"] == "replayed"
    assert payload["base_lines"] > 400
    assert "_empty_side_fork_reason" not in unit.structural_metadata
    # S31-FORK-R2: the ask bills the UNIT's budget bucket (the
    # design's registration), not the shared session bucket
    assert client.asks[0][1] == unit.unit_id


def test_keep_routes_the_survivor_splice():
    fake = _FakeOrch()
    unit, base, survivor = _scikit_shape_unit()
    client = _Client(_outcome(KEEP))
    fake._empty_side_client = client
    out = Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    assert out == ("accepted-outcome",)
    winner, why, _ = fake._accepts[0]
    assert winner == survivor           # the survivor's block verbatim
    assert fake.journal.events[0][1]["outcome"] == "keep"


def test_none_is_the_abstention():
    fake = _FakeOrch()
    client = _Client(_outcome("NONE_OF_THE_ABOVE"))
    out, unit = _drive_full(fake, client)
    assert out is None                  # the honest skip fires after
    assert fake._accepts == []
    (name, payload), = fake.journal.events
    assert payload["outcome"] == "abstained"
    assert payload["chosen"] == "NONE_OF_THE_ABOVE"
    # the stash carries the sub-reason into the arm's skip line
    assert (unit.structural_metadata.get("_empty_side_fork_reason")
            == "abstained")


def test_not_ready_is_unavailable():
    fake = _FakeOrch()
    client = _Client(_outcome(None, ok=False, error="not_ready"))
    out, unit = _drive_full(fake, client)
    assert out is None
    assert fake._accepts == []
    (name, payload), = fake.journal.events
    assert payload["outcome"] == "unavailable"
    assert payload["wire_error"] == "not_ready"
    assert (unit.structural_metadata.get("_empty_side_fork_reason")
            == "not_ready")


def test_latch_one_ask_per_unit():
    fake = _FakeOrch()
    client = _Client(_outcome(HONOR))
    fake._empty_side_client = client
    unit, base, survivor = _scikit_shape_unit()
    Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    again = Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    assert again is None
    assert len(client.asks) == 1        # the latch suppressed the re-ask
    # S31-FORK-R (review): a NEW step re-extracts the unit — the re-ask
    # is permitted there (changed state; an identical wire body still
    # dedupes on the M15-8 replay cache at the real chokepoint).
    fake.step = 2
    third = Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    assert third == ("accepted-outcome",)
    assert len(client.asks) == 2


def test_rewrite_shape_declines_the_fork():
    """S31-FORK-LIVE (scikit-0017): chg > base is a REWRITE — the
    keep/prune machinery's class per the mechanism's own doctrine; the
    fork declines before any wire."""
    fake = _FakeOrch()
    client = _Client(_outcome(HONOR))
    fake._empty_side_client = client
    # an 6-line base whose survivor is a 12-line rewrite (chg > base)
    base = "def a():\n    x = 1\n\ndef b():\n    y = 2\n\n"
    survivor = ("def a():\n    x = 2\n    z = 3\n\ndef b_new():\n"
                "    y = 3\n    w = 4\n\ndef c():\n    v = 5\n\n")
    unit, _, _ = _scikit_shape_unit()
    out = Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    assert out is None
    assert client.asks == []            # declined BEFORE the wire
    assert fake._accepts == []
    (name, payload), = fake.journal.events
    assert payload["outcome"] == "declined_rewrite"
    assert payload["changed_lines"] > payload["base_lines"]


def test_growth_shape_declines_the_fork():
    """S31T4 (libuv-0056): a survivor that GREW the region >=20% is
    extending it — the census's growth band leans 83% away from
    deletion; declined BEFORE the wire (the 427/340 sighting shipped a
    0.42 escalation)."""
    fake = _FakeOrch()
    client = _Client(_outcome(HONOR))
    fake._empty_side_client = client
    # a 100-line base whose survivor grew to 130 lines (>=1.2x)
    base = "\n".join(f"line {i}" for i in range(100)) + "\n"
    survivor = base + "\n".join(f"added {i}" for i in range(30)) + "\n"
    unit, _, _ = _scikit_shape_unit()
    out = Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    assert out is None
    assert client.asks == []
    (name, payload), = fake.journal.events
    assert payload["outcome"] == "declined_growth"
    assert payload["survivor_lines"] >= 1.2 * payload["base_lines"]
    # a FLAT survivor (the ordinary fork shape) still asks
    fake2 = _FakeOrch()
    client2 = _Client(_outcome(HONOR))
    unit2, base2, surv2 = _scikit_shape_unit()   # 1380/1379: flat
    fake2._empty_side_client = client2
    out2 = Orchestrator._empty_side_decision_fork(
        fake2, unit2, surv2, False, 0.9, base2, surv2)
    assert out2 == ("accepted-outcome",)
    assert len(client2.asks) == 1


# ---------------------------------------------------------------------------
# the packet's information contract (the R-review's corrected state)
# ---------------------------------------------------------------------------


def _question_of(client: _Client):
    (q, unit_key), = client.asks
    assert unit_key, "the per-unit budget key must ride the ask"
    return q


def test_packet_state_carries_the_corrected_frame():
    era = {"vote": "replayed", "cur_hits": 0, "rep_hits": 4,
           "cur_churn": 31, "rep_churn": 464}
    fake = _FakeOrch(era=era, subject="Remove one-hot encoder tests")
    client = _Client(_outcome(HONOR))
    _drive_full(fake, client)
    q = _question_of(client)
    state = "\n".join(q.context)
    # R1: the frame line names both sides' roles EXPLICITLY...
    assert ("the replayed side is the commit being applied"
            in state)
    assert ("the current side is the upstream target"
            in state)
    # ...and the conditional deleting line (replayed deleted here)
    assert ("deleting side: replayed — the applied commit removed the "
            "entire region") in state
    # R2: the score rides as a FACT with its meaning, no verdict word
    assert "edit score: survivor-vs-base token jaccard 0.90" in state
    assert "light" not in q.text.lower()      # the doctrine word is gone
    # era + obligations + the stamped subject
    assert "era vote (file-level): winner=replayed" in state
    assert "future obligations naming symbols defined in the region: 0" \
        in state
    assert "applied commit subject: Remove one-hot encoder tests" in state


def test_packet_state_conditional_for_current_deleting():
    """The mirrored conditional when CURRENT deleted (upstream's take)."""
    unit, base, survivor = _scikit_shape_unit()
    # flip: current deleted, replayed kept
    unit2 = ConflictUnit(
        session_id=unit.session_id, step_index=1, path=unit.path,
        language=unit.language, conflict_type="UU", unit_id=unit.unit_id,
        unit_kind=unit.unit_kind,
        base=unit.base,
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=survivor),
        original_worktree_text="", marker_span=(0, 0),
        structural_metadata={})
    fake = _FakeOrch()
    client = _Client(_outcome(KEEP))
    fake._empty_side_client = client
    Orchestrator._empty_side_decision_fork(
        fake, unit2, survivor, True, 0.9, base, survivor)
    state = "\n".join(_question_of(client).context)
    assert ("deleting side: current — the upstream target removed the "
            "entire region") in state
    assert ("surviving side: replayed" in state)


def test_criteria_carry_the_actual_numbers_and_effects():
    fake = _FakeOrch()
    client = _Client(_outcome(HONOR))
    unit, base, survivor = _scikit_shape_unit(changed=8)
    fake._empty_side_client = client
    Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.9, base, survivor)
    q = _question_of(client)
    assert q.options == [HONOR, KEEP]
    allowed = q.allowed_answers()
    assert "NONE_OF_THE_ABOVE" in allowed
    assert q.key == "empty_side_regional_deletion"
    d = q.criteria_descriptions
    assert (f"the {len(unit.base.text.splitlines())}-line region"
            in d[HONOR])
    assert "removed from the file" in d[HONOR]
    assert "acceptance machinery" in d[HONOR]
    assert "deletion is discarded entirely" in d[KEEP]
    # R5: NONE's merge semantics ride the instructions
    assert "keeping PART of the region" in q.text
    assert "NONE_OF_THE_ABOVE" in q.text


def test_numbers_only_payload_fits_any_window():
    """A 10K-line region: the packet stays numbers-only (~Kc, not KB)."""
    fake = _FakeOrch()
    client = _Client(_outcome(HONOR))
    unit, base, survivor = _scikit_shape_unit(deleter_lines=10_000)
    fake._empty_side_client = client
    Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, False, 0.95, base, survivor)
    q = _question_of(client)
    assert q.packet_chars() < 3_000     # the payload asymmetry, pinned


# ---------------------------------------------------------------------------
# the registered live fixture (S31T2's scikit-0003), reconstructed
# offline via the census's own re-derivation
# ---------------------------------------------------------------------------


def test_scikit_0003_fixture_shape():
    case_path = (Path(__file__).resolve().parent.parent
                 / "extracted-testdata" / "realworld"
                 / "scikit-learn-history-0003.json")
    if not case_path.is_file():
        return  # corpus not checked out — the shape pins cover it
    case = json.loads(case_path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        for n, t in (("c", case["current"]), ("b", case["base"]),
                     ("r", case["replayed"])):
            (d / n).write_text(t, encoding="utf-8")
        out = subprocess.run(
            ["git", "merge-file", "--diff3", "-p",
             "-L", "current", "-L", "base", "-L", "replayed",
             str(d / "c"), str(d / "b"), str(d / "r")],
            capture_output=True, text=True)
    from capybase.adapters.parsers import parse_marker_blocks
    from capybase.merge_intent import classify_side
    blocks = [b for b in parse_marker_blocks(out.stdout)
              if bool((b.current_text or "").strip())
              != bool((b.replayed_text or "").strip())
              and (b.base_text or "").strip()]
    assert blocks, "the fixture must re-derive the one-side-empty region"
    blk = blocks[0]
    deleting_is_current = not (blk.current_text or "").strip()
    survivor = (blk.replayed_text if deleting_is_current
                else blk.current_text)
    deleting_file = (case["current"] if deleting_is_current
                     else case["replayed"])
    assert deleting_is_current is False          # replayed deleted
    assert classify_side(case["base"], deleting_file) == "modified"
    # the fork's evidence on this shape: the numbers the census recorded
    fake = _FakeOrch(era={"vote": "replayed", "cur_hits": 0,
                         "rep_hits": 4, "cur_churn": 31,
                         "rep_churn": 464})
    client = _Client(_outcome(HONOR))
    unit, _, _ = _scikit_shape_unit()
    unit = ConflictUnit(
        session_id="s", step_index=1, path=case["conflict_path"],
        language=case["language"], conflict_type="UU",
        unit_id=f"{case['conflict_path']}:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=blk.base_text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=blk.current_text),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=blk.replayed_text),
        original_worktree_text="", marker_span=(0, 0),
        structural_metadata={})
    fake._empty_side_client = client
    Orchestrator._empty_side_decision_fork(
        fake, unit, survivor, deleting_is_current, 0.78,
        blk.base_text, survivor)
    q = _question_of(client)
    state = "\n".join(q.context)
    assert "deleting side: replayed" in state
    assert f"the region's diff3 base is {len(blk.base_text.splitlines())} lines" \
        in state
    (name, payload), = fake.journal.events
    assert payload["deleting_side"] == "replayed"
    assert payload["base_lines"] == len(blk.base_text.splitlines())
    assert payload["survivor_lines"] == len(survivor.splitlines())
