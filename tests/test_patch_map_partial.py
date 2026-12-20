"""P17 (the M3 arc): partial transport — the pure layer.

The canonical mixed shape: one file, one change git merged cleanly
(APPLY), one change git stopped on (target_diverged residual). The
reconstruction is pristine T + the APPLY postimage + the resolver's
resolution for the residual — one forward pass, independently
re-verified.
"""

from __future__ import annotations

from pathlib import Path

from capybase.git_backend import GitBackend
from capybase.patch_map.mapper import rescue_bundle
from capybase.patch_map.partial import (
    account,
    construct_partial,
    match_residual_units,
)
from capybase.patch_map.transport import plan_transport

from tests.conftest import git


def _mixed_repo(repo: Path) -> tuple[Path, str, str]:
    """feat edits two distant regions; main rewrites one differently —
    change0 APPLY (clean merge), change1 residual (the stop)."""
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("h1\nx = 1\nmid\ny = 2\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("h1\nX = 10\nmid\nY = 20\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat edits both")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("h1\nx = 1\nmid\ny = 99\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main rewrites y")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    return repo, head, tree


def _plan_of(repo: Path, head: str, tree: str):
    g = GitBackend(repo)
    b = rescue_bundle(g, head, tree)
    groups, mpp, tt, _tb = b
    return (plan_transport(groups, mpp, tt, commit=head, target=tree),
            mpp, tt)


def test_account_the_mixed_shape(tmp_path):
    repo, head, tree = _mixed_repo(tmp_path / "m")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    acc = account(plan)
    assert acc.as_dict() == {"applies": 1, "satisfied": 0,
                             "residuals": 1, "blocking": 0}
    assert acc.eligible


def test_account_pure_residual_is_not_partial(tmp_path):
    """A value-conflict-only plan has no deterministic portion: the
    ordinary fall-through (the resolver's own file is already right)."""
    repo = tmp_path / "v"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("header\nt = 10\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("header\nt = 20\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("header\nt = 30\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    acc = account(plan)
    assert acc.as_dict() == {"applies": 0, "satisfied": 0,
                             "residuals": 1, "blocking": 0}
    assert not acc.eligible


def test_construct_partial_the_mixed_shape(tmp_path):
    """THE reconstruction: pristine T + the APPLY postimage + the
    resolver's resolution — and byte-identical outside the declared
    regions."""
    repo, head, tree = _mixed_repo(tmp_path / "c")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    results = construct_partial(
        plan, tt, {("f.py", res_id): ("y = 42",)})
    assert results is not None
    assert results["f.py"] == "h1\nX = 10\nmid\ny = 42\ntail\n"


def test_construct_declines_missing_resolution(tmp_path):
    repo, head, tree = _mixed_repo(tmp_path / "d")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    assert construct_partial(plan, tt, {}) is None


def test_construct_declines_unknown_target_text(tmp_path):
    repo, head, tree = _mixed_repo(tmp_path / "e")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    assert construct_partial(plan, {}, {("f.py", res_id): ("y = 42",)}) is None


def test_match_residual_units_exact_and_mismatch():
    from types import SimpleNamespace as NS

    def unit(uid, cur, rep):
        return NS(unit_id=uid,
                  current=NS(text=cur), replayed=NS(text=rep))

    ev = [{"change_id": "f.py:replace:1",
           "current": ["y = 99"], "replayed": ["Y = 20"]}]
    m = match_residual_units(
        ev, [unit("u0", "x = 1\n", "X = 10\n"),
             unit("u1", "y = 99\n", "Y = 20\n")])
    assert m == {(None, "f.py:replace:1"): "u1"}  # RR36-07 keys
    # granularity mismatch: no unit matches exactly -> decline
    assert match_residual_units(
        ev, [unit("u0", "y = 99\nextra\n", "Y = 20\n")]) is None
    # one unit carrying TWO residual regions -> decline
    ev2 = [{"change_id": "a", "current": ["y = 99"], "replayed": ["Y"]},
           {"change_id": "b", "current": ["y = 99"], "replayed": ["Y"]}]
    assert match_residual_units(
        ev2, [unit("u1", "y = 99\n", "Y\n")]) is None


# ---------------------------------------------------------------------------
# RR-N-66 — the match is scoped to the triple's OWN FILE, and whole-file
# units never match. The old content-only matching let a two-file side
# swap permute each file's resolution into the other's span — past the
# unique-match guard (no double-book: each unit took one triple) AND
# the caller's all-units-matched check — splicing b.py's resolution at
# a.py's span and vice versa through construct_partial.
# ---------------------------------------------------------------------------

def test_rr_n66_no_cross_file_matching():
    """THE swap victim: a.py's triple carries b.py's unit sides and
    vice versa (the cross-file content coincidence). Pre-fix the match
    returned the permutation {'a.py:replace:1': 'u_b',
    'b.py:replace:1': 'u_a'} — every guard green, both resolutions
    spliced into the WRONG file. Post-fix: path scoping leaves each
    triple without a same-file match -> decline."""
    from types import SimpleNamespace as NS

    def unit(uid, path, cur, rep):
        return NS(unit_id=uid, path=path, unit_kind="text_marker_block",
                  current=NS(text=cur), replayed=NS(text=rep))

    ev = [
        {"path": "a.py", "change_id": "a.py:replace:1",
         "current": ["y = 99"], "replayed": ["Y = 20"]},
        {"path": "b.py", "change_id": "b.py:replace:1",
         "current": ["x = 1"], "replayed": ["X = 10"]},
    ]
    assert match_residual_units(
        ev, [unit("u_a", "a.py", "x = 1\n", "X = 10\n"),
             unit("u_b", "b.py", "y = 99\n", "Y = 20\n")]) is None


def test_rr_n66_same_file_match_still_works():
    """The control: scoping never breaks a CORRECT match — a triple
    whose own file's unit carries its sides still maps to it, with the
    other file's identical-content unit present as noise."""
    from types import SimpleNamespace as NS

    def unit(uid, path, cur, rep):
        return NS(unit_id=uid, path=path, unit_kind="text_marker_block",
                  current=NS(text=cur), replayed=NS(text=rep))

    ev = [{"path": "a.py", "change_id": "a.py:replace:1",
           "current": ["y = 99"], "replayed": ["Y = 20"]}]
    assert match_residual_units(
        ev, [unit("u_b", "b.py", "y = 99\n", "Y = 20\n"),
             unit("u_a", "a.py", "y = 99\n", "Y = 20\n")]) == {
        ("a.py", "a.py:replace:1"): "u_a"}


def test_rr_n66_whole_file_units_never_match():
    """A whole-file unit's resolution IS the file — it cannot splice
    into a localized span. Pre-fix a side-equal whole-file unit matched
    (the loop never read unit_kind); post-fix it is skipped and the
    triple declines."""
    from types import SimpleNamespace as NS

    wf = NS(unit_id="wf", path="a.py", unit_kind="whole_file",
            current=NS(text="y = 99\n"), replayed=NS(text="Y = 20\n"))
    ev = [{"path": "a.py", "change_id": "a.py:replace:1",
           "current": ["y = 99"], "replayed": ["Y = 20"]}]
    assert match_residual_units(ev, [wf]) is None


# ---------------------------------------------------------------------------
# P17b: the orchestrator wiring — end-to-end over the canonical mixed
# shape. The resolver resolves the residual unit; partial transport then
# reconstructs from pristine T and installs; the continue completes.
# ---------------------------------------------------------------------------


def test_partial_transport_installs_end_to_end(tmp_path):
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    import json

    class ResolvingClient:
        def __init__(self):
            self.calls = 0

        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            self.calls += 1
            return LLMResponse(text=json.dumps(
                {"resolved_text": "y = 42", "explanation": "m",
                 "self_reported_confidence": 0.9}))

    repo, head, tree = _mixed_repo(tmp_path / "e2e")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # The stub's answer replaces both sides' lines, which the drop-a-side
    # warning refuses; these runs are about the transport, not that rule.
    # (They used to land through the terminal beam's assembly-pass rescue,
    # which shipped the refused candidate because it compiled.)
    cfg.validation.reject_if_drops_a_side = False
    cfg.future.enable_source_portfolio = False
    client = ResolvingClient()
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=client))
    assert report.would_succeed, report.summary()
    from pathlib import Path as P
    journal = P(report.state_path).parent / "session" / "journal.jsonl"
    events = [json.loads(ln) for ln in journal.read_text().splitlines()]
    partial = [e["payload"] for e in events
               if e.get("event_type") == "patch_map_partial"]
    assert partial, "partial transport never fired"
    assert partial[0]["applies"] == 1 and partial[0]["residuals"] == 1
    # the promoted tree carries the CONSTRUCTED content: T + the APPLY
    # postimage + the resolver's resolution
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    text = git(repo, "show", "feat:f.py").stdout
    assert text == "h1\nX = 10\nmid\ny = 42\ntail\n"


def _shared_flank_repo(repo: Path) -> tuple[Path, str, str]:
    """Both sides rewrote one line of a function. The replayed side's
    rewrite opens with three lines of its own and then agrees with the
    target's for three: git's markers hold the differing heads alone (one
    line against three), while the change the plan maps spans the whole
    rewrite (four lines of the target against six). The replayed commit
    also edits a distant line the target kept."""
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text(
        "h1 = 1\ndef f():\n    op()\nmid = 3\ny = 2\ntail = 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text(
        "h1 = 1\ndef f():\n    x = theirs()\n    y = 1\n    z = 2\n"
        "    if a():\n        op()\n    return\nmid = 3\nY = 20\ntail = 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat rewrites f and edits y")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text(
        "h1 = 1\ndef f():\n    x = ours()\n    if a():\n        op()\n"
        "    return\nmid = 3\ny = 2\ntail = 5\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main rewrites f")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    return repo, head, tree


def test_partial_transport_keeps_the_lines_a_marker_block_never_held(tmp_path):
    """The resolver resolves the marker block, and the marker block can be
    narrower than the change the plan maps: git leaves the lines both
    sides added alike outside the conflict. The unit then matches its
    triple through its refined sides, and a resolution written over the
    narrow block does not cover the triple's wider span — spliced there
    as it is, it dropped the three shared lines from a file the resolver
    had already built clean."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    import json

    class ResolvingClient:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "    x = merged()", "explanation": "m",
                 "self_reported_confidence": 0.9}))

    repo, _head, _tree = _shared_flank_repo(tmp_path / "flank")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model, client=ResolvingClient()))
    assert report.would_succeed, report.summary()
    from pathlib import Path as P
    journal = P(report.state_path).parent / "session" / "journal.jsonl"
    events = [json.loads(ln) for ln in journal.read_text().splitlines()]
    partial = [e["payload"] for e in events
               if e.get("event_type") == "patch_map_partial"]
    assert partial, "partial transport never fired"
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    # the constructed file: the target, the distant edit, the resolver's
    # line where the markers were — and the three shared lines kept
    assert git(repo, "show", "feat:f.py").stdout == (
        "h1 = 1\ndef f():\n    x = merged()\n    if a():\n        op()\n"
        "    return\nmid = 3\nY = 20\ntail = 5\n")


def _mixed_repo_three_files(repo: Path) -> tuple[Path, str, str]:
    """RR-N-32: ONE commit spanning THREE ledger files — f.py the
    mixed shape (APPLY + residual), g.py a clean APPLY (main never
    touches it), h.py a fully SATISFIED file (main already made
    feat's edit; main's EXTRA edit on the next line anchors the
    mapping so the change classifies SATISFIED — region ==
    postimage — instead of not_uniquely_locatable). Three ledger
    files, TWO results entries (h.py materializes nothing)."""
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("h1\nx = 1\nmid\ny = 2\ntail\n")
    (repo / "g.py").write_text("a = 1\n")
    (repo / "h.py").write_text("hdr\ns = 0\nmid\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("h1\nX = 10\nmid\nY = 20\ntail\n")
    (repo / "g.py").write_text("a = 2\n")
    (repo / "h.py").write_text("hdr\ns = 9\nmid\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat edits all three")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("h1\nx = 1\nmid\ny = 99\ntail\n")
    # main mirrors feat's s edit and diverges at the FAR line (tail) —
    # both of the s-change's neighbors stay stable so the mapping is
    # two-sided-anchor locatable, and the mapped region equals the
    # postimage: the change classifies SATISFIED
    (repo / "h.py").write_text("hdr\ns = 9\nmid\ntail9\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main rewrites y and mirrors h.s")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    return repo, head, tree


def test_rr_n32_multi_file_partial_transport_installs(tmp_path):
    """RR-N-32: the accounting gate's two defects, discriminated in
    one end-to-end run — the leaked `o.path` verified every file's
    obligations against the LAST ledger file's text (every multi-file
    partial transport declined with accounting_violation), and
    `set(by_path) <= set(results)` rejected any commit carrying a
    fully SATISFIED file (it materializes nothing yet lands in the
    ledger). Pre-fix this shape declines; post-fix the transport
    fires and the promoted tree carries all three files' content."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import promote_candidate, run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    from pathlib import Path as P
    import json

    class ResolvingClient:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "y = 42", "explanation": "m",
                 "self_reported_confidence": 0.9}))

    repo, head, tree = _mixed_repo_three_files(tmp_path / "e2e32")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # The stub's answer replaces both sides' lines, which the drop-a-side
    # warning refuses; these runs are about the transport, not that rule.
    # (They used to land through the terminal beam's assembly-pass rescue,
    # which shipped the refused candidate because it compiled.)
    cfg.validation.reject_if_drops_a_side = False
    cfg.future.enable_source_portfolio = False
    report = run_candidate_rebase(
        cfg, repo, "main",
        resolution_engine=ResolutionEngine(cfg.model,
                                           client=ResolvingClient()))
    assert report.would_succeed, report.summary()
    journal = P(report.state_path).parent / "session" / "journal.jsonl"
    events = [json.loads(ln) for ln in journal.read_text().splitlines()]
    partial = [e["payload"] for e in events
               if e.get("event_type") == "patch_map_partial"]
    assert partial, "the multi-file partial transport never fired"
    declined = [e["payload"] for e in events
                if e.get("event_type") == "patch_map_partial_declined"]
    assert not declined, declined
    result = promote_candidate(repo, approve=True)
    assert result.promoted, result.summary()
    assert git(repo, "show", "feat:f.py").stdout == \
        "h1\nX = 10\nmid\ny = 42\ntail\n"
    assert git(repo, "show", "feat:g.py").stdout == "a = 2\n"
    # h.py rode as SATISFIED (no results entry, no construction): its
    # merged state = main's mirror of the s edit + main's own tail edit
    assert git(repo, "show", "feat:h.py").stdout == \
        "hdr\ns = 9\nmid\ntail9\n"


