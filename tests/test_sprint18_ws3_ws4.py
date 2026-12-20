"""Sprint 18 WS3: deletion-respect swap (pre-stage resurrection repair).

tokio-0037/0046 shape: every conflict unit resolves correctly
(current_only), but git's auto-merge context OUTSIDE the markers
re-introduces content the upstream branch deleted. The end-of-rebase
resurrection scan stops the rebase — correct, but too late to repair. The
deletion-respect swap runs PRE-STAGE (merge-index stages still readable):
when the buffer carries upstream-deleted blocks and is otherwise the
upstream side, swap in the verified upstream side.
"""

from __future__ import annotations

from pathlib import Path

from capybase.config import Config
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator

from tests.conftest import git
from tests.multistep_builder import CommitEdit, build_multistep_rebase
from capybase.adapters.parsers import parse_marker_blocks


DEAD_BLOCK = "\n".join(f"def dead_{i}():\n    return {i}" for i in range(4))
# A realistic live region: enough unique lines that the dead block is a small
# fraction of the buffer (tokio-0037: 12 dead lines vs ~200 live lines).
LIVE = "\n".join(f"live_{i} = {i}" for i in range(90))
BASE = f"{LIVE}\n\n{DEAD_BLOCK}\n\ntail = 2\n"
CUR = f"{LIVE}\n\ntail = 2\n"                      # upstream deleted the block
REP = f"{LIVE}\n\n{DEAD_BLOCK}\n\ntail = 3\n"     # replayed kept it + edit
# The PURE-resurrection buffer: upstream plus the deleted block, and nothing
# else — the only shape the swap may act on. REP is NOT it: REP also carries
# the replayed commit's own edit (`tail = 3`), which no finding explains.
PURE = CUR.replace("tail = 2", f"\n{DEAD_BLOCK}\ntail = 2")


def _repo_at_conflict(repo: Path) -> None:
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": BASE},
        feat_commits=[CommitEdit("feat: keep block + edit tail",
                                 {"app.py": REP})],
        main_commits=[CommitEdit("main: delete dead block",
                                 {"app.py": CUR})],
        stop_early=True,
    )


def _unit(repo: Path) -> ConflictUnit:
    worktree = (repo / "app.py").read_text()
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=REP),
        original_worktree_text=worktree, marker_span=(2, 4),
    )


def _orch(repo: Path) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


