"""TRIAL-R41-FORENSICS fixes — the pins.

The trial's two non-PASS rows were pipeline-caused (ledger
"TRIAL-R41-FORENSICS"): tikv-0015's correct take was vetoed by an
adjudication fed false evidence, and sqlite-0080's correct per-unit
merge was swapped to the stale side in a tree the harness made
unbuildable. Each section pins one fix against the shape that failed.
The fixtures are NEW synthetic code carrying each case's shape (no
corpus text is reproduced; the case ids stay as the provenance
pointers).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from capybase.adjudication_prompts import (
    _delta_evidence_block,
    _loser_absent_lines,
    _subsumption_adjudication_prompt,
)
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.subsumption_evidence import (
    classify_loser_delta,
    declared_files,
    gather_winner_tree,
)

REPO = Path(__file__).resolve().parent.parent
ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True, check=True, env=ENV).stdout.strip()


# ---------------------------------------------------------------------------
# Fix 1 — the subsumption adjudication's evidence
# ---------------------------------------------------------------------------

# tikv-0015's shape, minimal, in synthetic Rust: CURRENT moved the impl
# into worker.rs (already speaking lease_no); REPLAYED renamed round ->
# lease_no in the code CURRENT moved away.
_BASE_RS = """use crate::lease;

pub struct Worker {
    queue: Vec<u64>,
}

impl Worker {
    fn run_task(&self, job: Job, round: u64) {
        self.registry.load(&job, round);
    }
}
"""
_REPLAYED_RS = _BASE_RS.replace("round", "lease_no").replace(
    "use crate::lease;", "use crate::lease;\n// TODO: check lease_no")
_CURRENT_RS = "mod worker;\n\npub use self::worker::Worker;\n\nuse crate::lease;\n"
_WORKER_RS = """pub struct Worker {
    registry: Registry,
}

impl Worker {
    fn run_task(&self, job: Job, lease_no: u64) -> Outcome {
        self.registry.load(job, lease_no)
    }
}
"""


def test_fix1_moved_code_is_not_absent_work():
    """tikv-0015: every line REPLAYED added only renames into identifiers
    the code CURRENT moved to worker.rs already uses; the definitions
    CURRENT deleted reappear there. Nothing is missing — the rendered
    evidence says so instead of listing 24 'must survive' lines."""
    tree = {"src/runtime/jobs/worker.rs": _WORKER_RS}
    blind = classify_loser_delta(_CURRENT_RS, _REPLAYED_RS, _BASE_RS,
                                 language="rust", path="src/x/mod.rs")
    assert len(blind.absent) >= 2           # the old single-file view
    delta = classify_loser_delta(_CURRENT_RS, _REPLAYED_RS, _BASE_RS,
                                 tree=tree, language="rust",
                                 path="src/runtime/jobs/mod.rs")
    assert delta.absent == []
    assert delta.comments == 1
    assert {i for _l, ids, _p in delta.adopted for i in ids} == {"lease_no"}
    assert ("Worker", "src/runtime/jobs/worker.rs") in \
        delta.moved_definitions
    block = _delta_evidence_block("REPLAYED", "CURRENT", delta)
    assert "No line REPLAYED added is missing from CURRENT" in block
    assert "src/runtime/jobs/worker.rs" in block
    assert "NOWHERE" not in block


def test_fix1_reindented_and_reblocked_base_code_is_not_an_addition():
    """sqlite-0080: wrapping a loop in an `if` re-adds every line of it,
    and `if (c) continue;` re-blocked as `if (c) {` keeps the base
    condition — BASE content, not the smaller side's work."""
    base = ("int f(void){\n  while( next(&i) ){\n"
            "    if( i<=n || i>m ) continue;\n    write(i);\n  }\n}\n")
    loser = ("int f(void){\n  if( ready ){\n    while( next(&i) ){\n"
             "      if( i<=n || i>m ){\n        continue;\n      }\n"
             "      write(i);\n    }\n  }\n}\n")
    winner = "int f(void){\n  return step(&ckpt);\n}\n"
    delta = classify_loser_delta(winner, loser, base, language="c",
                                 path="src/wal.c")
    absent = [l.strip() for l, _n in delta.absent]
    assert "if( i<=n || i>m ){" not in absent
    assert "while( next(&i) ){" not in absent
    assert delta.reformatted >= 3
    assert absent == ["if( ready ){"]   # the one genuinely new line


def test_fix1_a_near_base_bug_fix_stays_evidence():
    """The exactness guard: `>` becoming `>=` is near-identical to the
    base line — a fuzzy 'reformat' filter would hide exactly the bug-fix
    class. It stays evidence, shown beside the rewrite's variant."""
    base = "int f(int x){\n  if (x > 0) return 1;\n  return 0;\n}\n"
    loser = "int f(int x){\n  if (x >= 0) return 1;\n  return 0;\n}\n"
    winner = ("int f(int x){\n  log(x);\n  if (x > 0) return 1;\n"
              "  return 0;\n}\n")
    delta = classify_loser_delta(winner, loser, base, language="c",
                                 path="f.c")
    assert delta.reformatted == 0
    assert [(l.strip(), n) for l, n in delta.absent] == [
        ("if (x >= 0) return 1;", "if (x > 0) return 1;")]
    block = _delta_evidence_block("REPLAYED", "CURRENT", delta)
    assert "close variant" in block and "must survive the merge" in block


def test_fix1_keywords_and_short_names_never_prove_adoption():
    """prusaslicer-0030: a `using namespace Gx;` line introduced `using`
    (a keyword) and `Gx` (too short to be distinctive) — a tree that
    also says `using` does not cover it; neither does `static` cover a
    line whose only new word is `static`."""
    base = "#include <a.h>\nint x;\n"
    loser = "#include <a.h>\nusing namespace Gx;\nint x;\n"
    tree = {"other.hpp": "using std::vector;\n"}
    delta = classify_loser_delta(base, loser, base, tree=tree,
                                 language="cpp", path="a.cpp")
    assert delta.adopted == []
    assert [l.strip() for l, _n in delta.absent] == ["using namespace Gx;"]
    base = "int counter;\n"
    loser = "int counter;\nstatic int counter;\n"
    tree = {"other.c": "static void helper(void) {}\n"}
    delta = classify_loser_delta(base, loser, base, tree=tree,
                                 language="c", path="a.c")
    assert delta.adopted == []
    assert [l.strip() for l, _n in delta.absent] == ["static int counter;"]


def test_fix1_counterparts_are_variants_not_boilerplate():
    """Two different #include lines are ~0.7 similar — pairing them told
    the adjudicator the rewrite 'has' the smaller side's include
    (prusaslicer-0030 drifted 1/8 -> 7/8 superseded). Only a variant of
    the same line (>= 0.8) is shown beside it."""
    base = '#include "a/Base.hpp"\n'
    winner = base + '#include "Slic3r/App/WX/Widgets/CheckBox.hpp"\n'
    loser = base + '#include "Slic3r/App/WX/I18N.hpp"\n'
    delta = classify_loser_delta(winner, loser, base, language="cpp",
                                 path="a.cpp")
    assert delta.absent == [('#include "Slic3r/App/WX/I18N.hpp"', None)]


def test_fix1_comment_leaders_are_language_aware():
    """`#include` in C is a directive, not a comment; `# note` in python
    is a comment; markdown lines are the content itself."""
    base = "int a;\n"
    c_loser = ('#include "x.h"\n// just a note\n#elif defined(FAST)\n'
               "int a;\n")
    d = classify_loser_delta(base, c_loser, base, language="c", path="a.c")
    assert d.comments == 1
    assert sorted(l.strip() for l, _n in d.absent) == [
        '#elif defined(FAST)', '#include "x.h"']
    md = classify_loser_delta("# v1\n", "# v1\n# v2 release notes\n",
                              "# v1\n", language=None, path="CHANGELOG.md")
    assert d.comments == 1 and md.comments == 0
    assert [l.strip() for l, _n in md.absent] == ["# v2 release notes"]


def test_fix1_prompt_drops_the_unverified_build_claim():
    """The gate runs BEFORE any unit is resolved (and the whole-side
    repair seat runs after the merge FAILED to compile) — 'compiles and
    passes tests' was never verified. The conservative default is stated
    as policy instead."""
    p = _subsumption_adjudication_prompt(
        "f.c", "c", "int a;\n", "current", "int a;\nint b;\n", "int a;\n")
    assert "compiles and passes tests" not in p
    assert "Keeping both sides' work is the default" in p
    assert "deleted or moved the code" in p


def test_fix1_absent_lines_keeps_its_legacy_contract():
    """The whole-side repair prompt still renders a plain list."""
    base = "int main() {\n    setup();\n    return 0;\n}\n"
    winner = ("int main() {\n    log_init();\n    setup();\n"
              "    return 0;\n}\n")
    loser = "int main() {\n    setup();\n    init_paths();\n    return 0;\n}\n"
    assert _loser_absent_lines(winner, loser, base) == ["    init_paths();"]
    block = _delta_evidence_block("REPLAYED", "CURRENT",
                                  ["    init_paths();"])
    assert "+ init_paths();" in block and "must survive the merge" in block


def test_fix1_declared_files_follow_each_languages_module_rules():
    assert declared_files("src/runtime/jobs/mod.rs", "mod worker;\n",
                          "rust") == ["src/runtime/jobs/worker.rs",
                                      "src/runtime/jobs/worker/mod.rs"]
    assert declared_files("src/foo.rs", "pub(crate) mod bar;\n", "rust") == [
        "src/foo/bar.rs", "src/foo/bar/mod.rs"]
    assert declared_files("src/wal.c", '#include "wal.h"\n#include <x.h>\n',
                          "c") == ["src/wal.h", "wal.h"]
    assert declared_files("pkg/a.py", "from .b import c\nfrom . import d\n",
                          "python") == ["pkg/b.py", "pkg/b/__init__.py",
                                        "pkg/d.py", "pkg/d/__init__.py"]
    assert declared_files("a.c", '#include "../up.h"\n', "c") == []