def test_kill_switch_disables_partial_transport(tmp_path):
    """P21's coarse switch: CAPYBASE_PATCH_MAP=0 kills the partial
    transport with the rest of the layer."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine
    import json
    import os

    class ResolvingClient:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "y = 42", "explanation": "m",
                 "self_reported_confidence": 0.9}))

    repo, head, tree = _mixed_repo(tmp_path / "off")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # The stub's answer replaces both sides' lines, which the drop-a-side
    # warning refuses; these runs are about the transport, not that rule.
    # (They used to land through the terminal beam's assembly-pass rescue,
    # which shipped the refused candidate because it compiled.)
    cfg.validation.reject_if_drops_a_side = False
    cfg.future.enable_source_portfolio = False
    # RR52-14: the old finally `del` destroyed an ambient
    # CAPYBASE_PATCH_MAP even on the success path — capture-entry +
    # restore (the pattern that dominates in-repo)
    _pm_entry = os.environ.get("CAPYBASE_PATCH_MAP")
    os.environ["CAPYBASE_PATCH_MAP"] = "0"
    try:
        report = run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(cfg.model,
                                               client=ResolvingClient()))
    finally:
        if _pm_entry is None:
            os.environ.pop("CAPYBASE_PATCH_MAP", None)
        else:
            os.environ["CAPYBASE_PATCH_MAP"] = _pm_entry
    assert report.would_succeed, report.summary()
    from pathlib import Path as P
    journal = P(report.state_path).parent / "session" / "journal.jsonl"
    events = [json.loads(ln) for ln in journal.read_text().splitlines()]
    assert not [e for e in events
                if e.get("event_type") == "patch_map_partial"]


# ---------------------------------------------------------------------------
# P18: the obligation ledger + the accounting verifier.
# ---------------------------------------------------------------------------


def _ledger_of(tmp_path, resolution=("y = 42",)):
    repo, head, tree = _mixed_repo(tmp_path / "lg")
    plan, mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    from capybase.patch_map.partial import (
        construct_partial,
        obligations_from_plan,
    )
    ledger = obligations_from_plan(plan, {("f.py", res_id): resolution}, mpp)
    results = construct_partial(plan, tt, {("f.py", res_id): resolution})
    return ledger, results, tt


def test_ledger_states_and_replacements(tmp_path):
    from capybase.patch_map.partial import ObligationState
    ledger, _results, _tt = _ledger_of(tmp_path)
    states = {o.obligation_id: o.state for o in ledger}
    kinds = sorted(o.state.value for o in ledger)
    assert kinds == ["resolved_residual", "transported"]
    tr = next(o for o in ledger
              if o.state is ObligationState.TRANSPORTED)
    assert tr.replacement == ("X = 10",)
    rr = next(o for o in ledger
              if o.state is ObligationState.RESOLVED_RESIDUAL)
    assert rr.replacement == ("y = 42",)
    assert rr.source_span == (4, 4)  # the mapper's join threaded


def test_verify_accounting_accepts_the_construction(tmp_path):
    from capybase.patch_map.partial import verify_accounting
    ledger, results, tt = _ledger_of(tmp_path)
    by_path: dict[str, list] = {}
    for o in ledger:
        by_path.setdefault(o.path, []).append(o)
    for path, obs in by_path.items():
        assert verify_accounting(results[path], tt[path], obs)


def test_verify_accounting_catches_lost_edits(tmp_path):
    from capybase.patch_map.partial import verify_accounting
    ledger, results, tt = _ledger_of(tmp_path)
    # the final LOST the transported postimage (T stands instead)
    tampered = results["f.py"].replace("X = 10", "x = 1")
    assert not verify_accounting(tampered, tt["f.py"], ledger)


def test_verify_accounting_catches_duplicated_blocks(tmp_path):
    from capybase.patch_map.partial import verify_accounting
    ledger, results, tt = _ledger_of(tmp_path)
    dup = results["f.py"].replace(
        "X = 10\n", "X = 10\nX = 10\n")
    assert not verify_accounting(dup, tt["f.py"], ledger)


def test_verify_accounting_catches_overwrites(tmp_path):
    from capybase.patch_map.partial import verify_accounting
    ledger, results, tt = _ledger_of(tmp_path)
    stomped = results["f.py"].replace("y = 42", "y = 2")
    assert not verify_accounting(stomped, tt["f.py"], ledger)


def test_obligations_decline_on_blocking(tmp_path):
    """A blocking change yields no ledger (the whole-commit boundary)."""
    repo = tmp_path / "b"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_bytes(b"h\n\x00\x01bin\nf\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_bytes(b"h\n\x00\x01changed\nf\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat binary edit")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_bytes(b"h2\n\x00\x01bin\nf\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    plan, _mpp, _tt = _plan_of(repo, head, tree)
    from capybase.patch_map.partial import obligations_from_plan
    assert obligations_from_plan(plan, {}) is None


# ---------------------------------------------------------------------------
# RR-F-23: the empty-vs-non-empty span collision — an empty span strictly
# inside a participating region (a < k <= b) drove the walk's cursor
# BACKWARD (pos passed b+1, then the insertion reset it to k), re-emitting
# replaced lines; _verify and verify_accounting share the walk arithmetic,
# so the corruption verified True on both sides of the equality.
# ---------------------------------------------------------------------------

def _rr_f23_plan(insert_span, replace_span=(3, 5)):
    """A hand-built one-file plan: one APPLY replace + one APPLY empty
    insertion at `insert_span` over a 7-line target. The mapper
    allegedly cannot produce the inside-region shape — the API
    contract must hold for what the pure function is handed anyway."""
    from capybase.patch_map.types import ChangeOp, Span
    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.transport import (
        FilePlan, PlannedChange, TransportPlan, TransportVerdict)

    def _ch(cid, span, op, pre, post):
        return PlannedChange(
            change_id=cid, source_path="f.py", target_span=span,
            operation=op,
            eligibility=Eligibility(
                kind=EligibilityKind.APPLY,
                reason=EligibilityReason.TARGET_MATCHES_PREIMAGE),
            preimage=tuple(pre), postimage=tuple(post),
            preimage_hash="h1", postimage_hash="h2")

    changes = (
        _ch("c1", Span(*replace_span), ChangeOp.REPLACE,
            ("l3", "l4", "l5"), ("R3", "R4", "R5")),
        _ch("c2", Span(*insert_span), ChangeOp.INSERT, (), ("INS",)),
    )
    fp = FilePlan(path="f.py", changes=changes, applies=2, satisfied=0)
    return TransportPlan(commit="C", target="T", files=(fp,),
                         verdict=TransportVerdict.TRANSPORTABLE)


_RR_F23_T = "l1\nl2\nl3\nl4\nl5\nl6\nl7\n"


def test_rr_f23_insertion_inside_region_rejected_not_corrupted():
    """An empty insertion at k=5 inside the replace (3,5]: pre-fix the
    walk returned a CORRUPTED text (l5 re-emitted after its own
    replacement); post-fix the collision is rejected outright."""
    plan = _rr_f23_plan((5, 4))
    results = construct_partial(plan, {"f.py": _RR_F23_T}, {})
    assert results is None


def test_rr_f23_verify_accounting_no_longer_blesses_the_corruption():
    """The starkest shape: hand the verifier the ledger AND the exact
    corrupted walk output — pre-fix it returned True (both sides of
    the equality shared the backward cursor); post-fix the collision
    fails the account."""
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation, verify_accounting)

    obligations = [
        PatchObligation(
            obligation_id="o1", path="f.py", operation="replace",
            source_span=(3, 5), target_span=(3, 5),
            preimage=("l3", "l4", "l5"), postimage=("R3", "R4", "R5"),
            state=ObligationState.TRANSPORTED,
            replacement=("R3", "R4", "R5")),
        PatchObligation(
            obligation_id="o2", path="f.py", operation="insert",
            source_span=(5, 4), target_span=(5, 4),
            preimage=(), postimage=("INS",),
            state=ObligationState.TRANSPORTED, replacement=("INS",)),
    ]
    # the corrupted walk output: l5 duplicated after its replacement
    corrupted = "l1\nl2\nR3\nR4\nR5\nINS\nl5\nl6\nl7\n"
    assert verify_accounting(corrupted, _RR_F23_T, obligations) is False
    # and no candidate can satisfy this account (the collision itself)
    assert verify_accounting("l1\nl2\nR3\nR4\nR5\nl6\nl7\n",
                             _RR_F23_T, obligations) is False


def test_rr_f23_boundary_insertions_stay_allowed():
    """The tightened predicate (a < k <= b, not the blueprint's
    a <= k <= b+1): the two UNAMBIGUOUS boundary insertions still
    materialize — k == b+1 splices at the cursor (post-block), k == a
    sorts the empty first (pre-block)."""
    post_block = construct_partial(
        _rr_f23_plan((6, 5)), {"f.py": _RR_F23_T}, {})
    assert post_block == {"f.py": "l1\nl2\nR3\nR4\nR5\nINS\nl6\nl7\n"}
    pre_block = construct_partial(
        _rr_f23_plan((3, 2)), {"f.py": _RR_F23_T}, {})
    assert pre_block == {"f.py": "l1\nl2\nINS\nR3\nR4\nR5\nl6\nl7\n"}


# ---------------------------------------------------------------------------
# RR-F-30 (REFUTED — the first fully-false finding of the arc): the
# claimed SATISFIED-empty duplication is UNREACHABLE (classify's truth
# table: an empty region matches preimage first -> APPLY (the F-43
# insertion); otherwise region==postimage requires postimage==[] (the
# deletion-T-already-lacks case) -> SATISFIED with an EMPTY
# replacement the walk no-ops; a non-empty postimage with an empty
# region can match neither -> BLOCKED) — and the blueprint's filter
# would WEAKEN fail-closed for a hand-built contradictory ledger.
# These pins document both grounds.
# ---------------------------------------------------------------------------

def test_rr_f30_real_satisfied_empty_shape_verifies():
    """GROUND 1: the only SATISFIED-empty shape the pipeline can mint
    (a deletion T already lacks: empty span, EMPTY postimage/replacement)
    verifies today — alone AND mixed with an APPLY replace through the
    full construct_partial -> obligations_from_plan -> verify_accounting
    miniature (the orchestrator's exact flow)."""
    from capybase.patch_map.types import ChangeOp, Span
    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.transport import (
        FilePlan, PlannedChange, TransportPlan, TransportVerdict)
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation, obligations_from_plan,
        verify_accounting)

    t = "l1\nl2\nl3\nl4\nl5\n"
    ob = PatchObligation(
        obligation_id="d1", path="f.py", operation="delete",
        source_span=(2, 2), target_span=(2, 1),
        preimage=("gone",), postimage=(),
        state=ObligationState.SATISFIED, replacement=())
    assert verify_accounting(t, t, [ob]) is True

    # the mixed miniature: one APPLY replace + the SATISFIED deletion
    def _ch(cid, span, op, pre, post, kind, reason):
        return PlannedChange(
            change_id=cid, source_path="f.py", target_span=span,
            operation=op,
            eligibility=Eligibility(kind=kind, reason=reason),
            preimage=tuple(pre), postimage=tuple(post),
            preimage_hash="h1", postimage_hash="h2")

    changes = (
        _ch("c1", Span(3, 3), ChangeOp.REPLACE, ("l3",), ("R3",),
            EligibilityKind.APPLY,
            EligibilityReason.TARGET_MATCHES_PREIMAGE),
        _ch("d1", Span(2, 1), ChangeOp.DELETE, ("gone",), (),
            EligibilityKind.SATISFIED,
            EligibilityReason.TARGET_MATCHES_POSTIMAGE),
    )
    plan = TransportPlan(
        commit="C", target="T",
        files=(FilePlan(path="f.py", changes=changes,
                        applies=1, satisfied=1),),
        verdict=TransportVerdict.TRANSPORTABLE)
    results = construct_partial(plan, {"f.py": t}, {})
    assert results == {"f.py": "l1\nl2\nR3\nl4\nl5\n"}
    ledger = obligations_from_plan(plan, {})
    assert ledger is not None
    assert verify_accounting(
        results["f.py"], t, ledger) is True