def test_swap_replaces_context_resurrection(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    # The buffer the per-unit flow produced: correct current_only units, but
    # git's auto-merge context carried the dead block back in.
    assert PURE == CUR.replace("tail = 2", f"\n{DEAD_BLOCK}\ntail = 2")
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is not None, "context resurrection should swap to upstream"
    assert out[0][1].resolved_text == CUR
    assert out[0][1].provenance == "deterministic_source_current_only"
    events = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap" in events
    probe = next(e.payload for e in orch.journal.read_events()
                 if e.event_type == "deletion_respect_swap_probe")
    assert (probe["foreign_lines"], probe["missing_lines"]) == (0, 0)


def test_no_swap_when_buffer_is_clean(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    assert orch._try_deletion_respect_swap(
        "app.py", "python", [unit], CUR) is None
    # no probe event either — nothing resurrected
    events = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap_probe" not in events


def test_no_swap_for_woven_merge(tmp_path: Path):
    """A buffer weaving REAL replayed-side features (not just git context)
    must not be swapped: containment in the upstream side is too low, the
    end-of-rebase scan decides."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    woven = (
        "live = 1\n"
        + "replayed_feature = True\n" * 20  # substantial replayed-side content
        + f"\n{DEAD_BLOCK}\ntail = 3\n"
    )
    assert orch._try_deletion_respect_swap(
        "app.py", "python", [unit], woven) is None


# ---------------------------------------------------------------------------
# The swap's warrant: upstream plus the detected blocks, and nothing else
# ---------------------------------------------------------------------------


def _declines(orch: Orchestrator) -> dict:
    declined = [e.payload for e in orch.journal.read_events()
                if e.event_type == "deletion_respect_swap_declined"]
    assert len(declined) == 1, declined
    assert declined[0]["reason"] == "buffer_beyond_upstream"
    return declined[0]


def test_no_swap_when_a_small_replayed_edit_rides_the_resurrection(
        tmp_path: Path):
    """php-history-0017's shape in miniature: the buffer is upstream plus
    the resurrected block PLUS the replayed commit's own edit. The edit is
    a rounding error against the file (containment ~0.99) — the old ratio
    let the swap fire and the edit was silently dropped. The swap's warrant
    is "upstream plus the detected blocks, and nothing else": one line
    beyond it declines, and the edit stays in the buffer."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    assert "tail = 3" in REP and "tail = 3" not in CUR
    assert orch._try_deletion_respect_swap("app.py", "python", [unit], REP) is None
    d = _declines(orch)
    # the edit replaced one upstream line: one foreign, one missing
    assert (d["foreign_lines"], d["missing_lines"]) == (1, 1)
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap" not in kinds
    assert "deletion_respect_swap_reverted" not in kinds


def test_no_swap_when_the_buffer_dropped_an_upstream_line(tmp_path: Path):
    """The other direction: a line upstream has that the buffer lacks is a
    deletion the replayed side made — the swap would silently undo it."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    dropped = PURE.replace("live_7 = 7\n", "")
    assert "live_7 = 7" in CUR and "live_7 = 7" not in dropped
    assert orch._try_deletion_respect_swap(
        "app.py", "python", [unit], dropped) is None
    d = _declines(orch)
    assert (d["foreign_lines"], d["missing_lines"]) == (0, 1)


def test_no_swap_when_an_upstream_move_is_read_as_a_resurrection(
        tmp_path: Path):
    """Upstream MOVES a helper (and changes one line of it on the way): the
    diff reports the old position as a clean deletion, the detector finds
    the block's lines "back" in the buffer — they are upstream's own, at
    the new position — and a buffer carrying a small replayed fix elsewhere
    reads as ~99% upstream. Nothing was resurrected; the only thing the
    swap would have changed is dropping the replayed fix."""
    from capybase.merge_intent import detect_resurrection

    live = "\n".join(f"live_{i} = {i}" for i in range(60))
    helper = "\n".join(f"def helper_{i}():\n    work({i})" for i in range(10))
    moved = helper.replace("work(3)", "work(33)")
    base = f"{live}\n\n{helper}\n\nfinish = 1\n"
    # upstream moved the helper above the live region AND edited the tail
    cur = f"{moved}\n\n{live}\n\nfinish = 3\n"
    # the replayed commit: one fix line among the live ones, plus its own
    # edit of the tail — the two tail edits are what makes the rebase stop
    rep = (base.replace("live_9 = 9", "live_9 = 9  # fixed")
              .replace("finish = 1", "finish = 2"))
    # the per-unit flow resolved the tail conflict upstream's way; what is
    # left beyond upstream is exactly the replayed commit's fix line
    buffer = cur.replace("live_9 = 9", "live_9 = 9  # fixed")
    findings = detect_resurrection(base, cur, buffer)
    assert [f.block_line_count for f in findings] == [20]
    assert findings[0].coverage >= 0.85

    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": base},
        feat_commits=[CommitEdit("feat: fix", {"app.py": rep})],
        main_commits=[CommitEdit("main: move helper", {"app.py": cur})],
        stop_early=True,
    )
    worktree = (repo / "app.py").read_text()
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=worktree, marker_span=(2, 4),
    )
    orch = _orch(repo)
    assert orch._try_deletion_respect_swap(
        "app.py", "python", [unit], buffer) is None
    d = _declines(orch)
    assert (d["foreign_lines"], d["missing_lines"]) == (1, 1)


def test_beyond_upstream_is_exact_over_normalized_nonblank_lines():
    from capybase.merge_intent import beyond_upstream, detect_resurrection

    findings = detect_resurrection(BASE, CUR, PURE)
    assert [f.block_line_count for f in findings] == [8]
    assert beyond_upstream(PURE, CUR, findings) == (0, 0)
    # re-indented / extra-blank-line variants of upstream are still upstream
    reindented = "\n".join(
        f"    {ln}" if ln.strip() else ln for ln in PURE.splitlines()) + "\n\n"
    assert beyond_upstream(reindented, CUR, findings) == (0, 0)
    # a PARTIAL resurrection is within the warrant too
    half = CUR.replace("tail = 2",
                       "\n" + "\n".join(DEAD_BLOCK.splitlines()[:6]) + "\ntail = 2")
    assert beyond_upstream(half, CUR, findings) == (0, 0)
    assert beyond_upstream(REP, CUR, findings) == (1, 1)        # tail = 3
    assert beyond_upstream(CUR, CUR, findings) == (0, 0)


def test_no_swap_when_detection_disabled(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    cfg = Config()
    cfg.model.model = "fake"
    cfg.validation.enable_resurrection_detection = False
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    unit = _unit(repo)
    buffer = CUR.replace("tail = 2", f"\n{DEAD_BLOCK}\ntail = 2")
    assert orch._try_deletion_respect_swap(
        "app.py", "python", [unit], buffer) is None


# ---------------------------------------------------------------------------
# Sprint 18 WS4: side-collapse guard (sea-orm-0027 class)
# ---------------------------------------------------------------------------

COLLAPSE_BASE = "\n".join(f"orig_{i} = {i}" for i in range(40)) + "\n"
COLLAPSE_CUR = "\n".join(f"cur_{i} = {i}" for i in range(30)) + "\n" + \
    "\n".join(f"orig_{i} = {i}" for i in range(30, 40)) + "\n"   # rewrote 75%
COLLAPSE_REP = "\n".join(f"rep_{i} = {i}" for i in range(28)) + "\n" + \
    "\n".join(f"orig_{i} = {i}" for i in range(28, 40)) + "\n"   # rewrote 70%


def _collapse_repo(repo: Path) -> None:
    """Both sides rewrote most of a 40-line file (deep in the woven band);
    git stops at the conflict."""
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": COLLAPSE_BASE},
        feat_commits=[CommitEdit("feat: rewrite most", {"app.py": COLLAPSE_REP})],
        main_commits=[CommitEdit("main: rewrite more", {"app.py": COLLAPSE_CUR})],
        stop_early=True,
    )


def _collapse_unit(repo: Path) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=COLLAPSE_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=COLLAPSE_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=COLLAPSE_REP),
        original_worktree_text=(repo / "app.py").read_text(),
        marker_span=(0, 5),
    )


def test_detect_side_collapse_fires_on_verbatim_side():
    from capybase.orchestrator import _detect_side_collapse
    det = _detect_side_collapse(COLLAPSE_BASE, COLLAPSE_CUR, COLLAPSE_REP,
                                COLLAPSE_REP)  # buffer = replayed verbatim
    assert det is not None and det["collapsed_to"] == "replayed"
    assert det["current_new_kept"] <= 0.10


def test_detect_side_collapse_declines_on_woven_merge():
    from capybase.orchestrator import _detect_side_collapse
    woven = ("\n".join(f"cur_{i} = {i}" for i in range(15)) + "\n"
             + "\n".join(f"rep_{i} = {i}" for i in range(14)) + "\n"
             + "\n".join(f"orig_{i} = {i}" for i in range(28, 40)) + "\n")
    assert _detect_side_collapse(COLLAPSE_BASE, COLLAPSE_CUR, COLLAPSE_REP,
                                 woven) is None


def test_detect_side_collapse_declines_outside_both_rewrite():
    """One side barely touched the file (small loser churn): verbatim winner
    picks are frequently correct there (79 corpus cases) — no collapse."""
    from capybase.orchestrator import _detect_side_collapse
    small_edit = COLLAPSE_BASE.replace("orig_0 = 0", "orig_0 = 42")
    det = _detect_side_collapse(COLLAPSE_BASE, COLLAPSE_REP, small_edit,
                                COLLAPSE_REP)
    assert det is None


class _AdjClient:
    """Engine client whose subsumption adjudication verdict is scripted."""

    def __init__(self, payload: str):
        self._payload = payload

    def complete(self, messages, **kw):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=self._payload)


def _collapse_orch(repo: Path, adj_payload: str | None):
    from capybase.resolution_engine import ResolutionEngine
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    engine = (ResolutionEngine(cfg.model, client=_AdjClient(adj_payload))
              if adj_payload is not None else None)
    return Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)


class _StepResult:
    escalated = False
    reason: str | None = None
    step_index = 1


def test_collapse_guard_escalates_on_keep_verdict(tmp_path: Path):
    import json as _json
    repo = tmp_path / "r"
    repo.mkdir()
    _collapse_repo(repo)
    orch = _collapse_orch(
        repo, _json.dumps({"verdict": "keep", "confidence": 0.9,
                           "reason": "current's rewrite adds real API"}))
    unit = _collapse_unit(repo)
    res = _StepResult()
    fired = orch._check_side_collapse("app.py", "python", [unit],
                                      COLLAPSE_REP, res)
    assert fired and res.escalated
    assert "side collapse" in res.reason and "current" in res.reason
    events = [e.event_type for e in orch.journal.read_events()]
    assert "side_collapse_probe" in events
    assert "side_collapse_adjudicated" in events


def test_collapse_guard_accepts_on_superseded_verdict(tmp_path: Path):
    import json as _json
    repo = tmp_path / "r"
    repo.mkdir()
    _collapse_repo(repo)
    orch = _collapse_orch(
        repo, _json.dumps({"verdict": "superseded", "confidence": 0.9,
                           "reason": "replayed subsumes current"}))
    unit = _collapse_unit(repo)
    res = _StepResult()
    assert not orch._check_side_collapse("app.py", "python", [unit],
                                         COLLAPSE_REP, res)
    assert not res.escalated


def test_collapse_guard_accepts_without_endpoint(tmp_path: Path):
    """No endpoint → adjudication unavailable → conservative accept (the
    guard must not hard-escalate on churn numbers alone)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _collapse_repo(repo)
    orch = _collapse_orch(repo, adj_payload=None)
    unit = _collapse_unit(repo)
    res = _StepResult()
    assert not orch._check_side_collapse("app.py", "python", [unit],
                                         COLLAPSE_REP, res)
    assert not res.escalated



def test_first_empty_oversized_prompt_skips_retries(tmp_path: Path):
    """A >= 6K-token prompt whose first LLM response is EMPTY goes straight
    to deterministic recovery — one model call total, not 30-60s of retries
    on a prompt the endpoint will never answer."""
    import json as _json
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.resolution_engine import ResolutionEngine

    class _EmptyClient:
        calls = 0

        def complete(self, messages, **kw):
            type(self).calls += 1
            return LLMResponse(text="")

    # The CONFLICT BLOCK must be huge (the estimator measures the block,
    # not the file): both sides rewrite all ~700 long lines so the whole
    # file is one marker hunk ≈ 40K chars ≈ 10K estimated tokens.
    base = "\n".join(
        f'value_{i:04d} = "x" * 40 + "{i}"' for i in range(700)) + "\n"
    rep = "\n".join(
        f'repval_{i:04d} = "y" * 40 + "{i}"' for i in range(700)) + "\n"
    cur = "\n".join(
        f'curval_{i:04d} = "z" * 40 + "{i}"' for i in range(700)) + "\n"

    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": base},
        feat_commits=[CommitEdit("feat: rewrite", {"app.py": rep})],
        main_commits=[CommitEdit("main: rewrite", {"app.py": cur})],
        stop_early=True,
    )
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False      # reach the LLM path
    engine = ResolutionEngine(cfg.model, client=_EmptyClient())
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    result = orch.run()
    # The oversized empty fast-fail fired and recovered deterministically.
    empties = [e.payload for e in orch.journal.read_events()
               if e.event_type == "llm_empty_fragment"]
    assert empties and empties[0]["oversized"] is True
    assert empties[0]["token_estimate"] >= 6000
    # Exactly ONE generation round — count context_built events (client
    # calls also include the side-collapse guard's adjudication of the
    # recovered verbatim side, which is a legitimate consult). The pre-fix
    # flow burned a full retry ladder: 3 rounds of regeneration.
    rounds = [e for e in orch.journal.read_events()
              if e.event_type == "context_built"]
    assert len(rounds) == 1, (
        f"retries must be skipped on the oversized arm; saw {len(rounds)} "
        f"generation rounds")
    assert not result.escalated


# ---------------------------------------------------------------------------
# Sprint 18 (post-validation): transport failures never feed the side pick
# ---------------------------------------------------------------------------

def test_transport_failure_does_not_become_a_side_pick(tmp_path: Path):
    """A request that never completed (failure_kind=request_failed) must NOT
    trigger the first-empty fast-fail's deterministic side pick — the endpoint
    expressed no opinion about the conflict. s18 validation: sea-orm-0027
    shipped a one-side merge (ORACLE_DIVERGENT) during a transient network
    outage because the empty-fallback mistook "no route to host" for an empty
    model verdict. Expected now: escalate honestly after the retry ladder."""
    from capybase.resolution_engine import ResolutionEngine

    class _DeadClient:
        def complete(self, messages, **kw):
            raise ConnectionError("no route to host (simulated outage)")

    base = "def parse():\n    return 1\n"
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"cfg.py": base},
        feat_commits=[CommitEdit("feat: bump", {"cfg.py": "def parse():\n    return 2\n"})],
        main_commits=[CommitEdit("main: bump too", {"cfg.py": "def parse():\n    return 99\n"})],
        stop_early=True,
    )
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False      # reach the LLM path
    engine = ResolutionEngine(cfg.model, client=_DeadClient())
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    result = orch.run()
    # No deterministic side pick happened on a transport failure...
    accepts = [e.payload for e in orch.journal.read_events()
               if e.event_type == "candidate_accepted"]
    assert not any(a.get("via") == "empty_fast_fail" for a in accepts), (
        "a transport failure must never be converted into a side pick")
    # ...and the empty-fragment journal (if any) records the true cause.
    frags = [e.payload for e in orch.journal.read_events()
             if e.event_type == "llm_empty_fragment"]
    assert all(f.get("failure_kind") == "request_failed" for f in frags)
    # The honest outcome during an outage: escalation, not a silent merge.
    assert result.escalated


