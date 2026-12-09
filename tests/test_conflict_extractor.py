from capybase.conflict_extractor import ConflictExtractor, detect_language
from capybase.git_backend import GitBackend


def test_extract_units(conflicted_repo):
    git = GitBackend(conflicted_repo["repo"])
    ex = ConflictExtractor(git)
    units = ex.extract_file_units("app.py", step_index=1, session_id="s1")
    assert len(units) == 1
    u = units[0]
    assert u.unit_kind == "text_marker_block"
    assert u.path == "app.py"
    assert u.language == "python"
    assert u.conflict_type == "UU"
    # base side is the full base file (stage 1 blob).
    assert u.base.text == conflicted_repo["base"]
    # current/replayed sides are the marker-block inner texts.
    assert u.current.text == "    return 'hi'"
    assert u.replayed.text == "    return 'howdy'"
    assert u.marker_span is not None
    assert "<<<<<<<" in u.original_worktree_text


def test_policy_gather_yields_the_unit(conflicted_repo):
    """The live gather loop: policy.classify admits the UU path, and the
    marker path extracts its unit from the policy-supported entry."""
    from capybase.policy import Policy

    git = GitBackend(conflicted_repo["repo"])
    policy = Policy(git, supported_file_kinds={"text"})
    decision = policy.classify(git.list_unmerged_paths())
    assert decision.skipped == []
    assert [e.path for e in decision.supported] == ["app.py"]
    ex = ConflictExtractor(git)
    units = ex.extract_file_units(
        "app.py", step_index=1, session_id="s1",
        unmerged=decision.supported[0])
    assert len(units) == 1


def test_detect_language():
    assert detect_language("a/b.py") == "python"
    assert detect_language("x.ts") == "typescript"
    assert detect_language("Makefile") is None


def test_extract_multi_unit_populates_sibling_metadata(multi_unit_conflicted_repo):
    """A two-hunk file yields two units, each annotated with sibling metadata
    so the context builder can confine its window across block boundaries."""
    git = GitBackend(multi_unit_conflicted_repo["repo"])
    ex = ConflictExtractor(git)
    units = ex.extract_file_units(
        multi_unit_conflicted_repo["path"], step_index=1, session_id="s1"
    )
    assert len(units) == 2
    for u in units:
        assert u.structural_metadata.get("sibling_count") == 2
        siblings = u.structural_metadata.get("sibling_units")
        assert isinstance(siblings, list) and len(siblings) == 2
        # Each sibling entry has a unit_id and a 2-element marker_span.
        for sib in siblings:
            assert "unit_id" in sib
            assert isinstance(sib["marker_span"], list) and len(sib["marker_span"]) == 2


def test_single_unit_has_no_sibling_metadata(conflicted_repo):
    """A single-hunk file must NOT set sibling metadata (no siblings)."""
    git = GitBackend(conflicted_repo["repo"])
    ex = ConflictExtractor(git)
    units = ex.extract_file_units("app.py", step_index=1, session_id="s1")
    assert len(units) == 1
    assert "sibling_units" not in units[0].structural_metadata


def test_detect_language_strips_linecol_suffix():
    """Git conflict paths may carry a ':line:col' suffix (e.g. 'src/foo.rs:1:0').
    detect_language must strip it so the extension lookup succeeds — without
    this fix, every conflict from git has language=None, silently skipping the
    comment pass + shadow jury."""
    from capybase.conflict_extractor import detect_language
    assert detect_language("src/foo.rs:1:0") == "rust"
    assert detect_language("src/foo.rs") == "rust"
    assert detect_language("lib/bar.py:5:10") == "python"
    assert detect_language("lib/bar.py") == "python"
    # No extension → None
    assert detect_language("Makefile") is None
    assert detect_language("Makefile:1:0") is None