def test_rr_f30_contradictory_ledger_fails_closed():
    """GROUND 2: a hand-built SATISFIED obligation with an EMPTY span
    and a NON-EMPTY replacement is self-contradictory (SATISFIED says
    T already holds the rep; the empty span says T holds nothing
    there) — today's duplication -> False is the CORRECT fail-closed
    answer. The blueprint's filter would have blessed this ledger."""
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation, verify_accounting)

    t = "l1\nl2\nl3\n"
    ob = PatchObligation(
        obligation_id="x", path="f.py", operation="insert",
        source_span=(2, 1), target_span=(2, 1),
        preimage=(), postimage=("NEW",),
        state=ObligationState.SATISFIED, replacement=("NEW",))
    assert verify_accounting(t, t, [ob]) is False


def test_rr14_02_refined_sides_match_residual_triples():
    """RR14-02 (fails pre-fix): the matcher compared only the RAW
    marker sides — diff3 refinement narrows the ACTIVE sides, and the
    residual triples are built on the plan's refined spans, so any
    unit whose markers carry common flanks (refinement stripped them)
    failed triple matching and partial transport aborted for the WHOLE
    file (unit_granularity_mismatch decline). The refined sides
    (order: current, base, replayed) are checked after the raw text."""
    from types import SimpleNamespace as NS
    from capybase.patch_map.partial import match_residual_units

    def unit(uid, cur, rep, refined=None):
        u = NS(unit_id=uid, current=NS(text=cur), replayed=NS(text=rep),
               path="f.py")
        if refined is not None:
            u.refined_sides = refined
        return u

    ev = [{"change_id": "f.py:replace:1", "path": "f.py",
           "current": ["y = 99"], "replayed": ["Y = 20"]}]
    # victim: markers carry common flanks; the triple is the refined view
    assert match_residual_units(ev, [unit(
        "u1", "ctx\ny = 99\nctx2\n", "ctx\nY = 20\nctx2\n",
        refined=("y = 99\n", "", "Y = 20\n"))]) == {
            ("f.py", "f.py:replace:1"): "u1"}
    # control: the raw exact match (no refinement) is unchanged
    assert match_residual_units(
        ev, [unit("u1", "y = 99\n", "Y = 20\n")]) == {
            ("f.py", "f.py:replace:1"): "u1"}
    # control: a triple matching NEITHER raw nor refined still declines
    assert match_residual_units(ev, [unit(
        "u1", "other\n", "OTHER\n", refined=("y = 99\n", "", "nope\n"))
    ]) is None