# ---------------------------------------------------------------------------
# EXTEND-95: the deletion-respect PRUNE arm (the mirror shape).
# clickhouse-0013: current is a pure DELETION side, replayed is the REWRITE;
# the buffer carries replayed's rewrite but resurrects current's deleted
# blocks. The swap arm declines (buffer not >=0.90 in current — correctly,
# its side-swap would install the pre-rewrite upstream file); the prune arm
# removes the resurrected blocks: replayed minus current's deletions — the
# formula that reproduces the human oracle at 0.998 token-Jaccard.
# ---------------------------------------------------------------------------

# The mirror fixture: current DELETES the dead block; replayed REWRITES
# (keeps the block region's old content and adds new lines).
M_LIVE = "\n".join(f"live_{i} = {i}" for i in range(90))
M_BASE = f"{M_LIVE}\n\n{DEAD_BLOCK}\n\ntail = 2\n"
M_CUR = f"{M_LIVE}\n\ntail = 2\n"                      # pure deletion side
M_REP = (f"{M_LIVE}\n\n{DEAD_BLOCK}\n\nnew_rewrite_1 = 1\n"
         f"new_rewrite_2 = 2\n\ntail = 3\n")           # rewrite + kept block


def _mirror_repo(repo: Path) -> None:
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": M_BASE},
        feat_commits=[CommitEdit("feat: rewrite + keep", {"app.py": M_REP})],
        main_commits=[CommitEdit("main: delete dead block",
                                 {"app.py": M_CUR})],
        stop_early=True,
    )


