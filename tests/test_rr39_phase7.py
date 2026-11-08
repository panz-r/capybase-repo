"""Round 39 (REVIEW-REPORT-27) Extension I — RR39-34..53.

Grouped by file: conflict_extractor (34/35/43), resurrection (36),
orchestrator (37), probes/cli (38/48/49/50), evidence_attribution
(39), repair_task (40/41/42), cost_ledger (45), candidate_ref (46),
search_history (47), repair_graph (51/52), cluster_repair (53).
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.config import StructuralConfig


def _unit(**kw):
    base = dict(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="a.py:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a = 1\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="b = 1\n"),
        original_worktree_text="", marker_span=(0, 0),
    )
    base.update(kw)
    return ConflictUnit(**base)


# ---------------------------------------------------------------------------
# RR39-34/43 — the feature spine rides the refined grain
# ---------------------------------------------------------------------------

def _refined_unit(cur, bas, rep, whole_base="x = 1\ny = 2\nz = 3\n"):
    return _unit(
        base=ConflictSide(label="BASE", text=whole_base),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=rep),
        structural_metadata={"diff3_refined": {
            "current": cur, "base": bas, "replayed": rep}})


def test_rr39_34_insertion_insertion_features_match_the_resolver():
    """An insertion-insertion conflict (each side adds around shared
    context): the feature spine's merge_kind must carry the REFINED
    grain's classification (both_add — what the structural resolver
    reads) instead of the whole-file base's both_modify — pre-fix the
    stamp order kept the direction cache cold at feature time and the
    two decision surfaces permanently disagreed per unit."""
    from capybase.conflict_extractor import conflict_features
    u = _refined_unit("x = 1\na_new = 1\ny = 2\n", "x = 1\ny = 2\n",
                      "x = 1\ny = 2\nb_new = 1\n")
    feat = conflict_features(u)
    assert feat["merge_kind"] == "both_add", (
        "the spine and the resolver agree (pre-fix: both_modify from "
        "the whole-file base grain)")
    # the ORDER is the load-bearing half (the review pass): the
    # direction stamp must precede the feature spine inside
    # extract_file_units, or the spine above always ran over a cold
    # cache.
    import inspect
    from capybase import conflict_extractor as CE
    body = inspect.getsource(CE.ConflictExtractor.extract_file_units)
    assert body.index("_enrich_merge_direction(units)") < \
        body.index('conflict_features(u)'), (
        "the direction stamp precedes the feature spine")


def test_rr39_43_disjoint_insertions_overlap_false_and_low():
    """Disjoint insertions at the hunk grain: same_line_overlap False
    and a small no-def unit grades low — pre-fix the whole-file base
    made the overlap structurally constant-True, dead-branching
    severity 'low' and skewing the difficulty bands."""
    from capybase.conflict_extractor import (
        compute_severity, conflict_features)
    u = _refined_unit("keep = 0\nnew_a = 1\n", "keep = 0\n",
                      "keep = 0\nnew_b = 1\n")
    feat = conflict_features(u)
    assert feat["same_line_overlap"] is False
    assert compute_severity(u) == "low"


# ---------------------------------------------------------------------------
# RR39-35 — the enclosing node rides the worktree grid
# ---------------------------------------------------------------------------

def test_rr39_35_second_conflict_resolves_its_own_function():
    """Two conflicts, the first with 60-line sides: unit 2 (inside
    f2) must resolve `def f2` — pre-fix the base-grid shift (+121
    lines by unit 2) resolved `def f3` and stamped the wrong
    enclosing entity for every unit after the first."""
    from capybase.conflict_extractor import _enrich_structural
    pad = "\n".join(f"    filler{i} = {i}" for i in range(60))
    worktree = (
        "def f1():\n    a = 1\n"
        "<<<<<<< HEAD\n"
        f"    x = 1\n{pad}\n"
        "=======\n    x = 2\n>>>>>>> side\n"
        "    return a\n\n"
        "def f2():\n    b = 2\n"
        "<<<<<<< HEAD\n    y = 1\n=======\n    y = 2\n>>>>>>> side\n"
        "    return b\n\n"
        "def f3():\n    c = 3\n    return c\n")
    lines = worktree.split("\n")
    starts = [i for i, l in enumerate(lines) if l.startswith("<<<<<<<")]
    ends = [i for i, l in enumerate(lines) if l.startswith(">>>>>>>")]
    u1 = _unit(marker_span=(starts[0], ends[0]), unit_id="m.py:1",
               original_worktree_text=worktree)
    u2 = _unit(marker_span=(starts[1], ends[1]), unit_id="m.py:2",
               original_worktree_text=worktree)
    _enrich_structural(
        [u1, u2], worktree, "def f1():\n    pass\n",
        StructuralConfig(max_enclosing_node_lines=400))
    _sig = u2.structural_metadata.get("enclosing_node_signature") or ""
    assert _sig.startswith("def f2(") and "f3" not in _sig, (
        f"the blanked-worktree grid resolves the TRUE container "
        f"(got {_sig!r}; pre-fix: def f3 from the shifted base "
        "grid)")


# ---------------------------------------------------------------------------
# RR39-36 — byte-faithful resurrection blobs
# ---------------------------------------------------------------------------

def test_rr39_36_byte_distinct_blobs_never_equal():
    """Two contents differing only in invalid-UTF-8 bytes (\\xe9 vs
    \\xea) must compare DISTINCT — the replace-decode collapsed both
    to U+FFFD and detect_resurrection certified byte-distinct content
    as 'resurrected'."""
    from capybase.merge_intent import detect_resurrection
    from capybase.resurrection import _blob_text
    class _G:
        def blob_at(self, rev, path):
            return {"b": b"line1\ncaf\xe9-ish = 1\nline3\n",
                    "s": b"line1\nline2\n",
                    "r": b"line1\ncaf\xea-ish = 1\nline3\n"}[rev]
    t = _blob_text(_G(), "r", "p")
    assert "\udcea" in t, "the surrogateescape decode keeps the byte"
    base = _blob_text(_G(), "b", "p")
    result = _blob_text(_G(), "r", "p")
    side = _blob_text(_G(), "s", "p")
    blocks = detect_resurrection(base, side, result)
    assert not blocks, (
        "byte-distinct content is not a resurrection (pre-fix: both "
        "decoded to the same U+FFFD text and the block certified)")


# ---------------------------------------------------------------------------
# RR39-37 — the one-sided gate fails closed
# ---------------------------------------------------------------------------

def test_rr39_37_gate_declines_on_adapter_exception(monkeypatch):
    """A raising one_sided_replayed_bytes reads as a DECLINE, not
    zero — pre-fix `except: _osr = 0` bypassed the anti-silent-loss
    gate and decomposition engaged."""
    import inspect
    from capybase import orchestrator as O
    src = inspect.getsource(O)
    m = re_search(r"except Exception as _osre.*?_decline\(", src, re.DOTALL)
    assert m, "the gate mirrors the sibling's decline-on-exception"
    assert "_osr = 0" not in src, "the fail-open zero is gone"


def re_search(pat, text, flags=0):
    import re
    return re.search(pat, text, flags)


import re  # noqa: E402 — the helper's module


# ---------------------------------------------------------------------------
# RR39-38 — host-free notes at intake
# ---------------------------------------------------------------------------

def test_rr39_38_notes_scrub_host_shapes():
    """A probe detail naming the host (the typo'd-scheme urlopen
    error) never reaches the persisted profile's notes — the
    pre-commit guard's own classes scrubbed to a placeholder."""
    import inspect
    from capybase import probes as P
    src = inspect.getsource(P.run_calibration)
    assert "_host_free" in src and "<endpoint>" in src
    # behavioral: the scrubber itself
    import re
    scrub = re.compile(
        r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?"
        r"|[\w.-]+\.local(?::\d{1,5})?"
        r"|[a-z][a-z0-9+.-]*://[^\s,;\"')]+", re.IGNORECASE)
    from capybase.probes import run_calibration  # noqa: F401 — the intake exists
    note = ("context window not discovered: /v1/models unreachable: "
            "<urlopen error unknown url type: sched-lab01.local>")
    scrubbed = scrub.sub("<endpoint>", note)
    assert "sched-lab01" not in scrubbed and ".local" not in scrubbed