def _unit(cur, rep, refined=None):
    from types import SimpleNamespace as NS
    u = NS(unit_id="u1", path="f.py", unit_kind="text_marker_block",
           current=NS(text=cur), replayed=NS(text=rep))
    if refined is not None:
        u.refined_sides = refined
    return u


def _lines(*lines):
    return "\n".join(lines) + "\n"


def test_a_resolution_takes_its_marker_blocks_place_in_a_wider_change():
    """The change the plan maps is wider than git's markers: both sides
    added three lines alike after the lines they disagree on, and the
    merge left those outside the conflict. The unit matches its triple
    through its refined sides; the resolution was written over the narrow
    block and goes between the lines the target already holds."""
    from capybase.patch_map.partial import residual_resolution_lines
    from capybase.union_text import file_lines
    ours = "#if !defined(DEBUG)"
    theirs = ("#ifndef DEBUG", "  /* keep the opcodes under DEBUG",
              "  ** but not in a production build */")
    shared = ("  if( explain==2 )", "#endif", "  {")
    change_cur = _lines(ours, *shared)
    change_rep = _lines(*theirs, *shared)
    unit = _unit(ours, _lines(*theirs),
                 refined=(change_cur, _lines("  op(){"), change_rep))
    placed = residual_resolution_lines(
        unit, "#if defined(NDEBUG)", file_lines(change_cur),
        file_lines(change_rep))
    assert placed == ("#if defined(NDEBUG)",) + shared


def test_a_resolution_loses_the_flanks_its_markers_still_carried():
    """The other way round: the markers are wider than the change (the
    refinement stripped flanks the block still includes). A resolution
    that still opens and closes with them would double lines the target
    holds outside the span; one written to the change's width stands."""
    from capybase.patch_map.partial import residual_resolution_lines
    unit = _unit("ctx\ny = 99\nctx2", "ctx\nY = 20\nctx2",
                 refined=("y = 99", "y = 2", "Y = 20"))
    triple = (["y = 99"], ["Y = 20"])
    assert residual_resolution_lines(unit, "ctx\ny = 42\nctx2", *triple) == (
        "y = 42",)
    assert residual_resolution_lines(unit, "y = 42", *triple) == ("y = 42",)


