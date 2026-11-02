"""M8 / RP10 (S29-313b, M8-J): the Git-clean differential oracle —
normal cherry-pick as ground truth, the plan's tree in the same
scratch, TREE-OID EQUALITY as the verdict; the tri-state; the
mismatch diff; the always-discard teardown; the aggregate RP13's
metric reads.
"""

from __future__ import annotations

import subprocess

import pytest

from corpus._gitshim import git
from capybase.candidate_ref import ANCHORS_NAMESPACE
from capybase.patch_map.partial import (
    ObligationState,
    PatchObligation,
)
from capybase.plan_oracle import (
    OracleVerdict,
    run_differential_oracle,
    summarize_oracle,
)
from capybase.replay_plan import build_replay_plan

BASE_TEXT = ("def a():\n"
             "    return 1\n"
             "\n"
             "def b():\n"
             "    return 2\n")


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


def _setup(repo, *, target_touches_f):
    (repo / "f.py").write_text(BASE_TEXT)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "checkout", "-q", "-b", "src")
    # the source: f.py line 2 -> return 10 (ON src — a real
    # commit whose parent is base, so cherry-pick has a merge
    # base; a root commit would add/add-conflict everything)
    (repo / "f.py").write_text(BASE_TEXT.replace("return 1",
                                                 "return 10"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "source")
    git(repo, "checkout", "-q", "main")
    # the target: g.py added (clean case) or the SAME line touched
    # (the conflict case)
    if target_touches_f:
        (repo / "f.py").write_text(BASE_TEXT.replace("return 1",
                                                     "return 99"))
    else:
        (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "target")
    git(repo, "checkout", "-q", "src")
    return {
        "source": _oid(repo, "rev-parse", "src"),
        "target_commit": _oid(repo, "rev-parse", "main"),
        "target_tree": _oid(repo, "rev-parse", "main^{tree}"),
    }


@pytest.fixture
def clean_repo(repo, git_backend):
    ids = _setup(repo, target_touches_f=False)
    return {"repo": repo, "git": git_backend, **ids}


@pytest.fixture
def conflict_repo(repo, git_backend):
    ids = _setup(repo, target_touches_f=True)
    return {"repo": repo, "git": git_backend, **ids}


def _plan(sim, content=("    return 10",), span=(2, 2)):
    obligations = [PatchObligation(
        obligation_id="O1", path="f.py", operation="MODIFY",
        source_span=span, target_span=span,
        preimage=("    return 1",), postimage=tuple(content),
        state=ObligationState.RESOLVED_RESIDUAL,
        replacement=tuple(content))]
    plan = build_replay_plan(
        obligations, source_commit=sim["source"],
        target_tree=sim["target_tree"],
        transport_ops={"O1": {"file": "f.py", "span": span,
                              "content": tuple(content)}})
    assert plan is not None
    return plan


def _object_count(sim) -> int:
    out = subprocess.run(
        ["git", "count-objects", "-v"], cwd=sim["repo"],
        capture_output=True, text=True, check=True).stdout
    counts = dict(line.split(": ") for line in out.splitlines()
                  if ": " in line)
    return int(counts["count"]) + int(counts["in-pack"])


def _teardown_complete(sim) -> bool:
    sessions = sim["repo"] / ".rebase-agent" / "sessions"
    anchors = subprocess.run(
        ["git", "for-each-ref", ANCHORS_NAMESPACE],
        cwd=sim["repo"], capture_output=True, text=True,
        check=True).stdout.strip()
    return (not sessions.exists()
            or not any(sessions.iterdir())) and anchors == ""


def test_the_free_correctness_example(clean_repo):
    # the plan reproduces git's own cherry-pick tree: EQUAL oids,
    # verdict CORRECT — one of the thousands of free examples
    before = _object_count(clean_repo)
    head = clean_repo["git"].head_oid()
    plan = _plan(clean_repo)
    result = run_differential_oracle(
        plan, clean_repo["git"],
        source_oid=clean_repo["source"],
        target_oid=clean_repo["target_commit"],
        case="case-1")
    assert result.verdict is OracleVerdict.CORRECT
    assert result.git_tree and result.git_tree == result.plan_tree
    assert result.main_head_after == head
    assert _object_count(clean_repo) == before
    assert _teardown_complete(clean_repo)


def test_the_mismatch_names_its_files(clean_repo):
    # the plan writes different content: the oids differ and the
    # mismatch names f.py (diffed while both trees existed)
    plan = _plan(clean_repo, content=("    return 99 ;",))
    result = run_differential_oracle(
        plan, clean_repo["git"],
        source_oid=clean_repo["source"],
        target_oid=clean_repo["target_commit"], case="case-2")
    assert result.verdict is OracleVerdict.MISMATCH
    assert result.git_tree and result.plan_tree
    assert result.git_tree != result.plan_tree
    assert any("f.py" in m for m in result.mismatch)
    assert _teardown_complete(clean_repo)


def test_the_conflicting_case_is_not_judged(conflict_repo):
    # git itself conflicts: NOT_CLEAN, no verdict, no trees — the
    # rescue's territory (RP12), never the correctness
    # denominator
    before = _object_count(conflict_repo)
    plan = _plan(conflict_repo)
    result = run_differential_oracle(
        plan, conflict_repo["git"],
        source_oid=conflict_repo["source"],
        target_oid=conflict_repo["target_commit"], case="case-3")
    assert result.verdict is OracleVerdict.NOT_CLEAN
    assert result.git_tree == "" and result.plan_tree == ""
    assert _object_count(conflict_repo) == before
    assert _teardown_complete(conflict_repo)


def test_a_structurally_failing_plan_is_an_honest_mismatch(
        clean_repo):
    plan = _plan(clean_repo, span=(99, 100))
    result = run_differential_oracle(
        plan, clean_repo["git"],
        source_oid=clean_repo["source"],
        target_oid=clean_repo["target_commit"], case="case-4")
    assert result.verdict is OracleVerdict.MISMATCH
    assert result.plan_tree == ""
    assert any("does not fit" in m for m in result.mismatch)


def test_rr_n26_a_string_mismatch_is_one_element(clean_repo):
    """RR-N-26: three infra-failure sites passed the parenthesized
    single-argument form ``mismatch=("msg")`` — a plain str, not a
    tuple — and _done's tuple(mismatch) exploded it into
    single-character elements (the reason became character soup
    exactly on the paths it exists to explain). A bogus-but-
    well-formed target tree fires the base-mint path; the reason
    now rides as ONE element."""
    plan = _plan(clean_repo)
    plan.target_tree = "0" * 40     # nonexistent tree: commit-tree fails
    result = run_differential_oracle(
        plan, clean_repo["git"],
        source_oid=clean_repo["source"],
        target_oid=clean_repo["target_commit"], case="case-rrn26")
    assert result.verdict is OracleVerdict.MISMATCH
    assert len(result.mismatch) == 1
    assert "base commit did not mint" in result.mismatch[0]


def test_the_event_payload_carries_the_metric_fields(clean_repo):
    plan = _plan(clean_repo)
    result = run_differential_oracle(
        plan, clean_repo["git"],
        source_oid=clean_repo["source"],
        target_oid=clean_repo["target_commit"], case="c/123:abcd")
    payload = result.to_event_payload()
    assert payload["case"] == "c/123:abcd"
    assert payload["verdict"] == "correct"
    assert payload["git_clean"] is True
    assert payload["tree_oid_equal"] is True
    assert payload["git_tree"] == result.git_tree
    assert payload["mismatch"] == []


def test_bogus_inputs_raise_never_fabricate_a_verdict(clean_repo):
    # the review's probes, pinned: (1) a BOGUS source oid used to
    # come back NOT_CLEAN — an infra error silently vanishing out
    # of the metric's denominator; now it RAISES (a cherry-pick
    # failure without CHERRY_PICK_HEAD is an input/object error)
    # with the teardown still complete; (2) empty inputs raise
    # ValueError — an oracle result claims a replay ran, and none
    # did
    plan = _plan(clean_repo)
    with pytest.raises(RuntimeError, match="without a conflict"):
        run_differential_oracle(
            plan, clean_repo["git"],
            source_oid="0" * 40,
            target_oid=clean_repo["target_commit"], case="bogus")
    assert _teardown_complete(clean_repo)
    with pytest.raises(ValueError, match="oracle inputs"):
        run_differential_oracle(
            plan, clean_repo["git"],
            source_oid=clean_repo["source"], target_oid="",
            case="empty")


def test_the_summary_excludes_not_clean_from_the_denominator():
    from capybase.plan_oracle import OracleResult

    def r(verdict):
        return OracleResult("c", verdict)

    summary = summarize_oracle(
        [r(OracleVerdict.CORRECT), r(OracleVerdict.CORRECT),
         r(OracleVerdict.MISMATCH), r(OracleVerdict.NOT_CLEAN)])
    assert summary.total == 4
    assert (summary.correct, summary.mismatch,
            summary.not_clean) == (2, 1, 1)
    assert summary.judged == 3          # NOT_CLEAN never judged
    assert summary.correctness_rate == 2 / 3
    # an empty corpus has NO rate — RP15's 'essentially perfect'
    # never reads a vacuous 1.0
    empty = summarize_oracle([])
    assert empty.correctness_rate is None


def test_rr18_39_merge_commit_declines_not_crashes(repo, git_backend):
    """RR18-39 (fails pre-fix): a merge-commit source_oid made git
    refuse the cherry-pick WITHOUT a sequencer state ('is a merge
    but no -m option was given') — no CHERRY_PICK_HEAD, so the
    disambiguation raised RuntimeError and killed the whole
    evaluation batch instead of classifying the case not-judged
    (probe pre-fix verbatim: RuntimeError 'cherry-pick failed
    without a conflict ... is a merge but no -m option')."""
    import subprocess
    from capybase.plan_oracle import run_differential_oracle
    from capybase.replay_plan import build_replay_plan

    # main carries a real merge commit (merge --no-ff of feat)
    (repo / "f.py").write_text(BASE_TEXT)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "x.py").write_text("X = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat work")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "feat")
    merge_oid = _oid(repo, "rev-parse", "HEAD")
    target_tree = _oid(repo, "rev-parse", "HEAD^{tree}")
    plan = build_replay_plan([], source_commit=merge_oid,
                             target_tree=target_tree)
    result = run_differential_oracle(
        plan, git_backend, source_oid=merge_oid,
        target_oid=merge_oid, case="merge-declined")
    assert result.verdict is OracleVerdict.NOT_CLEAN
    assert any("merge but no -m" in m for m in result.mismatch)
    assert _teardown_complete({"repo": repo})