def test_add_add_conflict_extracts_with_empty_base(repo):
    """AA (add/add): no stage-1 base exists. The stage-1 read used to RAISE,
    the gather loop skipped the path as an extraction error, and a step whose
    conflicts were all add/add escalated as 'all conflicted paths are
    unsupported' (libuv-0019's test-emfile.c — a crash misread as a policy
    boundary). The extractor now degrades to an empty base — the same 3-way
    git's own add/add content merge uses."""
    from corpus._gitshim import git

    # empty root, then each side independently ADDS the file (true add/add)
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "emfile.c").write_text(
        "int main(void) {\n  int ok = 2;\n  return ok ? 0 : 1;\n}\n")
    git(repo, "add", "emfile.c")
    git(repo, "commit", "-q", "-m", "theirs adds")
    git(repo, "checkout", "-q", "main")
    (repo / "emfile.c").write_text(
        "int main(void) {\n  int ok = 1;\n  return ok ? 0 : 1;\n}\n")
    git(repo, "add", "emfile.c")
    git(repo, "commit", "-q", "-m", "ours adds")
    git(repo, "merge", "side", check=False)

    git_backend = GitBackend(repo)
    ex = ConflictExtractor(git_backend)
    # The gather's unmerged entry: mode AA, stages 2+3 only.
    class _E:
        path = "emfile.c"
        mode = "AA"
        stages = {2: "x2", 3: "x3"}

    units = ex.extract_file_units(
        "emfile.c", step_index=1, session_id="s1", unmerged=_E())
    assert units, "AA conflict must extract, not raise/skip"
    for u in units:
        assert u.conflict_type == "AA"
        assert u.base.text == ""  # no stage 1 — empty base, like git's merge
        assert u.current.text.strip() and u.replayed.text.strip()


def test_add_add_conflict_supported_by_default_policy(repo):
    """s27-68: the policy gate must pass genuine add/add through. s27-67b
    relabeled {2,3}-without-base from "UU" to "AA" in _synthesize_mode, but
    the policy's supported set never learned "AA" — every add/add was then
    skipped as 'unsupported conflict mode AA', so a step whose only
    conflicts are add/add escalated at gather (clap-0011: 36-second
    ESCALATE at step 1 on .gitignore+README.md), and the extractor's
    empty-base branch (s27-48) became production-dead code."""
    from corpus._gitshim import git
    from capybase.config import Config
    from capybase.policy import Policy

    # Same true add/add shape as the test above: both sides add the file.
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "added.txt").write_text("side adds a line\n")
    git(repo, "add", "added.txt")
    git(repo, "commit", "-q", "-m", "theirs adds")
    git(repo, "checkout", "-q", "main")
    (repo / "added.txt").write_text("main adds a line\n")
    git(repo, "add", "added.txt")
    git(repo, "commit", "-q", "-m", "ours adds")
    git(repo, "merge", "side", check=False)

    backend = GitBackend(repo)
    unmerged = backend.list_unmerged_paths()
    assert any(e.mode == "AA" for e in unmerged), "fixture must produce AA"

    cfg = Config()
    policy = Policy(
        backend,
        supported_file_kinds=set(cfg.policy.supported_file_kinds),
    )
    decision = policy.classify(unmerged)
    assert decision.skipped == [], (
        f"AA skipped as unsupported: {[s.reason for s in decision.skipped]}")
    assert [e.path for e in decision.supported] == ["added.txt"]


def test_missing_stage3_read_degrades_to_empty(repo):
    """The marker path's tolerant stage reads (s27-67b: 'missing stage =
    empty') must actually degrade. The replayed arm assigned the bare name
    ``b`` — a NameError the moment the except fired, contradicting the
    tolerance the comment promises."""
    git_backend = GitBackend(repo)
    ex = ConflictExtractor(git_backend)

    class _E:
        path = "whatever.txt"
        mode = "UU"
        stages = {1: "x1", 2: "x2"}  # stage 3 missing — must not raise

    (repo / "whatever.txt").write_text("")
    units = ex.extract_file_units(
        "whatever.txt", step_index=1, session_id="s1", unmerged=_E())
    # No markers in the empty worktree file → no units, but NO raise.
    assert units == []