def test_a_resolution_with_one_flank_has_no_exact_placement():
    """The markers are wider on both sides and the resolution carries one
    flank. It was placed as it stood, and the target — which holds that
    line outside the span — got it twice. One flank says the resolver's
    frame is neither the block's nor the change's: where the rest belongs
    in the span is not known, and the caller declines to the resolver's
    own file."""
    from capybase.patch_map.partial import residual_resolution_lines
    unit = _unit("ctx\ny = 99\nctx2", "ctx\nY = 20\nctx2",
                 refined=("y = 99", "y = 2", "Y = 20"))
    triple = (["y = 99"], ["Y = 20"])
    assert residual_resolution_lines(unit, "ctx\ny = 42", *triple) is None
    assert residual_resolution_lines(unit, "y = 42\nctx2", *triple) is None


def test_a_flank_on_one_side_alone_is_lost_when_carried():
    """The markers are wider at one end only. A resolution that carries
    that flank loses it — there is no other to leave in doubt; one written
    to the change's width stands."""
    from capybase.patch_map.partial import residual_resolution_lines
    triple = (["y = 99"], ["Y = 20"])
    top = _unit("ctx\ny = 99", "ctx\nY = 20",
                refined=("y = 99", "y = 2", "Y = 20"))
    assert residual_resolution_lines(top, "ctx\ny = 42", *triple) == (
        "y = 42",)
    assert residual_resolution_lines(top, "y = 42", *triple) == ("y = 42",)
    bottom = _unit("y = 99\nctx2", "Y = 20\nctx2",
                   refined=("y = 99", "y = 2", "Y = 20"))
    assert residual_resolution_lines(bottom, "y = 42\nctx2", *triple) == (
        "y = 42",)
    assert residual_resolution_lines(bottom, "y = 42", *triple) == ("y = 42",)


def test_a_resolution_in_the_spans_own_frame_goes_in_as_it_is():
    from capybase.patch_map.partial import residual_resolution_lines
    unit = _unit("y = 99", "Y = 20", refined=("y = 99", "y = 2", "Y = 20"))
    assert residual_resolution_lines(
        unit, "y = 42\nz = 1", ["y = 99"], ["Y = 20"]) == ("y = 42", "z = 1")


def test_two_frames_with_no_exact_placement_decline():
    """The marker block does not lie at one offset of both sides of the
    change between lines the sides share: nothing says where the
    resolution belongs in the span."""
    from capybase.patch_map.partial import residual_resolution_lines
    unit = _unit("A", "B", refined=("x\nA\ny", "o", "x\nB\nz"))
    assert residual_resolution_lines(
        unit, "M", ["x", "A", "y"], ["x", "B", "z"]) is None
    # no refined sides at all behind a match that was not raw
    assert residual_resolution_lines(
        _unit("A", "B"), "M", ["x", "A", "y"], ["x", "B", "z"]) is None


def test_rr15_07_mapping_count_mismatch_blocks_the_commit():
    """RR15-07 (fails pre-fix): plan_transport zipped group.changes
    against the mapped list with no length contract — a short list
    silently truncated the unseen changes and a MISSING dict entry
    yielded an empty list with the same effect: no plan for them, no
    BLOCKED mark, verdict TRANSPORTABLE (probe pre-fix: a group with
    two changes and no mapping entry -> TRANSPORTABLE). The mapper's
    contract is 1:1 (the classifier emits one stub per change even
    when unmapped); any mismatch now blocks the whole commit as
    FILE_MAPPING_UNSUPPORTED — effect completeness by construction."""
    from types import SimpleNamespace as NS
    from capybase.patch_map.transport import plan_transport, TransportVerdict
    hc = NS(op=NS(value="replace"), source_span=NS(start=1, end=1),
            deleted_lines=["a\n"], inserted_lines=["b\n"])
    group = NS(old_path="f.py", new_path="f.py", binary=False,
               created=False, deleted=False, changes=[hc, hc])
    plan = plan_transport(
        commit=NS(oid="c1", message="m"), target="t1", groups=[group],
        mapped_by_path={}, target_texts={"f.py": "x\ny\n"})
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT
    assert plan.reject_reason is not None


def test_rr15_08_planner_checks_collisions():
    """RR15-08 (fails pre-fix): _check_collisions lived ONLY inside
    materialize() — two overlapping APPLY spans (or duplicated
    insertion points) each classified APPLY independently, the plan
    read TRANSPORTABLE, and the accounting trusted a plan that could
    never construct (probe pre-fix: spans (1,3)+(2,4) both APPLY,
    verdict TRANSPORTABLE, materialize would return None). The
    collision test is a PLANNING invariant now, run over every APPLY
    across all files before the verdict."""
    from types import SimpleNamespace as NS
    from capybase.patch_map.transport import (
        plan_transport, TransportVerdict)
    from capybase.patch_map.types import Span, MappingKind
    from capybase.patch_map.classifier import MappedChange
    from capybase.patch_map.parser import ChangeOp

    def mc(cid, s, e):
        return MappedChange(
            change_id=cid, source_path="f.py", source_span=Span(1, 1),
            target_path="f.py", target_span=Span(s, e),
            operation=ChangeOp.REPLACE, anchors=(),
            mapping_kind=MappingKind.EXACT, reject_reason=None)

    def h(deleted, inserted):
        return NS(op=ChangeOp.REPLACE, source_span=Span(1, 1),
                  deleted_lines=deleted, inserted_lines=inserted)

    group = NS(old_path="f.py", new_path="f.py", binary=False,
               created=False, deleted=False,
               changes=[h(["a", "a", "a"], ["X"]),
                        h(["a", "a", "a"], ["Y"])])
    target = "a\na\na\na\n"
    # victim: overlapping spans both APPLY -> must NOT be transportable
    plan = plan_transport(
        commit=NS(oid="c1", message="m"), target="t1", groups=[group],
        mapped_by_path={"f.py": [mc("c1", 1, 3), mc("c2", 2, 4)]},
        target_texts={"f.py": target})
    assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT
    # control: disjoint spans with matching preimages stay transportable
    g2 = NS(old_path="f.py", new_path="f.py", binary=False,
            created=False, deleted=False,
            changes=[h(["a", "a"], ["X"]), h(["a", "a"], ["Y"])])
    assert plan_transport(
        commit=NS(oid="c1", message="m"), target="t1", groups=[g2],
        mapped_by_path={"f.py": [mc("c1", 1, 2), mc("c2", 3, 4)]},
        target_texts={"f.py": target}).verdict is TransportVerdict.TRANSPORTABLE