def test_fix1_winner_tree_reads_the_winners_own_revision(tmp_path):
    """At a rebase stop: HEAD is CURRENT, REBASE_HEAD the replayed pick
    (its parent the 3-way base). The declared file and the file CURRENT
    added in the directory are read at HEAD; a replayed-side read uses
    REBASE_HEAD; the conflict file itself is never part of the tree."""
    r = tmp_path / "r"
    (r / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(r))
    (r / "src" / "mod.rs").write_text(_BASE_RS)
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base")
    base = _git(r, "rev-parse", "HEAD")
    (r / "src" / "mod.rs").write_text(_REPLAYED_RS)
    _git(r, "commit", "-qam", "replayed")
    pick = _git(r, "rev-parse", "HEAD")
    _git(r, "checkout", "-q", base)
    (r / "src" / "mod.rs").write_text(_CURRENT_RS)
    (r / "src" / "worker.rs").write_text(_WORKER_RS)
    (r / "src" / "notes.rs").write_text("// added by current\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "current")
    _git(r, "update-ref", "REBASE_HEAD", pick)
    tree = gather_winner_tree(r, "src/mod.rs", "rust", "current",
                              _CURRENT_RS)
    assert sorted(tree) == ["src/notes.rs", "src/worker.rs"]
    assert "lease_no" in tree["src/worker.rs"]
    assert gather_winner_tree(r, "src/mod.rs", "rust", "replayed",
                              "mod worker;\n") == {}


def test_fix1_adjudication_reads_the_tree_and_journals_the_evidence(
        tmp_path):
    """The orchestrator seat: the winner's tree is gathered at the rebase
    stop and the returned verdict carries the evidence summary the
    midband journal event records; a seat without a git backend (the
    stub orchestrators) degrades to no tree, never a crash."""
    from types import SimpleNamespace
    from capybase.orchestrator import Orchestrator

    r = tmp_path / "r"
    (r / "src").mkdir(parents=True)
    _git(tmp_path, "init", "-q", str(r))
    (r / "src" / "mod.rs").write_text(_BASE_RS)
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base")
    base = _git(r, "rev-parse", "HEAD")
    (r / "src" / "mod.rs").write_text(_REPLAYED_RS)
    _git(r, "commit", "-qam", "replayed")
    pick = _git(r, "rev-parse", "HEAD")
    _git(r, "checkout", "-q", base)
    (r / "src" / "mod.rs").write_text(_CURRENT_RS)
    (r / "src" / "worker.rs").write_text(_WORKER_RS)
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "current")
    _git(r, "update-ref", "REBASE_HEAD", pick)

    prompts = []

    class _Engine:
        config = SimpleNamespace(max_tokens=4096)

        def raw_complete(self, prompt, **_kw):
            prompts.append(prompt)
            return SimpleNamespace(
                text='{"verdict": "superseded", "confidence": 1.0, '
                     '"reason": "moved"}')

    orch = object.__new__(Orchestrator)
    orch.resolution_engine = _Engine()
    orch.journal = SimpleNamespace(emit=lambda *a, **k: None)
    orch.step = 1
    orch.git = SimpleNamespace(repo=r)
    sides = {"current": _CURRENT_RS, "replayed": _REPLAYED_RS}
    out = orch._adjudicate_subsumption("src/mod.rs", "rust", _BASE_RS,
                                       sides, "current")
    assert out["evidence"]["absent"] == 0
    assert out["evidence"]["tree"] == ["src/worker.rs"]
    assert "No line REPLAYED added is missing from CURRENT" in prompts[0]
    del orch.git
    out = orch._adjudicate_subsumption("src/mod.rs", "rust", _BASE_RS,
                                       sides, "current")
    assert out["evidence"]["tree"] == [] and out["evidence"]["absent"] >= 1


# ---------------------------------------------------------------------------
# Fix 2 — the whole-file portfolio honors a lopsided era vote (mid-band)
# ---------------------------------------------------------------------------


def test_fix2_decisive_means_lopsided():
    from capybase.era_votes import _era_vote_decisive
    v = lambda c, r: {"vote": "current" if c > r else "replayed",  # noqa: E731
                      "cur_hits": c, "rep_hits": r}
    assert _era_vote_decisive(v(55, 0))          # sqlite-0080
    assert _era_vote_decisive(v(3, 0))           # tikv-0015
    assert _era_vote_decisive(v(24, 2))          # redis-0049's class
    assert not _era_vote_decisive(v(5, 2))       # a lean, not a voice
    assert not _era_vote_decisive(v(2, 0))       # too little evidence
    assert not _era_vote_decisive(None)
    assert not _era_vote_decisive({"vote": None, "cur_hits": 9, "rep_hits": 0})
    assert not _era_vote_decisive({"vote": "current", "cur_hits": True,
                                   "rep_hits": 0})


def _portfolio_world(monkeypatch, rep_ic):
    from capybase.conflict_model import CandidateResolution
    import capybase.orchestrator as orch
    import capybase.structural_resolver as sr
    import capybase.whole_file_sides as wfs

    class _U:
        unit_id = "u"
        marker_span = None
        language = "c"
        path = "src/wal.c"
    cur = CandidateResolution(candidate_id="cur", unit_id="u", model_name="t",
                              prompt_version="t", resolved_text="cur_x\n",
                              provenance="t")
    rep = CandidateResolution(candidate_id="rep", unit_id="u", model_name="t",
                              prompt_version="t", resolved_text="rep_x\n",
                              provenance="t")

    def _sides(units, *, on_decline=None):
        return [("current", [(_U(), cur)]), ("replayed", [(_U(), rep)])]

    def _score(text, *_a):
        return rep_ic if "rep_x" in text else 0.444

    monkeypatch.setattr(orch, "_whole_file_side_candidates", _sides)
    monkeypatch.setattr(wfs, "_whole_file_side_candidates", _sides)
    monkeypatch.setattr(sr, "intent_coverage_score", _score)
    return _U, cur


class _J:
    def __init__(self):
        self.events = []

    def emit(self, name, payload, **_kw):
        self.events.append((name, payload))


def _midband_sides():
    """A file in the mid-band: CURRENT rewrote 20 of 40 lines, REPLAYED
    touched 5 (churn ratio 0.80, dominance 4x)."""
    from capybase.merge_intent import midband_subsumption_gates
    base = "".join(f"line {i};\n" for i in range(40))
    cur = "".join(f"rewritten {i};\n" if i < 20 else f"line {i};\n"
                  for i in range(40))
    rep = "".join(f"patched {i};\n" if 30 <= i < 35 else f"line {i};\n"
                  for i in range(40))
    assert midband_subsumption_gates(base, cur, rep)["in_band"]
    return {"current": cur, "replayed": rep}, base


def test_fix2_a_lopsided_vote_vetoes_the_midband_swap(monkeypatch):
    """sqlite-0080: the per-unit merge followed the rewrite's era (the
    auto-merged regions voted 55-0); coverage then preferred the stale
    side by a huge margin (0.973 vs 0.444) and swapped every unit to it.
    In the mid-band a lopsided vote is a veto."""
    from capybase.orchestrator import _try_whole_file_portfolio
    _U, cur = _portfolio_world(monkeypatch, rep_ic=0.973)
    j = _J()
    out = _try_whole_file_portfolio(
        [_U(), _U()], [(_U(), cur), (_U(), cur)], "x\n", journal=j,
        path="src/wal.c", true_sides=_midband_sides(),
        era_vote={"vote": "current", "cur_hits": 55, "rep_hits": 0})
    assert out is None
    dec = [p for n, p in j.events if n == "whole_file_portfolio_era_decline"]
    assert dec and dec[0]["veto"] == "decisive_midband"
    assert dec[0]["winning_side"] == "replayed"


def test_fix2_a_lean_vote_stays_evidence_in_the_midband(monkeypatch):
    """The S30-166 law holds below the veto: a 5-2 lean is evidence a
    decisive coverage margin may outvote."""
    from capybase.orchestrator import _try_whole_file_portfolio
    _U, cur = _portfolio_world(monkeypatch, rep_ic=0.973)
    out = _try_whole_file_portfolio(
        [_U(), _U()], [(_U(), cur), (_U(), cur)], "x\n", journal=_J(),
        path="src/wal.c", true_sides=_midband_sides(),
        era_vote={"vote": "current", "cur_hits": 5, "rep_hits": 2})
    assert out is not None and out[1]["side"] == "replayed"


# ---------------------------------------------------------------------------
# Fix 3 — the pre-merge tree must build what the human's merge builds
# ---------------------------------------------------------------------------


def _load_harness(name):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def both_changed_merge(tmp_path):
    """base -> (upstream, topic) -> M. sqlite-0080's shape: the header
    BOTH sides extended (upstream a new type, topic a new constant — a
    clean 3-way merge), plus a file both changed in conflict (the human
    resolved it in M)."""
    src = tmp_path / "src"
    src.mkdir()
    _git(tmp_path, "init", "-q", "-b", "main", str(src))

    def commit(msg):
        _git(src, "add", "-A")
        _git(src, "commit", "-q", "-m", msg)

    hdr = "".join(f"/* api {i} */\n" for i in range(20))
    (src / "f_conflict.c").write_text("int base;\n")
    (src / "api.h").write_text(hdr)
    (src / "clash.txt").write_text("v1\n")
    commit("base")
    _git(src, "checkout", "-q", "-b", "upstream")
    (src / "f_conflict.c").write_text("int current_side;\n")
    (src / "api.h").write_text("typedef struct ckpt ckpt;\n" + hdr)
    (src / "clash.txt").write_text("upstream v2\n")
    commit("upstream")
    _git(src, "checkout", "-q", "main")
    _git(src, "checkout", "-q", "-b", "topic")
    (src / "f_conflict.c").write_text("int replayed_side;\n")
    (src / "api.h").write_text(hdr + "#define TESTCTRL_INITMODE 25\n")
    (src / "clash.txt").write_text("topic v2\n")
    commit("topic")
    _git(src, "checkout", "-q", "upstream")
    subprocess.run(["git", "-C", str(src), "merge", "--no-commit", "--no-ff",
                    "topic"], capture_output=True, env=ENV)
    (src / "f_conflict.c").write_text("int resolved;\n")
    (src / "api.h").write_text("typedef struct ckpt ckpt;\n" + hdr
                               + "#define TESTCTRL_INITMODE 25\n")
    (src / "clash.txt").write_text("human-resolved v3\n")
    commit("merge M")
    return src