def _mirror_unit(repo: Path) -> ConflictUnit:
    worktree = (repo / "app.py").read_text()
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=M_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=M_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=M_REP),
        original_worktree_text=worktree, marker_span=(2, 4),
    )


def test_prune_repairs_replayed_side_resurrection(tmp_path: Path):
    """Buffer = replayed verbatim (resurrects current's deletions) → the
    prune arm returns replayed-minus-deletions: dead block gone, replayed's
    NEW rewrite lines kept."""
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)
    out = orch._try_deletion_respect_swap(
        "app.py", "python", [unit], M_REP)  # buffer IS the replayed side
    assert out is not None
    text = out[0][1].resolved_text
    assert "dead_0" not in text and "dead_3" not in text   # deletions honored
    assert "new_rewrite_1" in text and "new_rewrite_2" in text  # rewrite kept
    assert out[0][1].model_name == "deletion_respect_prune"


def test_no_prune_for_woven_buffer(tmp_path: Path):
    """A buffer not >=0.90 contained in replayed (a real woven merge) is
    neither arm's shape → None."""
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)
    woven = f"{M_LIVE}\n\nwoven_new = 42\n\ntail = 3\n"
    assert orch._try_deletion_respect_swap("app.py", "python", [unit], woven) is None


def test_no_prune_when_resurrection_partial(tmp_path: Path):
    """The dead block only PARTIALLY resurrected → no exact run → decline
    (the collapse guard's adjudication remains the honest outcome)."""
    from capybase.merge_intent import find_block_run, detect_resurrection
    # sanity: partial block (half the lines) is detected as a finding but
    # not locatable as an exact run
    partial = "\n".join(DEAD_BLOCK.splitlines()[:2])
    assert find_block_run(f"x()\n{partial}\ny()\n", DEAD_BLOCK) is None
    assert find_block_run(f"x()\n{DEAD_BLOCK}\ny()\n", DEAD_BLOCK) == (1, 1 + len(DEAD_BLOCK.splitlines()))
    # end-to-end: a buffer whose resurrection is partial declines.
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)
    half_block = "\n".join(DEAD_BLOCK.splitlines()[:2])
    buf = f"{M_LIVE}\n\n{half_block}\n\nnew_rewrite_1 = 1\n\ntail = 3\n"
    assert detect_resurrection(M_BASE, M_CUR, buf) == []
    assert orch._try_deletion_respect_swap("app.py", "python", [unit], buf) is None


def test_collapse_guard_skips_prune_provenance(tmp_path: Path):
    """A buffer accepted via deletion_respect_prune is one-sided BY
    CONSTRUCTION with the deletion side honored — the guard must not
    re-adjudicate it (clickhouse-0013: the 2-1 split would veto the oracle
    at 0.998)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)
    pruned = M_REP.replace(DEAD_BLOCK + "\n\n", "")
    accepted = [(unit, type("C", (), {
        "model_name": "deletion_respect_prune",
        "flagged_by_preservation_heuristic": False,
        "resolved_text": pruned})())]
    # _StepResult shim (same as the guard tests above)
    class _R:
        escalated = False
        reason = ""
        step_index = 1
    from capybase.verification import VerificationEngine
    orch.verification = VerificationEngine.__new__(VerificationEngine)
    assert orch._check_side_collapse(
        "app.py", "python", [unit], pruned, _R(), accepted=accepted) is False


def test_prune_handles_interleaved_resurrection(tmp_path):
    """A rewrite that WOVE the deleted block's lines among new content (the
    real clickhouse-0013 shape: 2 of 6 blocks non-contiguous) — span removal
    declines per-block, multiset line removal honors the deletion (one
    occurrence per deleted line), and the compile gate still protects."""
    from capybase.merge_intent import find_block_run
    dead_lines = DEAD_BLOCK.splitlines()
    # The REWRITE itself wove the old block's lines among new additions —
    # the replayed side IS the interleaving (real 0013 shape: 2 of 6 blocks).
    woven_rep = (
        f"{M_LIVE}\n\n"
        f"{dead_lines[0]}\nnew_a = 1\n"
        f"{dead_lines[1]}\nnew_b = 2\n"
        f"{dead_lines[2]}\nnew_c = 3\n"
        f"{dead_lines[3]}\nnew_d = 4\n"
        f"{dead_lines[4]}\nnew_e = 5\n"
        f"{dead_lines[5]}\nnew_f = 6\n"
        f"{dead_lines[6]}\nnew_g = 7\n"
        f"{dead_lines[7]}\nnew_h = 8\n"
        "\ntail = 3\n"
    )
    assert find_block_run(woven_rep, DEAD_BLOCK) is None  # not contiguous
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": M_BASE},
        feat_commits=[CommitEdit("feat: woven rewrite", {"app.py": woven_rep})],
        main_commits=[CommitEdit("main: delete dead block",
                                 {"app.py": M_CUR})],
        stop_early=True,
    )
    worktree = (repo / "app.py").read_text()
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=M_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=M_CUR),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=woven_rep),
        original_worktree_text=worktree, marker_span=(2, 4),
    )
    orch = _orch(repo)
    # Buffer = the woven replayed side verbatim.
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], woven_rep)
    assert out is not None
    text = out[0][1].resolved_text
    for dl in dead_lines:
        assert dl not in text, dl          # every deleted line honored
    for keep in ("new_a = 1", "new_h = 8", "live_0 = 0", "tail = 3"):
        assert keep in text                # the rewrite's additions survive


# ---------------------------------------------------------------------------
# EXTEND-96: the empty-side fragment rule. zenodo-0027: a mid-expression
# fragment with an EMPTY current block side; the oracle keeps the deletion
# (correct answer ""); the model reasoned correctly but its whole-statement
# shape broke the splice. classify_side discriminates deterministically.
# ---------------------------------------------------------------------------

E_BASE = (
    "def run():\n"
    "    x = call(\n"
    "        a=1,\n"
    "        grad=old_style(\n"
    "            [1, 2, 3],\n"
    "            dtype=floatX,\n"
    "        ),\n"
    "        b=2,\n"
    "    )\n"
    "    return x\n"
)
E_CUR_DELETED = (            # pure-deletion side: dropped the grad kwarg
    "def run():\n"
    "    x = call(\n"
    "        a=1,\n"
    "        b=2,\n"
    "    )\n"
    "    return x\n"
)
E_REP = (                    # replayed modified the kwarg (a LIGHT edit)
    "def run():\n"
    "    x = call(\n"
    "        a=1,\n"
    "        grad=new_style(\n"
    "            [1, 2, 3],\n"
    "            dtype=floatX,\n"
    "        ),\n"
    "        b=2,\n"
    "    )\n"
    "    return x\n"
)


def _empty_side_repo(repo: Path, *, cur_text: str, rep_text: str,
                     cur_other_file: str | None = None) -> None:
    """Repo whose conflict file has ONE block with an EMPTY current side.

    ``cur_other_file``: when given, the main commit touches ONLY that
    unrelated file's content (so app.py's current stage stays byte-equal to
    base — the "unchanged deleter" premise — while the commit itself is
    non-empty).
    """
    git(repo, "init", "-q", "-b", "main")
    if cur_other_file is not None:
        main_edit = {"other.py": cur_other_file}
    else:
        main_edit = {"app.py": cur_text}
    build_multistep_rebase(
        repo,
        base_files={"app.py": E_BASE, "other.py": "o = 0\n"},
        feat_commits=[CommitEdit("feat: modify kwarg", {"app.py": rep_text})],
        main_commits=[CommitEdit("main: drop kwarg", main_edit)],
        stop_early=True,
    )


def _empty_side_unit(repo: Path, *, cur_block: str, rep_block: str) -> ConflictUnit:
    worktree = (repo / "app.py").read_text()
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=E_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_block),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_block),
        original_worktree_text=worktree,
        marker_span=parse_marker_blocks(worktree)[0].span,
    )


def test_empty_side_rule_honors_coherent_deletion(tmp_path: Path):
    """File-level current is a PURE DELETION -> the empty block side is the
    side's coherent intent -> winner '' (the 0027 oracle answer)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    unit = _empty_side_unit(repo, cur_block="", rep_block="grad=new_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),")
    out = orch._try_empty_side_fragment(unit)
    assert out is not None
    assert out.accepted.resolved_text == ""
    assert out.accepted.provenance == "deterministic_empty_side"


