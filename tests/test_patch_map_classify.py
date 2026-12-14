"""P3+P4: the classifier and the facades.

The centerpiece is the design document's own motivating example: an
insertion whose neighbors (init_a(); / init_b();) survive upstream
changes that shifted and surrounded them — the two-sided mapped
interval that stale context cannot express.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from capybase.git_backend import GitBackend
from capybase.patch_map import (
    MappingKind,
    map_patch,
    map_versions,
    parse_patch,
)
from tests.conftest import git


def _commit(repo: Path, msg: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", msg)
    return git(repo, "rev-parse", "HEAD").stdout.strip()


def _document_example(tmp_path: Path) -> tuple[Path, str]:
    """feat edits setup() (inserts enable_tls()); upstream MOVED AROUND
    it (new logging/network lines). The anchors survive; line numbers
    shifted."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "setup.c").write_text(
        "void setup(void) {\n"
        "    init_a();\n"
        "    init_b();\n"
        "}\n")
    _commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "setup.c").write_text(
        "void setup(void) {\n"
        "    init_a();\n"
        "    enable_tls();\n"
        "    init_b();\n"
        "}\n")
    head = _commit(repo, "feat: enable_tls")
    git(repo, "checkout", "-q", "main")
    (repo / "setup.c").write_text(
        "void setup(void) {\n"
        "    initialize_logging();\n"
        "    init_a();\n"
        "\n"
        "    configure_network();\n"
        "    init_b();\n"
        "}\n")
    main_tip = _commit(repo, "upstream: logging + network")
    return repo, head, main_tip


def test_two_sided_anchor_survives_upstream_noise(tmp_path):
    repo, head, main_tip = _document_example(tmp_path)
    g = GitBackend(repo)
    patch = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", main_tip,
        [(grp.old_path, grp.new_path) for grp in patch])
    enriched = map_patch(patch, report, g, f"{head}^", main_tip)
    assert len(enriched.mapped_changes) == 1
    mc = enriched.mapped_changes[0]
    assert mc.mapping_kind is MappingKind.TWO_SIDED_ANCHOR
    assert mc.reject_reason is None
    # the anchors: init_a() and init_b(), both mapped, both unique
    sides = {a.side: a for a in mc.anchors}
    assert sides["before"].source_text == "    init_a();"
    assert sides["after"].source_text == "    init_b();"
    assert sides["before"].target_line == 3
    assert sides["after"].target_line == 6
    assert all(a.duplicate_count == 1 for a in mc.anchors)
    # the mapped interval is exactly the empty span between them
    assert mc.target_span == (type(mc.target_span)(4, 5))


def test_duplicate_anchor_is_ambiguous(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    # P13: a 4-line duplicate run whose CONTEXT lines duplicate too —
    # vouch-proof under dup-block (every twin's adjacent line is another
    # duplicate), so the ambiguity is genuine at any flag state.
    (repo / "f.py").write_text(
        "x = 1\nx = 1\nx = 1\nx = 1\nmiddle\nx = 1\n")
    _commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text(
        "x = 1\nx = 1\nNEW\nx = 1\nx = 1\nmiddle\nx = 1\n")
    head = _commit(repo, "feat: insert NEW between duplicates")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text(
        "x = 1\nx = 1\nx = 1\nx = 1\nmiddle\nx = 1\nEND\n")
    main_tip = _commit(repo, "main: tail change only")
    g = GitBackend(repo)
    patch = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", main_tip,
        [(grp.old_path, grp.new_path) for grp in patch])
    enriched = map_patch(patch, report, g, f"{head}^", main_tip)
    mc = enriched.mapped_changes[0]
    # the NEW line's neighbors are x = 1 lines that repeat in the target
    assert mc.mapping_kind is MappingKind.AMBIGUOUS
    assert mc.reject_reason and "weak anchor" in mc.reject_reason


