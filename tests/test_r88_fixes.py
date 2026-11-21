"""TRIAL-R88's two commissioned fixes (the overnight batch's two
machinery defects, both ours).

1. THE SIBLING CEILING (php-0226's 2,300s runaway): the R83
   sibling-only exemption skipped the rescue count increment, so the
   repeat cap could NEVER trip on an eternally flapping sibling —
   3,593 same-key rescues of engine_mt19937.c looped until the case
   wall killed a case the model had already resolved in 2 calls.
   Sibling-only rescues now carry their OWN counter and ceiling
   (8 — environment deserves more chances than content's 3, not
   infinite); the content cap and R83's law are untouched.

2. THE SEEDED CONTINUE (prusaslicer-0389's four-cycle wedge): the
   continue failed with "Aborting commit due to empty commit
   message" — staged changes present (the resolution!), message file
   absent, GIT_EDITOR=true aborts. --skip would DROP the resolution;
   the git layer now seeds a synthetic message and retries once
   (continue_rebase_seeded).

Pins behavioral, parent-RED.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


# ---------------------------------------------------------------- fix 1

class _Ver:
    def verify_file(self, *a, **kw):
        return NS(passed=True, hard_failures=[])


class _Jrn:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _stub(cache, counts, sib_counts=None):
    return NS(
        _gate_pass_cache={"f.c": cache},
        _gate_pass_rescue_counts=counts,
        _gate_pass_sibling_rescue_counts=sib_counts if sib_counts is not None else {},
        verification=_Ver(), journal=_Jrn(), step=1,
        git=NS(repo="/tmp/repo"),
    )


def _units():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return [ConflictUnit(
        session_id="p", step_index=1, path="f.c", language="c",
        unit_id="f.c:1:1",
        base=ConflictSide(label="BASE", text="b\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="c\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="r\n"),
        original_worktree_text="<<<<<<< A\nc\n=======\nr\n>>>>>>> B\n",
        marker_span=(0, 4))]


def _lookup(stub, **kw):
    from capybase.orchestrator import Orchestrator
    return Orchestrator._gate_pass_cache_lookup(
        stub, "f.c", "c", "orig", _units(), "failed-buf", **kw)


def test_past_the_sibling_ceiling_the_rescue_declines():
    """THE LIVE SHAPE (php-0226's 3,593rd rescue): sibling-only counts
    at 8 → the entry declines with the cap event. Parent-RED: the
    branch did not exist — the rescue succeeded forever."""
    stub = _stub([("sha1", "good\n")], {},
                 sib_counts={("f.c", "sha1"): 8})
    out = _lookup(stub, sibling_only_failure=True)
    assert out is None
    assert any(et == "gate_pass_cache_sibling_cap"
               and p.get("sibling_rescues") == 8
               for et, p in stub.journal.events)


def test_under_the_ceiling_sibling_rescues_count_their_own_counter():
    """R83's law intact: a sibling-only rescue succeeds, increments
    ONLY the sibling counter — the content counter stays untouched
    (the two caps never contaminate each other)."""
    stub = _stub([("sha1", "good\n")], {})
    out = _lookup(stub, sibling_only_failure=True)
    assert out is not None
    assert stub._gate_pass_rescue_counts == {}          # content: never
    assert stub._gate_pass_sibling_rescue_counts == {("f.c", "sha1"): 1}


def test_the_content_cap_stands_unexempted():
    """redis-0032's law: content-attributed counts at 3 → the decline
    fires (the R83 pin's invariant, re-asserted beside the ceiling)."""
    stub = _stub([("sha1", "good\n")], {("f.c", "sha1"): 3})
    out = _lookup(stub, sibling_only_failure=False)
    assert out is None
    assert any(et == "gate_pass_cache_declined"
               and p.get("reason") == "rescue_repeat_cap"
               for et, p in stub.journal.events)


# ---------------------------------------------------------------- fix 2

def _gb(tmp_path):
    import subprocess as sp
    repo = tmp_path / "r"
    repo.mkdir()
    sp.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    sp.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
    sp.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    from capybase.git_backend import GitBackend
    return GitBackend(str(repo)), repo


def test_seed_rebase_message_seeds_only_when_absent(tmp_path):
    """The primitive: a blank/absent message file gets seeded; a real
    message is never touched. Parent-RED: the method did not
    exist."""
    gb, repo = _gb(tmp_path)
    assert gb.seed_rebase_message("synthetic message") is True
    msg = Path(__import__("subprocess").run(
        ["git", "rev-parse", "--git-path", "rebase-merge/message"],
        cwd=repo, capture_output=True, text=True,
        check=True).stdout.strip())
    if not msg.is_absolute():
        msg = repo / msg
    assert "synthetic message" in msg.read_text()
    # a real message present → never overwritten
    msg.write_text("the original commit message\n")
    assert gb.seed_rebase_message("other") is False
    assert "the original commit message" in msg.read_text()


def test_seeded_continue_retries_only_on_empty_message(tmp_path):
    """THE LIVE SHAPE: continue fails with 'Aborting commit due to
    empty commit message' → seed + retry once (never --skip — the
    staged changes ARE the resolution). A different failure passes
    through untouched."""
    gb, _ = _gb(tmp_path)
    calls = {"n": 0}

    def _cont():
        calls["n"] += 1
        if calls["n"] == 1:
            return NS(returncode=1, ok=False,
                      stderr="Aborting commit due to empty commit message."
                             "\nerror: could not commit staged changes.\n",
                      stdout="")
        return NS(returncode=0, ok=True, stderr="", stdout="done")

    gb.continue_rebase = _cont
    gb.rebase_in_progress = lambda: True
    cont, seeded = gb.continue_rebase_seeded("synthetic")
    assert seeded is True and cont.returncode == 0
    assert calls["n"] == 2

    # a non-empty-message failure passes through, no retry
    calls["n"] = 0

    def _cont2():
        calls["n"] += 1
        return NS(returncode=1, ok=False,
                  stderr="error: could not apply abc... some conflict\n",
                  stdout="")

    gb.continue_rebase = _cont2
    cont, seeded = gb.continue_rebase_seeded("synthetic")
    assert seeded is False and cont.returncode == 1
    assert calls["n"] == 1


def test_the_continue_seat_uses_the_seeded_variant():
    """Census pin: the step loop's continue goes through
    continue_rebase_seeded (0389's wedge can never recur through the
    bare continue)."""
    src = (Path(__file__).resolve().parents[1]
           / "src" / "capybase" / "orchestrator.py").read_text()
    assert "continue_rebase_seeded(" in src
    # the bare continue is no longer driven at the step seat
    assert 'cont = self.git.continue_rebase()\n' not in src