def test_empty_side_rule_insertion_wins_when_deleter_unchanged(tmp_path: Path):
    """File-level current UNCHANGED (its empty block side is incidental —
    replayed inserted content) -> winner = replayed's block text.

    A real git conflict with an UNCHANGED current side cannot exist (git
    auto-merges; app.py would never be unmerged) — the arm is defensive
    coverage for odd stage shapes, so the stage sides are injected directly
    rather than built as a repo."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    from capybase.adapters.parsers import parse_marker_blocks
    _d3 = ("def run():\n"
           "<<<<<<< A\n"
           "=======\n"
           "        grad=new_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),\n"
           ">>>>>>> B\n")
    _blocks = parse_marker_blocks(_d3)
    # synthesize the base section the default-style marker lacks
    _blocks[0].__dict__['base_text'] = _blocks[0].replayed_text.replace(
        "new_style", "old_style")
    orch.config.features.llm_critic = False  # no endpoint in tests
    orch.verification.config.enable_verifier_model = False
    orch._empty_side_stage_sides = lambda path: (
        {"current": E_BASE, "replayed": E_REP}, E_BASE, _blocks)
    unit = _empty_side_unit(repo, cur_block="", rep_block="grad=new_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),")
    out = orch._try_empty_side_fragment(unit)
    assert out is not None
    assert "new_style" in out.accepted.resolved_text


def test_empty_side_rule_declines_when_deleter_modified(tmp_path: Path):
    """File-level current MODIFIED elsewhere too — the empty block side's
    meaning is ambiguous -> decline (LLM decides, as before). Stages are
    injected (a real repo for this shape merges cleanly, so no conflict
    exists to build); the worktree text is synthetic marker-laden."""
    cur_modified = E_BASE.replace("return x", "return x + 1")
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    _d3 = ("def run():\n<<<<<<< A\n=======\n"
           "        grad=new_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),\n"
           ">>>>>>> B\n")
    _blocks = parse_marker_blocks(_d3)
    _blocks[0].__dict__['base_text'] = _blocks[0].replayed_text.replace(
        "new_style", "old_style")
    orch._empty_side_stage_sides = lambda path: (
        {"current": cur_modified, "replayed": E_REP}, E_BASE, _blocks)
    worktree = _d3  # synthetic marker-laden worktree
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=E_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="grad=new_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),"),
        original_worktree_text=worktree,
        marker_span=parse_marker_blocks(worktree)[0].span,
    )
    assert orch._try_empty_side_fragment(unit) is None

def test_empty_side_rule_needs_one_empty_side(tmp_path: Path):
    """Both sides non-empty -> not this rule's shape -> None."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    unit = _empty_side_unit(repo, cur_block="grad=old_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),",
                            rep_block="grad=new_style(\n            [1, 2, 3],\n            dtype=floatX,\n        ),")
    assert orch._try_empty_side_fragment(unit) is None


def test_empty_side_rule_declines_large_regions(tmp_path: Path):
    """The clickhouse-0013 regression pin: a LARGE non-empty block side
    (216-line rewrite units) must NOT be emptied — those regions belong to
    the keep-block / deletion-respect-prune path (the oracle keeps the
    rewrite minus pruned deletions; emptying them regressed 0013 from PASS
    1.00 to NEAR 0.85). Only fragments fire the rule."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    big_block = "\n".join(f"rewrite_line_{i}(new, json, serialize)" for i in range(30))
    unit = _empty_side_unit(repo, cur_block="", rep_block=big_block)
    assert orch._try_empty_side_fragment(unit) is None


# ---------------------------------------------------------------------------
# s27-71 (fifth-pass review D1): the absorbed-side arm's "pristine region"
# must be pristine — sibling units' unresolved conflict blocks are NOT
# decided text, and the containment must be line-anchored (a 2-line idiom
# block must not match fragments of unrelated adjacent outside lines).
# ---------------------------------------------------------------------------

_ABS_OTHER = "alpha_one()\nalpha_two()\n"


def _absorbed_unit(repo: Path, worktree: str, rep_block: str,
                   siblings: list | None = None) -> ConflictUnit:
    from capybase.adapters.parsers import parse_marker_blocks as _pmb
    u = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=E_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_block),
        original_worktree_text=worktree,
        marker_span=_pmb(worktree)[0].span,
    )
    if siblings is not None:
        u.structural_metadata["sibling_units"] = siblings
    return u


def _absorbed_stages(orch, other_text: str = _ABS_OTHER):
    """Unchanged-deleter shape: current stage == base (classify_side
    'unchanged' → insertion wins when the absorbed arm declines). The
    diff3 block's other side must CONTAIN the unit's other_block tokens
    (the parent-block subset contract) or the jaccard gate declines."""
    from capybase.adapters.parsers import parse_marker_blocks as _pmb
    _d3 = ("def run():\n<<<<<<< A\n=======\n"
           + other_text +
           ">>>>>>> B\n")
    _blocks = _pmb(_d3)
    # base == other side verbatim (jaccard 1.0 — a keep, the lightest
    # possible edit; anything less declines at the 0.6 gate)
    _blocks[0].__dict__["base_text"] = other_text
    _rep_file = E_BASE + other_text          # replayed file adds the block
    orch._empty_side_stage_sides = lambda path: (
        {"current": E_BASE, "replayed": _rep_file}, E_BASE, _blocks)


def test_absorbed_side_fires_on_true_absorption(tmp_path: Path):
    """Positive control: the other side's lines exist verbatim as plain
    OUTSIDE lines (the duckdb-0013 shape) → suppressed to empty."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    orch.config.features.llm_critic = False
    orch.verification.config.enable_verifier_model = False
    _absorbed_stages(orch)
    worktree = ("top = 0\n"
                "<<<<<<< ours\n"
                "=======\n"
                + _ABS_OTHER +
                ">>>>>>> theirs\n"
                "mid = 1\n"
                "alpha_one()\n"
                "alpha_two()\n"
                "end = 3\n")
    unit = _absorbed_unit(repo, worktree, _ABS_OTHER)
    out = orch._try_empty_side_fragment(unit)
    assert out is not None
    assert out.accepted.resolved_text == ""