# ---------------------------------------------------------------------------
# RR-F-18: the diff3 block/unit association is split-unaware — split
# sub-units (#s0/#s1) are slices of one parent marker block while git's
# blocks are whole-file regions. They are now FILTERED OUT of the
# association (raw marker sides kept — honest decline), and their
# presence no longer breaks refinement for every other unit.
# ---------------------------------------------------------------------------

def test_rr_f18_split_subunits_filtered_from_diff3_association(monkeypatch):
    from capybase.adapters import git_diff3
    from capybase.conflict_extractor import _refine_with_diff3
    from capybase.conflict_model import ConflictSide, ConflictUnit

    def _mk(uid, cur, rep, base, meta=None):
        return ConflictUnit(
            session_id="s", step_index=1, path="f.py", language="python",
            conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=base),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            original_worktree_text=cur,
            structural_metadata=dict(meta or {}),
        )

    # the split parent region: two sub-units (sliced sides)
    a1 = _mk("A#s0", "A1C", "A1R", "A1B",
             {"parent_unit_id": "A", "sub_unit_index": 0,
              "sub_unit_count": 2})
    a2 = _mk("A#s1", "A2C", "A2R", "A2B",
             {"parent_unit_id": "A", "sub_unit_index": 1,
              "sub_unit_count": 2})
    # a normal unit whose block IS tighter and placeable
    b = _mk("B", "H\nX1\nT", "H\nY1\nT", "H\nZ1\nT")

    # git's view: ONE whole-hunk block for the split region + B's
    # tightened hunk (2 blocks vs 3 units)
    blocks = [
        git_diff3.Diff3Block(ours="A1C\nSEP\nA2C", base="A1B\nSEP\nA2B",
                             theirs="A1R\nSEP\nA2R"),
        git_diff3.Diff3Block(ours="X1", base="Z1", theirs="Y1"),
    ]
    monkeypatch.setattr(git_diff3, "merge_file_diff3",
                        lambda *a, **k: list(blocks))

    base_text = "A1B\nSEP\nA2B\nH\nZ1\nT\n"
    _refine_with_diff3([a1, a2, b], base_text, "cur", "rep")

    # THE STRUCTURAL GUARANTEE: sub-units keep raw marker sides — no
    # whole-hunk stamp, by construction rather than by coincidence
    assert "diff3_refined" not in a1.structural_metadata
    assert "diff3_refined" not in a2.structural_metadata
    assert "refined_placement" not in a1.structural_metadata
    # THE RESTORATION: the split units' presence no longer breaks the
    # association for the unsplit remainder — B IS refined (pre-fix
    # the matcher bailed: A1 grabbed the whole-hunk block at 0.9 and
    # A2 found nothing >= 0.3 → None → the whole file lost refinement)
    refined = b.structural_metadata.get("diff3_refined")
    assert refined == {"current": "X1", "base": "Z1", "replayed": "Y1"}
    placement = b.structural_metadata.get("refined_placement")
    assert placement is not None
    assert placement["prefix"] == ["H"] and placement["suffix"] == ["T"]


# ---------------------------------------------------------------------------
# FU-RR-F18: per-sub-unit refinement — the split sub-units regain diff3
# coverage through their OWN sliced trios (association-by-construction:
# exactly one block is the member's tightened view; the S30-161a
# placement law guards the stamp; zero/multi-block keeps the honest raw
# decline). The RR-F-18 filter still owns the FILE-level association.
# ---------------------------------------------------------------------------