def test_fix3_both_changed_paths_take_the_merge(both_changed_merge,
                                                 tmp_path):
    """The pre-merge overlay wrote the TOPIC's copy of every path the
    topic changed — sqlite-0080's sqlite.h.in lost upstream's type while
    upstream's headers used it, and nothing (the oracle included) could
    build. A cleanly mergeable path takes git's 3-way merge; a
    conflicting one the human merge's blob."""
    le = _load_harness("le_fix3a")
    src = both_changed_merge
    show = lambda ref, p: _git(src, "show", f"{ref}:{p}") + "\n"  # noqa
    case = le.Case(
        id="fix3-both", path="f_conflict.c", language="c",
        base=show("main", "f_conflict.c"),
        current=show("upstream", "f_conflict.c"),
        replayed=show("topic", "f_conflict.c"),
        expected_resolved=show("HEAD", "f_conflict.c"), marker_original="",
        dataset="synthetic", conflict_path="f_conflict.c",
        merge_sha=_git(src, "rev-parse", "HEAD"))
    dst = tmp_path / "flat"
    dst.mkdir()
    le._materialize_conflict(case, dst, crate_source=src,
                             pre_merge_baseline=True)
    api = (dst / "api.h").read_text()
    assert "typedef struct ckpt ckpt;" in api            # upstream's
    assert "#define TESTCTRL_INITMODE 25" in api         # the topic's
    assert (dst / "clash.txt").read_text() == "human-resolved v3\n"
    assert le._MATERIALIZATION_DIAG["fix3-both"]["both_changed"] == {
        "paths": 2, "merged": 1, "merge_blob": 1}
    assert "<<<<<<<" in (dst / "f_conflict.c").read_text()


def test_fix3_a_side_deleting_the_path_keeps_the_legacy_rule(
        both_changed_merge):
    le = _load_harness("le_fix3b")
    src = both_changed_merge
    m = _git(src, "rev-parse", "HEAD")
    up, top = _git(src, "rev-parse", f"{m}^1"), _git(src, "rev-parse",
                                                     f"{m}^2")
    base = _git(src, "merge-base", up, top)
    assert le._merge_both_changed(src, base, up, top, m, "nope.h") == (
        None, "")
    merged, how = le._merge_both_changed(src, base, up, top, m, "api.h")
    assert how == "merged" and b"TESTCTRL_INITMODE" in merged


def test_fix3_oracle_errors_in_other_files_do_not_implicate_the_merge():
    """The calibrated gate exempts a candidate failure only when the
    ORACLE has the same error in the same file (line-insensitive); the
    merge's own new error still fails (sqlite-0080's 'sC' undeclared)."""
    from types import SimpleNamespace
    le = _load_harness("le_fix3c")
    oracle_out = (
        "src/pager.h:215:64: error: unknown type name 'journal_cursor'\n"
        "src/wal.h:137:3: error: unknown type name 'journal_cursor'\n"
        "src/os.c:9:1: error: unused variable 'x' [-Werror=unused-variable]\n"
        "make: *** [Makefile:12: wal.lo] Error 1\n")
    keys = le._cc_error_keys(oracle_out)
    assert keys == ["pager.h|error: unknown type name 'journal_cursor'",
                    "wal.h|error: unknown type name 'journal_cursor'"]
    probe = {"probes": {"oracle": {"rc": 2, "sig": [], "errors": keys}}}
    assert le._oracle_exempt_errors(probe) == []      # the old view: nothing
    assert le._oracle_exempt_pairs(probe) == keys
    assert le._oracle_exempt_pairs({"probes": {"oracle": {
        "rc": 0, "errors": keys}}}) == []

    F = lambda m: SimpleNamespace(message=m, validator="cc")  # noqa: E731
    shared = F("src/wal.h:140:3: error: unknown type name 'journal_cursor'")
    new = F("src/wal.c:2030:9: error: 'sC' undeclared")

    class _Inner:
        def verify_file(self, *a, **k):
            return SimpleNamespace(passed=False, hard_failures=[shared, new],
                                   warnings=[])

    w = le._OracleCalibratedVerification(_Inner(), [], case_id="c",
                                         exempt_pairs=keys)
    r = w.verify_file()
    assert r.hard_failures == [new] and not r.passed
    assert "[oracle-calibrated] src/wal.h:140:3" in r.warnings[0].message


def test_fix3_the_calibrated_gate_is_default_on(monkeypatch):
    monkeypatch.delenv("CAPYBASE_ORACLE_CALIBRATE", raising=False)
    assert _load_harness("le_fix3d")._ORACLE_CALIBRATE is True
    monkeypatch.setenv("CAPYBASE_ORACLE_CALIBRATE", "0")
    assert _load_harness("le_fix3e")._ORACLE_CALIBRATE is False
    src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    assert 'globals()["_ORACLE_CALIBRATE"] = bool(args.oracle_calibrate)' \
        not in src   # an absent CLI flag must not switch the default off


# ---------------------------------------------------------------------------
# Fix 4 — a dead build gate does not judge the merge
# ---------------------------------------------------------------------------

_WAL_H = "src/wal.h:137:3: error: unknown type name 'journal_cursor'"
_PAGER_H = "src/pager.h:215:64: error: unknown type name 'journal_cursor'"
_SC = "src/wal.c:2030:9: error: 'sC' undeclared (first use in this function)"


def test_fix4_detection_needs_identical_out_of_file_failures():
    from capybase.dead_gate import detect, failure_keys
    assert failure_keys([_WAL_H.replace(":137:", ":140:")]) == \
        failure_keys([_WAL_H])                       # line-insensitive
    both = {"current": [_WAL_H, _PAGER_H], "replayed": [_PAGER_H, _WAL_H]}
    assert detect("src/wal.c", both) == failure_keys([_WAL_H, _PAGER_H])
    # the sides differ: content-dependent, not the tree's
    assert detect("src/wal.c", {"current": [_WAL_H],
                                "replayed": [_WAL_H, _SC]}) is None
    # an error IN the conflict file is the file's business
    assert detect("src/wal.h", both) is None
    # one side builds (or was not probed): no dead gate
    assert detect("src/wal.c", {"current": [_WAL_H]}) is None
    # a message that is not a compiler error line never matches — not
    # even beside a located one (a linker error has no file:line)
    assert detect("src/wal.c", {"current": ["build failed (rc=2)"],
                                "replayed": ["build failed (rc=2)"]}) is None
    ld = "/usr/bin/ld: wal.o: undefined reference to `journal_cursor_step'"
    assert detect("src/wal.c", {"current": [_WAL_H, ld],
                                "replayed": [_WAL_H, ld]}) is None


def _rung_world(monkeypatch, merged_errors):
    from types import SimpleNamespace
    import capybase.orchestrator as O

    monkeypatch.setattr(O, "_true_stage_sides", lambda git, p: (
        {"current": "cur\n", "replayed": "rep\n"}, "base\n"))
    events = []

    class _Ver:
        def verify_file(self, path, language, original, spans, *,
                        whole_text="", **_kw):
            msgs = ([_WAL_H, _PAGER_H] if whole_text in ("cur\n", "rep\n")
                    else merged_errors)
            return SimpleNamespace(
                passed=not msgs, warnings=[], features={},
                resolved_text=None,
                hard_failures=[SimpleNamespace(message=m, validator="cc")
                               for m in msgs])

    orch = object.__new__(O.Orchestrator)
    orch.verification = _Ver()
    orch.journal = SimpleNamespace(
        emit=lambda e, p, **k: events.append((e, p)))
    orch.step = 1
    orch.git = SimpleNamespace(repo="/nonexistent")
    orch._write_worktree_only = lambda *a, **k: None
    return orch, events


def test_fix4_the_rung_accepts_a_merge_that_adds_no_error(monkeypatch):
    """sqlite-0080 after fix 2: the per-unit merge fails only on the
    tree's header error both sides share — it passes, the build outcome
    recorded as unknown, and every later validation of the path agrees."""
    orch, events = _rung_world(monkeypatch, [_WAL_H, _PAGER_H])
    out = orch._try_whole_side_repair_rung(
        "src/wal.c", "c", "orig", [], "merged\n", accepted=["A"])
    assert out is not None
    accepted, buffer, val = out
    assert accepted == ["A"] and buffer == "merged\n" and val.passed
    assert val.features == {"build_gate_dead": True,
                            "syntax_outcome": "unknown"}
    # RR51-19: `all()` was vacuous on empty — a downgrade that DROPS
    # the warning append left warnings == [] and every assert green;
    # the count is the teeth
    assert len(val.warnings) == 2, [w.message for w in val.warnings]
    assert all(w.message.startswith("[dead-gate]") for w in val.warnings)
    dead = [p for e, p in events if e == "dead_build_gate"]
    assert dead and dead[0]["merge_passes"] is True
    # a side the f1 takeover re-checks now passes the same way
    assert orch.verification.verify_file(
        "src/wal.c", "c", "o", [], whole_text="cur\n").passed


def test_fix4_a_merge_introduced_error_still_fails(monkeypatch):
    """The trial's swapped buffer: the shared header error PLUS 'sC'
    undeclared — the merge's own. The rung declines (the repair loop
    runs on the real error), but the dead set is installed for the
    path's later checks."""
    orch, events = _rung_world(monkeypatch, [_WAL_H, _SC])
    out = orch._try_whole_side_repair_rung(
        "src/wal.c", "c", "orig", [], "merged\n", accepted=["A"])
    assert out is None
    assert [p["merge_passes"] for e, p in events
            if e == "dead_build_gate"] == [False]
    r = orch.verification.verify_file("src/wal.c", "c", "o", [],
                                      whole_text="merged\n")
    assert not r.passed
    assert [f.message for f in r.hard_failures] == [_WAL_H, _SC]
    # another path is never filtered
    assert orch.verification.dead.keys() == {"src/wal.c"}


# ---------------------------------------------------------------------------
# Fix 5 — symbol injection: never a prototype for a type, never into the
# wrong file, and an inject that made the file worse is reverted
# ---------------------------------------------------------------------------


