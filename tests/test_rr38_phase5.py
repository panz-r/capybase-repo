"""Round 38 (REVIEW-REPORT-26) Phase 5 pins (part 1) — the git spine.

RR38-12 (via RF-754): the unmerged snapshot/restore round-trip rode
PATH BYTES through the lossy errors="replace" decode — a legacy
non-UTF-8 conflicted filename mangled into a DIFFERENT path, phantom
empty file + phantom index entry minted, and the decode-symmetric
verification certified it SUCCESS (S30-80b's law, the third axis).

RR38-13 (via RF-752): the canonical runner's env carried the nine
git-context variables — a planted GIT_DIR re-homes the whole session
past green preflights (env overrides beat `-C` discovery).

RR38-14: the run lock's tolerant reader parsed valid-JSON NON-OBJECTS
straight into record.get — every guarded command crashed at the
liveness beacon whose whole job is graceful refusal.

RR38-17: the snapshot validator's except tuple could not see its own
newest leg — a truthy non-dict `contexts` raised AttributeError past
the (KeyError, TypeError, ValueError) net, and the SHIPPED-artifact
leg (unguarded, unlike its override twin) crashed every run at
startup instead of degrading.
"""
import json
import os
import subprocess
from pathlib import Path


def _g(repo, *args, check=False):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True,
        check=check)


def _init(repo):
    repo.mkdir(parents=True, exist_ok=True)
    _g(repo, "init", "-q")
    _g(repo, "config", "user.email", "t@t.local")
    _g(repo, "config", "user.name", "Tester")