def test_fu_rr_f18_sub_unit_refined_through_own_trio(monkeypatch):
    """THE coverage pin: each member's OWN trio tightens to one block
    with a placeable frame → the sub-unit carries the refined triple +
    placement (pre-fix the RR-F-18 filter left split files with raw
    marker sides only — every refined-preferring consumer declined)."""
    from capybase.adapters import git_diff3
    from capybase.conflict_extractor import _refine_with_diff3
    from capybase.conflict_model import ConflictSide, ConflictUnit

    def _mk(uid, cur, rep, base, meta=None):
        return ConflictUnit(
            session_id="s", step_index=1, path="f.py", language="python",
            conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=base),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            original_worktree_text=cur,
            structural_metadata=dict(meta or {}),
        )

    # the member slices: each carries its own H/T common-ground frame
    a1 = _mk("A#s0", "H\nM1C\nT", "H\nM1R\nT", "H\nM1B\nT",
             {"parent_unit_id": "A", "sub_unit_index": 0,
              "sub_unit_count": 2})
    a2 = _mk("A#s1", "H\nM2C\nT", "H\nM2R\nT", "H\nM2B\nT",
             {"parent_unit_id": "A", "sub_unit_index": 1,
              "sub_unit_count": 2})
    b = _mk("B", "H\nX1\nT", "H\nY1\nT", "H\nZ1\nT")

    base_text = "H\nM1B\nT\nH\nM2B\nT\nH\nZ1\nT\n"
    file_blocks = [
        # git's whole-file view of the split region (split-unaware)
        git_diff3.Diff3Block(ours="H\nM1C\nT\nH\nM2C\nT",
                             base="H\nM1B\nT\nH\nM2B\nT",
                             theirs="H\nM1R\nT\nH\nM2R\nT"),
        git_diff3.Diff3Block(ours="X1", base="Z1", theirs="Y1"),
    ]
    member1 = [git_diff3.Diff3Block(
        ours="M1C", base="M1B", theirs="M1R")]
    member2 = [git_diff3.Diff3Block(
        ours="M2C", base="M2B", theirs="M2R")]

    def _dispatch(*a, **_k):
        if a and a[0] == base_text:
            return list(file_blocks)
        if a and a[0] == "H\nM1B\nT":
            return list(member1)
        if a and a[0] == "H\nM2B\nT":
            return list(member2)
        return []

    monkeypatch.setattr(git_diff3, "merge_file_diff3", _dispatch)
    _refine_with_diff3([a1, a2, b], base_text, "cur", "rep")

    r1 = a1.structural_metadata.get("diff3_refined")
    assert r1 == {"current": "M1C", "base": "M1B", "replayed": "M1R"}
    p1 = a1.structural_metadata.get("refined_placement")
    assert p1 is not None
    assert p1["prefix"] == ["H"] and p1["suffix"] == ["T"]
    r2 = a2.structural_metadata.get("diff3_refined")
    assert r2 == {"current": "M2C", "base": "M2B", "replayed": "M2R"}
    # the FILE-level association is unchanged: B still refines through
    # the whole-file blocks, and no whole-hunk stamp ever lands on a
    # sub-unit (the RR-F-18 structural guarantee)
    assert b.structural_metadata.get("diff3_refined") == {
        "current": "X1", "base": "Z1", "replayed": "Y1"}


def test_fu_rr_f18_member_refinement_survives_file_level_bail(monkeypatch):
    """FU-RR-F18-REVIEW: the member pass runs BEFORE the file-level
    gates — its coverage must not depend on the file association's
    outcome. The three early returns below it (the beyond-±2 count
    mismatch, the matcher bail, the base-substring validation) used to
    swallow the member refinement wholesale: a split-only file whose
    whole-file diff3 view coalesced differently (5 blocks vs 0 unsplit
    units) refined NOTHING. The member pass is independent — it fires
    regardless."""
    from capybase.adapters import git_diff3
    from capybase.conflict_extractor import _refine_with_diff3
    from capybase.conflict_model import ConflictSide, ConflictUnit

    def _mk(uid, cur, rep, base):
        return ConflictUnit(
            session_id="s", step_index=1, path="f.py", language="python",
            conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=base),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
            original_worktree_text=cur,
            structural_metadata={"parent_unit_id": "A",
                                 "sub_unit_index": 0,
                                 "sub_unit_count": 2},
        )

    a1 = _mk("A#s0", "H\nM1C\nT", "H\nM1R\nT", "H\nM1B\nT")
    a2 = _mk("A#s1", "H\nM2C\nT", "H\nM2R\nT", "H\nM2B\nT")
    base_text = "H\nM1B\nT\nH\nM2B\nT\n"
    # the file-level view: five coalesced blocks vs ZERO unsplit units —
    # beyond the ±2 gate, the early return
    file_blocks = [git_diff3.Diff3Block(ours=f"c{i}", base=f"b{i}",
                                        theirs=f"r{i}") for i in range(5)]

    def _dispatch(*a, **_k):
        if a and a[0] == base_text:
            return list(file_blocks)
        if a and a[0] == "H\nM1B\nT":
            return [git_diff3.Diff3Block(
                ours="M1C", base="M1B", theirs="M1R")]
        if a and a[0] == "H\nM2B\nT":
            return [git_diff3.Diff3Block(
                ours="M2C", base="M2B", theirs="M2R")]
        return []

    monkeypatch.setattr(git_diff3, "merge_file_diff3", _dispatch)
    _refine_with_diff3([a1, a2], base_text, "cur", "rep")
    assert a1.structural_metadata.get("diff3_refined") == {
        "current": "M1C", "base": "M1B", "replayed": "M1R"}
    assert a2.structural_metadata.get("diff3_refined") == {
        "current": "M2C", "base": "M2B", "replayed": "M2R"}