def test_fix5_location_and_type_readers():
    from capybase.diagnostic_text import (
        _failure_in_file, _type_diagnostic_symbols)
    assert not _failure_in_file(_WAL_H, "src/wal.c")      # same stem, other file
    assert _failure_in_file(_SC, "src/wal.c")
    assert _failure_in_file("error[E0425]: cannot find value `x`\n"
                            "  --> src/lib.rs:4:5", "src/lib.rs")
    assert not _failure_in_file("error[E0425]: cannot find value `x`\n"
                                "  --> src/other.rs:4:5", "src/lib.rs")
    assert _failure_in_file("ld returned 1 exit status", "src/wal.c")
    assert _type_diagnostic_symbols(
        _WAL_H + "\nx.cc:1:1: error: \u2018Tokenizer\u2019 does not name a type"
    ) == {"journal_cursor", "Tokenizer"}


def _inject_world(sides):
    from types import SimpleNamespace
    from capybase.conflict_model import CandidateResolution, ConflictUnit
    import capybase.orchestrator as O

    events = []
    orch = object.__new__(O.Orchestrator)
    orch.journal = SimpleNamespace(
        emit=lambda e, p, **k: events.append((e, p)))
    orch.step = 1
    orch._micro_stage_sides = lambda path: (sides, "")
    orch._pending_inject_outcome = None
    unit = ConflictUnit.model_construct(
        unit_id="src/wal.c:1:0", path="src/wal.c", language="c",
        marker_span=None, unit_kind="whole_file")
    cand = CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, model_name="t",
        prompt_version="t", provenance="t",
        resolved_text='#include "wal.h"\nint use(void){ return f(1); }\n')
    return orch, events, [(unit, cand)]


def test_fix5_no_derived_prototype_for_a_type_or_another_file():
    """sqlite-0080: a diagnostic naming a TYPE (`unknown type name
    'journal_cursor'`, in wal.h) made the injector derive a prototype
    from a side's definition whose function name merely CONTAINS the
    type's name — the result could only add errors. In the header the
    error never reaches the injector; in the file itself a type never
    gets a function prototype."""
    from types import SimpleNamespace
    sides = {"current": "static int journal_cursor_step(journal_cursor *pCur, "
                        "int flags) {\n"
                        "    return flags;\n}\n", "replayed": ""}
    orch, events, acc = _inject_world(sides)
    F = lambda m: SimpleNamespace(message=m, validator="cc")  # noqa: E731
    assert orch._try_symbol_injection_repair(
        "src/wal.c", "", acc, [F(_WAL_H)], 0) is None
    out = orch._try_symbol_injection_repair(
        "src/wal.c", "", acc,
        [F("src/wal.c:2:9: error: unknown type name 'journal_cursor'")], 0)
    protos = [p for e, p in events if e == "symbol_inject_applied"
              and p.get("kind") == "derived_prototype"]
    assert protos == []
    assert out is None or "journal_cursor_step(" not in \
        out[0][1].resolved_text


def test_fix5_the_prototype_is_the_named_functions():
    """An implicit declaration of `f` derives f's prototype — not that of
    `f_helper`, whose definition line merely contains the letters."""
    from types import SimpleNamespace
    sides = {"current": "int f_helper(int a){\n  return a;\n}\n"
                        "static int f(int x){\n  return x;\n}\n",
             "replayed": ""}
    orch, events, acc = _inject_world(sides)
    out = orch._try_symbol_injection_repair(
        "src/wal.c", "", acc, [SimpleNamespace(
            message="src/wal.c:2:25: error: implicit declaration of "
                    "function 'f' [-Wimplicit-function-declaration]",
            validator="cc")], 0)
    protos = [p["proto"] for e, p in events if e == "symbol_inject_applied"
              and p.get("kind") == "derived_prototype"]
    assert protos == ["static int f(int x);"]
    assert out is not None and "f_helper(int a);" not in \
        out[0][1].resolved_text


def test_fix5_an_inject_that_adds_errors_is_reverted():
    """The outcome check returns the pre-inject state when the injected
    symbol persists AND the same gate counts more errors (the C gate's
    hard failure is only the first error — the count is
    build_error_count)."""
    from types import SimpleNamespace
    import capybase.orchestrator as O
    orch = object.__new__(O.Orchestrator)
    events = []
    orch.journal = SimpleNamespace(emit=lambda e, p, **k: events.append(p))
    orch.step = 1
    fail = [SimpleNamespace(
        message="src/wal.c:9:1: error: unknown type name 'journal_cursor'")]

    def _pend(**over):
        orch._pending_inject_outcome = {
            "path": "src/wal.c", "unit_id": "u", "symbol": "journal_cursor",
            "pre_accepted": ["PRE"], "tried": set(), "tried_key": "k",
            "pre_count": 2, "pre_tool": "cc_build_command", **over}

    cc = {"syntax_tool": "cc_build_command"}
    _pend()
    back = orch._journal_inject_outcome(
        "src/wal.c", fail, {**cc, "build_error_count": 4})
    assert back is not None and back["pre_accepted"] == ["PRE"]
    assert events[-1]["reverted"] is True and events[-1]["errors_after"] == 4
    for over, post, feats in (({}, 2, cc), ({}, 4, {"syntax_tool": "x"}),
                              ({"pre_count": None}, 4, cc)):
        _pend(**over)
        assert orch._journal_inject_outcome(
            "src/wal.c", fail, {**feats, "build_error_count": post}) is None
    _pend()   # the symbol's error CLEARED: never a revert
    assert orch._journal_inject_outcome(
        "src/wal.c", [], {**cc, "build_error_count": 9}) is None


def test_fix5_the_c_gate_reports_the_full_error_count(monkeypatch, tmp_path):
    """The hard failure names the first error only; build_error_count is
    every distinct located error line (conflict file and siblings)."""
    from types import SimpleNamespace
    import capybase.verification as V
    from capybase.verification import (BuildStateTracker, ValidationConfig,
                                       VerificationEngine)
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.cc_build_command = "make -j4"
    eng.config.require_syntax_if_supported = True
    eng.build_state = BuildStateTracker(event_sink=lambda e, p: None)
    out = ("main.c:3:5: error: 'sC' undeclared\n"
           "main.c:9:5: error: 'p' undeclared\n"
           "util.c:4:1: error: unknown type name 'ckpt'\n"
           "make: *** [Makefile:2: all] Error 1\n")
    monkeypatch.setattr(V, "_run_shell_tree", lambda cmd, **kw:
                        SimpleNamespace(returncode=2, stderr=out, stdout=""))
    monkeypatch.setattr(V, "_compile_ccs", lambda whole, **kw: (True, "ok"))
    code = "int main(void) { return 0; }\n"
    # RR51-20: repo_root was the fixed shared "/tmp" — the cc_build
    # branch writes the candidate to Path(repo_root)/path (:10101), a
    # fixed /tmp/main.c OUTSIDE tmp_path (production restores it; an
    # xdist sibling or a mid-check crash does not). Every sibling
    # test uses tmp_path; this one does now too.
    r = eng.verify_file("main.c", "c", code, [], repo_root=str(tmp_path),
                        whole_text=code)
    assert not r.passed
    assert r.features["build_error_count"] == 3


def test_fix5_a_header_diagnostic_never_drives_an_inject_here():
    """The file filter on its own: a NON-type error located in wal.h (the
    side defines f) would derive f's prototype into wal.c without it."""
    from types import SimpleNamespace
    sides = {"current": "static int f(int x){\n  return x;\n}\n",
             "replayed": ""}
    orch, events, acc = _inject_world(sides)
    assert orch._try_symbol_injection_repair(
        "src/wal.c", "", acc, [SimpleNamespace(
            message="src/wal.h:50:3: error: implicit declaration of "
                    "function 'f'", validator="cc")], 0) is None
    assert not [p for e, p in events if e == "symbol_inject_applied"]


def test_fix5_a_type_never_gets_a_constructor_prototype():
    """The type guard on its own (duckdb's ParserCache class): the side's
    constructor line NAMES the type — `Tokenizer::Tokenizer(...) {` — yet
    no out-of-class constructor declaration can declare the type."""
    from types import SimpleNamespace
    sides = {"current": "Tokenizer::Tokenizer(KeywordHelper &kh) {\n}\n",
             "replayed": ""}
    orch, events, acc = _inject_world(sides)
    acc = [(acc[0][0].model_copy(update={"language": "cpp",
                                         "path": "src/p.cpp"}), acc[0][1])]
    out = orch._try_symbol_injection_repair(
        "src/p.cpp", "", acc, [SimpleNamespace(
            message="src/p.cpp:2:1: error: 'Tokenizer' does not name a type",
            validator="cc")], 0)
    assert not [p for e, p in events if e == "symbol_inject_applied"
                and p.get("kind") == "derived_prototype"]
    assert out is None or "Tokenizer::Tokenizer(KeywordHelper &kh);" not in \
        out[0][1].resolved_text


# ---------------------------------------------------------------------------
# Fix 6 — cargo that never compiled is UNKNOWN, and a parse floor holds
# ---------------------------------------------------------------------------

import shutil as _shutil

_needs_cargo = pytest.mark.skipif(
    _shutil.which("cargo") is None or _shutil.which("rustfmt") is None,
    reason="cargo/rustfmt not installed")


def _dead_dep_crate(tmp_path):
    """tikv-0015's sandbox shape without the network: a dependency cargo
    cannot obtain, so every `cargo check` dies BEFORE compiling."""
    root = tmp_path / "crate"
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text(
        '[package]\nname = "deadcrate"\nversion = "0.1.0"\n'
        'edition = "2018"\n\n[dependencies]\n'
        'ghost = { path = "../no-such-ghost-crate" }\n')
    (root / "src" / "lib.rs").write_text("pub mod txn;\n")
    return root


def _verify_rs(root, text, original):
    from capybase.verification import ValidationConfig, VerificationEngine
    eng = VerificationEngine.default(ValidationConfig())
    return eng.verify_file("src/txn.rs", "rust", original, [],
                           repo_root=str(root), whole_text=text)


_TXN_ORIGINAL = ("<<<<<<< H\npub struct S { a: u8 }\n=======\n"
                 "pub struct S { b: u8 }\n>>>>>>> b\n")