def test_rr18_40_whole_file_deletion_is_not_an_empty_blob(repo,
                                                          git_backend):
    """RR18-40 (fails pre-fix): a whole-file deletion op (full-range
    span, empty content) produced new_texts[f] == [] and the
    materialization wrote join([]) == '' — a 0-byte blob staged at
    the path instead of a deletion; git's cherry-pick cleanly
    removed the file, so every clean deletion commit verdicted a
    FALSE MISMATCH 'tree differs: f.py' (probe pre-fix verbatim).
    Post-fix the empty result UNLINKS the path."""
    from capybase.plan_oracle import run_differential_oracle
    from capybase.replay_plan import build_replay_plan

    (repo / "f.py").write_text(BASE_TEXT)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    git(repo, "rm", "-q", "f.py")
    git(repo, "commit", "-qm", "delete f.py")
    source = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "target work")
    target = _oid(repo, "rev-parse", "HEAD")
    tree = _oid(repo, "rev-parse", "HEAD^{tree}")
    ob = PatchObligation(
        obligation_id="O1", path="f.py", operation="DELETE",
        # RR24-51: the span is (1, 5) — the file's honest line
        # count. The pin's original (1, 6) was authored against the
        # oracle's PHANTOM trailing "" (split("\n") of a POSIX
        # blob), which RR24-51 removed: the oracle now reads the
        # same 5 lines plan_simulate always read (RR20-50's law),
        # and a 6-line span on a 5-line file honestly declines.
        source_span=(1, 5), target_span=(1, 5),
        preimage=tuple(BASE_TEXT.splitlines()), postimage=(),
        state=ObligationState.TRANSPORTED, replacement=())
    plan = build_replay_plan(
        [ob], source_commit=source, target_tree=tree,
        transport_ops={"O1": {"file": "f.py", "span": (1, 5),
                              "content": ()}})
    result = run_differential_oracle(
        plan, git_backend, source_oid=source, target_oid=target,
        case="whole-file-delete")
    assert result.verdict is OracleVerdict.CORRECT
    assert result.git_tree == result.plan_tree
    assert _teardown_complete({"repo": repo})