def test_rr15_21_root_commit_rescue_maps_empty_tree(tmp_path):
    """RR15-21 (fails pre-fix): rev-parse <root>^ fails on a root
    commit (no parent) and both rescue_bundle and
    shadow_report_for_commit returned None — the rescue/shadow
    machinery dead on the very first commit of a repository or an
    orphaned branch, even though commit_patch's diff-tree --root
    handles roots fine. The parent lookup now falls back to git's
    canonical EMPTY TREE hash."""
    import subprocess
    from capybase.git_backend import GitBackend
    from capybase.patch_map.mapper import rescue_bundle
    repo = tmp_path / "r"
    repo.mkdir()
    def g(*a):
        subprocess.run(["git", *a], cwd=repo, check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    (repo / "f.py").write_text("x = 1\n")
    g("add", "-A")
    g("commit", "-qm", "root")
    (repo / "f.py").write_text("x = 2\n")
    g("add", "-A")
    g("commit", "-qm", "second")
    root = subprocess.run(["git", "rev-parse", "HEAD~1"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    head_tree = subprocess.run(
        ["git", "rev-parse", "HEAD^{tree}"], cwd=repo,
        capture_output=True, text=True).stdout.strip()
    out = rescue_bundle(GitBackend(repo), root, head_tree)
    assert out is not None and len(out[0]) >= 1
    # control: a NON-root commit still resolves its real parent
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    out2 = rescue_bundle(GitBackend(repo), head, head_tree)
    assert out2 is not None


def test_rr15_48_concurrent_empty_insertions_at_one_boundary():
    """RR15-48: the collision checks covered overlapping non-empty
    regions and asymmetric empty-vs-non-empty pairs, but TWO empty
    spans anchored at the same boundary with different b coords
    ((5,4) and (5,0)) slipped every check — the non-empty leg needs
    b >= a, the asymmetric leg needs exactly one empty, and `seen`
    only catches exact tuple equality — so two concurrent insertions
    at one boundary verified as unambiguous (probe pre-fix: True)."""
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation, verify_accounting,
    )

    def ob(oid, span, rep):
        return PatchObligation(
            obligation_id=oid, path="f.txt", operation="insert",
            source_span=(0, 0), target_span=span, preimage=(),
            postimage=rep, state=ObligationState.TRANSPORTED,
            replacement=rep)

    t = "l1\nl2\nl3\nl4\nl5\nl6\n"
    # the victim: rebuild equality holds, both replacements land, and
    # pre-fix the pair verified — the insertion order at the shared
    # boundary is exactly the ambiguity the verifier exists to reject
    assert verify_accounting(
        "l1\nl2\nl3\nl4\nY\nX\nl5\nl6\n", t,
        [ob("o1", (5, 4), ("X",)), ob("o2", (5, 0), ("Y",))]
    ) is False
    # the report's exact span pair, opposite assignment
    assert verify_accounting(
        "l1\nl2\nl3\nl4\nX\nY\nl5\nl6\n", t,
        [ob("o1", (5, 0), ("X",)), ob("o2", (5, 4), ("Y",))]
    ) is False

    # controls: a single empty insertion still verifies (the guard
    # must not fire on the SELF-pair), and distinct boundaries verify
    assert verify_accounting(
        "l1\nl2\nl3\nl4\nZ\nl5\nl6\n", t,
        [ob("o1", (5, 4), ("Z",))]) is True
    assert verify_accounting(
        "l1\nl2\nW\nl3\nl4\nZ\nl5\nl6\n", t,
        [ob("o3", (5, 4), ("Z",)), ob("o4", (3, 2), ("W",))]) is True


def test_rr16_38_shadow_report_records_a_tree_oid_not_a_commit_oid(
        tmp_path):
    """RR16-38: shadow_report_for_commit resolved <commit>^ — the
    parent COMMIT oid — into MapReport.source_tree, whose name and
    sibling target_tree are TREE oids. Reads kept working (git
    resolves commit:path through its tree) but the RECORDED identity
    was the wrong kind, and a source_tree == target_tree parity
    check could never fire. The blueprint's ^{tree} fix was wrong a
    SECOND way — it resolves the commit's OWN tree (the post-state);
    the parent's tree is ~1^{tree}."""
    import subprocess
    from pathlib import Path
    from capybase.git_backend import GitBackend
    from capybase.patch_map.mapper import shadow_report_for_commit

    repo = tmp_path / "r"
    repo.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "t@t"],
                ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repo,
                   check=True)
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo,
        capture_output=True, text=True).stdout.strip()
    (repo / "b.py").write_text("y = 2\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c2"], cwd=repo,
                   check=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo,
        capture_output=True, text=True).stdout.strip()

    def tree_of(oid):
        return subprocess.run(
            ["git", "rev-parse", f"{oid}^{{tree}}"], cwd=repo,
            capture_output=True, text=True).stdout.strip()

    rep = shadow_report_for_commit(
        GitBackend(repo), head, tree_of(base))
    assert rep is not None
    # the parent's TREE — not the parent commit, not the own tree
    assert rep["source_tree"] == tree_of(base)
    assert rep["source_tree"] != base
    assert rep["source_tree"] != tree_of(head)
    # the parity check the report exists for, now capable of firing
    assert rep["source_tree"] == rep["target_tree"]
    # reads still resolve and mappings exist (behavior unchanged)
    assert len(rep["file_mappings"]) >= 1

    # the root-commit leg: ~1 fails, the RR15-21 empty-tree
    # fallback stands
    rep_root = shadow_report_for_commit(
        GitBackend(repo), base, tree_of(base))
    assert rep_root is not None


def test_rr17_17_rescue_bundle_reads_the_parent_tree(tmp_path):
    """RR17-17 (RR16-38's sibling): rescue_bundle resolved <commit>^
    — the parent COMMIT oid — into a field consumed as a TREE (the
    root-commit fallback is literally the empty TREE hash). Reads
    kept working through commit:path but the recorded identity is
    the wrong KIND for any tree-expecting consumer, and the report's
    own source_tree carried it. ~1^{tree} peels the first parent to
    its tree (the report's blueprint ^{tree} would resolve the
    commit's OWN tree — the post-state)."""
    import subprocess
    from pathlib import Path
    from capybase.git_backend import GitBackend
    from capybase.patch_map.mapper import rescue_bundle

    repo = tmp_path / "r"
    repo.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "t@t"],
                ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=repo, check=True)
    (repo / "a.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=repo,
                   check=True)
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    (repo / "b.py").write_text("y = 2\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "c2"], cwd=repo,
                   check=True)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()

    def tree_of(oid):
        return subprocess.run(
            ["git", "rev-parse", f"{oid}^{{tree}}"], cwd=repo,
            capture_output=True, text=True).stdout.strip()

    # the identity law, directly: the mapping consumed by the bundle
    # IS the parent's tree (verify through the git call the fix made)
    parent_tree = subprocess.run(
        ["git", "rev-parse", "--verify", f"{head}~1^{{tree}}"],
        cwd=repo, capture_output=True, text=True).stdout.strip()
    assert parent_tree == tree_of(base)
    assert parent_tree != base                 # a TREE, not the commit
    assert parent_tree != tree_of(head)        # the PARENT's, not own
    # end-to-end: the bundle reads cleanly off the parent tree, and
    # the rev-parse it ISSUES is the tree-peeling form (pre-fix: the
    # bare '^' — a commit oid)
    gb = GitBackend(repo)
    issued = []
    real_run = gb._run
    gb._run = lambda argv, what="": (
        issued.append(list(argv)) or real_run(argv, what=what))
    out = rescue_bundle(gb, head, tree_of(base))
    assert out is not None
    revs = [a for a in issued
            if a[:2] == ["rev-parse", "--verify"]]
    assert any(f"{head}~1^{{tree}}" in a for a in revs), issued


def test_rr17_21_a_multiline_rep_declines_fail_closed(tmp_path):
    """RR17-21 DISPOSITIONED UNREACHABLE-AND-FAIL-CLOSED (REPORT-5,
    HIGH): the report's victim — a rep element carrying an embedded
    newline — cannot occur through any live producer (APPLY postimages
    are parser splitlines products; the sole residual producer
    splitlines at orchestrator.py before the call), and IF one ever
    arrives the walk/verify model disagreement lands on the SAFE side:
    _verify rebuilds expected with the rep verbatim while n_lines
    re-splits the embedded newline, so the comparison fails and
    construct_partial declines to None — the mismatched file is
    discarded, never shipped. This pin freezes the fail-closed
    outcome: threading a multi-line rep through residual_lines yields
    None, not a corrupted result."""
    repo, head, tree = _mixed_repo(tmp_path / "rr17_21")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    results = construct_partial(
        plan, tt, {("f.py", res_id): ("y = 1\nz = 2",)})
    assert results is None


def test_rr19_37_identical_shapes_stay_a_non_unique_match():
    """RR19-37 REJECTED (the no-guess contract): the report wanted
    order-based pairing (assigned_units) so two identical-shape changes
    map to two identical-shape units — but content-identical sides make
    each triple's match NON-UNIQUE (both units match it), and the
    function's documented law declines exactly there ('None when ANY
    residual triple has no unique match — the granularity escape
    hatch... always correct'). Order-based pairing GUESSES position from
    list order: when the plan's change order and the target's marker
    order disagree, it splices the wrong resolution at the wrong span —
    the same wrong-site splice disease RR-N-66 just fixed cross-file,
    now same-file. When the duplicate changes' resolutions are also
    identical the decline costs nothing (interchangeable bytes); when
    they differ, the guess is dangerous — decline dominates both ways."""
    from types import SimpleNamespace as NS

    def unit(uid, cur, rep):
        return NS(unit_id=uid, path="svc.c", unit_kind="text_marker_block",
                  current=NS(text=cur), replayed=NS(text=rep))

    ev = [
        {"path": "svc.c", "change_id": "ch_1",
         "current": ['    log_error("timeout");'],
         "replayed": ["    metrics.record_timeout();"]},
        {"path": "svc.c", "change_id": "ch_2",
         "current": ['    log_error("timeout");'],
         "replayed": ["    metrics.record_timeout();"]},
    ]
    units = [unit("unit_alpha", '    log_error("timeout");\n',
                  "    metrics.record_timeout();\n"),
             unit("unit_beta", '    log_error("timeout");\n',
                  "    metrics.record_timeout();\n")]
    assert match_residual_units(ev, units) is None