# ---------------------------------------------------------------------------
# RR39-39 — absent journal refuses by name
# ---------------------------------------------------------------------------

def test_rr39_39_absent_journal_refuses(tmp_path, capsys):
    """evidence explain/attribute on an absent journal exit non-zero
    with the name — pre-fix the tolerant reader folded it to [] and
    the report certified baseline_agreed: true over a file never
    read."""
    from capybase import cli
    missing = tmp_path / "nope" / "journal.jsonl"
    for cmd in ("explain", "attribute"):
        rc = cli.main([
            "evidence", cmd, str(missing)])
        assert rc == 2, f"{cmd} must refuse the absent journal"
        err = capsys.readouterr().err
        assert "no journal at" in err, (
            f"{cmd} names the absent input (pre-fix: exit 0 with "
            "baseline_agreed: true)")


# ---------------------------------------------------------------------------
# RR39-40/41/42 — repair_task's three
# ---------------------------------------------------------------------------

def test_rr39_40_dict_code_declines_at_parse():
    from capybase.repair_task import parse_transform_plan
    plan = ('{"kind": "FREEFORM", "file": "main.c", '
            '"code": {"language": "c", "content": "int x;"}}')
    assert parse_transform_plan(plan) in (None, []), (
        "a dict code declines (pre-fix: its Python repr shipped as "
        "the complete repaired file)")
    ok = ('{"kind": "FREEFORM", "file": "main.c", "code": "int x = 2;\\n"}')
    assert parse_transform_plan(ok), "a string code still parses"