def test_unmapped_when_both_neighbors_gone(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("keep\nobsolete_a\nobsolete_b\nobsolete_c\n")
    _commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text(
        "keep\nobsolete_a\nINSERT\nobsolete_b\nobsolete_c\n")
    head = _commit(repo, "feat: insert between doomed lines")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("keep\n")
    main_tip = _commit(repo, "main: deleted the obsolete block")
    g = GitBackend(repo)
    patch = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", main_tip,
        [(grp.old_path, grp.new_path) for grp in patch])
    enriched = map_patch(patch, report, g, f"{head}^", main_tip)
    mc = enriched.mapped_changes[0]
    # 'keep' is before/after-adjacent? the insertion sits between
    # obsolete_a and obsolete_b — neither survives in main
    assert mc.mapping_kind is MappingKind.UNMAPPED
    assert mc.reject_reason == "no surviving neighbor maps to the target"


def test_exact_deletion_when_lines_survive(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\ndoomed1\ndoomed2\nb\n")
    _commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nb\n")
    head = _commit(repo, "feat: delete the doomed pair")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("EXTRA\na\ndoomed1\ndoomed2\nb\n")
    main_tip = _commit(repo, "main: extra line above, the doomed pair survives")
    g = GitBackend(repo)
    patch = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", main_tip,
        [(grp.old_path, grp.new_path) for grp in patch])
    enriched = map_patch(patch, report, g, f"{head}^", main_tip)
    mc = enriched.mapped_changes[0]
    assert mc.mapping_kind is MappingKind.EXACT
    # the doomed pair still exists in main at lines 3-4
    assert mc.target_span and (mc.target_span.start, mc.target_span.end) \
        == (3, 4)