def test_rr19_38_file_top_spans_are_one_based_and_slice_cleanly():
    """RR19-38 REJECTED (observation-false — the 0-based span has no
    producer): the report premised target_span.start == 0 driving
    lines[-1:hi] wraparound. Every producer is 1-BASED — the patch
    parser (git hunk headers count target lines from 1; an insertion at
    the file top yields Span(1, 0)), the classifier (t0+1 delete spans;
    anchor spans from 1-based target_line, minimum Span(1, 0)), and
    transport's own fallback (mc.target_span or Span(1, 0)) — and
    residual.py's docstring states the contract ('the plan's spans,
    1-based inclusive; the empty span slices empty'). lo = start - 1
    >= 0 on every reachable state; the file-top empty insertion slices
    EMPTY, never wraps to the file's bottom. The clamping blueprint
    would mask a hypothetical 0-based producer instead of exposing its
    off-by-convention bug."""
    from capybase.patch_map.residual import extract_residuals
    from capybase.patch_map.transport import (
        ChangeOp, Eligibility, EligibilityReason, FilePlan, PlannedChange,
        Span, TransportPlan)

    elig = Eligibility(
        kind=None, reason=EligibilityReason.INSERTION_SLOT_OCCUPIED,
        detail="")
    # the file-top insertion: the MINIMUM span, Span(1, 0) — empty
    ch = PlannedChange(
        change_id="f.py:insert:0", source_path="f.py",
        target_span=Span(1, 0), operation=ChangeOp.INSERT,
        eligibility=elig, preimage=(), postimage=("# new header",),
        preimage_hash="p", postimage_hash="q")
    plan = TransportPlan(commit="c0", target="t0",
                            files=(FilePlan("f.py", (ch,), 0, 1),),
                            verdict=None)
    text = "\n".join(f"line{i}" for i in range(10)) + "\n"
    out = extract_residuals(plan, {}, {"f.py": text})
    assert len(out) == 1
    # empty span slices empty — NOT the wraparound's last line
    assert out[0].current == ()
    # a span at the file HEAD takes the head lines
    ch2 = PlannedChange(
        change_id="f.py:replace:1", source_path="f.py",
        target_span=Span(1, 3), operation=ChangeOp.REPLACE,
        eligibility=elig, preimage=("line0", "line1", "line2"),
        postimage=("LINE0", "LINE1", "LINE2"),
        preimage_hash="p", postimage_hash="q")
    plan2 = TransportPlan(commit="c0", target="t0",
                             files=(FilePlan("f.py", (ch2,), 0, 1),),
                             verdict=None)
    out2 = extract_residuals(plan2, {}, {"f.py": text})
    assert out2[0].current == ("line0", "line1", "line2"), out2[0].current


def test_rr22_41_multi_file_ledgers_verify_through_path_scoping(tmp_path):
    """RR22-41 DISPOSITIONED OBSERVATION-FALSE (freeze pin, green both
    sides): the claim was that a multi-file plan's UNIFIED obligation
    list collides on line coordinates when verify_accounting runs per
    file. No live caller does that — the orchestrator groups the
    ledger by_path before each call (the RR-N-32 fix whose comment
    names exactly this multi-file disease) and the fabric adapter
    receives verify_ok as a computed flag; the function's own
    contract is 'the ledger for THIS file's text pair'.

    RR46-04 re-authored the fixture: the old single-path ledger
    (`_ledger_of` builds from f.py alone) left the misuse leg's
    `len(by_path) > 1` guard DEAD — the docstring's whole point (the
    full-ledger-against-one-file decline) was proven by nothing, and
    the lead assert was a `>= 1` re-scope. The three-file fixture
    arms the guard."""
    from capybase.patch_map.partial import (
        construct_partial,
        obligations_from_plan,
        verify_accounting,
    )
    repo, head, tree = _mixed_repo_three_files(tmp_path / "lg41")
    plan, mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files
                  for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    resolutions = {("f.py", res_id): ("y = 42",)}
    ledger = obligations_from_plan(plan, resolutions, mpp)
    results = construct_partial(plan, tt, resolutions)
    # the exact path set — three ledger files, no `>= 1` re-scope
    assert {o.path for o in ledger} == {"f.py", "g.py", "h.py"}, \
        sorted({o.path for o in ledger})
    by_path: dict[str, list] = {}
    for o in ledger:
        by_path.setdefault(o.path, []).append(o)
    assert len(by_path) > 1            # the misuse leg is ARMED
    # the production shape: each file against its OWN obligations
    for path, obs in by_path.items():
        if path in results:
            assert verify_accounting(results[path], tt[path], obs)
    # the misuse shape the report describes (full ledger against one
    # file) declines — cross-file contamination never verifies
    some_path = "f.py"
    assert verify_accounting(
        results[some_path], tt[some_path], ledger) is False


def test_rr24_53_target_tree_peeled_to_a_tree_oid(tmp_path):
    """RR24-53 (fails pre-fix): both facades peeled the SOURCE
    side (~1^{tree}, RR16-38) but recorded the target VERBATIM —
    the production callers pass head_oid() (a COMMIT), so the
    JSON audit carried a commit oid under target_tree and every
    source_tree == target_tree parity check could never fire.
    ^{tree} peels commits; an already-tree oid passes through."""
    import subprocess
    from capybase.git_backend import GitBackend
    from capybase.patch_map.mapper import (rescue_bundle,
                                           shadow_report_for_commit)

    r = tmp_path / "repo"
    r.mkdir()

    def g(*a):
        subprocess.run(["git", *a], cwd=r, capture_output=True,
                       check=True)

    g("init", "-q", "-b", "main")
    (r / "a.txt").write_text("one\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "base")
    (r / "b.txt").write_text("two\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "feat")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=r,
                          capture_output=True, text=True).stdout.strip()
    tree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=r,
                          capture_output=True, text=True).stdout.strip()
    git = GitBackend(str(r))

    rep = shadow_report_for_commit(git, head, head)
    assert rep["target_tree"] == tree          # the COMMIT peeled
    assert rep["target_tree"] != head
    assert rescue_bundle(git, head, head) is not None

    # an already-tree oid passes through unchanged
    rep2 = shadow_report_for_commit(git, head, tree)
    assert rep2["target_tree"] == tree