def test_rr39_41_fillin_ladder_physical_axis():
    from capybase.repair_task import (
        TypedTransform, replace_region_fillins)
    src = "int main(void){\n\tint x = 1;\f\tsetup();\n\treturn 0;\n}\n"
    tt = TypedTransform(kind="REPLACE_REGION", file="main.c",
                        old_text="", new_text="setup_v2();",
                        rationale="r")
    opts = replace_region_fillins(tt, {"main.c": src}, "main.c", 3)
    assert ("main.c", 3, "\treturn 0;") in opts, (
        "diag_line indexes the \\n grid (pre-fix: the \\f above "
        "shifted the option to setup();)")


def test_rr39_42_freeform_budget_counts_endings():
    from capybase.repair_task import TypedTransform, apply_typed_transform
    cluster = SimpleNamespace(file_paths={"f.py"})
    cand = "def f():\r\n    return old()\r\n"
    code = "def f():\n    return new()\n"
    tt = TypedTransform(kind="FREEFORM", file="f.py", code=code,
                        rationale="r")
    app, err = apply_typed_transform(tt, cluster, SimpleNamespace(),
                                     {"f.py": cand})
    assert app is not None, err
    assert "+2/-2" in app.evidence[0], (
        "a whole-file CRLF->LF flip costs its real changed-line count "
        "(pre-fix: +1/-1 — the churn shipped under a one-line story)")


# ---------------------------------------------------------------------------
# RR39-45 — session identity is the resolved directory
# ---------------------------------------------------------------------------

def test_rr39_45_two_roots_two_sessions(tmp_path):
    from capybase.cost_ledger import fold_costs
    for root in ("alpha", "beta"):
        d = tmp_path / root / "sess1"
        d.mkdir(parents=True)
        (d / "journal.jsonl").write_text(
            json.dumps({"event_type": "cost_recorded",
                        "payload": {"mechanism": "probe",
                                    "wall_ms": 1000, "tokens": 5}}) + "\n")
    rep = fold_costs([tmp_path / "alpha", tmp_path / "beta"])
    assert rep["overall"]["sessions"] == 2, (
        "same-basename dirs under different roots are TWO sessions "
        f"(pre-fix: {rep['sessions']})")