def test_end_to_end_s_equals_t_identity(tmp_path):
    """THE baseline invariant, mapping-layer form: when T == S, every
    change's target span equals its source span (deletions/replacements
    land EXACT on the same lines; insertions get the same empty
    positional span)."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\n")
    _commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nB1\nB2\nc\nNEW\n")
    head = _commit(repo, "feat: replace + insert")
    g = GitBackend(repo)
    target = head + "~"  # T == S
    patch = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, target, target,
        [(grp.old_path, grp.new_path) for grp in patch])
    enriched = map_patch(patch, report, g, target, target)
    assert enriched.mapped_changes
    for mc in enriched.mapped_changes:
        assert mc.target_span == mc.source_span
        if mc.operation.value == "replace":
            assert mc.mapping_kind is MappingKind.EXACT
        elif mc.operation.value == "insert" \
                and mc.source_span.start > 3:  # the EOF insertion:
            # its after-side is beyond the file — ONE_SIDED is correct
            assert mc.mapping_kind is MappingKind.ONE_SIDED_ANCHOR
        else:
            assert mc.mapping_kind is MappingKind.TWO_SIDED_ANCHOR


# ---------------------------------------------------------------------------
# P2c (S29-208): block-disambiguated anchors — a byte-duplicated anchor
# line vouched for by its byte-stable adjacent source line. LCS authority
# is never overridden: the disambiguation fires only when the LCS-chosen
# position is itself the vouched one.
# ---------------------------------------------------------------------------


def _dup_anchor_case(monkeypatch, *, flag: str, vouch_dup: bool = False):
    """S: [ctx0, dup, EDIT, ctx1] — the 'before' anchor line 'dup' has a
    byte-twin in T. With vouch_dup, T's twin carries the SAME context
    line too (honestly ambiguous); else only the LCS position extends."""
    from capybase.patch_map.classifier import _anchor_for

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_DUP", flag)
    source_lines = ["ctx0", "dup", "changed-line", "ctx1"]
    if vouch_dup:
        target_lines = ["ctx0", "dup", "ctx0", "dup", "ctx1"]
    else:
        target_lines = ["ctx0", "dup", "other", "dup", "ctx1"]
    pair_map = {1: 1}  # S's 'dup' (0-based 1) -> T[1]; the twin at 3
    ev = _anchor_for("before", 2, pair_map, target_lines,
                     source_lines=source_lines)
    return ev


def test_p2c_dup_anchor_vouched_by_unique_context(monkeypatch):
    ev = _dup_anchor_case(monkeypatch, flag="1")
    assert ev is not None
    assert ev.duplicate_count == 1          # disambiguated by the block
    assert ev.match_kind == "myers_lcs_dup_block"
    assert ev.target_line == 2              # the LCS-chosen twin, unchanged


def test_p2c_genuinely_duplicated_block_stays_ambiguous(monkeypatch):
    ev = _dup_anchor_case(monkeypatch, flag="1", vouch_dup=True)
    assert ev.duplicate_count == 2          # the context is duplicated too
    assert ev.match_kind == "myers_lcs"


def test_p2c_lcs_authority_never_overridden(monkeypatch):
    """The LCS-chosen position does NOT extend (its context differs) —
    even though another candidate would vouch, the anchor stays weak."""
    from capybase.patch_map.classifier import _anchor_for

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_DUP", "1")
    source_lines = ["ctxX", "dup", "changed-line", "ctx1"]
    target_lines = ["ctx0", "dup", "other", "dup", "ctx1"]
    pair_map = {1: 3}  # the LCS chose the OTHER twin (monotone shape)
    ev = _anchor_for("before", 2, pair_map, target_lines,
                     source_lines=source_lines)
    assert ev.duplicate_count == 2
    assert ev.match_kind == "myers_lcs"


def test_p2c_kill_switch_restores_the_window_rule(monkeypatch):
    """P13: dup-block vouching is DEFAULT-ON; the diagnostic kill
    switch (CAPYBASE_PATCH_MAP_DUP=0) restores the plain window rule."""
    ev = _dup_anchor_case(monkeypatch, flag="0")
    assert ev.duplicate_count == 2
    assert ev.match_kind == "myers_lcs"


def test_p2c_default_on_without_env(monkeypatch):
    """P13's promotion pin: with NO environment set, the vouching
    fires — the mapper's intended defaults are what the evaluation
    tests."""
    from capybase.patch_map.classifier import _anchor_for

    monkeypatch.delenv("CAPYBASE_PATCH_MAP_DUP", raising=False)
    ev = _anchor_for(
        "before", 2, {1: 1},
        ["ctx0", "dup", "other", "dup", "ctx1"],
        source_lines=["ctx0", "dup", "changed-line", "ctx1"])
    assert ev.duplicate_count == 1
    assert ev.match_kind == "myers_lcs_dup_block"


def test_p2c_run_of_identical_lines_vouches_as_a_block(monkeypatch):
    """The vouching line EQUALS the anchor (a run of duplicates): the
    (line, context) pair degenerates to a 2-line block match — still
    position evidence, still LCS-anchored, still unique in-window."""
    from capybase.patch_map.classifier import _anchor_for

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_DUP", "1")
    source_lines = ["dup", "dup", "changed"]
    target_lines = ["dup", "dup", "other", "dup"]
    # S's anchor = line 2 (the second 'dup'); the LCS sits it on T[1]
    ev = _anchor_for("before", 2, {1: 1}, target_lines,
                     source_lines=source_lines)
    assert ev is not None and ev.target_line == 2
    assert ev.duplicate_count == 1
    assert ev.match_kind == "myers_lcs_dup_block"


def test_p2c_ws_kind_wins_over_dup_block(monkeypatch):
    """Both evidence kinds on one anchor: the ws refill LOCATED it, so
    the location kind stays; the disambiguation still lands (duplicates
    2 -> 1). Evidence composes by precedence, never collides."""
    from capybase.patch_map.classifier import _anchor_for

    monkeypatch.setenv("CAPYBASE_PATCH_MAP_DUP", "1")
    source_lines = ["ctx0", "dup", "changed-line", "ctx1"]
    target_lines = ["ctx0", "dup", "other", "dup", "ctx1"]
    ev = _anchor_for("before", 2, {1: 1}, target_lines,
                     ws_pairs=frozenset({(1, 1)}),
                     source_lines=source_lines)
    assert ev.duplicate_count == 1
    assert ev.match_kind == "myers_lcs_ws"


def test_rr16_25_mode_change_headers_parse():
    """RR16-25: the header skip tuple carried 'old mode ' but not
    'new mode ' — a chmod +x commit's 'new mode 100755' fell through
    every check to the ValueError (probe pre-fix: 'unexpected diff
    line'), crashing patch parsing and the whole rebase step on ANY
    permission-change commit."""
    from capybase.patch_map.parser import parse_patch

    # mode-only commit parses, no changes
    r = parse_patch("diff --git a/scripts/deploy.sh b/scripts/deploy.sh\n"
                    "old mode 100644\nnew mode 100755\n")
    assert len(r) == 1
    assert r[0].old_path == "scripts/deploy.sh"
    assert r[0].new_path == "scripts/deploy.sh"
    assert not r[0].created and not r[0].deleted
    assert r[0].changes == ()

    # mode change + content change together
    r2 = parse_patch(
        "diff --git a/s.sh b/s.sh\nold mode 100644\nnew mode 100755\n"
        "index 111..222 100644\n--- a/s.sh\n+++ b/s.sh\n"
        "@@ -1 +1 @@\n-old\n+new\n")
    assert len(r2[0].changes) == 1


def test_rr18_47_bare_empty_context_still_counts():
    """RR18-47 (fails pre-fix): parse_patch's context arm accepted
    a bare empty line (unprefixed blank context) but skipped the
    coordinate counters under `if line:` — every bare-blank
    context line froze src_line/tgt_line and drifted all later
    spans one line per blank (probe pre-fix: the same hunk parsed
    Span(13,13) with git's prefixed ' ' blank and Span(12,12)
    with the bare '')."""
    from capybase.patch_map.parser import parse_patch
    from capybase.patch_map.types import Span
    head = ("diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n"
            "@@ -10,5 +10,5 @@\n def foo():\n     pass\n")
    tail = "-def bar():\n+def bar_v2():\n     return 2\n"
    prefixed = [(c.op.value, c.source_span, c.target_span)
                for g in parse_patch(head + " \n" + tail)
                for c in g.changes]
    bare = [(c.op.value, c.source_span, c.target_span)
            for g in parse_patch(head + "\n" + tail)
            for c in g.changes]
    assert prefixed == bare == [
        ("replace", Span(start=13, end=13), Span(start=13, end=13))]


def test_rr19_24_weak_before_strong_after_is_ambiguous_not_misanchored(
        tmp_path):
    """RR19-24 BOTH LEGS REJECTED (guard-reachability proof, live through
    the real pipeline): leg 1 claimed the one-sided-anchor branch picks
    the WEAK before-anchor when b_map holds while after is strong — but
    that mixed state never REACHES the elif: the earlier two-sided branch
    (b_map and a_map) intercepts every both-mapped state (rendering the
    weak/strong mix AMBIGUOUS by design), and the elif's reachable states
    are exactly (b_map, strong-before, no-after-map) or (a_map,
    strong-after, no-before-map) — in both, 'before if b_map else after'
    selects the STRONG side. The blueprint is a no-op on every reachable
    state. Leg 2 (line-1 changes 'drop boundary evidence') names evidence
    that does not exist: the one boundary anchor the classifier mints
    carries target_line=1 by construction and cannot flip any mapping
    kind; the designed boundary case is the empty-source INSERT branch.
    This witness pins the mixed
    state's actual outcome: AMBIGUOUS with the weak-anchor reason — never
    a one-sided anchor at a duplicate site."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    # vouch-proof duplicate run (context lines duplicate too), then a
    # unique 'middle' — the insertion's before neighbor is weak, its
    # after neighbor strong, BOTH mapped in T
    (repo / "f.py").write_text(
        "x = 1\nx = 1\nx = 1\nmiddle\ndef unique():\n")
    _commit(repo, "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text(
        "x = 1\nx = 1\nx = 1\nINSERTED\nmiddle\ndef unique():\n")
    head = _commit(repo, "feat: insert after the duplicate run")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text(
        "x = 1\nx = 1\nx = 1\nmiddle\ndef unique():\n# tail\n")
    main_tip = _commit(repo, "main: tail append (T keeps the region)")
    g = GitBackend(repo)
    patch = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", main_tip,
        [(grp.old_path, grp.new_path) for grp in patch])
    enriched = map_patch(patch, report, g, f"{head}^", main_tip)
    mc = enriched.mapped_changes[0]
    assert mc.mapping_kind is MappingKind.AMBIGUOUS, (
        "the both-mapped weak/strong mix belongs to the two-sided "
        "branch, not the one-sided elif")
    assert mc.reject_reason and "weak anchor" in mc.reject_reason
    assert mc.target_span is None, (
        "no anchor is placed at a duplicate site for this state")
