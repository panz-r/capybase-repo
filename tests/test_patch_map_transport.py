"""P9: the pure transport planner and materializer — the six proof
obligations over real parsed shapes, no Git mutation.

The harness mirrors the production flow: build the repo, take Δ from
commit_patch, map through the facades, plan, materialize — then assert
the properties.
"""

from __future__ import annotations

from pathlib import Path

from capybase.git_backend import GitBackend
from capybase.patch_map import (
    MappingKind,
    map_patch,
    map_versions,
    parse_patch,
)
from capybase.patch_map.transport import (
    TransportVerdict,
    materialize,
    plan_transport,
)
from tests.conftest import git


class _Flow:
    """The production pipeline over one repo, captured for planning."""

    def __init__(self, repo: Path):
        self.repo = repo
        self.g = GitBackend(repo)
        # THE commit being transported is the FEAT tip (S') — _build
        # leaves the repo checked out on main, whose own diff is NOT
        # the patch under test
        self.head = git(repo, "rev-parse", "feat").stdout.strip()
        self.parent = f"{self.head}^"
        self.groups = parse_patch(self.g.commit_patch(self.head))
        self.target_tree = git(repo, "rev-parse",
                               "HEAD^{tree}").stdout.strip()

    def plan_against(self, tree: str):
        target_texts = {
            path: (self.g.read_blob(tree, path) or b"").decode(
                "utf-8", errors="replace")
            for grp in self.groups
            for path in ((grp.old_path,) if grp.old_path else ())
            + ((grp.new_path,) if grp.new_path else ())
        }
        for grp in self.groups:
            if grp.new_path and grp.new_path not in target_texts:
                target_texts[grp.new_path] = ""
        mapped = {
            grp.old_path or grp.new_path or "":
            (lambda rep: [
                mc for mc in rep.mapped_changes
                if mc.source_path == (grp.old_path or grp.new_path or "")
            ])(map_versions(
                self.g, self.parent, tree,
                [(grp.old_path, grp.new_path) for grp in self.groups]))
            for grp in self.groups
        }
        # map the whole report ONCE (not per group) for consistency
        report = map_versions(
            self.g, self.parent, tree,
            [(grp.old_path, grp.new_path) for grp in self.groups])
        enriched = map_patch(self.groups, report, self.g,
                             self.parent, tree)
        by_path: dict[str, list] = {}
        for mc in enriched.mapped_changes:
            by_path.setdefault(mc.source_path, []).append(mc)
        plan = plan_transport(self.groups, by_path, target_texts,
                              commit=self.head, target=tree)
        return plan, target_texts, by_path


def _build(tmp_path: Path, name: str, base: str, feat: str,
           main: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text(base)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text(feat)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S' (feat)")
    git(repo, "checkout", "-q", "main")
    if main != base:
        (repo / "f.py").write_text(main)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "T (main)")
    return repo


def test_plan_and_materialize_stale_context_apply(tmp_path):
    """The draft's APPLY bucket: stale surrounding context, unchanged
    preimage — the transport applies and the result is feat's intent."""
    repo = _build(tmp_path, "apply",
                  "header\nvalue = 0\nfooter\n",
                  "header\nvalue = 111\nfooter\n",
                  "license\nheader\nvalue = 0\nfooter\ntrailer\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    results = materialize(plan, ttexts,
                          {"f.py": (flow.g.read_blob(
                              target_tree, "f.py") or b"")})
    assert results is not None
    # the transported value landed; the target's additions preserved
    assert "value = 111" in results["f.py"]
    assert "license" in results["f.py"] and "trailer" in results["f.py"]
    assert "value = 0" not in results["f.py"]