def test_fu_rr_f18_zero_and_multi_block_members_decline(monkeypatch):
    """CONTROLS: a member trio that merges CLEAN (zero blocks — no sides
    to record) or that diff3 SPLITS (two blocks — a sub-unit carries a
    single triple) keeps the honest raw-side decline."""
    from capybase.adapters import git_diff3
    from capybase.conflict_extractor import _refine_with_diff3
    from capybase.conflict_model import ConflictSide, ConflictUnit

    def _mk(uid):
        return ConflictUnit(
            session_id="s", step_index=1, path="f.py", language="python",
            conflict_type="UU", unit_id=uid, unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text="B0"),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="C0"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="R0"),
            original_worktree_text="C0",
            structural_metadata={"parent_unit_id": "A",
                                 "sub_unit_index": 0,
                                 "sub_unit_count": 2},
        )

    a1 = _mk("A#s0")   # clean member (zero blocks)
    a2 = _mk("A#s1")   # split member (two blocks)

    def _dispatch(*a, **_k):
        if a and a[0] == "B0":
            return []          # a1's trio merges clean
        return [git_diff3.Diff3Block(ours="x", base="b", theirs="y"),
                git_diff3.Diff3Block(ours="p", base="q", theirs="r")]

    monkeypatch.setattr(git_diff3, "merge_file_diff3", _dispatch)
    _refine_with_diff3([a1, a2], "file-base", "cur", "rep")
    assert "diff3_refined" not in a1.structural_metadata
    assert "diff3_refined" not in a2.structural_metadata


def test_fu_rr_f18_placement_law_guards_the_member_stamp(monkeypatch):
    """The S30-161a law at member level: a tighter member block whose
    frames neither contain the other (no single contiguous placement)
    must NOT stamp — the raw marker sides stay."""
    from capybase.adapters import git_diff3
    from capybase.conflict_extractor import _refine_with_diff3
    from capybase.conflict_model import ConflictSide, ConflictUnit

    a1 = ConflictUnit(
        session_id="s", step_index=1, path="f.py", language="python",
        conflict_type="UU", unit_id="A#s0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="B0"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="H\nX1\nT"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="K\nY1\nK2"),
        original_worktree_text="H\nX1\nT",
        structural_metadata={"parent_unit_id": "A", "sub_unit_index": 0,
                             "sub_unit_count": 2},
    )
    member = [git_diff3.Diff3Block(
        ours="X1", base="Z1", theirs="Y1")]

    def _dispatch(*a, **_k):
        return list(member) if a and a[0] != "file-base" else []

    monkeypatch.setattr(git_diff3, "merge_file_diff3", _dispatch)
    _refine_with_diff3([a1], "file-base", "cur", "rep")
    assert "diff3_refined" not in a1.structural_metadata
    assert "refined_placement" not in a1.structural_metadata