def test_rr25_11_span_bounds_and_satisfied_pre_state():
    """RR25-11 (probes verbatim: OOB target_span=(99,100) on a
    2-line file verified True — Python slicing clamps
    t_lines[0:98] silently, both the writer's walk and the
    verifier reproduce the SAME clamped arithmetic and the
    corruption certifies itself; a SATISFIED obligation whose
    postimage was NEVER in T ('old' at the span) verified True
    against a final that applied it — the verifier spliced the
    replacement in like a TRANSPORT instead of asserting T
    already held it). Bounds law: non-empty 1 <= a <= b <= len;
    empty insertion b == a-1, a <= len+1. The genuine-SATISFIED
    control (T already held the postimage) must stay True."""
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation, verify_accounting)

    def ob(oid, span, state, rep=("y",)):
        return PatchObligation(
            obligation_id=oid, path="a.py", operation="replace",
            source_span=(1, 1), target_span=span,
            preimage=("x",), postimage=tuple(rep),
            state=state, replacement=tuple(rep))

    # the OOB victim: span past EOF no longer certifies
    assert verify_accounting(
        "1\n2\ny\n", "1\n2\n",
        [ob("o1", (99, 100), ObligationState.TRANSPORTED)]) is False
    assert verify_accounting(
        "1\n2\ny\n", "1\n2\n",
        [ob("o1", (0, 1), ObligationState.TRANSPORTED)]) is False
    assert verify_accounting(
        "1\n2\ny\n", "1\n2\n",
        [ob("o1", (1, 99), ObligationState.TRANSPORTED)]) is False
    # empty spans: legal insertion slots pass bounds (behavior
    # unchanged), corrupt shapes refuse
    assert verify_accounting(
        "1\ny\n2\n", "1\n2\n",
        [ob("o1", (2, 1), ObligationState.TRANSPORTED)]) is True
    assert verify_accounting(
        "1\n2\ny\n", "1\n2\n",
        [ob("o1", (3, 2), ObligationState.TRANSPORTED)]) is True
    assert verify_accounting(
        "1\n2\ny\n", "1\n2\n",
        [ob("o1", (4, 3), ObligationState.TRANSPORTED)]) is False
    assert verify_accounting(
        "1\n2\ny\n", "1\n2\n",
        [ob("o1", (3, 1), ObligationState.TRANSPORTED)]) is False

    # the SATISFIED victim: T never held the postimage -> False
    ob_sat = PatchObligation(
        obligation_id="o2", path="a.py", operation="replace",
        source_span=(1, 1), target_span=(1, 1),
        preimage=("old",), postimage=("new",),
        state=ObligationState.SATISFIED, replacement=("new",))
    assert verify_accounting(
        "new\n2\n", "old\n2\n", [ob_sat]) is False
    # the genuine control: T already held it -> True (unchanged)
    assert verify_accounting(
        "new\n2\n", "new\n2\n", [ob_sat]) is True
    # in-range TRANSPORTED spans still verify (the ordinary path)
    assert verify_accounting(
        "y\n2\n", "x\n2\n",
        [ob("o3", (1, 1), ObligationState.TRANSPORTED)]) is True


def test_rr25_30_path_keyed_provenance_and_guarded_slice():
    """RR25-30 (probe verbatim: two files sharing change_id 'c0' —
    b.py's source_span (99, 100) OVERWROTE a.py's (10, 12) in the
    flat dict; and a Span(0, 1) target span sliced
    lines[-1:1] — Python read the -1 from the END — so the
    triple's current side went () instead of ('line1',), against
    the docstring's byte-for-byte promise). The provenance dicts
    key by (path, change_id), and the slice is the SAME guarded
    formula eligibility/transport use."""
    from types import SimpleNamespace

    from capybase.patch_map.eligibility import EligibilityReason
    from capybase.patch_map.residual import extract_residuals

    def _mc(cid, span, anchors=()):
        return SimpleNamespace(change_id=cid, source_span=span,
                               anchors=anchors)

    def _anchor(side="cur", sl=1, tl=1):
        return SimpleNamespace(side=side, source_line=sl,
                               target_line=tl, match_kind="exact",
                               duplicate_count=1)

    ch_a = SimpleNamespace(
        change_id="c0",
        operation=SimpleNamespace(value="REPLACE"),
        eligibility=SimpleNamespace(
            reason=EligibilityReason.TARGET_DIVERGED),
        preimage=("old",), postimage=("new",),
        target_span=SimpleNamespace(start=0, end=1))
    plan = SimpleNamespace(
        files=(SimpleNamespace(path="a.py", changes=(ch_a,)),))
    res = extract_residuals(
        plan,
        {"a.py": [_mc("c0", SimpleNamespace(start=10, end=12),
                      (_anchor(sl=11),))],
         "b.py": [_mc("c0", SimpleNamespace(start=99, end=100))]},
        {"a.py": "line1\nline2\nline3\n"})
    assert len(res) == 1
    # a.py's OWN provenance — b.py's c0 no longer overwrites
    assert res[0].source_span == (10, 12)
    assert res[0].anchors == (("cur", 11, 1, "exact", 1),)
    # the guarded slice: Span(0, 1) reads lines[0:1], not [-1:1]
    assert res[0].current == ("line1",)
    assert res[0].base == ("old",)
    assert res[0].replayed == ("new",)
    # a missing mapping stays the honest default
    ch_x = SimpleNamespace(
        change_id="zz",
        operation=SimpleNamespace(value="REPLACE"),
        eligibility=SimpleNamespace(
            reason=EligibilityReason.TARGET_DIVERGED),
        preimage=("a",), postimage=("b",),
        target_span=SimpleNamespace(start=2, end=1))
    plan2 = SimpleNamespace(
        files=(SimpleNamespace(path="a.py", changes=(ch_x,)),))
    res2 = extract_residuals(plan2, {}, {"a.py": "l1\nl2\nl3\n"})
    assert res2[0].source_span == (0, 0)
    assert res2[0].anchors == ()
    assert res2[0].current == ()   # the (k, k-1) slot slices empty


def test_an_empty_target_is_terminated_by_both_materializers():
    """An empty target carries no newline convention to preserve, and
    the transport's materializer terminates the inserted lines. The
    partial constructor read the empty target's absent newline as a
    convention and shipped the same plan's lines unterminated; the
    accounting verifier then held its convention check against the
    terminated text, certifying the unterminated one and refusing the
    transport's."""
    from capybase.patch_map.eligibility import (
        Eligibility, EligibilityKind, EligibilityReason)
    from capybase.patch_map.partial import (
        ObligationState, PatchObligation, construct_partial,
        verify_accounting)
    from capybase.patch_map.transport import (
        ChangeOp, FilePlan, PlannedChange, Span, TransportPlan,
        TransportVerdict, materialize)

    ch = PlannedChange(
        change_id="f.py:insert:0", source_path="f.py",
        target_span=Span(1, 0), operation=ChangeOp.INSERT,
        eligibility=Eligibility(
            kind=EligibilityKind.APPLY,
            reason=EligibilityReason.TARGET_MATCHES_PREIMAGE),
        preimage=(), postimage=("hdr", "l1"),
        preimage_hash="p", postimage_hash="q")
    plan = TransportPlan(commit="c0", target="t0",
                         files=(FilePlan("f.py", (ch,), 1, 0),),
                         verdict=TransportVerdict.TRANSPORTABLE)
    via_transport = materialize(plan, {"f.py": ""}, {"f.py": b""})
    assert via_transport == {"f.py": "hdr\nl1\n"}
    assert construct_partial(plan, {"f.py": ""}, {}) == via_transport

    # the verifier certifies the terminated text for an empty target,
    # and refuses the unterminated one
    obligation = PatchObligation(
        obligation_id="f.py:insert:0", path="f.py", operation="insert",
        source_span=(1, 0), target_span=(1, 0),
        preimage=(), postimage=("hdr", "l1"),
        state=ObligationState.TRANSPORTED, replacement=("hdr", "l1"))
    assert verify_accounting("hdr\nl1\n", "", [obligation])
    assert not verify_accounting("hdr\nl1", "", [obligation])

    # a target that deliberately lacks its newline keeps lacking it
    ch_nl = PlannedChange(
        change_id="f.py:insert:0", source_path="f.py",
        target_span=Span(2, 1), operation=ChangeOp.INSERT,
        eligibility=Eligibility(
            kind=EligibilityKind.APPLY,
            reason=EligibilityReason.TARGET_MATCHES_PREIMAGE),
        preimage=(), postimage=("hdr",),
        preimage_hash="p", postimage_hash="q")
    plan_nl = TransportPlan(commit="c0", target="t0",
                            files=(FilePlan("f.py", (ch_nl,), 1, 0),),
                            verdict=TransportVerdict.TRANSPORTABLE)
    assert construct_partial(plan_nl, {"f.py": "l1"}, {}) == {"f.py": "l1\nhdr"}
    assert materialize(plan_nl, {"f.py": "l1"}, {"f.py": b"l1"}) == {
        "f.py": "l1\nhdr"}
