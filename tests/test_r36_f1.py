"""R36-F1 — the cascade preempts the deletion law with the
preservation law: for a one-side-EMPTY unit whose empty side's FILE
intent is a coherent deletion, structural's block-level rules read
the split shape as an insertion (empty base slice) and accept the
SURVIVOR before the empty-side law — the only seat that consults the
file-level kind — can run. Found on protobuf-history-0055
(TRIAL-R36): replayed deleted a 515-line class (pure 521-line
deletion at file level), current lightly edited it; every sub-unit
resolved via one_sided_change to the survivor and the deletion never
had a seat."""

from pathlib import Path

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.adapters.parsers import parse_marker_blocks
from capybase.orchestrator import Orchestrator
from capybase.config import Config
from tests.conftest import git
from tests.multistep_builder import build_multistep_rebase, CommitEdit

# A 3-function file. The replayed commit DELETES big() outright; the
# current commit LIGHTLY EDITS it (two vocabulary lines) — the
# file-level shape of protobuf-0055 (521-line pure deletion vs a
# 0.991-jaccard light edit).
R_BASE = (
    "def small():\n"
    "    return 1\n"
    "\n"
    "\n"
    "def big():\n"
    "    total = 0\n"
    "    for item in items:\n"
    "        total += item\n"
    "    style = old_style()\n"
    "    label = 'v1'\n"
    "    return total\n"
    "\n"
    "\n"
    "def tail():\n"
    "    return 2\n"
)
R_CUR = R_BASE.replace(
    "    style = old_style()\n    label = 'v1'\n",
    "    style = new_style()\n    label = 'v2'\n",
)
R_REP = (
    "def small():\n"
    "    return 1\n"
    "\n"
    "\n"
    "def tail():\n"
    "    return 2\n"
)
# the marker block's sides, as git renders them for this edit pair
CUR_BLOCK = (
    "def big():\n"
    "    total = 0\n"
    "    for item in items:\n"
    "        total += item\n"
    "    style = new_style()\n"
    "    label = 'v2'\n"
    "    return total\n"
)
BASE_BLOCK = (
    "def big():\n"
    "    total = 0\n"
    "    for item in items:\n"
    "        total += item\n"
    "    style = old_style()\n"
    "    label = 'v1'\n"
    "    return total\n"
)


def _deletion_repo(repo: Path) -> None:
    """Stopped rebase: replayed (feat) purely deleted big(); current
    (main) lightly edited it — the marker block spans big()."""
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo,
        base_files={"app.py": R_BASE},
        feat_commits=[CommitEdit("feat: remove big()", {"app.py": R_REP})],
        main_commits=[CommitEdit("main: vocab edit", {"app.py": R_CUR})],
        stop_early=True,
    )


def _orch(repo: Path) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


def _unit(repo: Path, *, base_block: str) -> ConflictUnit:
    worktree = (repo / "app.py").read_text()
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:1:0#s0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base_block),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=CUR_BLOCK),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=worktree,
        marker_span=parse_marker_blocks(worktree)[0].span,
    )


def test_r36_f1_deletion_law_runs_before_structural(tmp_path):
    """R36-F1 (fails pre-fix): with the splitter's EMPTY base slice
    (protobuf-0055's real sub-unit shape), structural's
    one_sided_change reads base==replayed=='' as "replayed conceded"
    and accepts the survivor; the file-level deletion intent — the
    empty-side law's whole jurisdiction — never gets a seat. The
    empty-side fragment law now runs FIRST in the cascade: it
    declines on everything it cannot discriminate (falling through
    to structural exactly as before) and honors the coherent
    deletion when it can."""
    repo = tmp_path / "r"
    repo.mkdir()
    _deletion_repo(repo)
    orch = _orch(repo)
    unit = _unit(repo, base_block="")
    out = orch._resolve_unit(unit)
    acc = out.accepted
    assert acc is not None
    assert acc.provenance == "deterministic_empty_side"
    assert acc.resolved_text == ""


def test_r36_f1_aligned_base_slice_structural_still_serves_the_rewind(tmp_path):
    """Control (green both sides): with the base slice ALIGNED
    (non-empty), structural's own delete_side guard already honors a
    clean deletion — and for shapes it cannot resolve the empty-side
    law backs it up. The order change must not alter this path's
    outcome (still the deletion, whichever seat lands it)."""
    repo = tmp_path / "r2"
    repo.mkdir()
    _deletion_repo(repo)
    orch = _orch(repo)
    unit = _unit(repo, base_block=BASE_BLOCK)
    out = orch._resolve_unit(unit)
    acc = out.accepted
    assert acc is not None
    assert acc.resolved_text == ""


def test_r36_f1_wfregion_round_persists_its_prompt(tmp_path):
    """R36-F1 (the evidence gap, fails pre-fix): the whole-file-region
    round was the one LLM ask that never persisted its prompt/response
    — protobuf-0055's forensics found prompts/ empty for exactly this
    candidate. The round now stores both, keyed by the fault unit."""
    from types import SimpleNamespace as NS
    from unittest.mock import Mock
    repo = tmp_path / "r"
    repo.mkdir()
    _deletion_repo(repo)
    orch = _orch(repo)
    stored = {"p": [], "r": []}
    j = Mock()
    j.store_prompt = lambda u, a, t: stored["p"].append((u, t))
    j.store_response = lambda u, a, t: stored["r"].append((u, t))
    orch.journal = j
    orch.config.journal.enabled = True
    orch.config.journal.store_prompts = True

    unit = _unit(repo, base_block=BASE_BLOCK)
    accepted = [(unit, Mock(candidate_id="c0", resolved_text="    pass\n"))]
    # a >40-line buffer (the round's own floor) with the fault at line 5
    long_original = "\n".join(
        [f"line_{i} = {i}" for i in range(1, 5)]
        + ["<<<<<<< HEAD", "    pass", "=======", "    pass", ">>>>>>> side"]
        + [f"line_{i} = {i}" for i in range(6, 60)])
    from capybase.adapters.parsers import parse_marker_blocks as _pmb
    unit = unit.model_copy(
        update={"marker_span": _pmb(long_original)[0].span,
                "original_worktree_text": long_original})

    # the engine's own call shape: the round hands the ask its budget too
    orch.resolution_engine = NS(
        raw_complete=lambda p, json_mode=False, max_tokens=None: NS(
            text='{"resolved_text": "line_5 = 5\n"}'))
    out = orch._whole_file_region_round(
        "app.py", long_original, accepted,
        [NS(validator="python_syntax", severity="error",
            message="app.py:5:10: error: could not compile", detail={})],
        0)
    assert stored["p"], "the prompt must persist"
    assert "HOW YOUR ANSWER IS USED" in stored["p"][0][1]
    assert stored["r"] and "resolved_text" in stored["r"][0][1]
    assert stored["p"][0][0] == unit.unit_id