def test_absorbed_side_ignores_sibling_conflict_blocks(tmp_path: Path):
    """s27-71 D1: the other side's content sits ONLY inside a SIBLING
    unit's unresolved conflict block — not decided pristine text (the
    sibling may resolve the other way and drop it). The old arm read the
    sibling block as 'already absorbed elsewhere' and suppressed to empty;
    the fix excludes sibling spans, so insertion wins instead."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    orch.config.features.llm_critic = False
    orch.verification.config.enable_verifier_model = False
    _absorbed_stages(orch)
    from capybase.adapters.parsers import parse_marker_blocks as _pmb
    worktree = ("top = 0\n"
                "<<<<<<< ours\n"
                "=======\n"
                + _ABS_OTHER +
                ">>>>>>> theirs\n"
                "mid = 1\n"
                "<<<<<<< ours\n"
                + _ABS_OTHER +          # inside the SIBLING's current side
                "beta_other()\n"
                "=======\n"
                "gamma()\n"
                ">>>>>>> theirs\n"
                "end = 3\n")
    blocks = _pmb(worktree)
    siblings = [{"unit_id": "app.py:1:1", "marker_span": list(blocks[1].span)}]
    unit = _absorbed_unit(repo, worktree, _ABS_OTHER, siblings=siblings)
    out = orch._try_empty_side_fragment(unit)
    assert out is not None
    # NOT suppressed: the insertion (replayed block) wins, as the
    # unchanged-deleter doctrine dictates when nothing was truly absorbed.
    assert out.accepted.resolved_text.strip() == _ABS_OTHER.strip()


def test_absorbed_side_requires_line_anchored_match(tmp_path: Path):
    """s27-71 D1: a 2-line idiom block whose FLATTENED text appears inside
    ONE unrelated outside line is not absorption — the old whitespace-
    flattened substring matched it and wrongly suppressed."""
    repo = tmp_path / "r"
    repo.mkdir()
    _empty_side_repo(repo, cur_text=E_CUR_DELETED, rep_text=E_REP)
    orch = _orch(repo)
    orch.config.features.llm_critic = False
    orch.verification.config.enable_verifier_model = False
    other = "    total = 0\n    return total\n"
    worktree = ("def run():\n"
                "    top = 0\n"
                "<<<<<<< ours\n"
                "=======\n"
                "    total = 0\n"
                "    return total\n"
                ">>>>>>> theirs\n"
                "    if flag: total = 0\n"
                "    return total\n")
    _absorbed_stages(orch, other)
    unit = _absorbed_unit(repo, worktree, other)
    out = orch._try_empty_side_fragment(unit)
    assert out is not None
    # NOT suppressed (no contiguous outside line-run matches the block):
    # insertion wins per the unchanged-deleter doctrine.
    assert out.accepted.resolved_text.strip() == other.strip()


def test_collapse_guard_accepts_designed_source_takes(tmp_path: Path):
    """S28-163 (flask-0006): a one-side-verbatim buffer produced by
    deterministic source-only takes is the portfolio working — the guard
    declines WITHOUT billing an adjudication, even on a 'keep' script."""
    import json as _json
    from capybase.conflict_model import CandidateResolution

    repo = tmp_path / "r2"
    repo.mkdir()
    _collapse_repo(repo)
    orch = _collapse_orch(
        repo, _json.dumps({"verdict": "keep", "confidence": 0.9,
                           "reason": "current's rewrite adds real API"}))
    unit = _collapse_unit(repo)
    cand = CandidateResolution(
        candidate_id=f"{unit.unit_id}:take", unit_id=unit.unit_id,
        model_name="deterministic", resolved_text=COLLAPSE_REP,
        prompt_version="v",
        provenance="deterministic_source_replayed_only_stage")
    fired = orch._check_side_collapse(
        "app.py", "python", [unit], COLLAPSE_REP, _StepResult(),
        accepted=[(unit, cand)])
    assert not fired
    events = [e.event_type for e in orch.journal.read_events()]
    assert "side_collapse_designed" in events
    # one event name for the family's two seats — the COLLAPSE CHECK
    # must not have adjudicated here (the designed-take exemption); the
    # take gate's own kept-outcome event may carry the family name.
    adjudicated = [e.payload for e in orch.journal.read_events()
                   if e.event_type == "side_collapse_adjudicated"]
    assert all(p.get("seat") != "collapse_check" for p in adjudicated)


def test_collapse_guard_still_fires_for_model_candidates(tmp_path: Path):
    """Model-drawn candidates concatenating to one side keep the guard's
    protection (sea-orm-0027/0010)."""
    from capybase.conflict_model import CandidateResolution
    import json as _json
    repo = tmp_path / "r3"
    repo.mkdir()
    _collapse_repo(repo)
    orch = _collapse_orch(
        repo, _json.dumps({"verdict": "keep", "confidence": 0.9,
                           "reason": "current's rewrite adds real API"}))
    unit = _collapse_unit(repo)
    cand = CandidateResolution(
        candidate_id=f"{unit.unit_id}:llm", unit_id=unit.unit_id,
        model_name="fake", resolved_text=COLLAPSE_REP,
        prompt_version="v", provenance="plain_llm")
    fired = orch._check_side_collapse(
        "app.py", "python", [unit], COLLAPSE_REP, _StepResult(),
        accepted=[(unit, cand)])
    assert fired


# ---------------------------------------------------------------------------
# S30-163a: the build adjudication — a floor never breaks a passing buffer
# ---------------------------------------------------------------------------

def test_swap_reverts_when_it_breaks_a_passing_build(tmp_path: Path):
    """redis-0032's doctrine: the swapped text FAILS the session's
    targeted build while the pre-swap buffer PASSED it → the swap
    declines (the caller re-stages the pre-swap buffer) and the revert
    is journaled."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    # the pre-swap buffer must be the pure-resurrection shape (upstream plus
    # the block, nothing else) for the swap to reach its build adjudication
    verdicts = {CUR: False, PURE: True}  # swapped=cur fails, pre-swap passes
    orch._swap_build_verdict = lambda path, text: verdicts.get(text)
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is None
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap_reverted" in kinds
    assert "deletion_respect_swap" not in kinds  # the swap never landed