def test_rr15_11_merge_recomputes_context_chars():
    """RR15-11 (fails pre-fix): _merge_cluster deduplicated the FILE
    list by path but blindly SUMMED context_chars — two clusters
    sharing one 15k-char file read 30k after the merge, and the
    inflated budget triggered spurious context truncation in the
    repair-loop prompt builders. The count is recomputed from the
    deduplicated snippets."""
    from types import SimpleNamespace as NS
    from capybase.coalesce import _merge_cluster, ClusterFile
    base = NS(files=(ClusterFile("db.rs", ("w1",), "x" * 15000),),
              edits=(), obligations=(), residuals=(), symbols=(),
              context_chars=15000, capped=False)
    add = NS(files=(ClusterFile("db.rs", ("w2",), "x" * 15000),),
             edits=(), obligations=(), residuals=(), symbols=(),
             context_chars=15000, capped=False)
    _merge_cluster(base, add)
    assert len(base.files) == 1 and base.context_chars == 15000
    # control: disjoint files still sum
    base2 = NS(files=(ClusterFile("a.rs", ("w",), "x" * 100),),
               edits=(), obligations=(), residuals=(), symbols=(),
               context_chars=100, capped=False)
    add2 = NS(files=(ClusterFile("b.rs", ("w",), "y" * 200),),
              edits=(), obligations=(), residuals=(), symbols=(),
              context_chars=200, capped=False)
    _merge_cluster(base2, add2)
    assert base2.context_chars == 300


def test_rr15_25_absent_worktree_classifies_via_stage_blobs(tmp_path):
    """RR15-25 (fails pre-fix): an asymmetric modify/delete conflict
    can leave the worktree WITHOUT the file (the deleting side
    unlinked it) — a worktree-only text check caught the
    FileNotFoundError as 'non-text file' and the gather SKIPPED a live
    conflict under a false label; direct extract_file_units crashed
    unhandled. The classification falls back to the index's STAGE BLOBS
    (any stage; asymmetric conflicts legitimately lack one side's
    stage), and the whole-file unit's worktree view falls back to the
    surviving side's text."""
    import subprocess
    from capybase.git_backend import GitBackend
    from capybase.conflict_extractor import looks_like_text_via_stages
    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a):
        return subprocess.run(["git", *a], cwd=repo,
                              capture_output=True, text=True)
    env = ["-c", "user.email=a@b", "-c", "user.name=a"]
    g("init", "-q", "-b", "main")
    (repo / "f.txt").write_text("base\n")
    g("add", "-A")
    g(*env, "commit", "-qm", "base")
    g("checkout", "-q", "-b", "topic")
    (repo / "f.txt").write_text("modified by topic\n")
    g(*env, "commit", "-qam", "topic edits")
    g("checkout", "-q", "main")
    g("rm", "-q", "f.txt")
    g(*env, "commit", "-qm", "delete on main")
    g("merge", "topic")
    (repo / "f.txt").unlink()          # the absent-worktree shape
    backend = GitBackend(repo)
    assert looks_like_text_via_stages(backend, "f.txt") is True
    # control: a genuinely binary stage blob still declines
    # (RR47-42: the announced assert targeted the ABSENT path — the
    # staged g.bin was never read; the real control asserted now)
    (repo / "g.bin").write_bytes(b"\x00\x01\x02bin")
    g("add", "g.bin")
    assert looks_like_text_via_stages(backend, "g.bin") is False
    assert looks_like_text_via_stages(backend, "nonexistent-absent.txt") is False


def test_rr15_26_latin1_requires_printable_ratio():
    """RR15-26 (fails pre-fix): latin-1 maps EVERY byte 0x00-0xFF —
    the bare decode never raised, the except UnicodeDecodeError was
    dead code, and ANY NUL-free binary (random blobs without 0x00)
    classified as text and leaked into prompts/parsers. The latin-1
    fallback now demands a >0.85 printable ratio; UTF-8 text and
    genuine latin-1 text stay accepted."""
    import random
    from capybase.conflict_extractor import looks_like_text
    rng = random.Random(2)
    blob = bytes(rng.randint(1, 255) for _ in range(500))
    assert looks_like_text(blob) is False          # the victim
    # controls
    assert looks_like_text(b"hello world") is True
    assert looks_like_text("café naïve résumé\n".encode("latin-1")) is True
    assert looks_like_text(b"a\x00b") is False
    # latin-1 with heavy C1 control bytes (non-UTF-8) declines
    ctrl = bytes([0x41] * 10 + [0x90] * 30)        # 25% printable
    assert looks_like_text(ctrl) is False