def _rr38_12_body(tmp_path):
    """Red pre-fix: the capture decoded through errors="replace" —
    caf\\xff.txt became caf\\xef\\xbf\\xbd.txt (a DIFFERENT path), the
    marker write hit a phantom file, the index replay minted a phantom
    entry, the REAL entry vanished, and the decode-symmetric verify
    returned True over the wreckage."""
    from capybase.git_backend import GitBackend
    repo = tmp_path / "r"
    _init(repo)
    fname = b"caf\xff.txt"
    p = repo / os.fsdecode(fname)
    p.write_bytes(b"base\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "base")
    main = _g(repo, "rev-parse", "--abbrev-ref",
              "HEAD").stdout.decode().strip()
    _g(repo, "checkout", "-qb", "feat")
    p.write_bytes(b"feat-side\n")
    _g(repo, "commit", "-qam", "feat")
    _g(repo, "checkout", "-q", main)
    p.write_bytes(b"main-side\n")
    _g(repo, "commit", "-qam", "main")
    _g(repo, "merge", "feat")            # conflict on the \xff path

    be = GitBackend(repo)
    snap = be.snapshot_unmerged()
    assert snap is not None
    (key,) = snap.keys()
    assert os.fsencode(key) == fname     # pre-fix: \xef\xbf\xbd
    captured_wt = snap[key][0]

    _g(repo, "reset", "-q")              # collapse the stages
    assert be.restore_unmerged(snap) is True
    raw = _g(repo, "ls-files", "-u", "-z").stdout
    assert fname in raw                  # the real entry survives
    assert b"\xef\xbf\xbd" not in raw    # pre-fix: the phantom entry
    assert p.read_bytes() == captured_wt  # markers restored byte-exact


def test_rr38_13_git_context_env_scrubbed(tmp_path, monkeypatch):
    """Red pre-fix: a planted GIT_DIR re-homed the session — the
    target's own committed file read as a deletion and
    worktree_is_clean() flipped to False with every internal check
    self-consistently green (env overrides beat `-C` discovery)."""
    from capybase.git_backend import GitBackend
    target = tmp_path / "t"
    _init(target)
    (target / "own.txt").write_text("x\n")
    _g(target, "add", "-A")
    _g(target, "commit", "-qm", "t")
    foreign = tmp_path / "f"
    _init(foreign)
    (foreign / "other.txt").write_text("y\n")
    _g(foreign, "add", "-A")
    _g(foreign, "commit", "-qm", "f")

    be = GitBackend(target)
    assert be.worktree_is_clean() is True
    monkeypatch.setenv("GIT_DIR", str(foreign / ".git"))
    assert be.worktree_is_clean() is True     # pre-fix: False
    # an ambient INDEX override must not re-home index reads either
    monkeypatch.setenv("GIT_INDEX_FILE",
                       str(foreign / ".git" / "index"))
    assert be.worktree_is_clean() is True
    # config is KEPT (RF-752's decision — cutting it breaks commit
    # identity): repo-local identity still stamps commits through the
    # runner (the regression guard for the scrub's scope).
    monkeypatch.delenv("GIT_DIR")
    monkeypatch.delenv("GIT_INDEX_FILE")
    _g(target, "config", "user.name", "Local Identity")
    be._run_ok(["commit", "--allow-empty", "-m", "id"],
               what="identity probe")
    assert _g(target, "log", "-1", "--format=%an").stdout.decode().strip() \
        == "Local Identity"


def test_rr38_14_nonobject_lock_reads_not_live(tmp_path):
    """Red pre-fix: `[]` PARSES (the JSONDecodeError arm never fires)
    and record.get detonated with AttributeError at the liveness
    beacon every mutating command reads first."""
    from capybase.runlock import live_lock
    d = tmp_path / ".rebase-agent"
    d.mkdir()
    (d / "run.lock").write_text("[]", encoding="utf-8")
    assert live_lock(tmp_path) is None       # pre-fix: AttributeError
    (d / "run.lock").write_text("3", encoding="utf-8")
    assert live_lock(tmp_path) is None


def test_rr38_17_nonobject_contexts_refused(tmp_path):
    """Red pre-fix: a truthy non-dict `contexts` raised AttributeError
    past the validator's (KeyError, TypeError, ValueError) net — the
    shape class the check exists to refuse bypassed the check."""
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    good = {"mechanisms": {"m": {"solve_rate": 0.5,
                                 "p90_wall_ms": 10.0,
                                 "contexts": {"py": {
                                     "solve_rate": 0.5}}}},
            "global": {"solve_rate": 0.5, "p90_wall_ms": 10.0}}
    assert orch._v1_snapshot_ok(good) is True        # control
    for bad in (["py"], "py", 5):
        snap = {"mechanisms": {"m": {"solve_rate": 0.5,
                                     "p90_wall_ms": 10.0,
                                     "contexts": bad}},
                "global": {"solve_rate": 0.5,
                           "p90_wall_ms": 10.0}}
        assert orch._v1_snapshot_ok(snap) is False   # pre-fix: raises


def test_rr38_12_unmerged_roundtrip_keeps_path_bytes():
    """The end-to-end \xff-filename round-trip (the report's probe
    shape). The scratch repo lives under /tmp directly — the CI
    basetemp mounts refuse non-UTF-8 filenames (EILSEQ), /tmp accepts
    them (probe-verified); removed in-run per the house /tmp
    hygiene."""
    import shutil
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="capy-r38-12-"))
    try:
        _rr38_12_body(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_rr38_20_strict_tier_defers_non_object_to_the_scan():
    """Red pre-fix: a valid-JSON non-object inside a fence hit the
    strict-first return, _as_dict converted it to the TERMINAL {} —
    and every later tier (including the documented "prefer the last
    balanced object" scan) was unreachable: a recoverable answer was
    classified parse_failed and the CEGIS ladder burned a full model
    round-trip re-asking for an answer the response already had."""
    from capybase.adapters.parsers import parse_resolution_json
    fenced = ('```json\n[1, 2]\n```\nand the answer:\n'
              '{"resolved_text": "x = 1"}')
    data, _w = parse_resolution_json(fenced)
    assert data.get("resolved_text") == "x = 1"    # pre-fix: {}
    # the answerless class still declines (the semantics to preserve)
    bare, _w2 = parse_resolution_json('```json\n[1, 2]\n```')
    assert bare == {}
    # control: the unfenced shape always reached the scan
    unfenced = ('here is a list [1, 2] and the answer:\n'
                '{"resolved_text": "y = 2"}')
    data3, _w3 = parse_resolution_json(unfenced)
    assert data3.get("resolved_text") == "y = 2"


def test_rr38_23_paren_from_import_yields_real_leaves():
    """Red pre-fix: the parenthesized from-import (the STANDARD
    multi-name idiom) yielded the literal '(' (multi-line) or
    '(parse_config'/'load)' (single-line) — the real leaves lost on
    BOTH faces of the guardrail (a candidate deleting the import
    passed; a faithful candidate false-failed)."""
    from capybase.future_obligations import (
        _imported_leaf_names, _imports_from_added)
    multi = "from config import (\n    parse_config,\n    load,\n)\n"
    assert _imported_leaf_names(multi) == {"parse_config", "load"}
    single = "from config import (parse_config, load)\n"
    assert _imported_leaf_names(single) == {"parse_config", "load"}
    # plain forms unchanged
    assert _imported_leaf_names(
        "from config import parse_config, load as ld\n") == \
        {"parse_config", "ld"}
    assert _imported_leaf_names("import a.b.c as abc\n") == {"abc"}
    # the CHECKER face: names a future commit imports from `defined`
    assert _imports_from_added(multi, {"parse_config", "other"}) == \
        {"parse_config"}                       # pre-fix: set()


def test_rr38_24_grouped_use_leaves_survive_inline_comments():
    """Red pre-fix: the grouped-use yield stays raw BY DESIGN but the
    leaf extractor never stripped comments — the fragment glues the
    following leaf to itself ('// legacy alias Display') and BOTH are
    lost (under-derivation on the generator face, false-reject on the
    checker face)."""
    from capybase.future_obligations import (
        _imported_leaf_names, _imports_from_added)
    commented = "use fmt::{\n    // legacy alias\n    Display,\n    Write,\n};\n"
    assert _imported_leaf_names(commented) == {"Display", "Write"}
    block = "use fmt::{\n    /* legacy */ Display,\n    Write,\n};\n"
    assert _imported_leaf_names(block) == {"Display", "Write"}
    clean = "use fmt::{\n    Display,\n    Write,\n};\n"
    assert _imported_leaf_names(clean) == {"Display", "Write"}
    assert _imports_from_added(
        commented, {"Display", "Write"}) == {"Display", "Write"}


def test_rr38_11_nested_distribution_floats_walled():
    """Red pre-fix: the finite wall stopped at the envelope's top-level
    scalars — one layer down, the nested score distributions rode bare
    float() (admitting NaN/Infinity and the string "nan" past the
    (TypeError, ValueError) net): a NaN median loaded ok=True, every
    median shift became NaN (abs(NaN) > k is False — the drift gate
    silently neutered exactly when the baseline is corrupt), and
    to_dict carried the bare nan into the save, which crashed AFTER
    computing everything."""
    import math

    from capybase.embeddings_calibration import (
        ScoreDistribution, _distribution_from_dict)
    nan = float("nan")
    d = _distribution_from_dict(
        {"count": 3, "min": 0.1, "max": 0.9, "mean": nan,
         "median": nan, "mad": nan})
    assert d.median == 0.0                       # pre-fix: nan
    assert d.mean == 0.0 and d.mad == 0.0
    assert d.count == 3

    # the drift gate: a genuinely shifted current vs a CORRUPT
    # baseline — post-fix the walled baseline (median 0.0) does REAL
    # math and the location check fires instead of NaN-neutering.
    from capybase.embeddings_calibration import compare_calibration
    cur = ScoreDistribution(count=5, minimum=0.4, maximum=0.5,
                            mean=0.42, median=0.42, mad=0.02)
    ok_cur = EmbeddingCalibration_probe(cur)
    # the corrupt baseline enters through the REAL intake (the
    # serialized envelope, as calibration_profile loads it)
    from capybase.embeddings_calibration import EmbeddingCalibration
    bad_base = EmbeddingCalibration.from_dict({
        "model": "m", "min_similarity": 0.5, "ok": True,
        "probed_at": "2026-01-01T00:00:00Z", "ks_separation": 0.5,
        "related_mad": 0.02, "unrelated_mad": 0.02,
        "related": {"count": 4, "min": nan, "max": nan,
                    "mean": nan, "median": nan, "mad": nan},
        "unrelated": {"count": 0},
    })
    rep = compare_calibration(ok_cur, bad_base)
    assert rep.drifted is True                   # pre-fix: False
    assert any("shifted" in r for r in rep.reasons)
    # the serializer never carries a non-finite (the save wall)
    blob = rep.to_dict()
    import json as _json
    _json.dumps(blob)                            # pre-fix: ValueError
    assert all(v is None or math.isfinite(v)
               for k, v in blob.items() if isinstance(v, float))


def EmbeddingCalibration_probe(related) -> "object":
    """A minimal EmbeddingCalibration carrying `related` (ok=True)."""
    from capybase.embeddings_calibration import (
        EmbeddingCalibration, ScoreDistribution)
    return EmbeddingCalibration(
        model="m", min_similarity=0.5, quantile_gap=0.2,
        related_p10=0.4, unrelated_p90=0.3, related=related,
        unrelated=ScoreDistribution(0, 0.0, 0.0, 0.0, 0.0, 0.0),
        ok=True, ks_separation=0.5, related_mad=0.02,
        unrelated_mad=0.02,
        isotonic_points=[], green_threshold=0.9, amber_threshold=0.7,
        red_threshold=0.5, probed_at="2026-01-01T00:00:00Z")


def test_rr38_26_nonscalar_glue_anchor_latches():
    """Red pre-fix: `anchor not in known` on an unhashable list raised
    TypeError instead of the contracted None — the documented per-unit
    latch became a whole-step abort walking _resolve_unit's unguarded
    try/finally frames, on the rescue path that only runs when
    generation already failed."""
    from capybase.splice_selection import parse_splice_answer
    chunks = [{"id": "A1", "lines": ["a"]},
              {"id": "R1", "lines": ["b"]}]
    good = '{"order": ["A1", "R1"], "glue": [{"after": ["A1"], "lines": ["x"]}]}'
    assert parse_splice_answer(good, chunks) is None  # pre-fix: raises
    unknown = '{"order": ["A1", "R1"], "glue": [{"after": "ZZ", "lines": ["x"]}]}'
    assert parse_splice_answer(unknown, chunks) is None   # control


def test_rr38_31_cjk_obligation_lines_enforced():
    """Red pre-fix: the noise exemption's ident class was the ASCII
    set — every all-non-ASCII obligation line (CJK comments, CJK
    identifiers) was silently unenforced by the default-on drop
    validator, purely-miss fail-open on a gate the law never
    intended to exempt."""
    from capybase.obligations import Obligations, SideObligations, \
        obligations_satisfied
    cjk = "# 注释：修复内存泄漏"
    obls = Obligations(
        current=SideObligations(added=[cjk], changed=[], removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok, dropped = obligations_satisfied(obls, "x = 1\n")   # line dropped
    assert ok is False                                   # pre-fix: True
    assert any("注释" in d for d in dropped)
    # punctuation/brace noise stays exempt (the law's own class)
    noise = Obligations(
        current=SideObligations(added=["}", ");"], changed=[],
                                removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok2, dropped2 = obligations_satisfied(noise, "x = 1\n")
    assert ok2 is True and dropped2 == []
    # a mixed line with one ASCII char still flags (boundary check)
    mixed = Obligations(
        current=SideObligations(added=["int x = ①;"], changed=[],
                                removed=[]),
        replayed=SideObligations(added=[], changed=[], removed=[]))
    ok3, _ = obligations_satisfied(mixed, "y = 2\n")
    assert ok3 is False


def test_rr38_29_lookalike_needs_preimage_gone():
    """Red pre-fix: only the single-line unique branch consulted the
    preimage — a 2-line postimage lookalike inside the ±5 window
    certified ALREADY_SATISFIED at the LOOKALIKE's lines while the
    span itself still held the preimage verbatim (the rescue skipped
    the real edit, wearing verifier-endorsed proof)."""
    from capybase.upstream_check import _postimage_satisfies
    block = ("if (!p)", "    return NULL;")
    preimage = ("if (p)", "    return 0;")
    hay = ["int main(void) {",
           "if (!p)", "    return NULL;",      # the lookalike (lines 2-3)
           "if (p)", "    return 0;",          # the span's OLD form (4-5)
           "return 1;", "}"]
    # the mapped span (4, 5) still holds the preimage: the lookalike
    # at 2-3 must NOT certify.
    got = _postimage_satisfies(hay, block, (4, 5), preimage)
    assert got == ("", None)                   # pre-fix: ("local", hit)
    # control: a genuine migration (preimage gone) still satisfies
    hay2 = ["int main(void) {",
            "if (!p)", "    return NULL;",
            "return 1;", "}"]
    got2 = _postimage_satisfies(hay2, block, (2, 3), preimage)
    assert got2[0] == "local"
    # span-less unique multi-line: preimage still present declines too
    got3 = _postimage_satisfies(hay, block, (0, 0), preimage)
    assert got3 == ("", None)                  # pre-fix: ("unique", ...)


def test_rr38_30_unmapped_sentinel_is_spanless():
    """Red pre-fix: the transport fabricated Span(1, 0) for unmapped
    changes — the checker's documented (0, 0) span-less contract was
    unreachable in production, and unplaceable obligations were
    certified against the file head (one occurrence near line 1 is
    precisely the lookalike class the span-less law exists for)."""
    from capybase.patch_map.transport import plan_transport
    from capybase.patch_map.types import (
        ChangeGroup, ChangeOp, HunkChange, MappedChange, MappingKind,
        Span)
    hc = HunkChange(op=ChangeOp.INSERT, source_span=Span(1, 1),
                    target_span=Span(1, 1), deleted_lines=(),
                    inserted_lines=("#include <config.h>",))
    group = ChangeGroup(old_path="a.c", new_path="a.c",
                        changes=[hc])
    mc = MappedChange(
        change_id="c1", source_path="a.c", source_span=Span(1, 1),
        target_path=None, target_span=None, operation=ChangeOp.INSERT,
        anchors=(), mapping_kind=MappingKind.UNMAPPED)
    plan = plan_transport([group], {"a.c": [mc]},
                          target_texts={"a.c": "#include <config.h>\n"})
    (fp,) = plan.files
    (pc,) = fp.changes
    assert (pc.target_span.start, pc.target_span.end) == (0, 0)
    #                      pre-fix: (1, 0)


def test_rr38_34_corrupt_probabilities_abstain():
    """Red pre-fix: the parser's wall collapsed corrupt wire
    probabilities to the UNMEASURED state (None) and the guard's
    `if not probabilities: return True` waved them through — the
    guard's own comment states the opposite law (corrupt abstains,
    never authorizes)."""
    from capybase.decisions import _parse_answer
    from capybase.decision_seats import boundary_margin_ok
    _a, _e, _d = _parse_answer({
        "choice": "CANDIDATE_A",
        "probabilities": {"CANDIDATE_A": "nan", "CANDIDATE_B": 0.05}},
        {"CANDIDATE_A", "CANDIDATE_B"})
    ans = _a
    assert ans is not None and ans.probabilities is not None
    #                      ^ the corrupt marker rides
    assert boundary_margin_ok(ans.probabilities,
                              chosen_key="CANDIDATE_A") is False
    # controls: absent probabilities still abstain-and-pass (unmeasured)
    none_ans = _parse_answer({"choice": "CANDIDATE_A"},
                             {"CANDIDATE_A"})[0]
    assert none_ans.probabilities is None
    assert boundary_margin_ok(None, chosen_key="CANDIDATE_A") is True
    # a thin genuine margin still declines
    thin = _parse_answer({
        "choice": "CANDIDATE_A",
        "probabilities": {"CANDIDATE_A": 0.52, "CANDIDATE_B": 0.48}},
        {"CANDIDATE_A", "CANDIDATE_B"})[0]
    assert boundary_margin_ok(thin.probabilities,
                              chosen_key="CANDIDATE_A") is False


def test_rr38_25_patch_map_records_carry_the_candidate_axis():
    """Red pre-fix (RF-755): the patch-map adapter's record ids and
    independence groups carried only the stopped_oid — the same
    stopped commit rescued under two candidates is TWO witnesses,
    never one (RR34-32's disease one adapter over: Fabric's observe
    is first-wins on id, step 2's records DROPPED and the two passes
    merged into one independence group)."""
    from capybase.evidence_fabric import EntityRef
    from capybase.patch_map.fabric_adapter import adapt_partial_ledger
    from capybase.patch_map.partial import ObligationState

    class _Obl:
        def __init__(self, oid):
            self.obligation_id = oid
            self.state = ObligationState.TRANSPORTED
            self.path = "a.c"
            self.source_span = (1, 1)
            self.target_span = (2, 2)
            self.operation = "insert"
            self.preimage = ()
            self.postimage = ("x",)

    seen = []

    class _Rec:
        def __init__(self, fab):
            self._fab = fab

        def declare(self, *a, **k):
            return None

        def observe(self, rec, **k):
            seen.append(rec)

    import capybase.patch_map.fabric_adapter as fa
    orig = fa.Fabric
    fa.Fabric = lambda recorder=None: _Rec(None)
    try:
        cand1 = EntityRef("candidate", "cand-A")
        cand2 = EntityRef("candidate", "cand-B")
        adapt_partial_ledger([_Obl("ob-1")], stopped_oid="deadbee",
                             candidate_ref=cand1, verify_ok=False)
        adapt_partial_ledger([_Obl("ob-1")], stopped_oid="deadbee",
                             candidate_ref=cand2, verify_ok=False)
    finally:
        fa.Fabric = orig
    ids = {r.id for r in seen}
    # both passes' records EXIST and name their own candidate axis
    assert "ledger:deadbee:cand-A:ob-1" in ids    # pre-fix: dropped
    assert "ledger:deadbee:cand-B:ob-1" in ids
    groups = {r.independence_group for r in seen}
    assert groups == {"ledger:deadbee:cand-A",
                      "ledger:deadbee:cand-B"}    # pre-fix: one group


def test_rr38_27_new_side_dump_joins_only_symbol_positions():
    """Red pre-fix: the family note dumped the NEW side's EVERY
    identifier into downstream_symbols — argument names masked
    genuine unrelated roots out of the P66 progress key forever, and
    the masked stall read as strict improvement (the extra-round
    grant and the third-round denial's false premise)."""
    from types import SimpleNamespace
    from capybase.repair_loop import RootLineage, delta_progress_key
    lin = RootLineage(original=(("a.py", "fetch_v1"),))
    lin.note_rewrite_family([
        ("ctx.fetch_v1(user_id, result)",
         "ctx.fetch_v2(user_id, result)")])
    assert "user_id" not in lin.downstream_symbols   # pre-fix: in
    assert "result" not in lin.downstream_symbols
    assert "fetch_v2" in lin.downstream_symbols       # the new form joins
    # the honest key: a round that fixes the root while surfacing
    # user_id/result-named unrelated roots COUNTS them
    delta = SimpleNamespace(root_new_diagnostics=[
        SimpleNamespace(path="a.py", symbol="user_id",
                        severity="error"),
        SimpleNamespace(path="a.py", symbol="result",
                        severity="error")])
    key = delta_progress_key(delta, lineage=lin)
    assert key[1] == 2                                # pre-fix: 0


def _ob_unit(base_text, cur_text, rep_text, *, kind="text_marker_block",
             marker_base=""):
    from types import SimpleNamespace
    return SimpleNamespace(
        unit_kind=kind, marker_base_text=marker_base,
        base=SimpleNamespace(text=base_text),
        current=SimpleNamespace(text=cur_text),
        replayed=SimpleNamespace(text=rep_text))


def test_rr38_32_fallback_base_shares_the_sides_scope():
    """Red pre-fix (RF-760): with no refinement the fallback diffed
    the WHOLE stage-1 base against hunk-interior sides — 298 false
    "removed" per ordinary hunk, the revert-detection leg
    structurally inert (never a changed pair), and the human
    acceptance report flooded uncapped."""
    from capybase.obligations import extract_obligations
    whole = "".join(f"line {i} = {i}\n" for i in range(1, 301))
    hunk_cur = "line 150 = NEW_VALUE\n"
    hunk_rep = "line 150 = 150\n"
    # merge-style markers (no base interior): region-scoped decline —
    # the ADDED leg stays, the uncomputable removed/changed legs are
    # honestly empty instead of garbage.
    unit = _ob_unit(whole, hunk_cur, hunk_rep)
    obls = extract_obligations(unit)
    assert obls.current.added == ["line 150 = NEW_VALUE"]
    assert obls.current.removed == []            # pre-fix: 297 lines
    assert obls.current.changed == []
    # diff3-style markers carry the block's OWN base interior — the
    # exact-scope base arms the changed (revert-detection) pair.
    unit3 = _ob_unit(whole, hunk_cur, hunk_rep,
                     marker_base="line 150 = 150\n")
    obls3 = extract_obligations(unit3)
    assert ("line 150 = 150", "line 150 = NEW_VALUE") \
        in obls3.current.changed                # pre-fix: inert
    assert obls3.current.removed == []
    # the whole-file unit kind keeps the original whole-base diff
    unitw = _ob_unit(whole, hunk_cur, hunk_rep, kind="whole_file")
    oblsw = extract_obligations(unitw)
    assert "line 150 = 150" in oblsw.current.removed   # control


def test_rr38_28_shadow_base_rides_the_hunk_tier():
    """Red pre-fix (RF-758): unit_texts implemented tiers 1 and 3
    only — every unrefined unit was judged against the WHOLE file
    while the accepted candidate was produced against the hunk base,
    systematically inverting the shadow's core datum in exactly the
    class the tier-2 recovery exists for."""
    from types import SimpleNamespace
    from capybase.counterfactual import classify_proposal, unit_texts
    from capybase.docs_union import propose_docs_union
    whole = ("# changelog\n\n## 1.0.1\n- first\n\n"
             "## 1.0.2\n- init release\n\n## 1.0.3\n- later\n")
    hunk_cur = "## 1.0.2\n- init release\n- current adds\n"
    hunk_rep = "## 1.0.2\n- init release\n- replayed adds\n"
    unit = SimpleNamespace(
        structural_metadata={},
        base=SimpleNamespace(text=whole),
        current=SimpleNamespace(text=hunk_cur),
        replayed=SimpleNamespace(text=hunk_rep))
    base, cur, rep = unit_texts(unit)
    assert base != whole                      # pre-fix: the whole file
    assert "## 1.0.2" in base
    # end-to-end: the union proposal against the tier-2 base matches
    # the accepted text -> would_have_solved (pre-fix: the whole-file
    # base declined it, "side removes existing entries").
    accepted = propose_docs_union("CHANGELOG.md", base, cur, rep).text
    assert accepted is not None
    assert classify_proposal(
        accepted, accepted_text=accepted, base_text=base) == \
        "would_have_solved"


def test_rr38_36_unknown_language_masks_both_comment_styles():
    """Red pre-fix: language=None inherited the Family-B mask alone —
    a rust/c file's `// }` comment counted as CODE and a comment brace
    REPAIRED the stack, passing a genuinely unbalancing edit on an
    acceptance-adjacent gate (fail-open)."""
    from capybase.brace_utils import brackets_balanced_masked
    rust = ("fn a() {\n"
            "    // } (legacy block closer)\n"
            "    work();\n")
    assert brackets_balanced_masked(rust, None) is False  # pre-fix: True
    assert brackets_balanced_masked(rust, "rust") is False   # control
    py = "def a():\n    # } comment\n    pass\n"
    assert brackets_balanced_masked(py, None) is True   # no converse block
    good_rust = "fn a() {\n    work();\n}\n"
    assert brackets_balanced_masked(good_rust, None) is True


def test_rr38_37_literal_ref_line_declines_factoring():
    """Red pre-fix: a side carrying a LITERAL @A<digits> line (test
    fixtures, docs/templates for this protocol) made the reference
    grammar ambiguous — expansion consumed the literal as the
    reference and landed the span at the wrong position."""
    from capybase.common_spans import (
        expand_factored_resolution, factor_common_spans)
    shared = "".join(f"shared_{i}\n" for i in range(60))
    base = "head\n" + shared + "tail\n"
    cur = "head\n" + shared + "@A1\n"      # the literal content line
    rep = "head\n" + shared + "other\n"
    factored = factor_common_spans(base, cur, rep)
    assert factored is None                    # pre-fix: a factored dict
    # control: no literal @A line — factoring still works
    factored2 = factor_common_spans(base, cur.replace("@A1", "cur-x"),
                                   rep)
    assert factored2 is not None
    expanded = expand_factored_resolution(
        factored2["rendered_base"], factored2["spans"])
    assert expanded is not None


def test_rr38_38_shape_view_on_the_physical_axis():
    """Red pre-fix: the shape view manufactured 4 phantom line breaks
    where the pipeline's split("\\n") view has none — identical-shape
    siblings missed reuse/pattern hits."""
    from capybase.memory.shape import _normalize
    text = ("alpha\x1cbeta\ngamma\fddelta\u2028eps\x0beta\nzeta")
    got = _normalize(text)
    assert len(got.split("\n")) == 3            # pre-fix: 7 lines


def test_rr38_39_dedup_key_distinguishes_non_utf8():
    """Red pre-fix: the candidate dedup key encoded with
    errors="replace" — every distinct surrogate (the NORMAL
    representation of non-UTF-8 bytes in this house) mapped to the
    same U+FFFD and two materially different candidates collapsed to
    one with no journal trace."""
    from capybase.decision_seats import _text_key
    assert _text_key("\udcc0\udcc1") != _text_key("\udcc2\udcc3")
    assert _text_key("plain") == _text_key("plain")   # control


def test_rr38_40_explain_names_unreadable_decisions(tmp_path):
    """Red pre-fix: `evidence explain` counted only survivors — a
    wrong-shaped decision event vanished with no marker while its
    sibling command names the drop."""
    import json as _json
    from capybase.evidence_explain import explain_session
    j = tmp_path / "journal.jsonl"
    good = {"event_type": "decision_made", "session_id": "s",
            "seq": 1, "payload": _good_decision_payload()}
    bad = {"event_type": "decision_made", "session_id": "s",
           "seq": 2, "payload": {"garbage": True}}
    j.write_text(_json.dumps(good) + "\n" + _json.dumps(bad) + "\n",
                 encoding="utf-8")
    out = explain_session(j)
    assert "decisions: 1 (1 unreadable)" in out     # pre-fix: "decisions: 1"


def _good_decision_payload() -> dict:
    from capybase.evidence_fabric import Decision
    # via the class's own from_dict round-trip (the explain reader's
    # own construction path)
    d = Decision.from_dict(_fallback_decision())
    return d.to_dict()


def _fallback_decision() -> dict:
    return {"result": "accept", "policy_name": "p",
            "policy_version": "1", "input_claims": [],
            "evidence_ids": [], "rule_path": ""}


def test_rr38_41_drift_gate_names_the_embeddings_axis(
        tmp_path, real_profile_loader):
    """Red pre-fix: the drift gate named the LLM axis only — an
    embeddings-model swap under a constant LLM profile fed the
    comparison a baseline from a DIFFERENT embedding space and the
    advisory verdict attributed the drift to calibration instability.
    CARRIED in the review pass: the pin was a source grep (green
    whatever the gate does) and the human report said NOTHING on a
    skip; it now drives the real command on a swapped-model baseline —
    the drift comparison is skipped AND named for a human reader."""
    import io
    from tests.test_cli_calibrate_embeddings import (
        _DomainFakeClient, _factory)
    from capybase.cli import _run_calibrate_embeddings
    from capybase.config import Config
    from capybase.calibration_profile import ModelProfile
    # a prior calibration under a DIFFERENT embeddings model (same LLM
    # model — the swap the old gate could not see)
    from capybase.calibration_profile import (
        ModelProfile, PromptProfileSection)
    from capybase.prompt_profile import OutputLayout, PromptProfile
    prior = ModelProfile(model="vibethink", max_tokens=4096,
                         prompt=PromptProfileSection(
                             profile=PromptProfile(
                                 output_layout=OutputLayout.JSON_V6)))
    prior.embedding_calibration = {"model": "old-embed"}
    prior.save(tmp_path / "model_profile.json")
    cfg = Config()
    cfg.model.model = "vibethink"
    cfg.memory.embeddings_model = "qwen-embed"
    buf = io.StringIO()
    rc = _run_calibrate_embeddings(
        cfg, repo=str(tmp_path),
        profile_path=str(tmp_path / "model_profile.json"),
        client_factory=_factory(_DomainFakeClient()), out=buf)
    assert rc == 0
    assert "drift comparison skipped" in buf.getvalue()
    assert "old-embed" in buf.getvalue()      # names the swap


def test_rr38_42_rewriter_matches_the_attestation_boundary_class():
    """Red pre-fix: the miner attested punctuation-tailed stale uses
    by LOOKAROUND (RR27-09's own pinned reason) while the scoped
    rewriter compiled \\b — whose trailing boundary between `>` and
    `(` never fires — so the attested line was kept verbatim and the
    deterministic substitution under-delivered on exactly the uses
    its applicability names."""
    from capybase.cluster_repair import _rewrite_identifier
    text = "    auto p = db.operator->();\n"
    new_text, changed = _rewrite_identifier(
        text, "operator->", "fetch", target_lines={1}, language="cpp")
    assert changed == [1]                       # pre-fix: []
    assert "db.fetch()" in new_text
    # control: occurrences inside longer identifiers untouched
    t2 = "    auto q = operator_x();\n"
    _n2, c2 = _rewrite_identifier(t2, "operator", "op",
                                  target_lines={1}, language="cpp")
    assert c2 == []


# ── RR38-35 (the open leg): common-span factoring splices CODE ─────────

def _rr38_35_resolve(repo, shared_line):
    """Drive the real factoring seat (_resolve_unit) on a rust unit whose
    prompt sides are separator-projected and deferred-masked — the
    defaults the orchestrator passes — and return the stash plus the raw
    current side."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.adapters.separator_projection import project_separators
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    common = "".join(f"    let shared_{i:03d} = {i};\n" for i in range(80))
    common = common.replace("    let shared_020 = 20;\n",
                            f"    {shared_line}\n")
    cur_t = "fn f() {\n    let top = 1;\n" + common + "    let bottom = 2;\n}\n"
    rep_t = "fn f() {\n    let top = 3;\n" + common + "    let bottom = 4;\n}\n"
    base_t = "fn f() {\n    let top = 0;\n" + common + "    let bottom = 0;\n}\n"
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1
    cfg.model.enable_self_consistency = False
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.validation.enable_per_unit_syntax_check = False
    cfg.features.structural_resolution = False
    cfg.features.combination_search = False
    cfg.future.enable_source_portfolio = False
    cfg.future.enable_common_span_factoring = True

    class _Garbage:
        def complete(self, messages, **kw):
            return LLMResponse(text="garbage — the parse may fail")

    engine = ResolutionEngine(cfg.model, client=_Garbage())
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    orch.step = 1
    unit = ConflictUnit(
        session_id="s", step_index=1, path="lib.rs", language="rust",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base_t),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_t),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep_t),
        original_worktree_text=cur_t,
        marker_span=(0, cur_t.count("\n") - 1))
    unit.structural_metadata["diff3_refined"] = {
        "current": cur_t, "base": base_t, "replayed": rep_t}
    unit.structural_metadata["diff3_projected"] = {
        k: project_separators(v, "rust")
        for k, v in (("current", cur_t), ("base", base_t),
                     ("replayed", rep_t))}
    orch._resolve_unit(unit, max_retries=0)
    return unit.structural_metadata.get("_common_span_factoring"), cur_t


def test_rr38_35_a_dense_shared_line_round_trips(repo):
    """Red pre-fix: the spans were built from the separator-PROJECTED
    prompt sides, so expanding a keep-current answer spliced the dense
    shared line back as separator fragments on separate physical lines
    (the R29-F3 style corruption of unconflicted code)."""
    from capybase.common_spans import expand_factored_resolution
    line = "let v = f(g(h(i, j), k), m);"
    stash, cur_t = _rr38_35_resolve(repo, line)
    assert stash is not None, "the unit must factor"
    out = expand_factored_resolution(stash["rendered_cur"], stash["spans"])
    assert out == cur_t
    assert f"    {line}\n" in out


def test_rr38_35_a_deferred_comment_round_trips_and_stays_hidden(repo):
    """Red pre-fix: the deferred-comment mask was applied before
    factoring, so the span carried the BLANKED comment into the file (a
    line no separator rejoin can recover). The mask is a display
    concern: the model still never sees the comment."""
    from capybase.common_spans import expand_factored_resolution
    line = "let retries = 3; // tuned under load during the q3 incident"
    stash, cur_t = _rr38_35_resolve(repo, line)
    assert stash is not None
    assert expand_factored_resolution(
        stash["rendered_cur"], stash["spans"]) == cur_t
    assert any("tuned under load" in s for s in stash["spans"])
    for side in ("rendered_cur", "rendered_base", "rendered_rep"):
        assert "tuned under load" not in stash[side]


def _rr38_35_candidate(prompt_version):
    import json
    from types import SimpleNamespace as NS
    from capybase.resolution_engine import ResolutionEngine
    eng = ResolutionEngine.__new__(ResolutionEngine)
    eng.config = NS(model="m")
    # the answer is a genuine multi-line call; the sides also carry the
    # one-line form, so a separator rejoin would collapse it
    cur = "x = 1\nfoo(x)\nfoo(\nx)\n"
    unit = NS(unit_id="u", language="rust",
              current=NS(text=cur), replayed=NS(text=cur),
              base=NS(text=cur), structural_metadata={
                  "diff3_projected": {"current": cur, "base": cur,
                                      "replayed": cur},
                  "_common_span_factoring": {"spans": ["foo(\nx)"]}})
    text = "@A1" if "#f" in prompt_version else "foo(\nx)"
    resp = NS(text=json.dumps({"resolved_text": text,
                               "explanation": "e"}),
              finish_reason="stop", raw={}, mean_token_entropy=0.0)
    return eng._candidate_from_response(unit, prompt_version, resp)


def test_rr38_35_a_factored_answer_is_not_rejoined():
    """Red pre-fix: a factored prompt renders the CODE sides, so its
    answer carries no separator echo — the rejoin could only collapse a
    genuine multi-line construct whose pieces concatenate to a real line
    elsewhere."""
    assert _rr38_35_candidate("v1#f").resolved_text == "foo(\nx)"


def test_rr38_35_an_unfactored_echo_still_rejoins():
    """Control: R29-F3's rejoin still serves projected (unfactored)
    prompts."""
    assert _rr38_35_candidate("v1").resolved_text == "foo(x)"