def test_swap_stands_when_both_fail_the_build(tmp_path: Path):
    """Both texts fail the targeted build (the unfixable-remainder shape):
    the floor's deletion-respect judgment stands and the both-fail fact is
    journaled for the census — the verdict chain reads the content state
    honestly."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    orch._swap_build_verdict = lambda path, text: False
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is not None
    assert out[0][1].resolved_text == CUR
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap_both_fail" in kinds
    assert "deletion_respect_swap_reverted" not in kinds


def test_swap_accepts_when_the_swapped_text_builds(tmp_path: Path):
    """The swapped text passes the targeted build → accept exactly as
    before (no adjudication events)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    orch._swap_build_verdict = lambda path, text: True
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is not None and out[0][1].resolved_text == CUR
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap_reverted" not in kinds
    assert "deletion_respect_swap_both_fail" not in kinds


def test_prune_reverts_when_it_breaks_a_passing_build(tmp_path: Path):
    """The prune arm carries the same adjudication: pruned text fails the
    targeted build, pre-swap passes → decline + journal."""
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)

    def _verdict(path, text):
        # the pruned text carries no dead_ lines — make IT fail while the
        # resurrection-carrying pre-swap buffer passes
        return "dead_0" in text

    orch._swap_build_verdict = _verdict
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], M_REP)
    assert out is None
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "deletion_respect_swap_reverted" in kinds
    # the prune computation's own event may precede the revert (it fires
    # at prune time); the REVERT is the outcome signal


def test_no_targeted_gate_leaves_the_swap_unchanged(tmp_path: Path):
    """No build gate (None) — python fixtures have no cc_build_target
    template — the swap keeps its verify-only behavior (today's path,
    pinned end-to-end by the original tests above)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    called = []
    # (RR52-14 claimed this seat landed; RR53-03 found it UNTOUCHED —
    # the batch edit script died at an earlier seat's assert before
    # reaching it, and the family-green run masked the miss. Landed
    # now: the `real = ...` dead binding (assigned, never used — a
    # dropped restore-in-finally tell) deleted; the gate-consult law
    # asserted directly.)
    orch._swap_build_verdict = (
        lambda path, text: (called.append(text), None)[1])
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is not None  # None verdict → accept as before
    # RR53-03: the gate-consult law asserted directly — the swap WAS
    # consulted, exactly once, and the ACCEPTED text is the text it
    # was consulted on (the old body rested solely on
    # `out is not None`; the consulted text is the pruned candidate,
    # not REP verbatim — probed)
    assert len(called) == 1, called
    assert out[0][1].resolved_text == called[0], (
        "the accepted text must be exactly the gate-consulted text")


def test_rr24_52_two_resurrected_blocks_prune_without_drift(tmp_path):
    """RR24-52 (fails pre-fix): spans are ORIGINAL-buffer
    coordinates, but the loop deleted findings-order against the
    MUTATED list — the second block's stale span cut INNOCENT
    lines while the block itself survived (probe pre-fix with the
    live find_block_run: BLOCK_B preserved, line12/line13
    destroyed). All spans collect first, delete HIGHEST-first;
    the multiset fallback stays content-based."""
    from capybase.merge_intent import detect_resurrection

    live1 = "\n".join(f"live1_{i} = {i}" for i in range(10))
    live2 = "\n".join(f"live2_{i} = {i}" for i in range(10))
    tail = "\n".join(f"tail_{i} = {i}" for i in range(4))
    block_a = "\n".join(f"def deadA_{i}():\n    return {i}"
                        for i in range(2))
    block_b = "\n".join(f"def deadB_{i}():\n    return {i}"
                        for i in range(2))
    base = f"{live1}\n\n{block_a}\n\n{live2}\n\n{block_b}\n\n{tail}\n"
    cur = f"{live1}\n\n{live2}\n\n{tail}\n"      # deletes BOTH blocks
    rep = base.replace("live1_0 = 0", "live1_0 = 42")  # edit + keep

    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": base},
        feat_commits=[CommitEdit("feat: edit live1", {"app.py": rep})],
        main_commits=[CommitEdit("main: delete both blocks",
                                 {"app.py": cur})],
        stop_early=True,
    )
    worktree = (repo / "app.py").read_text()
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=worktree, marker_span=(2, 4),
    )
    orch = _orch(repo)
    # sanity: both blocks are real resurrection findings with runs
    res = detect_resurrection(base, cur, rep)
    assert len(res) == 2, [f.text[:20] for f in res]
    from capybase.merge_intent import find_block_run
    assert all(find_block_run(rep, f.text) is not None for f in res)

    out = orch._try_deletion_respect_prune(
        "app.py", "python", [unit], rep, res,
        {"base": base, "current": cur, "replayed": rep}, base)
    assert out is not None
    text = out[0][1].resolved_text
    # both blocks gone
    assert "deadA_0" not in text and "deadB_0" not in text
    # EVERY innocent line survives (the drift deleted tail lines)
    for i in range(4):
        assert f"tail_{i} = {i}" in text, f"tail_{i} lost: {text!r}"
    # the replayed edit survives
    assert "live1_0 = 42" in text


class _FailedVerdict:
    """A verifier verdict that fails, with no repair text: forces the
    arms' post-write decline legs (the write already happened)."""

    passed = False
    resolved_text = None
    hard_failures: list = []