def test_rr20_68_policy_gate_classifies_absent_worktree_via_stages(tmp_path):
    """RR20-68 (fails pre-fix): the POLICY gate runs first in the
    orchestrator pipeline — its _is_text read only the worktree file,
    so the absent-worktree AU/UA modify/delete shape (the deleting
    side unlinked it) raised FileNotFoundError, returned False, and
    the live text conflict was skipped as 'non-text file' BEFORE the
    extractor's RR15-25 fallback ever saw the path. The gate now
    rides the same shared stage-blob law (looks_like_text_via_stages)
    as the extractor."""
    import subprocess
    from capybase.git_backend import GitBackend
    from capybase.policy import Policy
    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a):
        return subprocess.run(["git", *a], cwd=repo,
                              capture_output=True, text=True)
    env = ["-c", "user.email=a@b", "-c", "user.name=a"]
    g("init", "-q", "-b", "main")
    (repo / "f.txt").write_text("base\n")
    g("add", "-A")
    g(*env, "commit", "-qm", "base")
    g("checkout", "-q", "-b", "topic")
    (repo / "f.txt").write_text("modified by topic\n")
    g(*env, "commit", "-qam", "topic edits")
    g("checkout", "-q", "main")
    g("rm", "-q", "f.txt")
    g(*env, "commit", "-qm", "delete on main")
    g("merge", "topic")
    (repo / "f.txt").unlink()          # the absent-worktree shape
    backend = GitBackend(repo)
    unmerged = backend.list_unmerged_paths()
    assert [(e.path, e.mode) for e in unmerged] == [("f.txt", "AU")]
    decision = Policy(backend, supported_file_kinds={"text"}).classify(unmerged)
    assert [(s.path, s.reason) for s in decision.skipped] == []
    assert [e.path for e in decision.supported] == ["f.txt"]
    # control: a genuinely absent-everywhere path still declines
    d2 = Policy(backend, supported_file_kinds={"text"}).classify(
        [type(unmerged[0])(path="nonexistent-absent.txt", mode="AU",
                           stages={3: "0" * 40})])
    assert [(s.path, s.reason) for s in d2.skipped] == [
        ("nonexistent-absent.txt", "non-text file")]


def test_rr21_45_short_fragments_do_not_steal_blocks():
    """RR21-45 (fails pre-fix at a SILENT SWAP): the substring
    shortcut accepted any containment — a short fragment ('return
    0;', '}') is a substring of nearly every block in a C-family
    file, so the FIRST containing block was claimed at 0.9 with an
    immediate break (probe pre-fix: the 'return 0;' unit took the
    big function block and the big unit took the exact fragment
    block — aligned [base_foo, base_ret], silently WRONG base hunks,
    no None). The shortcut now demands SUBSTANTIAL sides (>=30
    chars or both multiline) and no longer breaks — a later exact
    match outranks it."""
    from collections import namedtuple
    from capybase.conflict_model import ConflictUnit, ConflictSide
    from capybase.conflict_extractor import _match_blocks_to_units
    Block = namedtuple("Block", ["ours", "theirs", "base"])
    blocks = [
        Block(ours="void foo() {\n    return 0;\n}", theirs="",
              base="base_foo"),
        Block(ours="return 0;", theirs="", base="base_ret"),
    ]

    def mk(uid, cur):
        return ConflictUnit(
            session_id="s", step_index=0, path="t.c", language="c",
            conflict_type="content", unit_id=uid,
            unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
            original_worktree_text="", marker_span=(0, 2))

    units = [mk("u0", "return 0;"),
             mk("u1", "void foo() {\n    return 0;\n}")]
    res = _match_blocks_to_units(blocks, units, "base_foo\nbase_ret")
    # the exact fragment match and the big block each land on their
    # own unit
    assert [b.base for b in res] == ["base_ret", "base_foo"]
    # a substantial substring still shortcuts: the big block's text
    # contained in an even bigger unit-side block aligns correctly
    blocks2 = [Block(ours="void foo() {\n    return 0;\n}",
                     theirs="", base="base_foo")]
    units2 = [mk("u2", "void foo() {\n    return 0;\n}\n// tail line here")]
    res2 = _match_blocks_to_units(blocks2, units2, "base_foo")
    assert res2 is not None and res2[0].base == "base_foo"