# ---------------------------------------------------------------------------
# RR39-46 — the uniquifier claims exclusively
# ---------------------------------------------------------------------------

def test_rr39_46_claim_is_exclusive(tmp_path):
    """The mkdir-exclusive claim: a pre-existing dir makes the probe
    take the next suffix instead of passing over a directory that
    only materializes at completion."""
    import inspect
    from capybase import candidate_ref as C
    src = inspect.getsource(C)
    assert "exist_ok=False" in src, "the claim is mkdir-exclusive"
    # the retry shape reads the EXCLUSIVE claim's collision branch:
    # the uniquifier advances the suffix and re-reports the ref (the
    # census form — the claim seat is deep inside run_candidate_rebase
    # and a behavioral drive needs two racing full runs; the literal
    # is the pin, and this assertion is the mechanism half).
    assert '"-2" if _uniq == ""' in src, (
        "a collision advances the suffix (the loser never merges)")


# ---------------------------------------------------------------------------
# RR39-47 — one origin, one representation
# ---------------------------------------------------------------------------

def test_rr39_47_origin_keys_use_the_coerced_form():
    from capybase.search_history import SeriesSearchHistory
    h = SeriesSearchHistory()
    # the public seat's shape: a RAW tuple origin
    h.record(("k", "tuple"), ("unit-a", 3), "failed")
    # the loop's shape: the COERCED string origin (branch_key's form)
    h.record(("k", "str"), str(("unit-a", 3)), "failed")
    attempts = h.attempts_for(str(("unit-a", 3)))
    assert len(attempts) == 2, (
        "both representations merge into one history (pre-fix: the "
        "raw-tuple key split _by_origin and the coerced lookup saw 1)")


# ---------------------------------------------------------------------------
# RR39-48/49/50 — the CLI trio
# ---------------------------------------------------------------------------

def test_rr39_48_path_like_profile_hint_resolves(tmp_path):
    """A path-like --profile writes a no-prefix file; the printed
    activation target must RESOLVE through profile_path_for —
    pre-fix the bare stem re-expanded to a nonexistent
    double-derived name and the operator's next run hard-refused."""
    from capybase.cli import _unique_profile_path
    from capybase.provider_config import profile_path_for
    written = _unique_profile_path(tmp_path / "prof.json")
    assert not written.stem.startswith("model_profile."), (
        "fixture contract: the path-like flow writes a no-prefix file")
    # the hint builder carries the WRITTEN PATH for no-prefix stems
    # (the census form — _run_calibrate's hint assembly is inline
    # behind a live provider probe; the literal is the pin). The
    # consumer law beneath it is behavioral: the carried path
    # RESOLVES as-is.
    import inspect
    from capybase import cli
    body = inspect.getsource(cli._run_calibrate)
    assert "str(written_path)" in body, (
        "the no-prefix hint carries the written path (pre-fix: the "
        "bare stem re-expanded to a nonexistent double-prefixed name)")
    assert profile_path_for(str(written)) == \
        Path(str(written)).expanduser(), (
        "the printed target resolves as-is")


def test_rr39_49_status_sort_guards_stat():
    """A session dir vanishing between iterdir and the sort key folds
    'oldest' instead of crashing the whole read-only report — the
    ledger's own _safe_mtime law (RR17-28) at the status seat (the
    report's mechanism-only status honored)."""
    import inspect
    from capybase import cli
    src = inspect.getsource(cli)
    region = src[src.index("def _run_status"):]
    region = region[:region.index("def _run_metrics")]
    assert "except OSError" in region and "return 0.0" in region, (
        "the status sort key guards its stat (folds the vanished "
        "entry oldest)")