def test_swap_decline_restores_the_pre_probe_worktree(tmp_path: Path):
    """The swap's write→verify window must never LEAK the unverified
    candidate: the arm writes `cur` to the worktree BEFORE verifying,
    and on the verify-failed decline the pre-probe disk text (the
    marker worktree) goes back. The staging tail rewrites the file
    only when the arm SUCCEEDS, and the side-collapse adjudication's
    escalation exit returns with no rewrite at all — a declined
    candidate left on disk is what the stopped rebase presents while
    the escalation reason describes the spliced buffer."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    pre = (repo / "app.py").read_text()
    orch.verification.verify_file = lambda *a, **k: _FailedVerdict()
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is None
    assert (repo / "app.py").read_text() == pre, (
        "the verify-failed swap candidate must not stay in the worktree")


def test_prune_decline_restores_the_pre_probe_worktree(tmp_path: Path):
    """The prune arm's mirror of the same leak: the pruned candidate
    is written to the worktree before its whole-file verify, and the
    verify-failed decline must restore the pre-probe bytes (the
    marker worktree), not leave the gate-rejected text standing."""
    from capybase.merge_intent import detect_resurrection

    live = "\n".join(f"live_{i} = {i}" for i in range(30))
    dead = "\n".join(f"def dead_{i}():\n    return {i}" for i in range(4))
    base = f"{live}\n\n{dead}\n\ntail = 1\n"
    cur = f"{live}\n\ntail = 1\n"                     # upstream deleted it
    rep = base.replace("tail = 1", "tail = 2")        # replayed kept it

    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": base},
        feat_commits=[CommitEdit("feat: keep block + edit tail",
                                 {"app.py": rep})],
        main_commits=[CommitEdit("main: delete dead block",
                                 {"app.py": cur})],
        stop_early=True,
    )
    worktree = (repo / "app.py").read_text()
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=worktree, marker_span=(2, 4),
    )
    orch = _orch(repo)
    res = detect_resurrection(base, cur, rep)
    assert res and all(
        f.block_line_count for f in res)
    orch.verification.verify_file = lambda *a, **k: _FailedVerdict()
    out = orch._try_deletion_respect_prune(
        "app.py", "python", [unit], rep, res,
        {"base": base, "current": cur, "replayed": rep}, base)
    assert out is None
    declined = [p.get("declined") for p in
                [e.payload for e in orch.journal.read_events()
                 if e.event_type == "deletion_respect_prune"]
                if p.get("declined")]
    assert declined == ["verify_failed"], declined
    assert (repo / "app.py").read_text() == worktree, (
        "the verify-failed prune candidate must not stay in the worktree")


class _RaisingVerify:
    """A verification object whose verify_file raises — the exception
    R67-02 arms both deletion-respect arms with."""

    def __init__(self, inner):
        self._inner = inner

    def verify_file(self, *a, **k):
        raise RuntimeError("verify_file exploded")


def test_swap_restores_pre_probe_bytes_when_the_verify_raises(tmp_path: Path):
    """The swap arm writes its candidate before the verify. A raise inside
    the write-verify window must leave the pre-probe bytes back on disk —
    the belt every sibling whole-file probe carries (RR29-08, RR30-42)."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    (repo / "app.py").write_text(PURE)
    orch.verification = _RaisingVerify(orch.verification)
    try:
        orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the raise must reach the caller")
    assert (repo / "app.py").read_text() == PURE


def test_prune_restores_pre_probe_bytes_when_the_verify_raises(tmp_path: Path):
    """The prune arm, the same belt."""
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)
    pre = M_REP
    (repo / "app.py").write_text(pre)
    orch.verification = _RaisingVerify(orch.verification)
    try:
        orch._try_deletion_respect_swap("app.py", "python", [unit], M_REP)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the raise must reach the caller")
    assert (repo / "app.py").read_text() == pre


class _RepairedVerdict:
    """A verifier verdict that passes only after a coherence repair: the
    repair set resolved_text, so the text the arm handed over came back
    changed."""

    passed = True
    resolved_text = "<repaired>"
    hard_failures: list = []


def test_the_swap_declines_a_side_the_verifier_repaired(tmp_path: Path):
    """The swap handed the verifier the upstream side as a pristine side
    but named no pristine-side text, so the repair exemption stayed
    disarmed: on a side whose braces sit inside conditional arms the
    preprocessor-blind brace counter "repaired" the pristine side, the
    arm adopted the mutation, and the candidate shipped as the verified
    upstream side. The side now rides as a pristine side (the exemption
    armed), and a side that still comes back repaired is declined — a
    repaired side is no longer the pristine side — with a named event."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    pre = (repo / "app.py").read_text()
    seen: dict = {}

    def _verify(*a, **k):
        seen.update(k)
        return _RepairedVerdict()
    orch.verification.verify_file = _verify
    out = orch._try_deletion_respect_swap("app.py", "python", [unit], PURE)
    assert out is None              # pre-fix: a candidate carrying "<repaired>"
    assert seen.get("pristine_side_texts") == [CUR]      # pre-fix: None
    assert seen.get("whole_is_pristine_side") is True
    declined = [e.payload for e in orch.journal.read_events()
                if e.event_type == "deletion_respect_swap_declined"]
    assert [d["reason"] for d in declined] == ["coherence_repair_needed"]
    assert (repo / "app.py").read_text() == pre


def test_the_swap_journals_its_verify_failed_decline(tmp_path: Path):
    """The swap's verify-failed decline was the one decline in the family
    with no event; the prune arm journals its twin."""
    repo = tmp_path / "r"
    repo.mkdir()
    _repo_at_conflict(repo)
    orch = _orch(repo)
    unit = _unit(repo)
    orch.verification.verify_file = lambda *a, **k: _FailedVerdict()
    assert orch._try_deletion_respect_swap(
        "app.py", "python", [unit], PURE) is None
    declined = [e.payload for e in orch.journal.read_events()
                if e.event_type == "deletion_respect_swap_declined"]
    assert [d["reason"] for d in declined] == ["verify_failed"]


def test_the_prune_verifies_against_the_step_s_sides_and_names_a_repair(
        tmp_path: Path):
    """The prune arm verified its pruned buffer with no side baseline at
    all, and adopted the verifier's repair without a journal line. The
    step's two sides now ride as the baseline, and an adopted repair is
    journaled: the pruned buffer is a rescue product, so a repair it
    needs is kept — but no candidate ships carrying one unnamed."""
    repo = tmp_path / "r"
    repo.mkdir()
    _mirror_repo(repo)
    orch = _orch(repo)
    unit = _mirror_unit(repo)
    seen: dict = {}

    def _verify(*a, **k):
        seen.update(k)
        return _RepairedVerdict()
    orch.verification.verify_file = _verify
    out = orch._try_deletion_respect_swap(
        "app.py", "python", [unit], M_REP)   # the buffer IS the replayed side
    assert seen.get("pristine_side_texts") == [M_CUR, M_REP]  # pre-fix: None
    assert out is not None and out[0][1].resolved_text == "<repaired>"
    events = [e.payload for e in orch.journal.read_events()
              if e.event_type == "deletion_respect_prune"]
    assert [p.get("repaired") for p in events if p.get("repaired")] == [
        "coherence_repair_adopted"]
    assert (repo / "app.py").read_text() == "<repaired>"