def test_rr21_51_preprocessor_arms_are_brace_neutral():
    """RR21-51 (fails pre-fix): raw brace counting credited BOTH arms
    of an #if/#else against the shared tail — one unbalanced pair
    skewed depth +1 forever and the oversized side minted NO split
    points past the conditional (probe pre-fix on a 70-line side:
    points stopped at the #ifdef). CALIBRATION: the blueprint's own
    fix (directive lines neutral) is INEFFECTIVE for its worked
    example — the braces sit on the arms' CODE lines ('if (h) {'),
    not the '#' lines; the ARMS are handled now (directive lines
    neutral + the first arm counts, the #else arm brace-neutral)."""
    from capybase.conflict_extractor import _statement_split_points_side
    body = ["int big() {"]
    body += [f"    int a{i} = {i};" for i in range(1, 30)]
    body += ["#ifdef _WIN32",
             "    if (h != INVALID_HANDLE_VALUE) {",
             "        CloseHandle(h);",
             "#else",
             "    if (fd >= 0) {",
             "        close(fd);",
             "#endif",
             "    }"]
    body += [f"    int b{i} = {i};" for i in range(30, 60)]
    body += ["    return 0;", "}"]
    pts = _statement_split_points_side(
        "\n".join(body), language="c", max_lines=20, min_splits=3)
    # statements BEYOND the conditional split again (pre-fix: none)
    assert any(p > 37 for p in pts)
    # and the count matches a preprocessor-free control
    ctrl = ["int big() {"]
    ctrl += [f"    int a{i} = {i};" for i in range(1, 60)]
    ctrl += ["    return 0;", "}"]
    pts2 = _statement_split_points_side(
        "\n".join(ctrl), language="c", max_lines=20, min_splits=3)
    assert len(pts) == len(pts2) == 59
    # a #define carrying a brace on the directive line is neutral too
    body3 = ["int f() {",
             "#define BEGIN {",
             "    int x = 1;",
             "    int y = 2;",
             "    return x;",
             "}"]
    pts3 = _statement_split_points_side(
        "\n".join(body3 * 8), language="c", max_lines=20, min_splits=3)
    assert pts3                            # splits found, no drift


def test_a_failed_raw_merge_file_is_a_silent_no_op(monkeypatch):
    """The refinement's contract: every failure is a silent no-op. git's
    merge-file can fail (its ceiling, a transient OSError, git absent)
    and the adapter answers None; the projected pass may then merge
    clean and answer []. The safety guard read ``len(blocks)`` on the
    None and raised, and the step's extraction of the whole path was
    skipped for an advisory refinement's transient failure."""
    from capybase.adapters import git_diff3
    from capybase.conflict_extractor import _refine_with_diff3
    from capybase.conflict_model import ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=1, path="a.cpp", language="cpp",
        conflict_type="UU", unit_id="a:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int x = 1;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int x = 2;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int x = 3;\n"),
        original_worktree_text="int x = 1;\n", marker_span=(0, 0),
        structural_metadata={})
    monkeypatch.setattr(git_diff3, "merge_file_diff3", lambda *a, **k: None)
    monkeypatch.setattr(
        "capybase.conflict_extractor._maybe_use_projected",
        lambda *a, **k: [])
    _refine_with_diff3([unit], "int x = 1;\n", "int x = 2;\n", "int x = 3;\n",
                       project_separators=True, language="cpp")
    assert unit.structural_metadata == {}