def test_value_conflict_whole_commit_falls_back(tmp_path):
    """The canonical BLOCK: the same-line differing replacement makes
    the WHOLE commit INELIGIBLE — nothing transported, fall through."""
    repo = _build(tmp_path, "blocked",
                  "header\nvalue = 0\nfooter\n",
                  "header\nvalue = 111\nfooter\n",
                  "header\nvalue = 222\nfooter\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, _, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT
    assert plan.reject_reason is not None
    assert materialize(plan, {}, {}) is None


def test_satisfied_upstreamed_edit(tmp_path):
    """The draft's SATISFIED bucket: the edit was independently
    upstreamed — the target already holds the postimage."""
    repo = _build(tmp_path, "satisfied",
                  "header\nvalue = 0\nfooter\n",
                  "header\nvalue = 111\nfooter\n",
                  "header\nvalue = 111\nfooter\nextra\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    results = materialize(plan, ttexts,
                          {"f.py": (flow.g.read_blob(
                              target_tree, "f.py") or b"")})
    # fully SATISFIED: NOTHING to write — the target already holds the
    # postimage, so the result dict is empty by contract
    assert results == {}


def test_identity_property_whole_text(tmp_path):
    """IDENTITY: T == S => the materialized result is exactly S'."""
    # an interior replace only: the EOF-insertion shape FALLS THROUGH
    # by design (one-sided) and must not be part of the identity claim
    repo = _build(tmp_path, "identity",
                  "a\nb\nc\n",
                  "a\nB1\nB2\nc\n",
                  "a\nb\nc\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    results = materialize(plan, ttexts,
                          {"f.py": (flow.g.read_blob(
                              target_tree, "f.py") or b"")})
    assert results is not None
    assert results["f.py"] == "a\nB1\nB2\nc\n"


def test_idempotence_property(tmp_path):
    """IDEMPOTENCE: transporting the same patch against the RESULT
    reads all-SATISFIED and leaves the bytes unchanged."""
    repo = _build(tmp_path, "idem",
                  "header\nvalue = 0\nfooter\n",
                  "header\nvalue = 111\nfooter\n",
                  "license\nheader\nvalue = 0\nfooter\ntrailer\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(target_tree)
    results = materialize(plan, ttexts,
                          {"f.py": (flow.g.read_blob(
                              target_tree, "f.py") or b"")})
    assert results is not None
    first = results["f.py"]
    # re-plan the SAME delta against the RESULT
    (repo / "f.py").write_text(first)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "transported")
    flow2 = _Flow(repo)
    result_tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    plan2, ttexts2, _ = flow2.plan_against(result_tree)
    assert plan2.verdict is TransportVerdict.TRANSPORTABLE
    assert all(ch.eligibility.kind.value == "satisfied"
               for fp in plan2.files for ch in fp.changes)
    results2 = materialize(plan2, ttexts2,
                           {"f.py": (flow2.g.read_blob(
                               result_tree, "f.py") or b"")})
    assert results2 is not None
    assert results2.get("f.py", first) == first  # bytes unchanged


def test_identity_property_tree_level(tmp_path):
    """TREE-LEVEL identity (the draft's fifth property, explicitly
    'at tree level, not just per-file'): T == S for EVERY file of the
    commit -> the materialized whole tree IS the original commit's
    tree. Assembled through git plumbing and compared by oid — the
    per-file pins above could not catch a dropped or re-diffed file."""
    repo = tmp_path / "identity-tree"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\nc\n")
    (repo / "g.py").write_text("x\ny\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("a\nB1\nB2\nc\n")
    (repo / "g.py").write_text("x\nY1\ny\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S' (feat)")
    feat_tree = git(repo, "rev-parse", "feat^{tree}").stdout.strip()
    # main never moved: T == S for both files of the commit
    git(repo, "checkout", "-q", "main")

    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    results = materialize(
        plan, ttexts,
        {"f.py": flow.g.read_blob(target_tree, "f.py") or b"",
         "g.py": flow.g.read_blob(target_tree, "g.py") or b""})
    assert results is not None
    # assemble the materialized WHOLE tree and compare oids: any file
    # dropped, re-diffed, or byte-drifted breaks the equality
    entries = []
    for path in ("f.py", "g.py"):
        (repo / path).write_text(results[path])
        oid = git(repo, "hash-object", "-w", path).stdout.strip()
        entries.append(f"100644 blob {oid}\t{path}")
    tree = git(repo, "mktree",
               input_text="\n".join(entries) + "\n").stdout.strip()
    assert tree == feat_tree


def test_target_preservation_property(tmp_path):
    """PRESERVATION: bytes outside the transported regions are
    byte-identical to the target — verified by inverse reconstruction."""
    repo = _build(tmp_path, "preserve",
                  "a\nb\nc\nd\ne\n",
                  "a\nb\nX\nd\ne\n",
                  "TOP\ntop2\na\nb\nc\nd\ne\nBOTTOM\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    results = materialize(plan, ttexts,
                          {"f.py": (flow.g.read_blob(
                              target_tree, "f.py") or b"")})
    assert results is not None
    out_lines = results["f.py"].splitlines()
    t_lines = ttexts["f.py"].splitlines()
    # preservation, inverse-reconstructed: the result minus the
    # POSTIMAGE equals the target minus the PREIMAGE (order kept)
    out_filtered = [l for l in out_lines if l != "X"]
    t_filtered = [l for l in t_lines if l != "c"]
    assert out_filtered == t_filtered


def test_determinism_property(tmp_path):
    """DETERMINISM: same trees + commit => byte-identical plans."""
    repo = _build(tmp_path, "det",
                  "a\nb\nc\n",
                  "a\nX\nc\n",
                  "top\na\nb\nc\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan1, _, _ = flow.plan_against(target_tree)
    plan2, _, _ = flow.plan_against(target_tree)
    assert plan1 == plan2


def test_collision_two_applies_same_slot(tmp_path):
    """Two APPLY operations at one insertion boundary -> the whole
    commit falls back (ordering semantics deferred)."""
    from capybase.patch_map.transport import _check_collisions
    from capybase.patch_map.types import Span
    e = _check_collisions([("f.py", Span(3, 2)), ("f.py", Span(3, 2))])
    assert e is not None and e.reason.value == "target_spans_overlap"
    # distinct boundaries do not collide
    assert _check_collisions([("f.py", Span(3, 2)),
                              ("f.py", Span(5, 4))]) is None


def test_rr_n33_boundary_insertions_permitted():
    """RR-N-33: the closed boundary tests (plo <= point <= phi)
    blocked the UNAMBIGUOUS boundary insertions — an empty span
    (3,2) immediately before a region (3,6) has point 2 == plo, and
    a post-block insertion (7,6) has point 6 == phi; partial.py's
    own law allows both (only a < k <= b collides). The checks are
    strict-interior now; the interior insertion stays blocked."""
    from capybase.patch_map.transport import _check_collisions
    from capybase.patch_map.types import Span
    # pre-block insertion before the region — permitted (pre-fix BLOCKED)
    assert _check_collisions([("f.py", Span(3, 2)),
                              ("f.py", Span(3, 6))]) is None
    # post-block insertion after the region — permitted (pre-fix BLOCKED)
    assert _check_collisions([("f.py", Span(3, 6)),
                              ("f.py", Span(7, 6))]) is None
    # order-independence: the same pairs reversed
    assert _check_collisions([("f.py", Span(3, 6)),
                              ("f.py", Span(3, 2))]) is None
    assert _check_collisions([("f.py", Span(7, 6)),
                              ("f.py", Span(3, 6))]) is None
    # a STRICTLY INTERIOR insertion (before line 5, inside 3..6) collides
    e = _check_collisions([("f.py", Span(3, 6)),
                           ("f.py", Span(5, 4))])
    assert e is not None and e.reason.value == "target_spans_overlap"


def test_the_collision_check_reads_its_bounds_through_the_clamped_helper():
    """span_bounds' law is that every seat which reads a change's target
    region reads it through the helper. The collision check sat between
    the two seats that law was written for and wrote the arithmetic by
    hand; it slices no file, so the clamp never mattered there, and the
    law's claim was false. It reads through the helper now, and a span
    hand-built at 0 is clamped there too."""
    import inspect

    from capybase.patch_map import transport
    from capybase.patch_map.transport import _check_collisions
    from capybase.patch_map.types import Span

    src = inspect.getsource(transport)
    assert "span.start - 1" not in src
    # read once, above the branch: the point is the region's lower bound
    assert src.count("span_bounds(span.start, span.end)") == 1
    # a hand-built start-0 point: at the file's first boundary, where a
    # duplicate collides and the region's own edge does not
    assert _check_collisions([("f.py", Span(0, -1)),
                              ("f.py", Span(0, -1))]) is not None
    assert _check_collisions([("f.py", Span(0, -1)),
                              ("f.py", Span(1, 4))]) is None


def test_rr_n33_pre_block_insertion_orders_before_replacement():
    """RR-N-33's coupled legs in one materialize run: a replacement
    (3,5) plus a pre-block insertion (3,2) — pre-fix the collision
    check declined the pair (materialize -> None); with the boundary
    law fixed, the (start, end) sort puts the EMPTY span first (the
    pre-block insertion lands before the replaced block; a
    start-only sort left the pair in input order and a
    replacement-first walk would slice empty — silent corruption)."""
    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.transport import (
        FilePlan, PlannedChange, TransportPlan, TransportVerdict,
        materialize)
    from capybase.patch_map.types import ChangeOp, Span

    target = "\n".join(f"l{i}" for i in range(1, 9)) + "\n"
    apply_e = Eligibility(EligibilityKind.APPLY,
                          EligibilityReason.TARGET_MATCHES_PREIMAGE)
    # the REPLACEMENT first in the list — the input order the old
    # start-only sort would have preserved
    changes = (
        PlannedChange(
            change_id="c1", source_path="f.py", target_span=Span(3, 5),
            operation=ChangeOp.REPLACE, eligibility=apply_e,
            preimage=("l3", "l4", "l5"), postimage=("R",),
            preimage_hash="h1", postimage_hash="h2"),
        PlannedChange(
            change_id="c2", source_path="f.py", target_span=Span(3, 2),
            operation=ChangeOp.INSERT, eligibility=apply_e,
            preimage=(), postimage=("I",),
            preimage_hash="h3", postimage_hash="h4"),
    )
    plan = TransportPlan(
        commit="deadbeef", target="cafe",
        files=(FilePlan(path="f.py", changes=changes,
                        applies=2, satisfied=0),),
        verdict=TransportVerdict.TRANSPORTABLE)
    out = materialize(plan, {"f.py": target}, {"f.py": target.encode()})
    assert out == {"f.py": "l1\nl2\nI\nR\nl6\nl7\nl8\n"}


def test_rr_n64_the_walk_never_rolls_backward():
    """RR-N-64 WITNESS (dispositioned already-fixed by RR-N-33; no
    source change): the report claims the start-only sort lets the
    emission cursor roll backward and DUPLICATE consumed lines. The
    live sort is the (start, end) tie-break; these freeze the
    claimed-broken behavior on the shapes the RR-N-33 pins don't
    cover — the report's own single-line victim, the post-block
    boundary walk, a hostile-order three-change walk (every
    preserved line exactly once), and THE MOAT: end-touching region
    overlap declines before the walk (the pairwise-complete
    collision check that makes the cursor's monotonicity a theorem,
    which is why no in-walk backward guard is needed)."""
    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.transport import (
        FilePlan, PlannedChange, TransportPlan, TransportVerdict,
        materialize)
    from capybase.patch_map.types import ChangeOp, Span

    target = "\n".join(f"l{i}" for i in range(1, 9)) + "\n"
    apply_e = Eligibility(EligibilityKind.APPLY,
                          EligibilityReason.TARGET_MATCHES_PREIMAGE)

    def run(changes):
        plan = TransportPlan(
            commit="deadbeef", target="cafe",
            files=(FilePlan(path="f.py", changes=tuple(changes),
                            applies=len(changes), satisfied=0),),
            verdict=TransportVerdict.TRANSPORTABLE)
        return materialize(plan, {"f.py": target},
                           {"f.py": target.encode()})

    def mk(cid, span, op, pre, post):
        return PlannedChange(
            change_id=cid, source_path="f.py", target_span=span,
            operation=op, eligibility=apply_e, preimage=pre,
            postimage=post, preimage_hash="x", postimage_hash="y")

    # the report's exact victim, replacement FIRST in input order:
    # single-line (3,3) replaced, (3,2) inserted before it — no
    # duplication, the insertion lands before the replacement
    assert run([mk("c1", Span(3, 3), ChangeOp.REPLACE, ("l3",), ("R",)),
                mk("c2", Span(3, 2), ChangeOp.INSERT, (), ("I",))]) == {
        "f.py": "l1\nl2\nI\nR\nl4\nl5\nl6\nl7\nl8\n"}
    # the OTHER boundary edge through the walk: a post-block
    # insertion (6,5) after the replaced region (3,5)
    assert run([mk("c1", Span(3, 5), ChangeOp.REPLACE,
                   ("l3", "l4", "l5"), ("R",)),
                mk("c2", Span(6, 5), ChangeOp.INSERT, (), ("I",))]) == {
        "f.py": "l1\nl2\nR\nI\nl6\nl7\nl8\n"}
    # a hostile-order three-change walk: replace l2, pre-block
    # insertion before l5, replace l5-l6 — every preserved target
    # line exactly once, both edits on their correct side
    assert run([mk("c1", Span(2, 2), ChangeOp.REPLACE, ("l2",), ("R2",)),
                mk("c3", Span(5, 6), ChangeOp.REPLACE,
                   ("l5", "l6"), ("R56",)),
                mk("c2", Span(5, 4), ChangeOp.INSERT, (), ("I",))]) == {
        "f.py": "l1\nR2\nl3\nl4\nI\nR56\nl7\nl8\n"}
    # THE MOAT: end-touching regions (3,5)+(5,7) share line 5 — the
    # half-open region check collides them BEFORE the walk; if this
    # ever returns a buffer, the walk's monotonicity argument is
    # broken and the missing in-walk guard becomes a live defect
    assert run([mk("c1", Span(3, 5), ChangeOp.REPLACE,
                   ("l3", "l4", "l5"), ("A",)),
                mk("c2", Span(5, 7), ChangeOp.REPLACE,
                   ("l5", "l6", "l7"), ("B",))]) is None


def test_group_level_unsupported_blocks_whole_commit(tmp_path):
    """THE effect-completeness hole, pinned: a commit whose ONLY change
    is binary (or mode-only, or an empty created file) has NO line
    changes — the per-change gates would never fire and the verdict
    would read TRANSPORTABLE with nothing done. The group-level classes
    block at the group level: one unsupported group -> the normal
    replay path (the draft's rule)."""
    from capybase.patch_map.transport import TransportVerdict
    # binary-only commit
    repo = tmp_path / "r-bin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "keep.txt").write_text("keep\n")
    (repo / "img.bin").write_bytes(b"\x00\x01")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "img.bin").write_bytes(b"\x00\x02\x03")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: binary change")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, _, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT
    assert plan.reject_reason is not None
    assert plan.reject_reason.value == "binary"


# ---------------------------------------------------------------------------
# P2b (S29-206): the whitespace-refill mapping locates, the transport
# still compares BYTES — the two layered properties in one fixture pair.
# ---------------------------------------------------------------------------


def test_ws_anchor_locates_and_exact_bytes_apply(tmp_path, monkeypatch):
    """The positive P2b control: main reindented an UNRELATED line, so
    the anchors around the change are ws-located (myers_lcs_ws) — and
    the change itself still applies byte-exactly (TRANSPORTABLE)."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_WS", "1")
    repo = _build(tmp_path, "ws_apply",
                  "def f():\n    a = 1\n    b = 2\n    c = 3\n",
                  "def f():\n    a = 1\n    b = 22\n    c = 3\n",
                  "def f():\n        a = 1\n    b = 2\n    c = 3\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, _, by_path = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    kinds = {a.match_kind for mc in by_path["f.py"] for a in mc.anchors}
    assert "myers_lcs_ws" in kinds
    results = materialize(
        plan,
        {"f.py": "def f():\n        a = 1\n    b = 2\n    c = 3\n"},
        {"f.py": flow.g.read_blob(target_tree, "f.py") or b""})
    assert results is not None
    assert "    b = 22" in results["f.py"]
    assert "        a = 1" in results["f.py"]  # main's reindent PRESERVED


def test_ws_anchor_cannot_fake_an_apply(tmp_path, monkeypatch):
    """THE byte-strictness pin: the ws refill LOCATES the changed line
    (tab-reindented on main) — the anchors read myers_lcs_ws, yet the
    region's bytes match neither preimage nor postimage, so the change
    is BLOCKED and the whole commit INELIGIBLE. Location tolerance
    never becomes application tolerance."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_WS", "1")
    repo = _build(tmp_path, "ws_blocked",
        "def f():\n    keep = 0\n    b = 2\n    tail = 9\n",
        "def f():\n    keep = 0\n    b = 22\n    tail = 9\n",
        "def f():\n    keep = 0\n\tb = 2\n    tail = 9\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, _, by_path = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT
    # the ws pair is the CHANGED LINE itself — the span's location —
    # so the evidence sits on the file mapping, not on an anchor
    report = map_versions(flow.g, flow.parent, target_tree,
                          [("f.py", "f.py")])
    assert report.file_mappings[0].ws_pairs == ((2, 2),)
    reasons = {ch.eligibility.reason.value for ch in plan.files[0].changes}
    assert "target_diverged" in reasons


def test_flag_off_keeps_the_exact_only_mapping(tmp_path, monkeypatch):
    """Default OFF: no refill — the reindented line simply has no
    counterpart (and the mapping's evidence string is unchanged)."""
    monkeypatch.delenv("CAPYBASE_PATCH_MAP_WS", raising=False)
    repo = _build(tmp_path, "ws_off",
                  "def f():\n    b = 2\n",
                  "def f():\n    b = 22\n",
                  "def f():\n\tb = 2\n")
    flow = _Flow(repo)
    target_tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    report = map_versions(flow.g, flow.parent, target_tree,
                          [("f.py", "f.py")])
    fm = report.file_mappings[0]
    assert fm.ws_pairs == ()
    assert fm.evidence == "exact_path+myers_lcs"
    plan, _, _ = flow.plan_against(target_tree)
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT


# ---------------------------------------------------------------------------
# P14 (the M3 arc): extract_residuals — the (P, T, R) triple bridge data.
# ---------------------------------------------------------------------------


def _bundle(repo: Path, tree: str):
    from capybase.patch_map.mapper import map_patch, map_versions
    flow = _Flow(repo)
    groups = flow.groups
    report = map_versions(flow.g, flow.parent, tree,
                          [(g.old_path, g.new_path) for g in groups])
    enriched = map_patch(groups, report, flow.g, flow.parent, tree)
    by_path: dict[str, list] = {}
    for mc in enriched.mapped_changes:
        by_path.setdefault(mc.source_path, []).append(mc)
    target_texts = {
        p: (flow.g.read_blob(tree, p) or b"").decode("utf-8", "replace")
        for p in by_path}
    return groups, by_path, target_texts


def test_residual_triple_for_value_conflict(tmp_path):
    """The draft's canonical value conflict: the triple carries exactly
    P=timeout=10, T=timeout=30, R=timeout=20 — the byte gate refused
    transport (correctly) and the located region is the precise input
    the resolver stack wants."""
    from capybase.patch_map.residual import MappedConflict, extract_residuals
    from capybase.patch_map.transport import plan_transport

    repo = _build(tmp_path, "res3",
                  "header\ntimeout = 10\nfooter\n",
                  "header\ntimeout = 20\nfooter\n",
                  "header\ntimeout = 30\nfooter\n")
    tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    groups, by_path, texts = _bundle(repo, tree)
    plan = plan_transport(groups, by_path, texts,
                          commit=_Flow(repo).head, target=tree)
    triples = extract_residuals(plan, by_path, texts)
    assert len(triples) == 1
    t = triples[0]
    assert isinstance(t, MappedConflict)
    assert t.reason == "target_diverged"
    assert t.base == ("timeout = 10",)
    assert t.current == ("timeout = 30",)
    assert t.replayed == ("timeout = 20",)
    assert t.source_span == (2, 2) and t.target_span == (2, 2)


def test_residual_triple_for_occupied_insertion(tmp_path):
    """The concurrent-insertion class: base=[], current=[the upstream
    payload], replayed=[the replay payload] — the two independently
    introduced bodies at one mapped boundary, with NO ordering choice."""
    from capybase.patch_map.residual import extract_residuals
    from capybase.patch_map.transport import plan_transport

    repo = _build(tmp_path, "res4",
                  "A\nB\n",
                  "A\nreplay_added();\nB\n",
                  "A\nupstream_added();\nB\n")
    tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    groups, by_path, texts = _bundle(repo, tree)
    plan = plan_transport(groups, by_path, texts,
                          commit=_Flow(repo).head, target=tree)
    triples = extract_residuals(plan, by_path, texts)
    assert len(triples) == 1
    t = triples[0]
    assert t.reason == "insertion_slot_occupied"
    assert t.base == ()
    assert t.current == ("upstream_added();",)
    assert t.replayed == ("replay_added();",)


def test_no_triples_for_transportable_or_supported(tmp_path):
    """APPLY/SATISFIED/UNSUPPORTED changes are never triples: the
    first two are the transport's own answers, the third blocks the
    whole commit (its class is not a located region)."""
    from capybase.patch_map.residual import extract_residuals
    from capybase.patch_map.transport import plan_transport

    repo = _build(tmp_path, "res5",
                  "a\nb\nc\nd\ne\n",
                  "a\nb\nC2\nd\ne\n",
                  "a\nc\nd\ne\n")
    tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    groups, by_path, texts = _bundle(repo, tree)
    plan = plan_transport(groups, by_path, texts,
                          commit=_Flow(repo).head, target=tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    assert extract_residuals(plan, by_path, texts) == []


def test_no_triple_when_target_text_unknown(tmp_path):
    """Unknown target text is not a triple — the caller falls through
    (unknown is not pass, even at the bridge layer)."""
    from capybase.patch_map.residual import extract_residuals
    from capybase.patch_map.transport import plan_transport

    repo = _build(tmp_path, "res6",
                  "header\ntimeout = 10\nfooter\n",
                  "header\ntimeout = 20\nfooter\n",
                  "header\ntimeout = 30\nfooter\n")
    tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    groups, by_path, texts = _bundle(repo, tree)
    plan = plan_transport(groups, by_path, texts,
                          commit=_Flow(repo).head, target=tree)
    assert extract_residuals(plan, by_path, {}) == []


def test_residual_triple_carries_anchor_evidence(tmp_path):
    """S29-211 review: the draft's MappedConflict sketch includes the
    anchors — the provenance rides the triple (side, lines, kind,
    duplicate_count), so the P16 bridge never re-plumbs the join."""
    from capybase.patch_map.residual import extract_residuals
    from capybase.patch_map.transport import plan_transport

    repo = _build(tmp_path, "res7",
                  "header\ntimeout = 10\nfooter\n",
                  "header\ntimeout = 20\nfooter\n",
                  "header\ntimeout = 30\nfooter\n")
    tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    groups, by_path, texts = _bundle(repo, tree)
    plan = plan_transport(groups, by_path, texts,
                          commit=_Flow(repo).head, target=tree)
    t = extract_residuals(plan, by_path, texts)[0]
    sides = {a[0] for a in t.anchors}
    assert sides == {"before", "after"}
    assert all(a[3].startswith("myers_lcs") for a in t.anchors)
    # the two-sided anchors bracket the diverged line (target 2)
    tl = {a[2] for a in t.anchors}
    assert tl == {1, 3}

def test_rr22_27_missing_target_file_is_ineligible_through_the_pipeline(
        tmp_path):
    """RR22-27 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides, live-probed): the claim was that a modification whose
    target file is absent fabricates target_lines=[], every deletion
    matches postimage=[], and the commit reads falsely TRANSPORTABLE/
    SATISFIED_ALREADY. Unreachable through the live pipeline: the
    mapper cannot produce a LOCATABLE mapping for a file the target
    tree lacks (no anchors — map_versions reads the tree itself), so
    the change arrives UNSUPPORTED not_uniquely_locatable and the
    verdict is INELIGIBLE_WHOLE_COMMIT BEFORE the fabricated [] is
    ever compared (live-probed pre-fix). The report's path needs a
    locatable mapping and a missing target_texts entry SIMULTANEOUSLY
    — the production caller builds target_texts from the same tree
    the mapper read. (The report's SATISFIED_ALREADY verdict also
    does not exist in the live enum — stale base.)"""
    from capybase.patch_map.mapper import map_patch, map_versions
    from capybase.patch_map.transport import plan_transport
    # feat deletes a block from f.py; main DELETED f.py entirely
    repo = _build(tmp_path, "missing-target",
                  "header\nvalue = 0\nfooter\n",
                  "header\nfooter\n",
                  "header\nvalue = 0\nfooter\n")
    (repo / "f.py").unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T deletes f.py")
    flow = _Flow(repo)
    report = map_versions(flow.g, flow.parent, flow.target_tree,
                          [(g.old_path, g.new_path)
                           for g in flow.groups])
    enriched = map_patch(flow.groups, report, flow.g,
                         flow.parent, flow.target_tree)
    by_path: dict[str, list] = {}
    for mc in enriched.mapped_changes:
        by_path.setdefault(mc.source_path, []).append(mc)
    # target_texts WITHOUT f.py (the file is absent on the target)
    plan = plan_transport(flow.groups, by_path, {},
                          commit=flow.head, target=flow.target_tree)
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT
    assert plan.reject_reason is not None
    # control (green both sides): with the target present the same
    # commit transports (the stale-context APPLY law)
    repo2 = _build(tmp_path, "present-target",
                   "header\nvalue = 0\nfooter\n",
                   "header\nfooter\n",
                   "header\nvalue = 0\nfooter\n")
    flow2 = _Flow(repo2)
    plan2, _tt, _bp = flow2.plan_against(flow2.target_tree)
    assert plan2.verdict is TransportVerdict.TRANSPORTABLE