@_needs_cargo
def test_fix6_a_dead_cargo_is_unknown_not_a_pass(tmp_path):
    """Pre-fix: baseline and candidate both died on the same fetch error,
    the delta was empty, and the file 'passed' cargo — a compile that
    never happened (tikv-0015's syntax gate)."""
    root = _dead_dep_crate(tmp_path)
    r = _verify_rs(root, "pub struct S { a: u8, b: u8 }\n", _TXN_ORIGINAL)
    f = r.features
    assert f.get("syntax_passed") is not True
    assert f["syntax_outcome"] == "unknown"
    assert "failed to get" in f["cargo_precompile_fatal"]
    assert f["parse_floor"] == "pass"
    assert r.passed


@_needs_cargo
def test_fix6_the_parse_floor_rejects_structural_garbage(tmp_path):
    """tikv-0015's shipped file: a match arm spliced into a struct — any
    parser rejects it; the dead cargo could not."""
    root = _dead_dep_crate(tmp_path)
    garbage = ("pub struct Worker {\n    registry: Box<u8>,\n"
               "    Task::Run{lease_no, on_done, ..} => {,\n}\n")
    r = _verify_rs(root, garbage, _TXN_ORIGINAL)
    assert not r.passed
    assert r.features["parse_floor"] == "fail"
    assert r.features["syntax_passed"] is False
    assert any("rust parse floor" in h.message for h in r.hard_failures)


@_needs_cargo
def test_fix6_the_floor_accepts_any_editions_syntax(tmp_path):
    """Edition rules are compile concerns: `try!` (2015-only) in a 2018
    crate still PARSES under some edition — the floor never rejects it."""
    from capybase.verification import _rust_parse_floor
    root = _dead_dep_crate(tmp_path)
    ok, _ = _rust_parse_floor(
        "fn f() -> Result<(), ()> {\n    try!(Ok(()));\n    Ok(())\n}\n",
        str(root), "src/txn.rs")
    assert ok is True
    ok, _ = _rust_parse_floor("async fn g() {}\n", str(root), "src/txn.rs")
    assert ok is True


def test_fix6_only_precompile_fatals_count():
    from types import SimpleNamespace as NS
    from capybase.verification import _cargo_precompile_fatals
    D = lambda *ms: NS(errors=[NS(message=m) for m in ms])  # noqa: E731
    assert _cargo_precompile_fatals(D(
        "error: failed to download `uuid v0.1.18`")) == {
            "error: failed to download `uuid v0.1.18`"}
    # one real compile error among them: cargo DID compile something
    assert _cargo_precompile_fatals(D(
        "error: failed to download `uuid v0.1.18`",
        "mismatched types")) is None
    assert _cargo_precompile_fatals(D()) is None


# ---------------------------------------------------------------------------
# Fixes 7 + 8 — the structural block compares like with like
# ---------------------------------------------------------------------------

_BASE_FILE_RS = """use std::collections::VecDeque;

pub struct Worker {
    queue: VecDeque<u64>,
}

impl Worker {
    fn scan_batch(&self, round: u64) -> u64 {
        round + 1
    }

    fn commit_batch(&self, commit_round: u64) -> u64 {
        commit_round
    }
}

pub enum Error {
    Stale,
}
"""
_BASE_REGION = """    fn scan_batch(&self, round: u64) -> u64 {
        round + 1
    }

    fn commit_batch(&self, commit_round: u64) -> u64 {
        commit_round
    }
"""
_REP_REGION = _BASE_REGION.replace("commit_round", "commit_no").replace(
    "round", "lease_no")
_CUR_REGION = "use crate::lease;\n"


def _region_unit(refined: bool):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    meta = ({"diff3_refined": {"current": _CUR_REGION, "base": _BASE_REGION,
                               "replayed": _REP_REGION}} if refined else {})
    return ConflictUnit(
        session_id="s", step_index=1, path="src/runtime/jobs/mod.rs",
        language="rust",
        conflict_type="UU", unit_id="src/runtime/jobs/mod.rs:1:1",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=_BASE_FILE_RS),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_CUR_REGION),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_REP_REGION),
        original_worktree_text="", marker_span=(4, 6),
        structural_metadata=meta)


def test_fix7_the_block_diffs_the_refined_regions():
    """tikv-0015 unit 1:1: base.text is the whole base FILE beside region
    sides — every base entity read "deleted by both", the replayed
    functions "ADDED", the conflict "inside CLASS Error", and the
    delete/modify was "Required: preserve". The refined regions say what
    happened: CURRENT deleted the functions REPLAYED modified."""
    from capybase.resolution_engine import _structural_context_block
    blk = _structural_context_block(_region_unit(refined=True))
    assert "deleted by both" not in blk
    assert "ADDED by replayed" not in blk
    # worktree span (4, 6) against REGION spans would name commit_batch
    assert "This conflict is inside" not in blk
    assert "Required: preserve" not in blk
    assert "Structural conflicts: NONE" not in blk
    assert ("FUNCTION scan_batch: deleted by current/upstream, MODIFIED by "
            "replayed (delete/modify conflict)") in blk
    dm = [ln for ln in blk.splitlines() if ln.startswith("Delete/modify")]
    assert dm and "scan_batch" in dm[0] and "commit_batch" in dm[0]


def test_fix7_raw_fragment_sides_fall_back_to_the_file_inventory():
    """Without refined sides the 3-way diff would compare the base FILE
    with region fragments; the larger side under two thirds of the base
    (tikv's ratio 2.3 passed the old 3x test) takes the inventory path,
    which makes no per-unit change claims."""
    from capybase.resolution_engine import _structural_context_block
    blk = _structural_context_block(_region_unit(refined=False))
    assert "deleted by both" not in blk
    assert "ADDED by replayed" not in blk
    assert "File structure:" in blk


def _shifted_multi_hunk_unit():
    """A raw-side multi-hunk Python unit whose worktree carries lines
    inserted above the block: the block sits inside beta, but its
    worktree row falls on gamma's rows in the base file."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    base = (
        "def alpha():\n    a = 1\n" + "    a = a + 1\n" * 6
        + "    return a\n\n\n"
        "def beta():\n    b = 1\n    b += 1\n    b += 1\n    b += 1\n"
        "    return b\n\n\n"
        "def gamma():\n    g = 1\n" + "    g = g + 1\n" * 3
        + "    return g\n")
    bl = base.split("\n")
    assert bl[13] == "    b += 1" and bl[19] == "def gamma():", bl
    assert len(base) > 200                 # the inventory path's floor
    pad = ["# a side's edit above the block, carried by the auto-merge "
           "context"] * 8
    block = (["<<<<<<< HEAD"] + ["    b += 2"] * 3 + ["======="]
             + ["    b += 3"] * 3 + [">>>>>>> feat"])
    worktree = "\n".join(pad + bl[:13] + block + bl[16:])
    span = (13 + len(pad), 13 + len(pad) + len(block) - 1)
    assert span[0] > 19          # the worktree row lands on gamma's rows
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="app.py:%d:0" % (span[0] + 1),
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="    b += 2\n" * 3),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="    b += 3\n" * 3),
        original_worktree_text=worktree, marker_span=span,
        enclosing_symbol="beta")


def test_the_file_inventory_names_the_extractors_enclosing_unit():
    """The multi-hunk branch — raw sides, the base far larger, the
    frame-divergent shape by definition — searched the BASE file's unit
    spans for the conflict's WORKTREE row. Every line a side inserted or
    deleted above the block moves the worktree rows off the base grid,
    which is the ordinary case for the branch: the search named a
    neighbouring unit, or none, where the extractor had already read the
    enclosing symbol from the worktree text. The sentence now comes from
    the extractor's answer; the kind is resolved by name, never by a
    coordinate."""
    from capybase.resolution_engine import _structural_context_block
    unit = _shifted_multi_hunk_unit()
    blk = _structural_context_block(unit)
    assert "File structure:" in blk
    inside = [ln for ln in blk.splitlines()
              if ln.startswith("This conflict is inside")]
    assert inside == ["This conflict is inside: FUNCTION beta"], blk  # pre-fix: gamma
    # without an extractor answer there is no sentence to make
    unit.enclosing_symbol = None
    blk = _structural_context_block(unit)
    assert "This conflict is inside" not in blk
    assert "File structure:" in blk


def test_fix8_name_alignment_keys_on_the_declaration_keyword():
    """`struct Worker` and `impl Worker` share a name: the impl
    fragment was handed the struct as its base (tikv-0015 #s1)."""
    from capybase.conflict_extractor import _decl_keyword, _name_aligned_base
    lines = ["#[derive(Debug)]", "pub(crate) struct S {", "}",
             "impl S {", "    pub async fn go() {}", "}",
             "template <typename T> class C {};"]
    assert _decl_keyword(lines, (0, 2)) == "struct"
    assert _decl_keyword(lines, (3, 5)) == "impl"
    assert _decl_keyword(lines, (4, 4)) == "fn"
    assert _decl_keyword(lines, (6, 6)) == "class"
    base = "pub struct S {\n    a: u8,\n}\n\nfn other() {}\n"
    got = _name_aligned_base(base, "rust",
                             ["impl S {\n    fn go(&self) {}\n}\n",
                              "pub struct S {\n    a: u16,\n}\n"])
    assert got is not None
    assert got[0] == "" and "pub struct S {" in got[1]


# ---------------------------------------------------------------------------
# Fix 9 — the investigation never finds a definition inside the conflict
# ---------------------------------------------------------------------------


def test_fix9_marker_interiors_are_not_code():
    from capybase.search_expansion import _conflict_interior
    lines = ["a", "<<<<<<< HEAD", "x", "||||||| base", "y", "=======", "z",
             ">>>>>>> pick", "b"]
    assert _conflict_interior(lines) == [False] + [True] * 7 + [False]
    # a doc that merely MENTIONS a marker (no separator / no end) keeps all
    doc = ["Resolve lines between <<<<<<< and >>>>>>> markers", "<<<<<<< x",
           "text"]
    assert _conflict_interior(doc) == [False] * 3


def test_fix9_expansion_skips_the_conflicts_own_sides(tmp_path):
    """tikv-0015: the moved_to_object scan read the diff3 BASE section of
    the conflicted file as a live definition of scan_batch and the brief
    told the model "scan_batch unchanged (defined at mod.rs:148)"."""
    from capybase.search_expansion import SearchExpander
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "mod.rs").write_text(
        "mod worker;\n<<<<<<< HEAD\nuse crate::lease;\n"
        "||||||| base\nfn scan_batch(&self, round: u64) {}\n=======\n"
        "fn scan_batch(&self, lease_no: u64) {}\n>>>>>>> pick\n")
    (tmp_path / "src" / "worker.rs").write_text(
        "impl Worker {\n    fn scan_batch(&self, ts: u64) {}\n}\n")
    hits = SearchExpander(tmp_path).expand("moved_to_object", "scan_batch").hits
    assert [(h.anchor.repo_path, h.anchor.line) for h in hits] == [
        ("src/worker.rs", 2)]


