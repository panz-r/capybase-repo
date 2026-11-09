"""Round 42 REVIEW-PASS pins (the inspection of the REVIEW-REPORT-30
fixes, 3100a75b..23248c92). Each pin is RED at HEAD 23248c92
(stash-verified) and green after; test-tier repairs are sabotage-verified
instead."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


# ---------------------------------------------------------------------------
# Review 1: the RR42-26 masker reads only the file's own comment syntax
# ---------------------------------------------------------------------------

def test_review1_floor_division_is_code_not_a_comment():
    # the RR42-26 regression: the language-agnostic `//` mask read
    # Python's floor division as a comment, hid `per_page`, and the
    # loser's line read ADOPTED (pre-RR42-26 it read absent)
    from capybase.subsumption_evidence import classify_loser_delta
    d = classify_loser_delta(
        "def f():\n    ratio = total_count\n    return 0\n",
        "def f():\n    ratio = total_count // per_page\n    return 0\n",
        "def f():\n    return 0\n", language="python", path="m.py")
    assert d.adopted == [] and len(d.absent) == 1, d
    # Lua's `//` is floor division too (its comments are `--`)
    d = classify_loser_delta(
        "function f()\n  ratio = total_count\nend\n",
        "function f()\n  ratio = total_count // per_page\nend\n",
        "function f()\nend\n", language="lua", path="m.lua")
    assert d.adopted == [] and len(d.absent) == 1, d


def test_review1_each_language_masks_its_own_comments():
    from capybase.subsumption_evidence import classify_loser_delta
    # a Python `#` comment mention never adopts (RR42-26's law, kept)
    d = classify_loser_delta(
        "def f():\n    tick()\n    # TODO: wire scheduler_state later\n",
        "def f():\n    tick()\n    scheduler_state = True\n",
        "def f():\n    tick()\n", language="python", path="m.py")
    assert d.adopted == [] and len(d.absent) == 1, d
    # neither does a Lua `--` comment mention (the `--` leads now mask)
    d = classify_loser_delta(
        "function run()\n  tick()\n  -- TODO: wire scheduler_state later\nend\n",
        "function run()\n  tick()\n  scheduler_state = true\nend\n",
        "function run()\n  tick()\nend\n", language="lua", path="r.lua")
    assert d.adopted == [] and len(d.absent) == 1, d
    # control: a real Python use in the winner still adopts
    d = classify_loser_delta(
        "def f():\n    tick()\n    use(scheduler_state)\n",
        "def f():\n    tick()\n    scheduler_state = True\n",
        "def f():\n    tick()\n", language="python", path="m.py")
    assert len(d.adopted) == 1, d


def test_review1_block_comments_span_lines_and_lex_before_quotes():
    from capybase.subsumption_evidence import classify_loser_delta
    base = "void run() {\n    tick();\n}\n"
    loser = "void run() {\n    tick();\n    if (scheduler_state) {\n}\n"
    # the winner mentions the identifier only inside a MULTI-LINE doc
    # comment — the per-line masker left the inner line as code and the
    # loser's real use read ADOPTED
    winner = ("void run() {\n    tick();\n    /*\n"
              "     * TODO: wire scheduler_state in later\n     */\n}\n")
    d = classify_loser_delta(winner, loser, base, language="c", path="r.c")
    assert d.adopted == [] and len(d.absent) == 1, d
    # an apostrophe inside a block comment paired with the line's later
    # quote when strings were stripped first: `scheduler_state` vanished
    # and the leftover comment words "adopted" the line
    d = classify_loser_delta(
        "void g() {\n    wouldn(xyzw);\n}\n",
        "void g() {\n    /* wouldn't */ scheduler_state = 'xyzw';\n}\n",
        "void g() {\n}\n", language="c", path="g.c")
    assert d.adopted == [] and len(d.absent) == 1, d


# ---------------------------------------------------------------------------
# Review 2: the SBCR skeleton filler reads git's labeled markers (RF-871)
# ---------------------------------------------------------------------------

_FORGED_BASE = "keep1\n<<<<<<< example\nkeep2\nkeep3\n"


def _forged_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="doc.txt", unit_id="doc.txt:1:0",
        language=None, original_worktree_text=_FORGED_BASE,
        base=ConflictSide(label="BASE", text=_FORGED_BASE),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=_FORGED_BASE.replace(
                                 "keep3", "OURS line\nkeep3")),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=_FORGED_BASE.replace(
                                  "keep3", "THEIRS line\nkeep3")),
        structural_metadata={})


def test_review2_marker_shaped_content_survives_the_combination_search():
    # RR42-02's labeled parser reads this add/add block correctly; the
    # filler's SHAPE walk then opened a region at the content line
    # `<<<<<<< example` and swallowed `keep2` up to git's real closer —
    # HEAD returned 'keep1\nOURS line\nTHEIRS line\nkeep3\n' (pre-RR42-02
    # the same input declined)
    from capybase.sbcr import resolve_by_combination_search
    r = resolve_by_combination_search(_forged_unit(), seed=1)
    assert r.text is not None, r
    lines = r.text.split("\n")
    assert lines[:3] == ["keep1", "<<<<<<< example", "keep2"], r.text
    assert lines[-2:] == ["keep3", ""], r.text
    assert sorted(lines[3:5]) == ["OURS line", "THEIRS line"], r.text


def test_review2_labeled_fill_contract():
    from capybase.sbcr import _fill_skeleton
    labels = ("capy-ours-n", "capy-base-n", "capy-theirs-n")
    block = ("<<<<<<< capy-ours-n\no\n||||||| capy-base-n\n=======\n"
             "t\n>>>>>>> capy-theirs-n\n")
    skel = "a\n<<<<<<< example\nb\n" + block + "c\n"
    # git's own block is filled; the forged opener and `b` are content
    assert _fill_skeleton(skel, ["F"], labels) == \
        "a\n<<<<<<< example\nb\nF\nc\n"
    # RR16-30's leak law, by label: an unfilled git block still declines
    assert _fill_skeleton(skel + block, ["F"], labels) is None
    # and a surplus fill still declines
    assert _fill_skeleton(skel, ["F", "G"], labels) is None


# ---------------------------------------------------------------------------
# Reviews 4 + 5: the corpus miner streams, and a merge-file failure fails
# the dataset by name (RR42-11's failure path, RR42-13's raise)
# ---------------------------------------------------------------------------

def _miner(tmp_path, monkeypatch):
    fm = _load("_rr42r_fetch", "scripts/fetch_mergeconflict_datasets.py")
    ext = tmp_path / "external"
    (ext / "dsx").mkdir(parents=True)
    monkeypatch.setattr(fm, "EXTERNAL", ext)
    monkeypatch.setattr(fm, "TESTDATA", tmp_path / "out")
    ds = fm.Dataset(id="dsx", kind="archive", url="", license="MIT",
                    source_url="", extract_subdir="dsx",
                    extractor="fake_rr42r")
    return fm, ds


def _tuple(fm, root, i):
    return fm.ConflictTuple(
        folder=root, base=f"fn f{i}() {{\n    o();\n}}\n",
        current=f"fn f{i}() {{\n    a();\n}}\n",
        replayed=f"fn f{i}() {{\n    b();\n}}\n",
        merged=f"fn f{i}() {{\n    a();\n    b();\n}}\n",
        language="rust", merge_sha="", conflict_path=f"src/a{i}.rs")


def test_review4_a_merge_file_failure_fails_the_dataset_by_name(
        tmp_path, monkeypatch, capsys):
    # RR42-13 made build_markers RAISE on a merge-file infra failure, but
    # process() caught only around the extractor: the raise escaped
    # process() and main() as a traceback, skipping every later dataset
    fm, ds = _miner(tmp_path, monkeypatch)
    monkeypatch.setitem(fm.EXTRACTORS, "fake_rr42r",
                        lambda root: iter([_tuple(fm, root, 1)]))

    def _merge_file_dies(*_a):
        raise fm.MiningGitError("merge-file failed (rc 255): fatal: x")
    monkeypatch.setattr(fm, "build_markers", _merge_file_dies)
    assert fm.process(ds, language="rust") == -1
    assert "mining failed for dsx: marker regeneration" in \
        capsys.readouterr().out
    assert not (tmp_path / "out").exists()          # nothing written
    # main names the dataset and exits 1 (the fetch leg stubbed out)
    monkeypatch.setitem(fm.DATASETS, "dsx", ds)
    monkeypatch.setattr(fm, "fetch", lambda dataset: None)
    assert fm.main(["--dataset", "dsx", "--language", "rust"]) == 1
    assert "mining FAILED for: dsx" in capsys.readouterr().out


def test_review5_the_extractor_streams_never_materializes(
        tmp_path, monkeypatch, capsys):
    # process() held list(extractor(...)) — every tuple of the dataset in
    # memory at once (hdiff: ~630 MB of file text) — where the loop had
    # streamed; tuple 1 must be processed before tuple 2 is even mined
    fm, ds = _miner(tmp_path, monkeypatch)
    calls, seen = [], []
    real = fm.build_markers
    monkeypatch.setattr(fm, "build_markers",
                        lambda b, c, r: (calls.append(c), real(b, c, r))[1])

    def _extractor(root):
        yield fm.MiningRefusal("a" * 40, "src/x.rs", "show failed (rc 128)")
        yield _tuple(fm, root, 1)
        seen.append(len(calls))
        yield _tuple(fm, root, 2)
    monkeypatch.setitem(fm.EXTRACTORS, "fake_rr42r", _extractor)
    assert fm.process(ds, language="rust") == 2
    assert seen == [1]
    # RR42-11's refusal law rides the stream: counted and named
    out = capsys.readouterr().out
    assert "[refused] aaaaaaaaaaaa:src/x.rs" in out
    assert "mining_git_failure" in out

    # a mining failure raised MID-stream still fails the dataset
    def _dies_midway(root):
        yield _tuple(fm, root, 1)
        raise fm.MiningGitError("rev-list failed (rc 128)")
    monkeypatch.setitem(fm.EXTRACTORS, "fake_rr42r", _dies_midway)
    assert fm.process(ds, language="rust") == -1


# ---------------------------------------------------------------------------
# Review 6: the recovery bullet names request_failed; only a refusal is a
# self-report (RR42-38's shared kind-to-phrase table, completed)
# ---------------------------------------------------------------------------

def _recovery_bullet(prev):
    from capybase.resolution_engine import build_recovery_prompt
    from tests.test_near_miss_seeding import _ctx, _unit
    p = build_recovery_prompt(_unit(), _ctx(), prev_candidate=prev,
                              failures=[])
    i = p.index("- (the previous attempt")
    return p[i:p.index("\n", i)]


def test_review6_a_transport_failure_is_never_a_self_report():
    from types import SimpleNamespace as NS
    # request_failed is the engine's TRANSPORT stamp (needs_human=False):
    # HEAD's table lacked it and the bullet told the model it had
    # "self-reported it could not merge"
    b = _recovery_bullet(NS(failure_kind="request_failed", needs_human=False))
    assert "self-reported" not in b, b
    assert "request failed" in b and "transport" in b, b
    # the other non-refusal kinds outside the table read neutral
    for kind in ("lsp_failed", "no_op_repair"):
        b = _recovery_bullet(NS(failure_kind=kind))
        assert "self-reported" not in b and "no usable merge" in b, (kind, b)
    # controls: a refusal keeps the self-report — stamped or field-only
    assert "self-reported" in _recovery_bullet(NS(failure_kind="model_refusal"))
    assert "self-reported" in _recovery_bullet(
        NS(failure_kind="", needs_human=True))


def test_review6_the_needs_human_validator_is_untouched_for_transport():
    # the shared table gained a row; NeedsHumanValidator reads it only
    # when needs_human is set — a transport candidate never is
    from types import SimpleNamespace as NS
    from capybase.verification import NeedsHumanValidator
    r = NeedsHumanValidator().verify(NS(candidate=NS(
        needs_human=False, failure_kind="request_failed")))
    assert r.passed and r.message == "model did not request human"
    assert r.features["engine_failure"] == ""


# ---------------------------------------------------------------------------
# Review 7: the scenario miner's merge-file twin (RR42-13's law, third seat)
# ---------------------------------------------------------------------------

def test_review7_scenario_markers_are_stable_and_failures_raise(monkeypatch):
    import subprocess as sp
    import tempfile

    import pytest
    sm = _load("_rr42r_mine", "scripts/mine_rebase_scenarios.py")
    base, cur, rep = "a\nx\nb\n", "a\ncur\nb\n", "a\nrep\nb\n"
    out = sm._build_markers(base, cur, rep)
    # the labels are the relative names — HEAD labelled every marker with
    # the temp dir's absolute path, new bytes on every mining run
    assert out is not None and tempfile.gettempdir() not in out, out
    assert "<<<<<<< A\n" in out and "||||||| O\n" in out, out
    assert ">>>>>>> B\n" in out, out
    assert sm._build_markers(base, cur, rep) == out          # byte-stable
    assert sm._build_markers(base, cur, base) is None         # clean: None
    # an infra exit outside git's 1..127 conflict window raises (the
    # per-merge barrier names it) — HEAD returned "" as a "conflict"
    monkeypatch.setattr(sp, "run", lambda *a, **k: sp.CompletedProcess(
        a, 255, b"", b"fatal: x"))
    with pytest.raises(RuntimeError, match="rc=255"):
        sm._build_markers(base, cur, rep)


# ---------------------------------------------------------------------------
# Review 8 (the review's noted follow-up): RF-870's four legs reach the
# materialization and rewind/replay git twins
# ---------------------------------------------------------------------------

_ID = ["-c", "user.email=t@t", "-c", "user.name=t"]


def _g(repo, *a, check=True, **kw):
    import subprocess
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, check=check, **kw)


def _legacy_subject_source(tmp_path):
    """The C-0A3 clean-series shape whose conflicting tip pick is a
    LEGACY commit object: a raw latin-1 subject, no encoding header
    (`git commit` re-encodes such messages since verify_utf8, so the
    object is written directly — old tools and converted histories
    carry exactly these)."""
    repo = tmp_path / "src"
    repo.mkdir()
    _g(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _g(repo, "add", "-A")
        _g(repo, *_ID, "commit", "-qm", msg)
    commit("a.py", "def foo():\n    return 0\n", "base")
    _g(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "def foo():\n    return 1\n", "u1")
    _g(repo, "checkout", "-q", "main")
    _g(repo, "checkout", "-q", "-b", "topic")
    commit("other.py", "x = 1\n", "t1")
    (repo / "a.py").write_text("def foo():\n    return 21\n")
    _g(repo, "add", "-A")
    tree = _g(repo, "write-tree").stdout.decode().strip()
    t1 = _g(repo, "rev-parse", "HEAD").stdout.decode().strip()
    obj = (f"tree {tree}\nparent {t1}\nauthor t <t@t> 0 +0000\n"
           f"committer t <t@t> 0 +0000\n\n").encode() + b"caf\xe9 fix\n"
    tip = _g(repo, "hash-object", "-t", "commit", "-w", "--stdin",
             input=obj).stdout.decode().strip()
    _g(repo, "update-ref", "refs/heads/topic", tip)
    _g(repo, "reset", "-q", "--hard", "topic")
    _g(repo, *_ID, "merge", "--no-edit", "upstream", check=False)
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _g(repo, "add", "-A")
    _g(repo, *_ID, "commit", "-qm", "merge resolved")
    return repo, _g(repo, "rev-parse", "HEAD").stdout.decode().strip()


def _materialize(src, merge_sha, target):
    from capybase.materialization import materialize_series_context
    return materialize_series_context(
        src, merge_sha, target, conflict_path="a.py",
        current_text="def foo():\n    return 1\n",
        replayed_text="def foo():\n    return 21\n")


def test_review8_a_legacy_latin1_subject_never_crashes_materialization(
        tmp_path):
    # `git rebase` prints "could not apply <sha>... caf\xe9 fix": HEAD's
    # text=True strict-decoded it and materialize_series_context raised
    # UnicodeDecodeError (the harness calls it with no barrier)
    from capybase.materialization import SERIES_CONTEXT
    src, merge_sha = _legacy_subject_source(tmp_path)
    result = _materialize(src, merge_sha, tmp_path / "tgt")
    assert result.mode == SERIES_CONTEXT, result.reason


def test_review8_the_round_trip_survives_the_same_subject(tmp_path):
    # the re-rebase prints the same subject: HEAD raised AFTER its
    # `rebase --abort` had already discarded the caller's stop
    from capybase.rewind_replay import (
        capture_stopped_state, rewind_round_trip)
    src, _merge = _legacy_subject_source(tmp_path)
    work = tmp_path / "work"
    _g(tmp_path, "clone", "-q", str(src), str(work))
    _g(work, "checkout", "-q", "-B", "upstream", "origin/upstream")
    _g(work, "checkout", "-q", "-B", "topic", "origin/topic")
    _g(work, *_ID, "rebase", "upstream", check=False)
    assert capture_stopped_state(work) is not None
    result = rewind_round_trip(work)
    assert result.ok is True, result.reason


def test_review8_the_wall_cuts_every_twin(tmp_path, monkeypatch):
    # a repo-local hook parks a git leg for as long as it likes; the
    # canonical wall cuts it (HEAD: each twin waited the full 6s)
    import time
    from capybase import materialization as mat
    from capybase import rewind_replay as rr
    repo = tmp_path / "r"
    repo.mkdir()
    _g(repo, "init", "-q", "-b", "main")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nsleep 6\n")
    hook.chmod(0o755)
    monkeypatch.setenv("CAPYBASE_GIT_WALL", "1")
    for twin in (mat._git, rr._git, rr._git_bytes):
        t0 = time.monotonic()
        r = twin(repo, "commit", "--allow-empty", "-qm", "x")
        assert time.monotonic() - t0 < 4.0, twin
        assert r.returncode == -1, (twin, r.returncode)


def test_review8_a_cut_off_rebase_is_named_not_mislabelled(
        tmp_path, monkeypatch):
    # the wall is a NEW way for a rebase to end: both modules name it
    # instead of reading the half-built state through their generic
    # reasons (HEAD: "the rebase failed without a conflict state" and
    # "the replay did not stop in a conflict state")
    import subprocess
    from capybase import materialization as mat
    from capybase import rewind_replay as rr
    from tests.test_rewind_replay_c0a3 import (
        _clean_series_source, _materialized)
    cut = subprocess.CompletedProcess([], -1, stdout="",
                                      stderr="git command timed out")

    def _cut_rebase(real):
        def _git(repo, *args):
            if args[:1] == ("rebase",) and args[1:2] != ("--abort",):
                return cut
            return real(repo, *args)
        return _git

    (tmp_path / "rt").mkdir()
    _src, _sha, target = _materialized(tmp_path / "rt")
    monkeypatch.setattr(rr, "_git", _cut_rebase(rr._git))
    result = rr.rewind_round_trip(target)
    assert not result.ok
    assert "did not complete" in result.reason, result.reason

    src, sha = _clean_series_source(tmp_path)
    monkeypatch.setattr(mat, "_git", _cut_rebase(mat._git))
    res = _materialize(src, sha, tmp_path / "tgt2")
    assert res.mode == mat.LEGACY_FLATTENED
    assert "did not complete" in res.reason, res.reason


# ---------------------------------------------------------------------------
# Review 9 (the review's noted follow-up, reclassified on the read): P72
# class 5's test-file veto — and the transplant guard sharing it — speak
# the ONE convention table (RF-875, RR42-10)
# ---------------------------------------------------------------------------

def _class5_vetoed(path: str) -> bool:
    from capybase.cluster_repair import (
        RepairApplication, RepairPlan, verify_plan)
    op = RepairApplication(file=path, new_text="int x = 2;\n",
                           mechanism="gcc_fixit", evidence=("e",),
                           changed_lines=(1,))
    plan = RepairPlan(plan_id="p", origin="deterministic", operations=[op],
                      evidence=("e",), scope=(path,),
                      expected_effect="compiles")
    reasons = verify_plan(plan, {path: "int x = 1;\n"}, [])
    return any("modifies a test file" in r for r in reasons)


def test_review9_a_repair_never_edits_a_test_file_of_any_convention():
    # cluster_repair kept its own two-suffix copy ("narrow on purpose"):
    # a repair editing gtest's foo_test.cc (cluster repair's home turf),
    # a Rust x_test.rs, or a jest App.test.tsx / __tests__ file passed
    # verify_plan unvetoed — while test_discovery's comment said this
    # veto consumes ITS broad table
    for path in ("src/foo_test.cc", "src/foo_test.cpp", "src/lib_test.rs",
                 "web/App.test.tsx", "web/__tests__/a.js"):
        assert _class5_vetoed(path), path
    # controls: the conventions already vetoed stay vetoed (P72's own
    # list), and production code is never a test file
    for path in ("tests/test_db.py", "test_db.py", "pkg/conftest.py",
                 "go/x_test.go", "win\\tests\\a.py"):
        assert _class5_vetoed(path), path
    for path in ("src/foo.cc", "src/contest.c", "src/latest.rs"):
        assert not _class5_vetoed(path), path


def test_review9_the_transplant_guard_accepts_a_gtest_destination():
    # the polarity-inverted twin: transplants may touch test files ONLY
    # — a gtest file beside its source IS one (HEAD: "not a test path")
    from capybase.transplant import TestTransplantPlan, verify_transplant
    src = "TEST(Foo, Bar) {\n  EXPECT_EQ(1, 1);\n}\n"
    ok = verify_transplant(TestTransplantPlan(
        destination="src/foo_test.cc", source_path="tests/foo_test.cc"),
        src)
    assert not any("not a test path" in r for r in ok), ok
    # production code stays refused
    bad = verify_transplant(TestTransplantPlan(
        destination="src/foo.cc", source_path="tests/foo_test.cc"), src)
    assert any("not a test path" in r for r in bad), bad
