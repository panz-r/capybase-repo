"""RR58-41 + RR58-43 + RR58-44 — REPORT-47's carried endgame
(Phase D): the three REPORT-46 findings no wave ever landed (this
campaign's verification confirmed the seats diseased at HEAD — the
RR58 scoreboard's "44/44" was wrong; REPORT-47 §10.1's accounting
stands, and this file is the correction's code).

RR58-41 (merge_intent): classify_deletion_stability counted the
block's absence BEFORE its first presence as a deletion — a
mid-window introduction deliberately deleted classified transient,
blinding the resurrection guard to a real resurrection.

RR58-43 (composition_guard): intent_contradiction_due exempted
model candidates by the BARE model-id test while its sibling used
RR40-09's shared provenance law — the consult could fire on a
model-produced merge and a confident take_rewrite REPLACE it (the
production-active MEDIUM under the zero-flags graduation).

RR58-44 (subsumption_evidence): gather_winner_tree decoded its
added-paths listing with replace — a non-UTF-8 path minted U+FFFD,
the cat-file could not resolve it, and the file silently dropped
from the winner tree (moved/adopted evidence under-firing).
"""
from types import SimpleNamespace as NS

import capybase.subsumption_evidence as se_mod
from capybase.composition_guard import intent_contradiction_due
from capybase.merge_intent import classify_deletion_stability


BLOCK = ["def dead_helper():", "    return 1"]
OTHER = ["def alive():", "    return 2"]


def test_rr58_41_leading_absence_is_not_a_deletion():
    """THE REPORT'S PROBE: [absent, present, absent] — the branch
    introduced the block mid-window and deliberately deleted it. The
    parent counted the LEADING absence as a deletion event,
    classified transient (the resurrection guard skipped the flag on
    a real resurrection); the taxonomy's answer is stable (it never
    reappeared)."""
    seq = ["\n".join(OTHER) + "\n",
           "\n".join(OTHER) + "\n" + "\n".join(BLOCK) + "\n",
           "\n".join(OTHER) + "\n"]
    assert classify_deletion_stability(BLOCK, seq) == "stable"


def test_rr58_41_the_controls_are_unchanged():
    """The stable control (present at base, deleted, never re-added)
    and the TRUE transient (present, absent, present again) keep
    their classes — the fix only re-arms the walk after first
    presence."""
    other = "\n".join(OTHER) + "\n"
    with_block = other + "\n".join(BLOCK) + "\n"
    # present at base -> deleted: stable (the deliberate deletion)
    assert classify_deletion_stability(BLOCK, [with_block, other]) \
        == "stable"
    # present -> absent -> present again: transient (re-introduced)
    assert classify_deletion_stability(
        BLOCK, [with_block, other, with_block]) == "transient"
    # present at tip: transient (the early return above the walk)
    assert classify_deletion_stability(
        BLOCK, [other, with_block]) == "transient"


def _era_fixture():
    """The duckdb-0143 firing shape: era vote names the LOW-churn
    side while the HIGH side's churn dominates a union-poor buffer
    (the base is the marker file — union presence parses its
    hunks; the buffer keeps neither side's lines)."""
    base_text = (
        "pre();\n<<<<<<< H\n"
        + "".join(f"cur_line_{i}();\n" for i in range(6))
        + "=======\n"
        + "".join(f"rep_line_{i}();\n" for i in range(6))
        + ">>>>>>> b\npost();\n")
    unit = NS(original_worktree_text=base_text)
    # union-poor: the buffer keeps none of either side's lines
    buffer = "unrelated_take();\n"
    era = {"vote": "replayed", "cur_churn": 993.0, "rep_churn": 183.0}
    return unit, buffer, era


def test_rr58_43_the_provenance_law_exempts_model_merges():
    """THE REPORT'S PROBE: a model-produced candidate
    (model_name='micro_patch_repair', provenance=
    'llm_whole_file_region') on the contradiction shape — the parent
    FIRED facts (the bare id test cannot see mechanism model_names);
    the shared law exempts (the model seat was already consulted —
    the exemption's own stated premise)."""
    unit, buffer, era = _era_fixture()
    accepted = [(unit, NS(model_name="micro_patch_repair",
                          provenance="llm_whole_file_region"))]
    assert intent_contradiction_due(accepted, buffer, era, "m") is None


def test_rr58_43_the_id_test_and_firing_shape_are_unchanged():
    """The bare id control still exempts; a NON-model candidate on
    the same shape still fires (the consult's designed class)."""
    unit, buffer, era = _era_fixture()
    # control: the configured model id exempts
    by_id = [(unit, NS(model_name="m", provenance="deterministic"))]
    assert intent_contradiction_due(by_id, buffer, era, "m") is None
    # the firing shape: a non-model candidate, union-poor take,
    # era vote on the LOW side, HIGH churn dominant
    plain = [(unit, NS(model_name="other", provenance="deterministic"))]
    facts = intent_contradiction_due(plain, buffer, era, "m")
    assert facts is not None
    assert facts["high_side"] == "current"
    assert facts["low_side"] == "replayed"
    assert facts["union_share"] < 0.5


def test_rr58_44_latin1_added_path_survives_the_listing(monkeypatch):
    """THE RR58-02 PROBE'S TWIN: a winner-added path carrying one
    Latin-1 byte (0xE9) — with replace the path minted U+FFFD and the
    cat-file could not resolve it (the file dropped from the tree);
    with the roster's path law the listing decodes as a carrier and
    the blob resolves (the moved/adopted evidence sees the file)."""
    raw_path = "caf\xe9_helper.h"
    carrier_path = raw_path.encode("latin-1").decode("utf-8",
                                                     "surrogateescape")
    blob = b"int helper(void);\n"

    def _fake_git(repo, *args):
        if args[:2] == ("diff", "--name-only"):
            return NS(returncode=0,
                      stdout=raw_path.encode("latin-1") + b"\0")
        assert args[:2] == ("cat-file", "blob"), args
        # the live failure mode: only the EXACT byte path resolves
        if args[2] == f"HEAD:{carrier_path}":
            return NS(returncode=0, stdout=blob)
        return NS(returncode=128, stdout=b"")

    monkeypatch.setattr(se_mod, "_git", _fake_git)
    tree = se_mod.gather_winner_tree(
        "/r", "src/main.c", "c", "current", "int main(void);\n")
    assert carrier_path in tree, "the latin-1 added path survives"
    assert tree[carrier_path] == blob.decode("utf-8", "surrogateescape")