# ---------------------------------------------------------------------------
# Fix 10 — named_field_union only ever moves struct FIELDS
# ---------------------------------------------------------------------------

_WORKER_REPLAYED = """pub struct Worker {
    registry: Box<Registry>,
    queue: VecDeque<Task>,
}

impl Worker {
    pub fn run(&mut self, task: Task) {
        match task {
            Task::Run{lease_no, on_done, ..} => {
                self.commit_batch(lease_no, on_done)
            }
            _ => {}
        }
    }
}
"""
_WORKER_CANDIDATE = """pub struct Worker {
    registry: Box<Registry>,
    queue: VecDeque<Task>,
}
"""


def test_fix10_a_path_is_never_a_field():
    from capybase.named_field_union import _field_name
    assert _field_name("    Task::Run{lease_no, on_done, ..} => {") \
        is None
    assert _field_name("    pub(crate) timeout: Duration,") == "timeout"
    assert _field_name("    map: HashMap<String, Vec<u8>>,") == "map"
    assert _field_name("    root: std::path::PathBuf,") == "root"


def test_fix10_a_nested_line_is_never_bound_to_a_struct():
    """tikv-0015: replayed's match arm (inside match / fn / impl) was walked
    back to `struct Worker` and spliced in as its last 'field'. Even a
    field-shaped line nested that way must not bind — the walk stops at
    the second unmatched opener."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    # directly under `match task {` — tikv's arm was the match's first line
    nested = _WORKER_REPLAYED.replace(
        "        match task {\n", "        match task {\n            label: u8,\n")
    assert codec.try_edit(_WORKER_CANDIDATE, "            label: u8,",
                          nested) is None
    # a genuine missing field still lands, Allman brace style included
    allman = ("pub struct Worker\n{\n    registry: Box<Registry>,\n"
              "    queue: VecDeque<Task>,\n    limit: usize,\n}\n")
    edit = codec.try_edit(_WORKER_CANDIDATE, "    limit: usize,", allman)
    assert edit is not None
    start, end, ins = edit                  # the codec's (offset, offset, text)
    out = _WORKER_CANDIDATE[:start] + ins + _WORKER_CANDIDATE[end:]
    assert out.index("limit: usize") < out.index("}")


# ---------------------------------------------------------------------------
# Fix 11 — "definitions this conflict depends on" are definitions
# ---------------------------------------------------------------------------


def test_fix11_rust_items_only_matches_items():
    """tikv-0015's prompt listed raft test functions as definitions of
    `store` (a `let`), `Vec` (a parameter type), `writes`/`registry`
    (fields) and `Some` (a field initializer). Items only: every Rust
    item starts with its keyword, past visibility and qualifiers."""
    from capybase.adapters.structural import _find_definition_span as F
    hits = {
        "pub(crate) async unsafe fn go() {}": "go",
        "pub const fn k() -> u8 { 1 }": "k",
        "pub const LIMIT: usize = 3;": "LIMIT",
        'pub extern "C" fn cb() {}': "cb",
        "pub static mut N: u8 = 0;": "N",
        "pub struct Worker {": "Worker",
        "pub trait Registry : Send + Sync {": "Registry",
    }
    for src, name in hits.items():
        assert F(src, name, "rust", items_only=True) is not None, src
    misses = {
        "    let store = Store::new();": "store",
        "fn check_value(v: Vec<u8>) -> u8 {": "Vec",
        "    writes: Vec<Op>,": "writes",
        "    watcher: Some(watcher),": "Some",
    }
    for src, name in misses.items():
        assert F(src, name, "rust", items_only=True) is None, src
    # the dropped-dependency validator keeps the field-aware legacy view
    assert F("struct S {\n    count: u32,\n}\n", "count", "rust") is not None


def test_fix11_the_slicer_skips_prelude_names(tmp_path):
    """`Vec`/`Some` never reach the definition search; a repo item does."""
    from types import SimpleNamespace as NS
    from capybase.context_builder import _slice_dependencies
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "registry.rs").write_text(
        "pub trait Registry {\n    fn get(&self) -> Option<u8>;\n}\n")
    # a repo item NAMED like a prelude type, plus the shapes the legacy
    # fallback misread (tikv's: a let, a field, a field initializer)
    (tmp_path / "src" / "util.rs").write_text(
        "pub struct Vec {\n    len: usize,\n}\n\n"
        "pub struct Holder {\n    writes: Vec<u8>,\n}\n\n"
        "fn make(watcher: u8) -> Holder {\n"
        "    let store = 1;\n"
        "    Holder { writes: build(store), watcher: Some(watcher), }\n"
        "}\n")
    unit = NS(language="rust", structural_metadata={}, enclosing_symbol=None,
              current=NS(text="fn f(e: &dyn Registry) -> Vec<u8> { writes(store) }"),
              replayed=NS(text="fn f(e: &dyn Registry) -> Option<u8> { Some(1) }"))
    builder = NS(cross_file_slice=True, slice_repo_root=str(tmp_path),
                 slice_search_globs=["src/**/*.rs"], max_related_snippets=5,
                 max_snippet_chars=400)
    snips = _slice_dependencies(unit, builder)
    assert [s.reason for s in snips] == ["Registry"]


# ---------------------------------------------------------------------------
# Fix 12 — the prompt budget holds what the request asks for
# ---------------------------------------------------------------------------

_SURROUND = """// head
<<<<<<< HEAD
fn a() {}
||||||| base
fn a() { old }
=======
fn a() { new }
>>>>>>> pick
// tail
"""


def test_fix12_the_surrounding_context_collapses_its_own_conflict():
    """The three bodies already render verbatim above (tikv-0015: ~6.5 KB
    of an 18.4 KB prompt was them twice); the block keeps its marker lines
    — where it sits — and a pointer."""
    from capybase.resolution_engine import _collapse_conflict_blocks
    out = _collapse_conflict_blocks(_SURROUND)
    assert out.count("fn a()") == 0            # no side body survives
    assert out.count("<<<<<<< HEAD") == 1      # placement survives
    assert out.count(">>>>>>> pick") == 1
    assert "shown in full above" in out
    assert _collapse_conflict_blocks("plain context") == "plain context"


# A split sub-unit's window is clamped where the neighbouring sub-unit
# begins — inside the block the two share. The first sub-unit's window
# holds the opener, its own two bodies and no closer; every later one's
# opens on its own bodies and may reach the closer.
_TAIL_CUT = """// head
<<<<<<< HEAD
int cur;
=======
int rep_1;
int rep_2;
"""

_HEAD_CUT = """int rep_tail;
>>>>>>> pick
// tail
"""

_MIDDLE_CUT = """int cur_tail;
=======
int rep_head;
"""


def _note() -> str:
    from capybase.resolution_engine import _CONFLICT_SHOWN_ABOVE
    return _CONFLICT_SHOWN_ABOVE


def test_fix12_a_block_the_window_cuts_at_its_end_keeps_the_opener_only():
    """The first sub-unit's window ends inside its block: the opener stays
    (where the block sits) with the pointer, and the bodies under the
    full ones go (the fmt-history-0005 prompt: 29 of a side's 65 lines
    rode the window, and the band cut inside them)."""
    from capybase.resolution_engine import _collapse_conflict_blocks
    out = _collapse_conflict_blocks(_TAIL_CUT, cut="tail")
    assert out.split("\n") == ["// head", "<<<<<<< HEAD", _note()]


def test_fix12_a_block_the_window_cuts_at_its_start_keeps_the_closer_only():
    from capybase.resolution_engine import _collapse_conflict_blocks
    out = _collapse_conflict_blocks(_HEAD_CUT, cut="head")
    assert out.split("\n") == [_note(), ">>>>>>> pick", "// tail", ""]


def test_fix12_a_window_wholly_inside_the_block_is_the_pointer_alone():
    """A sub-unit between two others: its window is the block's interior
    from its first line to its last, a stray separator between two
    partial bodies."""
    from capybase.resolution_engine import _collapse_conflict_blocks
    assert _collapse_conflict_blocks(_MIDDLE_CUT, cut="head") == _note()


def test_fix12_only_a_sub_units_window_is_cut_by_its_own_block():
    """A text that merely opens (or closes) with a marker line keeps its
    lines; a complete block collapses whichever edge is named."""
    from capybase.resolution_engine import _collapse_conflict_blocks
    assert _collapse_conflict_blocks(_TAIL_CUT) == _TAIL_CUT
    assert _collapse_conflict_blocks(_HEAD_CUT) == _HEAD_CUT
    assert _collapse_conflict_blocks(_MIDDLE_CUT) == _MIDDLE_CUT
    whole = _collapse_conflict_blocks(_SURROUND)
    assert _collapse_conflict_blocks(_SURROUND, cut="head") == whole
    assert _collapse_conflict_blocks(_SURROUND, cut="tail") == whole


def test_fix12_a_crlf_windows_bare_marker_is_still_a_marker():
    """The shared marker predicate strips a trailing carriage return; the
    collapse's head/tail branches used a private spelling that did not, so
    on a CRLF file an unlabeled marker was read as no marker: a head-cut
    window returned the pointer alone and lost the closer and every line
    after it, and a tail-cut window never collapsed at all."""
    from capybase.resolution_engine import _collapse_conflict_blocks
    crlf_head = "int rep_tail;\r\n>>>>>>>\r\n// tail\r\n"
    out = _collapse_conflict_blocks(crlf_head, cut="head")
    assert out.split("\n") == [_note(), ">>>>>>>\r", "// tail\r", ""]
    crlf_tail = "// head\r\n<<<<<<<\r\nint cur;\r\n"
    out = _collapse_conflict_blocks(crlf_tail, cut="tail")
    assert out.split("\n") == ["// head\r", "<<<<<<<\r", _note()]


def test_fix12_a_complete_crlf_bare_marker_block_still_collapses():
    """The interior grid and the collapse's cut branches must read a CRLF
    marker through one spelling: the grid spelled the opener and closer
    with a private two-clause test that has no carriage-return strip, so
    on a CRLF file a bare ``<<<<<<<`` was a marker to the branches and no
    opener to the grid — no line of the block was marked interior, and a
    COMPLETE block kept both sides' whole bodies verbatim (the
    truncation shape the collapse exists to remove)."""
    from capybase.search_expansion import _conflict_interior
    block = "<<<<<<<\r\nint cur;\r\n=======\r\nint rep;\r\n>>>>>>>\r\n"
    assert _conflict_interior(block.splitlines()) == [True] * 5
    text = "int a;\r\n" + block + "// tail\r\n"
    from capybase.resolution_engine import _collapse_conflict_blocks
    out = _collapse_conflict_blocks(text)
    assert out.split("\n") == [
        "int a;\r", "<<<<<<<\r", _note(), ">>>>>>>\r", "// tail\r", ""]


def _sub_unit(index: int, span: tuple, siblings: list) -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path="lib/a.cpp", language="cpp",
        conflict_type="UU", unit_id=f"lib/a.cpp:1:0#s{index}",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int old;"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="int cur;"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="int rep;"),
        original_worktree_text=(
            "int head;\n"
            "<<<<<<< HEAD\n"
            "int cur;\n"
            "=======\n"
            "int rep_a;\n"
            "int rep_b;\n"
            ">>>>>>> pick\n"
            "int tail;\n"
        ),
        marker_span=span,
        structural_metadata={"sub_unit_index": index, "sub_unit_count": 2,
                             "sibling_units": siblings},
    )


# the block of the fixture above, by line: the opener at 1, the closer at 6
_FIRST_SUB_SPAN = (1, 5)
_LAST_SUB_SPAN = (6, 6)


def _context_section(prompt: str) -> str:
    body = prompt.split("Surrounding file context:\n", 1)[1]
    return body.split("\nYour resolved_text", 1)[0]


def test_fix12_the_prompt_names_the_edge_the_sub_units_window_is_cut_at():
    """The builder clamps a sub-unit's window at its neighbours; the
    prompt collapses what is left of the block at that edge, and the
    context around it stands."""
    from capybase.context_builder import ResolveContextBuilder
    from capybase.resolution_engine import build_resolve_prompt

    first = _sub_unit(0, _FIRST_SUB_SPAN, [
        {"unit_id": "lib/a.cpp:1:0#s1", "marker_span": list(_LAST_SUB_SPAN)}])
    later = _sub_unit(1, _LAST_SUB_SPAN, [
        {"unit_id": "lib/a.cpp:1:0#s0", "marker_span": list(_FIRST_SUB_SPAN)}])
    builder = ResolveContextBuilder(context_lines=3)
    assert builder.build(first).primary_text.split("\n") == [
        "int head;", "<<<<<<< HEAD", "int cur;", "=======", "int rep_a;",
        "int rep_b;"]
    assert builder.build(later).primary_text.split("\n") == [
        ">>>>>>> pick", "int tail;", ""]

    section = _context_section(build_resolve_prompt(first, builder.build(first)))
    assert "<<<<<<< HEAD\n" + _note() in section
    assert "int head;" in section
    assert "int rep_a" not in section and "=======" not in section

    section = _context_section(build_resolve_prompt(later, builder.build(later)))
    assert _note() + "\n>>>>>>> pick\nint tail;" in section


def test_fix12_a_truncated_draw_halves_the_next_prompt_budget():
    """Same size, same truncation: the retry after finish_reason=length
    asks over half the budget (the reduced-context recovery's own rule)."""
    from types import SimpleNamespace as NS
    from capybase.conflict_model import TokenBudget
    from capybase.resolution_engine import ResolutionEngine
    eng = object.__new__(ResolutionEngine)
    eng.token_budget = TokenBudget(total=8192,
                                   reserved_for_completion=2048)
    # R65-IC1 law-moved: the truncated-retry branch reads the config's
    # completion cap for the boost note
    eng.config = NS(model="m", max_tokens=2048)
    eng._log_prompt = lambda *a, **k: None
    eng._repair_failure_history = {}
    eng._repair_prev_texts = {}
    from capybase import prompt_profile as _pp
    # RR51-20 (+RR52-08 merge of the two near-verbatim notes): a bare
    # set_active_profile(None) is a PROCESS-GLOBAL reset conftest's
    # autouse isolation does not cover — the entry value is captured
    # and restored in a finally covering the mutation's WHOLE span
    # (the review pass moved the restore out of the second inner
    # finally: asserts between the two builds failed without a
    # restore, leaking None session-wide).
    _entry_profile = _pp._ACTIVE_PROFILE
    _pp.set_active_profile(None)
    try:
        prev = NS(finish_reason="length", failure_kind="truncated",
                  resolved_text="", needs_human=True)
        unit = NS(structural_metadata={}, unit_id="u", language="c")
        seen = {}

        def fake_parts(unit, context, *, budget=None, **_kw):
            seen["budget"] = budget
            return {"intro": "i", "data": "d", "contract": "c",
                    "rules": "r", "trims": [], "goals": ""}

        import capybase.resolution_engine as re_mod
        orig = re_mod._resolve_prompt_parts
        re_mod._resolve_prompt_parts = fake_parts
        try:
            _p, _v, trims = eng.build_attempt_prompt(
                unit, object(), prev_candidate=prev)
        finally:
            re_mod._resolve_prompt_parts = orig
        assert seen["budget"].total == 4096
        assert any(t["section"] == "budget" and "halved to 4096t"
                   in t["detail"] for t in trims)
        # no truncation, no halving
        seen.clear()
        try:
            re_mod._resolve_prompt_parts = fake_parts
            eng.build_attempt_prompt(unit, object())
        finally:
            re_mod._resolve_prompt_parts = orig
        assert seen["budget"].total == 8192
    finally:
        _pp.set_active_profile(_entry_profile)


def test_fix12_the_truncation_word_is_the_engine_not_a_self_report():
    """Three of tikv-0015's four "model self-reported needs_human"
    rejections were length truncations the model never reported — the
    ENGINE stamps the flag on its failed candidates."""
    from types import SimpleNamespace as NS
    from capybase.verification import NeedsHumanValidator
    v = NeedsHumanValidator()
    for kind in ("truncated", "empty", "parse_failed"):
        r = v.verify(NS(candidate=NS(needs_human=True,
                                     failure_kind=kind)))
        assert "no usable answer" in r.message, kind
        assert r.message != "model self-reported needs_human=true"
        assert r.features["model_needs_human"] is True   # routing intact
        assert r.features["engine_failure"] == kind
    r = v.verify(NS(candidate=NS(needs_human=True, failure_kind="")))
    assert r.message == "model self-reported needs_human=true"
    assert r.features["engine_failure"] == ""


# (RR51-20: _load_harness_fresh stood here — a byte-identical copy of
# _load_harness above; "fresh" distinguished nothing. The alias keeps
# the call site's reading; there is one implementation.)
_load_harness_fresh = _load_harness


def test_fix12_the_reserve_holds_the_requested_completion(monkeypatch):
    """tikv-0015: max_tokens 2,880 against a 2,048 reserve in an 8,192
    window — the input budget admitted ~830 tokens the answer needed.
    The reserve grows to the requested completion (capped at half the
    window); an explicit env setting wins."""
    from types import SimpleNamespace as NS
    monkeypatch.delenv("CAPYBASE_COMPLETION_RESERVE", raising=False)
    monkeypatch.setenv("CAPYBASE_CONTEXT_WINDOW", "8192")
    le = _load_harness_fresh("le_fix12a")
    monkeypatch.setattr(le, "_require_provider", lambda: NS())
    monkeypatch.setattr(le, "apply_to_config",
                        lambda c, p: (c, None, {}))
    case = le.Case(id="x", path="f.c", language="c", base="", current="",
                   replayed="", expected_resolved="",
                   marker_original="".join(f"l{i}\n" for i in range(180)),
                   dataset="c")
    cfg = le._config_for(case, has_crate=False)
    assert (cfg.model.context_window, cfg.model.max_tokens) == (8192, 2880)
    assert cfg.model.completion_reserve == 2880
    case.marker_original = "".join(f"l{i}\n" for i in range(900))
    cfg = le._config_for(case, has_crate=False)
    assert cfg.model.completion_reserve == 4096          # half the window
    monkeypatch.setenv("CAPYBASE_COMPLETION_RESERVE", "1024")
    cfg = le._config_for(case, has_crate=False)
    assert cfg.model.completion_reserve == 1024


def test_the_profile_s_calibrated_cap_floors_the_conflict_sizing(monkeypatch):
    """libuv-0020 and php-0002: the sizing below ran after the calibration
    profile applied and sat UNDER the profile's own max_tokens — 2,240 for
    a 140-line conflict where the profile says 4,096 — and every answer
    was cut at the cap: the model's hidden reasoning is billed against
    the completion, and the visible answer began past it. The profile's
    calibrated cap is a floor of the sizing; a conflict large enough to
    need more is sized by its lines as before."""
    from types import SimpleNamespace as NS
    monkeypatch.delenv("CAPYBASE_COMPLETION_RESERVE", raising=False)
    monkeypatch.setenv("CAPYBASE_CONTEXT_WINDOW", "8192")
    le = _load_harness_fresh("le_capfloor")
    monkeypatch.setattr(le, "_require_provider", lambda: NS())

    def _calibrated(cfg, resolved):
        cfg.model.max_tokens = 4096                  # the profile's knob
        return cfg, ["max_tokens"], {}
    monkeypatch.setattr(le, "apply_to_config", _calibrated)
    case = le.Case(id="x", path="f.c", language="c", base="", current="",
                   replayed="", expected_resolved="",
                   marker_original="".join(f"l{i}\n" for i in range(140)),
                   dataset="c")
    cfg = le._config_for(case, has_crate=False)
    assert cfg.model.max_tokens == 4096              # pre-fix: 2240
    case.marker_original = "".join(f"l{i}\n" for i in range(500))
    cfg = le._config_for(case, has_crate=False)
    assert cfg.model.max_tokens == 8000              # the sizing stands above
    # no calibrated cap in the profile: the sizing alone, as before
    monkeypatch.setattr(le, "apply_to_config", lambda c, p: (c, None, {}))
    case.marker_original = "".join(f"l{i}\n" for i in range(140))
    cfg = le._config_for(case, has_crate=False)
    assert cfg.model.max_tokens == 2240


def test_fix12_the_recovery_ladder_skips_the_reframe_after_a_truncation():
    from types import SimpleNamespace as NS
    from capybase.orchestrator import _recovery_strategy_for as S
    assert S(1, None) == "reframe"
    assert S(1, NS(finish_reason="stop", failure_kind="")) == "reframe"
    assert S(2, None) == "reduced_context"
    assert S(1, NS(finish_reason="length", failure_kind="")) == \
        "reduced_context"
    assert S(1, NS(finish_reason=None, failure_kind="truncated")) == \
        "reduced_context"


def test_fix12_the_resolve_prompt_shows_each_side_body_once():
    from capybase.conflict_model import (ConflictSide, ConflictUnit,
                                         ContextBundle)
    from capybase.resolution_engine import build_resolve_prompt
    unit = ConflictUnit(
        session_id="s", step_index=1, path="f.rs", language="rust",
        conflict_type="UU", unit_id="f.rs:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="fn a() { unique_base_body }\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="fn a() { unique_current_body }\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="fn a() { unique_replayed_body }\n"),
        original_worktree_text="", marker_span=(1, 7))
    primary = ("// head\n<<<<<<< HEAD\nfn a() { unique_current_body }\n"
               "||||||| base\nfn a() { unique_base_body }\n=======\n"
               "fn a() { unique_replayed_body }\n>>>>>>> pick\n// tail\n")
    prompt = build_resolve_prompt(unit, ContextBundle(primary_text=primary))
    # the side blocks carry each body; the surrounding context does not
    # repeat them (the obligations digest quotes changed lines by design)
    head, _, surround = prompt.partition("Surrounding file context:")
    for body in ("unique_current_body", "unique_replayed_body",
                 "unique_base_body"):
        assert body in head, body
        assert body not in surround, body
    assert "<<<<<<< HEAD" in surround and "// tail" in surround


# ---------------------------------------------------------------------------
# Fix 13 — "the content matches the human resolution" is checked where it
# can fail: the conflict region, and the merge's own compile errors
# ---------------------------------------------------------------------------

_MARKERS = ("<<<<<<< a\nx1\nx2\n||||||| b\nb1\nb2\n=======\ny1\ny2\n"
            ">>>>>>> c\n")


def test_fix13_region_divergence_measures_the_region_not_the_file():
    le = _load_harness("le_fix13a")
    body = "".join(f"shared line {i};\n" for i in range(3000))
    oracle = body + "x1\ny2\n"
    assert le._region_divergence(oracle, oracle, _MARKERS) == 0.0
    # formatting never decides identity
    assert le._region_divergence(
        oracle.replace("x1", "  x1  ") + "\n\n", oracle, _MARKERS) == 0.0
    # a reverted region in a big file: the token sim barely moves, the
    # region measure does (sqlite-0080: sim 0.992, region 0.95)
    reverted = body + "b1\nb2\n"
    assert le._token_jaccard(reverted, oracle) > 0.99
    assert le._region_divergence(reverted, oracle, _MARKERS) == pytest.approx(
        2 / 6, abs=1e-3)                    # the row field rounds to 4 places
    assert le._region_divergence(oracle, oracle, "no markers") is None


def test_fix13_merge_introduced_errors_are_the_oracles_complement():
    le = _load_harness("le_fix13b")
    diag = ("src/wal.c:2032:9: error: 'sC' undeclared\n"
            "src/wal.h:137:3: error: unknown type name 'journal_cursor'\n"
            "src/wal.c:12:1: error: unknown type name 'journal_cursor'")
    built = {"probes": {"oracle": {"rc": 0}}}
    assert le._merge_introduced_errors(diag, "src/wal.c", built) == [
        "wal.c|error: 'sC' undeclared",
        "wal.c|error: unknown type name 'journal_cursor'"]
    failed = {"probes": {"oracle": {"rc": 2, "errors": [
        "wal.c|error: unknown type name 'journal_cursor'"]}}}
    assert le._merge_introduced_errors(diag, "src/wal.c", failed) == [
        "wal.c|error: 'sC' undeclared"]
    # the oracle's errors unknown (a pre-fix-3 probe): not measured
    assert le._merge_introduced_errors(
        diag, "src/wal.c", {"probes": {"oracle": {"rc": 2}}}) is None
    assert le._merge_introduced_errors(diag, "src/wal.c", None) is None


def _identity_row(le, **over):
    r = le.CaseResult(id="c", language="c", dataset="sqlite-history")
    r.escalated = True
    r.marker_free = True
    r.compiles = False
    r.matches_oracle = 0.992
    r.oracle_builds = None
    r.reason = ""
    for k, v in over.items():
        setattr(r, k, v)
    return r


def test_fix13_the_identity_label_needs_the_region_and_no_new_errors(
        monkeypatch):
    le = _load_harness("le_fix13c")
    monkeypatch.setattr(le, "_UNVERIFIED_RELABEL", True)
    monkeypatch.setattr(le, "_SHIP_GATE_READ", False)
    ok = _identity_row(le, region_divergence=0.01, merge_introduced_errors=[])
    assert le._verdict_chain(ok) == "GATE_UNAVAILABLE"
    assert ok.reason.startswith("oracle-identity")
    for over in ({"region_divergence": 0.95},
                 {"region_divergence": 0.0,
                  "merge_introduced_errors": ["wal.c|error: 'sC' undeclared"]}):
        r = _identity_row(le, **over)
        assert le._verdict_chain(r) != "GATE_UNAVAILABLE" or \
            not r.reason.startswith("oracle-identity"), over
    # a legacy row (nothing measured) keeps the old door
    assert le._verdict_chain(_identity_row(le)) == "GATE_UNAVAILABLE"


def test_fix13_the_non_escalated_identity_door_has_the_same_guard(
        monkeypatch):
    """R32-F1's sibling door (a non-escalated ORACLE_DIVERGENT row) makes
    the same claim — same guard."""
    le = _load_harness("le_fix13d")
    monkeypatch.setattr(le, "_UNVERIFIED_RELABEL", True)
    monkeypatch.setattr(le, "_SHIP_GATE_READ", False)
    r = _identity_row(le, escalated=False, compiles=False,
                      region_divergence=0.95)
    assert not (le._verdict_chain(r) == "GATE_UNAVAILABLE"
                and r.reason.startswith("oracle-identity"))
    r = _identity_row(le, escalated=False, compiles=False,
                      region_divergence=0.0, merge_introduced_errors=[])
    v = le._verdict_chain(r)
    # RR51-19: the old `v != "GATE_UNAVAILABLE" or reason.startswith(...)`
    # was a vacuous-first-disjunct OR — the door DOES open at HEAD (the
    # assert passed via the second leg), and a regression SHUTTING the
    # door for measured rows left the first disjunct true and the test
    # green (the one class the escalated pin's sibling cannot catch).
    # The strict model now (the :1415 escalated form): the door OPENS,
    # with the reason stamp.
    assert v == "GATE_UNAVAILABLE", v
    assert r.reason.startswith("oracle-identity"), r.reason


def test_fix3_a_clean_merge_the_human_fixed_takes_the_humans_blob(tmp_path):
    """duckdb-0048: both sides added an accessor of the same name to one
    class — git merges the header CLEANLY and keeps both, the header no
    longer compiles, and the case's sessions escalated on a file outside
    their conflict. The human's merge removed the duplicate: that blob is
    the version the tree is built with."""
    le = _load_harness("le_fix3f")
    src = tmp_path / "src"
    src.mkdir()
    _git(tmp_path, "init", "-q", "-b", "main", str(src))

    def commit(msg):
        _git(src, "add", "-A")
        _git(src, "commit", "-q", "-m", msg)

    pad = "".join(f"  // member {i}\n" for i in range(12))
    (src / "meta.hpp").write_text("struct Meta {\n" + pad + "};\n")
    commit("base")
    _git(src, "checkout", "-q", "-b", "upstream")
    (src / "meta.hpp").write_text(
        "struct Meta {\n  const Tag &Label() const;\n" + pad + "};\n")
    commit("upstream")
    _git(src, "checkout", "-q", "main")
    _git(src, "checkout", "-q", "-b", "topic")
    (src / "meta.hpp").write_text(
        "struct Meta {\n" + pad + "  const std::string &Label() const;\n};\n")
    commit("topic")
    _git(src, "checkout", "-q", "upstream")
    subprocess.run(["git", "-C", str(src), "merge", "--no-commit", "--no-ff",
                    "topic"], capture_output=True, env=ENV)
    human = "struct Meta {\n  const Tag &Label() const;\n" + pad + "};\n"
    (src / "meta.hpp").write_text(human)
    commit("merge M")
    m = _git(src, "rev-parse", "HEAD")
    up, top = _git(src, "rev-parse", f"{m}^1"), _git(src, "rev-parse",
                                                     f"{m}^2")
    base = _git(src, "merge-base", up, top)
    clean = subprocess.run(
        ["git", "-C", str(src), "merge-file", "-p", "--object-id",
         _git(src, "rev-parse", f"{up}:meta.hpp"),
         _git(src, "rev-parse", f"{base}:meta.hpp"),
         _git(src, "rev-parse", f"{top}:meta.hpp")],
        capture_output=True, text=True, env=ENV)
    assert clean.returncode == 0 and clean.stdout.count("Label") == 2
    blob, kind = le._merge_both_changed(src, base, up, top, m, "meta.hpp")
    assert (blob.decode(), kind) == (human, "merge_blob")
