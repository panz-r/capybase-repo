"""Round 42 (REVIEW-REPORT-30) pins — the scripts tier: RR42-11/12/13
(the corpus miner and the fixup-surface audit).

Each pin was driven red against the pre-fix code before its fix landed.
"""

from __future__ import annotations

import hashlib
import json
import importlib.util
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, _ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fetch_mod = _load("_rr42_fetch", "scripts/fetch_mergeconflict_datasets.py")

_needs_git = pytest.mark.skipif(shutil.which("git") is None,
                                reason="git not available")


def _g(repo, *a, check=True):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t",
         *a], capture_output=True, text=True, check=check)


# ---------------------------------------------------------------------------
# RR42-11 — the corpus miner never folds failure into absence
# ---------------------------------------------------------------------------

def _archive(tmp_path, files: dict[str, str]):
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    arc = downloads / "ds.tar.gz"
    with tarfile.open(arc, "w:gz") as tar:
        for name, body in files.items():
            data = body.encode()
            ti = tarfile.TarInfo(f"ds-top/{name}")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
    md5 = hashlib.md5(arc.read_bytes()).hexdigest()
    return downloads, md5


def test_rr42_11a_a_truncated_extraction_is_re_extracted(tmp_path, monkeypatch):
    # The reviewer's drive: an extracted-then-truncated dest re-ran as
    # "[skip] already extracted" — the missing folder never restored,
    # permanently across re-runs (presence, not integrity).
    downloads, md5 = _archive(tmp_path, {"a/one.txt": "1\n", "b/two.txt": "2\n"})
    external = tmp_path / "external"
    monkeypatch.setattr(fetch_mod, "DOWNLOADS", downloads)
    monkeypatch.setattr(fetch_mod, "EXTERNAL", external)
    ds = fetch_mod.Dataset(id="ds", kind="archive", url="", license="MIT",
                           source_url="", md5=md5, archive_name="ds.tar.gz",
                           extract_subdir="ds", extractor="hdiff")
    dest = fetch_mod.extract(ds)
    assert (dest / "b" / "two.txt").is_file()
    shutil.rmtree(dest / "b")                       # interrupted / truncated
    dest = fetch_mod.extract(ds)
    assert (dest / "b" / "two.txt").read_text() == "2\n"


def test_rr42_11a_control_a_complete_extraction_still_skips(
        tmp_path, monkeypatch, capsys):
    downloads, md5 = _archive(tmp_path, {"a/one.txt": "1\n"})
    monkeypatch.setattr(fetch_mod, "DOWNLOADS", downloads)
    monkeypatch.setattr(fetch_mod, "EXTERNAL", tmp_path / "external")
    ds = fetch_mod.Dataset(id="ds", kind="archive", url="", license="MIT",
                           source_url="", md5=md5, archive_name="ds.tar.gz",
                           extract_subdir="ds", extractor="hdiff")
    fetch_mod.extract(ds)
    capsys.readouterr()
    fetch_mod.extract(ds)
    assert "[skip]" in capsys.readouterr().out


