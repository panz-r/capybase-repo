"""M13-8 (S30-59): ROUTING FEATURES WITH EXPLICIT PHASE NAMING —
the registration's laws pinned: every feature carries phase +
provenance; the pre-candidate extractor's signature carries NO
candidate artifact (a candidate-relative value is unrepresentable
in that phase); topic_dependency's value is the TRICHOTOMY STRING
(UNKNOWN is its own value, never a midpoint; the series end reads
NO_LATER_COMMIT — known absence, not unknown); lineage_strength
rides the store's proofs; the post-candidate features are
candidate-relative for LATER decisions; and require_phase() is the
mis-pair guard — a feature from another phase refuses loudly."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.lookahead import LookaheadEvidence
from capybase.continuity import downstream_continuity
from capybase.routing_features import (
    NO_LATER_COMMIT,
    POST_CANDIDATE,
    PRE_CANDIDATE,
    PhaseViolation,
    post_candidate_features,
    pre_candidate_features,
    require_phase,
)
from capybase.series_plan import (
    LineageStore,
    build_downstream_map,
    build_series_plan,
    symbol_region,
)


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _stack(tmp_path, with_unknown=False):
    """seed -> C1 (a.py: foo) -> C2 (a.py: edit foo) -> [C3 the
    typechange when with_unknown]; returns (repo, plan)."""
    import os
    repo = Path(tempfile.mkdtemp(prefix="m13-rf-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "a.py").write_text("def foo():\n    return 1\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C1 add foo")
    (repo / "a.py").write_text("def foo():\n    return 2\n")
    (repo / "b.txt").write_text("hello\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C2 edit foo")
    if with_unknown:
        (repo / "b.txt").unlink()
        os.symlink("hello", repo / "b.txt")
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C3 typechange")
    plan = build_series_plan(repo, base, "HEAD")
    # RR20-20: the typechange parses as a modification now; the
    # UNKNOWN-extraction state is manufactured on the facts (the LAW
    # under test is the sensitivity gap's own feature).
    from capybase.series_plan import UNKNOWN as _U
    for c in plan.commits:
        if c.subject.endswith("typechange"):
            c.extraction = _U
    return repo, plan


def test_every_feature_carries_phase_and_provenance(tmp_path):
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 0)
    cont = downstream_continuity(dmap)
    feats = (pre_candidate_features(plan, dmap, 0)
             + post_candidate_features(cont))
    assert feats
    for f in feats:
        assert f.phase in (PRE_CANDIDATE, POST_CANDIDATE)
        assert f.provenance.strip()


def test_pre_candidate_features_are_original_series_only(tmp_path):
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 0)
    feats = pre_candidate_features(plan, dmap, 0)
    by_name = {f.name: f for f in feats}
    # the region/entity counts ride the map (file a.py + symbol foo
    # both sensitive via C2's edit)
    assert by_name["later_commit_touches_topic_region"].value >= 2
    assert by_name["later_commit_touches_topic_entity"].value == 1
    assert by_name["topic_dependency"].value == "DEPENDENT"
    # the provenance names ONLY original-series artifacts
    for f in feats:
        assert "candidate" not in f.provenance
        assert f.phase == PRE_CANDIDATE
    # the mis-pair guard accepts a clean pre-candidate set
    assert require_phase(feats, PRE_CANDIDATE) is feats


def test_the_trichotomy_never_flattens_and_the_end_reads_known_absence(
        tmp_path):
    repo, plan = _stack(tmp_path, with_unknown=True)
    # position 0's next (C2) is a clean extraction: DEPENDENT
    dmap0 = build_downstream_map(plan, 0)
    assert {f.name: f.value for f in pre_candidate_features(
        plan, dmap0, 0)}["topic_dependency"] == "DEPENDENT"
    # the LAST position has no next commit: NO_LATER_COMMIT (known
    # absence — deliberately not None)
    dmap_last = build_downstream_map(plan, len(plan.commits) - 1)
    last = {f.name: f.value for f in pre_candidate_features(
        plan, dmap_last, len(plan.commits) - 1)}
    assert last["topic_dependency"] == NO_LATER_COMMIT


def test_lineage_strength_rides_the_proofs(tmp_path):
    def finder(texts):
        def f(file, entity):
            t = texts.get(file, "")
            i = t.find(f"def {entity}(")
            if i < 0:
                return None
            import hashlib
            body = t[i:]
            return (i, i + len(body)), hashlib.sha256(
                body.encode()).hexdigest()[:16]
        return f

    t1 = {"a.py": "def foo():\n    return 1\n\n\n"
                  "def bar():\n    return 3\n"}
    t2 = {"a.py": "def foo():\n    return 1\n\n\n"
                  "def bar():\n    return 4\n"}   # bar's body moved
    store = LineageStore()
    ent1 = store.record("a.py", "foo", "sha-C1",
                        finder(t1)("a.py", "foo")[1])
    ent2 = store.record("a.py", "bar", "sha-C1",
                        finder(t1)("a.py", "bar")[1])
    store.prove(ent1, "oid1", finder(t1))     # proven at oid1
    store.prove(ent2, "oid1", finder(t1))     # proven at oid1
    # re-prove ent2 against a tree where bar's fingerprint differs:
    # the failed re-proof VOIDS the anchor -> candidate, never
    # stale-authoritative
    store.prove(ent2, "oid2", finder(t2))
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 0)
    feats = pre_candidate_features(plan, dmap, 0,
                                   lineage=store, tree_oid="oid1")
    by_name = {f.name: f for f in feats}
    assert "lineage_strength" in by_name
    assert by_name["lineage_strength"].value == 0.5
    # an empty store reads the UNDECIDABLE sentinel (RR29-89: the
    # vector stays fixed-width; never a fake 0.0)
    empty = LineageStore()
    feats = {f.name: f for f in pre_candidate_features(
        plan, dmap, 0, lineage=empty, tree_oid="oid1")}
    assert feats["lineage_strength"].value is None


def test_post_candidate_features_are_candidate_relative(tmp_path):
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 0)
    cont = downstream_continuity(
        dmap, [LookaheadEvidence(classification="CLEAN", commit="x" * 40)])
    feats = {f.name: f for f in post_candidate_features(
        cont, [LookaheadEvidence(classification="CLEAN",
                                 commit="x" * 40)])}
    assert feats["next_commit_clean_under_candidate"].value is True
    assert all(f.phase == POST_CANDIDATE
               for f in feats.values())
    for first, want in (("CONFLICT", False),
                        ("AMBIGUOUS", None)):
        e = [LookaheadEvidence(classification=first, commit="y" * 40)]
        v = {f.name: f.value
             for f in post_candidate_features(cont, e)}
        assert v["next_commit_clean_under_candidate"] is want, first


def test_the_mis_pair_guard_refuses_loudly(tmp_path):
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 0)
    pre = pre_candidate_features(plan, dmap, 0)
    post = post_candidate_features(downstream_continuity(dmap))
    try:
        require_phase(pre + post, PRE_CANDIDATE)
    except PhaseViolation as e:
        assert "post_candidate" in str(e)
    else:
        raise AssertionError("the mixed set was accepted")
    assert require_phase(post, POST_CANDIDATE) is post


def test_a_mismatched_map_position_is_refused(tmp_path):
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 1)
    try:
        pre_candidate_features(plan, dmap, 0)
    except ValueError:
        return
    raise AssertionError("mismatched position accepted")


def test_the_sensitivity_gap_is_its_own_feature(tmp_path):
    """The S30-58b class, one layer up: sensitivity-UNKNOWN regions
    never silently vanish from the feature vector — the gap is its
    own feature, and the touch count's provenance marks itself a
    LOWER BOUND when gaps exist."""
    repo, plan = _stack(tmp_path, with_unknown=True)
    # position 0 doesn't show the gap (b.txt isn't an obligation
    # yet); position 1 holds it with only the extraction-UNKNOWN
    # typechange remaining — its sensitivity reads UNKNOWN
    dmap = build_downstream_map(plan, 1)
    feats = {f.name: f for f in pre_candidate_features(plan, dmap, 1)}
    assert feats["region_sensitivity_unknown_count"].value >= 1
    assert "LOWER BOUND" in feats[
        "later_commit_touches_topic_region"].provenance
    # the clean series reads zero gaps and no lower-bound mark
    repo2, plan2 = _stack(tmp_path)
    dmap2 = build_downstream_map(plan2, 0)
    feats2 = {f.name: f
              for f in pre_candidate_features(plan2, dmap2, 0)}
    assert feats2["region_sensitivity_unknown_count"].value == 0
    assert "LOWER BOUND" not in feats2[
        "later_commit_touches_topic_region"].provenance


def test_no_tree_anchor_means_no_lineage_strength(tmp_path):
    """A missing tree_oid is UNDECIDABLE, not zero: every proven
    entry reads STALE against the empty anchor, and the feature
    would emit a confident fake 0.0 — the falsy-trap law. Absent,
    like the empty store."""
    def finder(texts):
        def f(file, entity):
            t = texts.get(file, "")
            i = t.find(f"def {entity}(")
            if i < 0:
                return None
            import hashlib
            body = t[i:]
            return (i, i + len(body)), hashlib.sha256(
                body.encode()).hexdigest()[:16]
        return f

    t1 = {"a.py": "def foo():\n    return 1\n"}
    store = LineageStore()
    ent = store.record("a.py", "foo", "sha-C1",
                       finder(t1)("a.py", "foo")[1])
    store.prove(ent, "oid1", finder(t1))     # AUTHORITATIVE at oid1
    repo, plan = _stack(tmp_path)
    dmap = build_downstream_map(plan, 0)
    # RR29-89 calibrated: the feature always EMITS (the pre-candidate
    # vector is fixed-width, the module's own RR23-33 law) — with
    # value None, the documented UNDECIDABLE encoding. The falsy-trap
    # law survives in the VALUE (never a fake 0.0); the ABSENCE was
    # the ragged-vector defect.
    feats = {f.name: f for f in pre_candidate_features(
        plan, dmap, 0, lineage=store, tree_oid="")}
    assert feats["lineage_strength"].value is None


def test_rr23_33_the_post_candidate_vocabulary_is_fixed():
    """RR23-33 (fails pre-fix): post_candidate_features dropped
    next_commit_clean_under_candidate entirely when lookahead was
    empty/None (the series tail, or lookahead disabled) — terminal
    commits emitted a 2-feature vector where intermediate emit 3,
    and any batched consumer (the offline learner, the routing
    table) met a ragged column set. The feature space is FIXED per
    phase: the tail emits the NO_LATER_COMMIT sentinel — the
    topic_dependency series-end law (known absence, not unknown;
    None already means UNDECIDABLE via the AMBIGUOUS/BUDGET leg)."""
    from types import SimpleNamespace as NS

    from unittest.mock import MagicMock

    from capybase.routing_features import NO_LATER_COMMIT

    cont = MagicMock()
    cont.rung_value.return_value = 5
    cont.unknown = []
    # the victim: empty and None lookahead both emit the feature
    for la in ([], None):
        feats = {f.name: f for f in post_candidate_features(
            cont, lookahead=la)}
        assert "next_commit_clean_under_candidate" in feats  # pre: absent
        assert feats["next_commit_clean_under_candidate"].value \
            is NO_LATER_COMMIT
        assert feats["next_commit_clean_under_candidate"].provenance \
            == "series_plan:series_end"
    # controls: the three lookahead verdicts are unchanged
    for cls, want in (("CLEAN", True), ("ALREADY_SATISFIED", True),
                      ("CONFLICT", False), ("AMBIGUOUS", None)):
        feats = {f.name: f for f in post_candidate_features(
            cont, lookahead=[NS(classification=cls,
                                commit="a1b2c3d4")])}
        v = feats["next_commit_clean_under_candidate"].value
        assert v is want, (cls, v)