def test_rr24_51_phantom_eof_line_no_longer_corrupts_the_tree(repo,
                                                              git_backend):
    """RR24-51 (fails pre-fix at the reason): the oracle was the
    lone reader still splitting raw — a POSIX blob's phantom
    trailing "" inflated its line count past plan_simulate's
    (RR20-50), so a span authored in the PHANTOM coordinate system
    (end = 6 on a 5-line file) applied and CONSUMED the phantom:
    the join-back wrote a NOEOL blob against git's POSIX tree — a
    FALSE 'tree differs' mismatch with zero content difference.
    Post-fix the phantom is gone; the invalid span honestly
    declines with the structural reason (the same law simulate
    already followed), and an honest last-line span round-trips
    the trailing newline to tree parity."""
    from capybase.plan_oracle import run_differential_oracle
    from capybase.replay_plan import build_replay_plan

    MOD = BASE_TEXT.replace("return 2", "return 20")
    (repo / "f.py").write_text(BASE_TEXT)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text(MOD)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "edit the last line")
    source = _oid(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "target work")
    target = _oid(repo, "rev-parse", "HEAD")
    tree = _oid(repo, "rev-parse", "HEAD^{tree}")

    def _ob(span):
        return PatchObligation(
            obligation_id="O1", path="f.py", operation="MODIFY",
            source_span=span, target_span=span,
            preimage=("    return 2",),
            postimage=("    return 20",),
            state=ObligationState.RESOLVED_RESIDUAL,
            replacement=("    return 20",))

    # the phantom-coordinate span honestly declines (pre-fix it
    # APPLIED, consumed the phantom, and wrote a NOEOL blob — the
    # false 'tree differs: f.py')
    bad = build_replay_plan(
        [_ob((5, 6))], source_commit=source, target_tree=tree,
        transport_ops={"O1": {"file": "f.py", "span": (5, 6),
                              "content": ("    return 20",)}})
    res_bad = run_differential_oracle(
        bad, git_backend, source_oid=source, target_oid=target,
        case="phantom-span")
    assert res_bad.verdict is OracleVerdict.MISMATCH
    assert any("does not fit" in m for m in res_bad.mismatch)
    assert not any("tree differs" in m for m in res_bad.mismatch)

    # the honest last-line span round-trips the trailing newline:
    # plan tree == git's cherry-pick tree, verdict CORRECT
    good = build_replay_plan(
        [_ob((5, 5))], source_commit=source, target_tree=tree,
        transport_ops={"O1": {"file": "f.py", "span": (5, 5),
                              "content": ("    return 20",)}})
    res_good = run_differential_oracle(
        good, git_backend, source_oid=source, target_oid=target,
        case="honest-span")
    assert res_good.verdict is OracleVerdict.CORRECT
    assert res_good.git_tree == res_good.plan_tree