def _conflicting_merge_repo(tmp_path):
    """base -> two branches change the same line -> a resolved merge."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _g(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "a.rs").write_text("fn f() {\n    base();\n}\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "base")
    _g(repo, "checkout", "-qb", "side")
    (repo / "src" / "a.rs").write_text("fn f() {\n    side();\n}\n")
    _g(repo, "commit", "-qam", "side")
    _g(repo, "checkout", "-q", "main")
    (repo / "src" / "a.rs").write_text("fn f() {\n    main();\n}\n")
    _g(repo, "commit", "-qam", "main")
    _g(repo, "merge", "-q", "side", check=False)
    (repo / "src" / "a.rs").write_text("fn f() {\n    main();\n    side();\n}\n")
    _g(repo, "add", "-A")
    _g(repo, "commit", "-qm", "merge")
    return repo


def _corrupt_blob(repo, rev, path):
    sha = _g(repo, "rev-parse", f"{rev}:{path}").stdout.strip()
    obj = repo / ".git" / "objects" / sha[:2] / sha[2:]
    obj.chmod(0o644)
    obj.write_bytes(b"garbage")


@_needs_git
def test_rr42_11b_a_failed_blob_read_is_named_not_an_empty_base(
        tmp_path, monkeypatch):
    # The reviewer's chain: `git show` failing on a path that EXISTS at
    # the merge base (the blobless clone's lazy fetch failing INSIDE the
    # read; merge-tree had already fetched its blobs) returned None, and
    # the modify/modify conflict was admitted as add/add with base="".
    repo = _conflicting_merge_repo(tmp_path)
    base = _g(repo, "merge-base", "HEAD^1", "HEAD^2").stdout.strip()
    real_git = fetch_mod._git

    def _lazy_fetch_fails(r, *args, **kw):
        if args[:1] == ("show",) and args[1].startswith(base):
            return subprocess.CompletedProcess(
                args, 128, "", "fatal: could not fetch blob from promisor")
        return real_git(r, *args, **kw)

    monkeypatch.setattr(fetch_mod, "_git", _lazy_fetch_fails)
    with pytest.raises(fetch_mod.MiningGitError):
        fetch_mod._show_blob(repo, base, "src/a.rs")
    out = list(fetch_mod.iter_git_history_conflicts(repo))
    assert not [t for t in out if isinstance(t, fetch_mod.ConflictTuple)]
    refusals = [t for t in out if isinstance(t, fetch_mod.MiningRefusal)]
    assert len(refusals) == 1 and refusals[0].path == "src/a.rs"


@_needs_git
def test_rr42_11b_a_corrupt_object_is_refused_not_silently_dropped(tmp_path):
    # A corrupted loose object (the reviewer's offline stand-in): the
    # read raises by name, and merge-tree's own rc 128 — pre-fix parsed
    # as "conflict with no files", the merge silently vanished — is a
    # named merge-level refusal.
    repo = _conflicting_merge_repo(tmp_path)
    base = _g(repo, "merge-base", "HEAD^1", "HEAD^2").stdout.strip()
    _corrupt_blob(repo, base, "src/a.rs")
    with pytest.raises(fetch_mod.MiningGitError):
        fetch_mod._show_blob(repo, base, "src/a.rs")
    out = list(fetch_mod.iter_git_history_conflicts(repo))
    assert not [t for t in out if isinstance(t, fetch_mod.ConflictTuple)]
    assert len([t for t in out
                if isinstance(t, fetch_mod.MiningRefusal)]) == 1


@_needs_git
def test_rr42_11b_control_absent_is_none_and_present_reads(tmp_path):
    repo = _conflicting_merge_repo(tmp_path)
    assert fetch_mod._show_blob(repo, "HEAD", "src/nope.rs") is None
    assert "main();" in fetch_mod._show_blob(repo, "HEAD", "src/a.rs")
    tuples = list(fetch_mod.iter_git_history_conflicts(repo))
    assert len(tuples) == 1
    assert isinstance(tuples[0], fetch_mod.ConflictTuple)
    assert "base();" in tuples[0].base


@_needs_git
def test_rr42_11c_a_broken_clone_is_a_failure_not_no_conflicts(tmp_path):
    # rev-list rc 128 on a non-repository read as zero merges -> "no
    # conflicts found", exit 0.
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    with pytest.raises(fetch_mod.MiningGitError):
        list(fetch_mod.iter_git_history_conflicts(not_a_repo))


def test_rr42_11d_markers_in_oracle_is_counted(tmp_path, monkeypatch, capsys):
    # The markers-in-oracle skip `continue`d without a filtered[] count —
    # the report could not reconcile scan -> written.
    ext = tmp_path / "external"
    (ext / "dsx").mkdir(parents=True)
    monkeypatch.setattr(fetch_mod, "EXTERNAL", ext)
    monkeypatch.setattr(fetch_mod, "TESTDATA", tmp_path / "out")
    oracle = ("fn f() {\n<<<<<<< HEAD\n    a();\n=======\n    b();\n"
              ">>>>>>> x\n}\n")
    tup = fetch_mod.ConflictTuple(
        folder=ext / "dsx", base="fn f() {\n    o();\n}\n",
        current="fn f() {\n    a();\n}\n",
        replayed="fn f() {\n    b();\n}\n", merged=oracle,
        language="rust", merge_sha="", conflict_path="src/a.rs")
    monkeypatch.setitem(fetch_mod.EXTRACTORS, "fake_rr42",
                        lambda root: iter([tup]))
    ds = fetch_mod.Dataset(id="dsx", kind="archive", url="", license="MIT",
                           source_url="", extract_subdir="dsx",
                           extractor="fake_rr42")
    fetch_mod.process(ds, language="rust")
    assert "markers_in_oracle" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# RR42-12 — the fixup-surface audit never reads git failure as "clean"
# ---------------------------------------------------------------------------

audit_mod = _load("_rr42_audit", "scripts/audit_human_fixup_surface.py")


@_needs_git
def test_rr42_12_a_failed_diff_is_an_error_not_clean(tmp_path, monkeypatch,
                                                     capsys):
    # The reviewer's drive: a bogus merge sha -> `git diff` rc != 0 -> the
    # empty set -> the audit line read "clean" and the case counted into the
    # denominator as clean (the leak looks narrower exactly when infra fails).
    repo = _conflicting_merge_repo(tmp_path)
    with pytest.raises(audit_mod.AuditGitError):
        audit_mod.fixup_surface(repo, "deadbeef" * 5, "src/a.rs")
    td = tmp_path / "td"
    td.mkdir()
    (td / "bad-0001.json").write_text(json.dumps({
        "dataset": "x-history", "merge_sha": "deadbeef" * 5,
        "conflict_path": "src/a.rs"}))
    (td / "good-0001.json").write_text(json.dumps({
        "dataset": "x-history",
        "merge_sha": _g(repo, "rev-parse", "HEAD").stdout.strip(),
        "conflict_path": "src/a.rs"}))
    (td / "orphan-0001.json").write_text(json.dumps({
        "dataset": "noclone-history", "merge_sha": "a" * 40,
        "conflict_path": "src/a.rs"}))
    monkeypatch.setattr(audit_mod, "TESTDATA", td)
    monkeypatch.setattr(audit_mod, "clone_dir",
                        lambda ds: repo if ds == "x-history" else None)
    rows = audit_mod.audit(["bad-0001", "good-0001", "orphan-0001"])
    out = capsys.readouterr().out
    bad = next(r for r in rows if r["case"] == "bad-0001")
    assert bad["error"] and "ERROR" in out
    orphan = next(r for r in rows if r["case"] == "orphan-0001")
    assert orphan["verdict"] == "no_clone"
    # only the audited case is in the denominator
    assert "non-empty fixup surface: 0/1" in out
    assert "excluded" in out


@_needs_git
def test_rr42_12_control_a_real_merge_reads_its_surface(tmp_path):
    repo = _conflicting_merge_repo(tmp_path)
    v1, v2, surface = audit_mod.fixup_surface(
        repo, _g(repo, "rev-parse", "HEAD").stdout.strip(), "src/a.rs")
    assert surface == set()


# ---------------------------------------------------------------------------
# RR42-13 — build_markers is hermetic (machine-independent corpus bytes)
# ---------------------------------------------------------------------------

_B = "fn f() {\n    base();\n}\n"
_C = "fn f() {\n    cur();\n}\n"
_R = "fn f() {\n    rep();\n}\n"


@_needs_git
def test_rr42_13_a_global_conflict_style_never_changes_corpus_bytes(
        tmp_path, monkeypatch):
    # The reviewer's drive: GIT_CONFIG_GLOBAL with merge.conflictStyle=diff3
    # put a ||||||| base section into marker_original — identical inputs,
    # different corpus bytes per host.
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    plain = fetch_mod.build_markers(_B, _C, _R)
    cfg = tmp_path / "gitconfig"
    cfg.write_text("[merge]\n\tconflictStyle = diff3\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(cfg))
    styled = fetch_mod.build_markers(_B, _C, _R)
    assert "|||||||" not in styled
    assert styled == plain


def test_rr42_13_an_infra_failure_is_named_not_empty_markers(monkeypatch):
    # merge-file infra failures (signal death, rc 255) landed in the conflict
    # branch returning empty stdout, which admit_case mislabels
    # "empty_markers" — an infra error counted as a corpus-quality stat.
    import subprocess as sp
    monkeypatch.setattr(
        fetch_mod, "_git",
        lambda repo, *a, **k: sp.CompletedProcess(a, 255, "", "fatal: x"))
    with pytest.raises(fetch_mod.MiningGitError):
        fetch_mod.build_markers(_B, _C, _R)


@_needs_git
def test_rr42_13_control_clean_merge_and_conflict():
    assert fetch_mod.build_markers(
        "a\nb\nc\n", "A\nb\nc\n", "a\nb\nC\n") is None
    out = fetch_mod.build_markers(_B, _C, _R)
    assert out.count("<<<<<<<") == 1 and "cur();" in out and "rep();" in out


# ---------------------------------------------------------------------------
# RR42-14..18 — the LOW tail
# ---------------------------------------------------------------------------

from capybase.f1_adjudication import _resolve_f1_ballot  # noqa: E402


def test_rr42_14_out_of_range_confidence_reads_neutral_zero():
    # Pre-fix: 60 (a percentage form) clamped UP to 1.0 and the caller's
    # conf >= 0.70 authorized a wholesale side pick scored below the bar.
    ch, conf, _r = _resolve_f1_ballot({"decision": "current",
                                       "confidence": 60})
    assert ch == "current" and conf == 0.0
    for bad in (-0.5, 2.0, 1.5, float("inf"), float("nan")):
        assert _resolve_f1_ballot({"decision": "weave",
                                   "confidence": bad})[1] == 0.0
    # controls: in-range values unchanged
    assert _resolve_f1_ballot({"decision": "weave",
                               "confidence": 0.85})[1] == 0.85
    assert _resolve_f1_ballot({"decision": "weave", "confidence": 0})[1] == 0.0


def test_rr42_14_negated_ballots_abstain_never_flip():
    # The reviewer's probes: contractions and neg-quantifiers sat outside
    # the (neither|not|rather than|instead of) wall — "don't take current"
    # chose CURRENT.
    for deco in ("don't take current", "do not take current",
                 "no current", "not replayed"):
        assert _resolve_f1_ballot({"decision": deco}) is None, deco


from capybase.tier_a import consider_tier_a  # noqa: E402


def test_rr42_15_nan_operands_never_ready():
    # RR35-39 walled the bars, not the operands: nan/inf failed both
    # comparisons vacuously and read READY (the coordinator's drives).
    for rate in (float("nan"), float("inf"), float("-inf")):
        assert consider_tier_a(rate, 100).decision == "not_now", rate
    assert consider_tier_a(0.99, float("nan")).decision == "not_now"
    assert consider_tier_a(1.0, float("inf")).decision == "not_now"
    # controls: the real gates hold (RATE_BAR=1.0, MIN_JUDGED=30)
    assert consider_tier_a(1.0, 5).decision == "not_now"    # min_judged
    assert consider_tier_a(1.0, 100).decision == "ready"
    assert consider_tier_a(0.99, 100).decision == "not_now"  # rate bar


from capybase.color import RED, make_styler, style  # noqa: E402

_HOSTILE = "conf\x1b]0;pwned\x07lict.py"


def test_rr42_16_control_sequences_never_reach_the_terminal():
    # Pre-fix: the OSC sequence survived style() inside the styled span
    # AND the make_styler(False) passthrough — a hostile repo name
    # executes terminal-control sequences; --no-color renders it raw.
    out = style(_HOSTILE, RED)
    assert "\x1b]0;" not in out and "pwned" not in out
    plain = make_styler(False)(_HOSTILE, RED)
    assert "\x1b]0;" not in plain and "pwned" not in plain
    # controls: styling itself still works, plain text unchanged
    assert style("ok.py", RED) == "\x1b[31mok.py\x1b[0m"
    assert make_styler(False)("ok.py", RED) == "ok.py"
    assert out == "\x1b[31mconflict.py\x1b[0m"


from capybase.metrics import compute_metrics  # noqa: E402
from types import SimpleNamespace  # noqa: E402


class _Store:
    """The memory store's barrier shape (RR38-50): __iter__ drops the
    unreadable rows, count_unreadable() names them."""

    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter([r for r in self._rows if r is not None])

    def count_unreadable(self):
        return sum(1 for r in self._rows if r is None)


def test_rr42_17_unreadable_rows_are_named_in_the_report():
    # The reviewer's drive: 2 valid accepted + 2 unreadable rows rendered
    # "2 accepted, 100% accept rate" with no mention of the skipped half.
    rows = [
        SimpleNamespace(provenance="plain_llm", outcome="accepted",
                        validator_features={}),
        SimpleNamespace(provenance="plain_llm", outcome="accepted",
                        validator_features={}),
        None, None,
    ]
    report = compute_metrics(_Store(rows))
    assert report.unreadable == 2
    assert "2 unreadable" in report.render_table()


def test_rr42_17_control_a_clean_store_says_nothing():
    rows = [SimpleNamespace(provenance="plain_llm", outcome="accepted",
                            validator_features={})]
    assert "unreadable" not in compute_metrics(_Store(rows)).render_table()


def test_rr42_18_a_null_normalized_witness_is_a_named_refusal():
    # The RR15-29 twin's port: an explicit None `normalized` crashed the
    # first witness read with AttributeError (an unnamed crash in the
    # differential leg); the kinds/norms read three lines below already
    # applied the law. Now: an empty view -> the NAMED mismatch refusal.
    import dataclasses
    import importlib.util as _iu
    spec = _iu.spec_from_file_location(
        "_rr42_cx_fixture", _ROOT / "tests" / "test_counterexample.py")
    cxf = _iu.module_from_spec(spec)
    spec.loader.exec_module(cxf)
    from capybase.counterexample import counterexample_from
    probe, cls, obl = cxf._srtc()
    nulled = dataclasses.replace(
        cls, witness={**(cls.witness or {}), "normalized": None})
    with pytest.raises(ValueError, match="do not match"):
        counterexample_from(nulled, obl, probe=probe)
    # control: the healthy pair still builds
    assert counterexample_from(cls, obl, probe=probe) is not None


# ---------------------------------------------------------------------------
# RR42-19 — a C dereference statement is never a comment
# ---------------------------------------------------------------------------

from capybase.subsumption_evidence import classify_loser_delta  # noqa: E402


def test_rr42_19_a_dereference_statement_is_absent_not_comment():
    # The coordinator's probe (the production language="c"): a loser
    # adding the real statement `*p = 42;` the winner lacks classified
    # comments:1 — the rendered evidence asserted "only comments" and
    # the affirmative false-covered claim at four takeover seats.
    d = classify_loser_delta("int q;\n", "int q;\n*p = 42;\n", "int q;\n",
                             language="c")
    assert d.comments == 0, d
    assert len(d.absent) >= 1


def test_rr42_19_a_continuation_deref_is_not_a_comment_either():
    d = classify_loser_delta("int q;\n", "int q;\n    *p + 7);\n",
                             "int q;\n", language="c")
    assert d.comments == 0, d


def test_rr42_19_control_real_comment_lines_still_classify_comment():
    for line in ("/* trailing note */", "// note", "* a doc continuation",
                 "*p;  /* bare deref, no body — still not prose"):
        d = classify_loser_delta("int q;\n", f"int q;\n{line}\n",
                                 "int q;\n", language="c")
        assert d.comments <= 1, line
    d = classify_loser_delta("int q;\n",
                             "int q;\n/* trailing note */\n// x\n",
                             "int q;\n", language="c")
    assert d.comments == 2, d


# ---------------------------------------------------------------------------
# RR42-26..28 — subsumption_evidence's remaining evidence laws
# ---------------------------------------------------------------------------

def test_rr42_26_a_comment_mention_never_adopts():
    # The reviewer's probe: a winner mentioning `scheduler_state` only in
    # a TODO comment ADOPTED a loser line using it; the string-literal
    # control already did not — the asymmetry was comments.
    base = "void run() {\n    tick();\n}\n"
    winner = ("void run() {\n    tick();\n"
              "    // TODO: wire scheduler_state in later\n}\n")
    loser = ("void run() {\n    tick();\n"
             "    if (scheduler_state) {\n}\n")
    d = classify_loser_delta(winner, loser, base, language="c")
    assert d.adopted == [] and len(d.absent) == 1, d
    # control: a real code use in the winner still adopts
    winner_code = ("void run() {\n    tick();\n"
                   "    use(scheduler_state);\n}\n")
    d2 = classify_loser_delta(winner_code, loser, base, language="c")
    assert len(d2.adopted) == 1, d2


def test_rr42_27_reblocked_tail_is_deterministic_across_hash_seeds():
    # The reviewer's five-seed drive flipped the must-survive tail between
    # 'return 2;' and 'return 1;' (set iteration order).
    import os
    import subprocess as sp
    prog = (
        "import sys; sys.path.insert(0, 'src')\n"
        "from capybase.subsumption_evidence import _reblocked_base\n"
        "base = {'if(flag_value)return1;', 'if(flag_value)return2;',"
        " 'if(flag_value)x();'}\n"
        "print(_reblocked_base('if(flag_value){', base))\n")
    outs = set()
    for seed in range(5):
        env = dict(os.environ, PYTHONHASHSEED=str(seed))
        outs.add(sp.run([sys.executable, "-c", prog], cwd=str(_ROOT),
                        env=env, capture_output=True, text=True).stdout)
    assert len(outs) == 1, outs


def test_rr42_28_the_docstrings_own_short_example_reblocks():
    # `if (c) stmt;` re-blocked as `if (c) {` — squashed `if(c){` is 6
    # chars and the `len < 8` guard refused the module's own example.
    from capybase.subsumption_evidence import _reblocked_base
    assert _reblocked_base("if(c){", {"if(c)stmt;"}) == "stmt;"
    base = "int f() {\n    if (c) step(a, b, c);\n}\n"
    loser = "int f() {\n    if (c) {\n        step(a, b, c);\n    }\n}\n"
    d = classify_loser_delta(base, loser, base, language="c")
    assert d.reformatted >= 1 and not d.absent, d
    # controls: a brace without a condition never reblocks; long ones do
    assert _reblocked_base("x{", {"xfoo;"}) is None
    assert _reblocked_base("else{", {"elsefoo();"}) is None
    assert _reblocked_base("if(long_condition){",
                           {"if(long_condition)go();"}) == "go();"