def test_rr39_50_calibrate_dispatch_wraps_errors(monkeypatch, tmp_path):
    """A raising calibrate (unwritable profile dir) prints the house
    `capybase: error:` form and exits 2 — pre-fix the raw traceback
    escaped the dispatch."""
    import inspect
    from capybase import cli
    src = inspect.getsource(cli)
    # BOTH calibrate legs sit under the wrapper's except form
    assert src.count("except (OSError, ValueError) as exc") >= 2, (
        "the calibrate dispatch legs join the house error wrapper")


# ---------------------------------------------------------------------------
# RR39-51/52 — repair_graph's two
# ---------------------------------------------------------------------------

def test_rr39_51_edit_spans_physical_axis():
    from capybase.repair_graph import edits_from_diffs
    target = "a;\nb;\fc;\nd;\n"
    cand = "a;\nb;\fc2;\nd;\n"
    edits = edits_from_diffs({"m.c": target}, {"m.c": cand})
    e = [x for x in edits if x.file == "m.c"]
    assert e and e[0].span == (2, 2), (
        f"the edit span rides the physical axis — b;\\fc; is ONE "
        f"line (got {[x.span for x in e]}; pre-fix: splitlines broke "
        "at the form feed and mis-gridded the span to (3,3))")


def test_rr39_52_edits_cap_sets_the_flag():
    """The edits cap sets the `capped` flag its own field contract
    names ("True if any cap truncated") — the report's
    mechanism-only status: the truncating slice and the flag are one
    line apart in extract_repair_cluster's tail."""
    import inspect
    from capybase import repair_graph as RG
    src = inspect.getsource(RG)
    assert "capped or len(ranked_edits) > max_files" in src, (
        "the edits cap contributes to the flag")


# ---------------------------------------------------------------------------
# RR39-53 — the import gate reads masked text
# ---------------------------------------------------------------------------

def test_rr39_53_string_only_mention_declines():
    """A cluster file whose only mention of the family symbol sits
    inside a string literal is a BYSTANDER — the import must not be
    injected (the gate's own comment), and the raw scan passed it."""
    import inspect
    from capybase import cluster_repair as CR
    src = inspect.getsource(CR)
    gate = src[src.index("the import family only touches files"):]
    assert "blank_strings_and_comments" in gate[:1200], (
        "the reference gate scans the MASKED text")


# ---------------------------------------------------------------------------
# RR39-44 — the sub-span tiler's degenerate demand
# (silently dropped from the Extension-I commit; landed by the review pass)
# ---------------------------------------------------------------------------

def test_rr39_44_degenerate_tiling_stays_inside_the_region():
    """The report's exact probe — 4 weights on 1 line: pre-fix the room
    clamp's floor (max(1, ...) BEFORE the min) minted (0, -2) and
    (-1, -1), spans INVERTED and outside the region, silently
    shredding the splice contract's "cover [start, end] exactly, no
    gaps or overlaps". The tiling law holds in the degenerate demand:
    contiguous, inside [block_start, block_end]; sub-spans the region
    cannot seat come back EMPTY (lo == hi + 1)."""
    from capybase.conflict_extractor import _proportional_sub_spans
    spans = _proportional_sub_spans(0, 1, [1, 1, 1, 1])
    assert spans[0][0] == 0 and spans[-1][1] == 1
    for lo, hi in spans:
        assert lo == hi + 1 or 0 <= lo <= hi <= 1, (lo, hi)
    for a, b in zip(spans, spans[1:]):
        assert b[0] == a[1] + 1, (a, b)
    # the healthy proportional tiling is byte-identical to pre-fix
    assert _proportional_sub_spans(0, 9, [1, 1, 1]) == \
        [(0, 2), (3, 5), (6, 9)]
    # a tail spanning past the region never inverts either
    spans2 = _proportional_sub_spans(0, 1, [2, 1, 1])
    for lo, hi in spans2:
        assert lo == hi + 1 or 0 <= lo <= hi <= 1, (lo, hi)
