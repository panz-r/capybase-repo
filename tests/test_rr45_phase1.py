"""Round 45 REVIEW-REPORT-33 pins — phase 1. Each pin is RED at HEAD
stash-verified and green after (controls pass both sides, as always)."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _lerw(name="lerw_rr45"):
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
    return m


# ---------------------------------------------------------------------------
# RR45-01 — the structured-outcome mint-consume law (RF-914)
# ---------------------------------------------------------------------------

def test_rr45_01_ic_a_row_keeps_infra_lost_through_the_chain():
    """The report's probed chain: the IC-A mint sets terminal_reason=
    INFRA_LOST, but main's run loop RE-DERIVES every escalated row's
    terminal_reason from the reason prose via _classify_terminal_reason
    — which had NO INFRA_LOST arm — so the row read OTHER → ESCALATE →
    the real-conflict denominator, poisoning derive_priors and reading
    ACTIONABLE R4 in the harvest: the arm's purpose defeated on its
    own motivating shape (duckdb-0122). The classifier now knows the
    mint's own stable reason prefix (the producer-consumer identity
    law, RF-903's)."""
    import time as _time
    m = _lerw()
    res = m.CaseResult(id="x", language="cpp", dataset="duckdb-history")
    probe = {"gate": "cmake --build build",
             "unbuildable_keys": ["parser.cpp|error: x"],
             "tree_unbuildable": True}
    out = m._mark_tree_unbuildable(res, probe, _time.time() - 5)
    # the run loop's re-derivation (verbatim call shape)
    tr = m._classify_terminal_reason(
        out.reason, elapsed_s=out.elapsed, budget_s=2300.0)
    assert tr == "INFRA_LOST"
    # the denominator law excludes it
    assert tr in ("SAFE_SKIP", "SETUP_FAILED", "INFRA_LOST")
    # and the verdict layer keeps the RR43-22 shape (ESCALATE verdict +
    # INFRA_LOST terminal — every infra consumer keys on terminal_reason)
    assert m._verdict_chain(out) == "ESCALATE"


def test_rr45_01_dead_child_prefix_belated_too():
    """The belt: _infra_lost_row's rows bypass the re-derivation today
    (the isolated-child branch continues before it) — the classifier
    still knows their prefix so the mint-consume law holds if any
    future branch lets them reach it. And the structured prefix is the
    FIRST arm — no later prose arm can steal it."""
    m = _lerw()
    assert m._classify_terminal_reason(
        "case child died before writing a result "
        "(memory ceiling or crash — TRIAL-R46 IC19 per-case isolation)"
    ) == "INFRA_LOST"
    assert m._classify_terminal_reason(
        "tree unbuildable by construction: all three probe texts "
        "(both sides and the oracle) fail the gate — timed out anyway"
    ) == "INFRA_LOST"


# ---------------------------------------------------------------------------
# RR45-02 — the caller note's content law (RF-915)
# ---------------------------------------------------------------------------

def test_rr45_02_symbol_named_path_earns_nothing_on_its_path():
    """The probed arm: `src/Catalog.cpp:77:1: // Catalog is never
    touched here` earned the strong "must keep these compiling" framing
    on the PATH alone (`Catalog.` inside the path prefix) — the exact
    false compile-dependence constraint RR44-06 banned, through the
    path door, on the dominant real-tree naming convention. The
    framing classification now runs on the line's CONTENT (the
    path:lineno: prefix stripped)."""
    import re

    def _content_earns(line, syms):
        # the production shape verbatim (the fix's _grep_content + the
        # use-position regex), driven through the real note path below
        parts = line.split(":", 2)
        content = parts[2] if len(parts) == 3 else line
        use_re = re.compile(
            r"\b(?:" + "|".join(re.escape(s) for s in syms)
            + r")\s*(?:\(|\.|->)")
        return bool(use_re.search(content))

    for line in (
        "src/Catalog.cpp:77:1: // Catalog is never touched here",
        "src/Catalog.cpp:80:1: assert(other_thing);",
    ):
        assert not _content_earns(line, ["Catalog"]), line
    # the genuine call control still earns
    assert _content_earns(
        "src/catalog.cpp:1:1: auto &t = g->GetTokenizer();",
        ["GetTokenizer"])


def test_rr45_02_real_note_degrades_on_path_coincidence(tmp_path):
    """End-to-end through the REAL _stash_header_caller_note: a tree
    whose only mention lines live in a symbol-named FILE (a comment
    and an unrelated assert) reads 'references, UNVERIFIED' — never
    'must keep these compiling'; a genuine call line still earns the
    strong framing (the RR44-06 control, unchanged)."""
    from types import SimpleNamespace
    from capybase.git_backend import GitBackend
    from capybase.orchestrator import Orchestrator
    import os
    import shutil
    import subprocess
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "Catalog.cpp").write_text(
        "// Catalog is never touched here\nassert(other_thing);\n")
    (repo / "src" / "hdr.hpp").write_text("#pragma once\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-qm", "x", "--no-verify"],
        check=True,
        env={**os.environ, "GIT_COMMITTER_NAME": "t",
             "GIT_COMMITTER_EMAIL": "t@x",
             "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x"})
    region = "class Catalog {\n  void run();\n};\n"
    unit = SimpleNamespace(
        structural_metadata={}, language="cpp",
        base=SimpleNamespace(text=region),
        current=SimpleNamespace(text=region),
        replayed=SimpleNamespace(text=region))
    Orchestrator._stash_header_caller_note(
        SimpleNamespace(git=GitBackend(str(repo))), "src/hdr.hpp", unit)
    note = unit.structural_metadata.get("header_caller_note", "")
    assert "UNVERIFIED" in note, note
    assert "must keep these compiling" not in note


# ---------------------------------------------------------------------------
# RR45-03 — the JSON-lines shape sweep (RF-916)
# ---------------------------------------------------------------------------

def test_rr45_03_funnel_survives_nonobject_lines(tmp_path):
    """The probed crash: one `null` line (proc-macro/build-script
    prints are legal JSON-lines noise) parsed fine and the loader's
    SORT raised AttributeError (e.get on None) — killing the whole
    funnel CLI sweep. The shape law skips counted."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "af_rr45", REPO / "scripts" / "attribution_funnel.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["af_rr45"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("af_rr45", None)
    jp = tmp_path / "journal.jsonl"
    jp.write_text(
        '{"seq": 2, "event_type": "b", "payload": {}}\n'
        "null\n"
        "42\n"
        '{"seq": 1, "event_type": "a", "payload": {}}\n')
    events = m._load_journal(tmp_path)  # takes the SESSION dir
    assert [e.get("event_type") for e in events] == ["a", "b"]


def test_rr45_03_census_never_yields_nonobjects(tmp_path):
    """The census sibling: a non-object line yielded (case_id, None)
    and the unbelted consumers crashed mid-run."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "hc_rr45", REPO / "scripts" / "harvest_census.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["hc_rr45"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("hc_rr45", None)
    jd = tmp_path / "flights" / "c" / "s1"
    jd.mkdir(parents=True)
    (jd / "journal.jsonl").write_text(
        '{"seq": 1, "event_type": "a", "payload": {}}\n'
        "null\n"
        "42\n")
    got = list(m._iter_journals(str(tmp_path / "flights")))
    assert got, "the session must still be picked"
    assert all(isinstance(d, dict) for _cid, d in got)
    assert len(got) == 1


# ---------------------------------------------------------------------------
# RR45-04 — the terminal_reason predicate sweep (RF-917)
# ---------------------------------------------------------------------------

_ROWS_45_04 = [
    {"id": "ok", "verdict": "PASS", "dataset": "d", "terminal_reason": ""},
    {"id": "skip", "verdict": "ESCALATE", "dataset": "d",
     "terminal_reason": "SAFE_SKIP"},
    {"id": "setup", "verdict": "ESCALATE", "dataset": "d",
     "terminal_reason": "SETUP_FAILED"},
    {"id": "infra", "verdict": "ESCALATE", "dataset": "d",
     "terminal_reason": "INFRA_LOST",
     "reason": "case child died before writing a result "
               "(memory ceiling or crash)"},
]


def test_rr45_04_shared_predicate_law():
    import sys
    sys.path.insert(0, str(REPO / "scripts"))
    try:  # RR46-08: restore what you mutate
        from harvest_infra import is_infra_row
    finally:
        sys.path.pop(0)
    assert [is_infra_row(r) for r in _ROWS_45_04] == \
        [False, True, True, True]


def test_rr45_04_merge_denominator_excludes_all_infra(tmp_path):
    """The report's probe: four rows in the harness's own minted shapes
    read 'real-conflict PASS: 1/3 = 33.3%' with the SAFE_SKIP-only cut
    — the harness's own law scores 1/1 = 100%. Driven through the real
    CLI (subprocess, like the report)."""
    import json
    import subprocess
    import sys
    base = tmp_path / "base.json"
    base.write_text(json.dumps(_ROWS_45_04))
    out = tmp_path / "merged.json"
    r = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "merge_harvest_tables.py"),
         "--base", str(base), "--out", str(out)],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "real-conflict PASS: 1/1 = 100.0%" in r.stdout, r.stdout
    # the exclusion names itself (law 5's count-and-name)
    assert "INFRA_LOST=1" in r.stdout and "SETUP_FAILED=1" in r.stdout
    assert "SAFE_SKIP=1" in r.stdout


def test_rr45_04_r2_landing_adjusted_rate(tmp_path):
    """Arm B of the probe: r2_landing's totals printed adj= 33.3% with
    the SAFE_SKIP-only cut; the law says 1/1 = 100%."""
    import importlib.util
    import json
    import sys
    out_dir = tmp_path / "s22r2"
    out_dir.mkdir()
    (out_dir / "r2-c.jsonl").write_text(
        "\n".join(json.dumps(r) for r in _ROWS_45_04) + "\n")
    sys.path.insert(0, str(REPO / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "r2_rr45", REPO / "scripts" / "r2_landing.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["r2_rr45"] = m
    try:
        spec.loader.exec_module(m)
        m.OUT = out_dir  # AFTER exec: the top-level rebinds it
    finally:
        sys.modules.pop("r2_rr45", None)
        sys.path.pop(0)  # RR46-08: the exec needed scripts/ only here
    import io
    from contextlib import redirect_stdout
    buf = io.StringIO()
    with redirect_stdout(buf):
        m.totals()
    out = buf.getvalue()
    assert "100.0%" in out, out


def test_rr45_04_triage_routes_infra_environmental():
    """The triage arm: the dead-child prose matched no keyword list and
    read 'investigate' (the defect work list) for both death variants;
    the infra predicate routes environmental FIRST."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "tri_rr45", REPO / "scripts" / "triage_harvest.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["tri_rr45"] = m
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("tri_rr45", None)
        sys.path.pop(0)  # RR46-08
    infra = _ROWS_45_04[3]
    assert m._categorize(infra) == "environmental"
    wall = dict(infra, reason="case child died before writing a result "
                              "(the parent's own wall expired)")
    assert m._categorize(wall) == "environmental"
    # control: a genuine resolver escalation keeps its keyword routing
    assert m._categorize({
        "verdict": "ESCALATE", "terminal_reason": "",
        "reason": "model returned empty"}) == "model-capability"


# ---------------------------------------------------------------------------
# RR45-09 — the attribute walk masks string content (RF-904's rider)
# ---------------------------------------------------------------------------

def test_rr45_09_attribute_strings_do_not_shift_depth():
    """The probed arms: an unbalanced paren inside an attribute STRING
    (section("foo(") — attribute silently DROPPED; alias("foo)") —
    truncated into a malformed declaration). The paren walk runs over
    the MASKED line (house law 8); the mask is length-preserving so
    the emitted slice stays verbatim."""
    def _R():
        from capybase.verification import _decl_def_signature_repair
        return _decl_def_signature_repair

    def _drive(decl):
        buf = "\n".join((decl, "void log_name(int a) { }", ""))
        why: list[str] = []
        out = _R()(buf, "t.c:2:6: error: conflicting types for "
                   "'log_name'", "c", path="t.c", decline=why)
        return out[0].splitlines()[0] if out else None

    assert _drive('__attribute__((section("foo("))) void log_name('
                  'const char *n);') == \
        '__attribute__((section("foo("))) void log_name(int a);'
    assert _drive('__attribute__((alias("foo)"))) void log_name('
                  'const char *n);') == \
        '__attribute__((alias("foo)"))) void log_name(int a);'
    # controls: the balanced shapes ride unchanged
    assert _drive('__attribute__((weak)) void log_name(const char *n);'
                  ) == '__attribute__((weak)) void log_name(int a);'
    assert _drive('__attribute__((deprecated("use foo(int) instead"))) '
                  'void log_name(const char *n);') == \
        '__attribute__((deprecated("use foo(int) instead"))) ' \
        'void log_name(int a);'


# ---------------------------------------------------------------------------
# RR45-10 — cleanup's third fsdecode seat (RF-881's round-trip form)
# ---------------------------------------------------------------------------

def test_rr45_10_hostile_path_rebase_state_resolves(tmp_path):
    """The family's third seat, on the BITING shape: from a LINKED
    WORKTREE mid-rebase, rev-parse --git-path returns an ABSOLUTE path
    through the hostile common dir — errors="replace" mangled the
    \xff\xfe bytes, .exists() read False, and the abort could never
    attribute (probed: replace-mangled → False, fsdecoded → True).
    The full drive: a worktree rebase stopped on conflict + an
    unfinished session journal + the recovery ref — the attribution
    RESOLVES and the abort executes."""
    import os
    import shutil
    import subprocess
    import sys
    from tests.conftest import byte_transparent_mkdtemp
    sys.path.insert(0, str(REPO / "src"))
    try:  # RR46-08
        from capybase.cleanup import _try_abort_capybase_rebase
        from capybase.git_backend import GitBackend
    finally:
        sys.path.pop(0)
    # the scratch goes where the raw bytes can be a name (a tmpfs)
    base = byte_transparent_mkdtemp(prefix="capy-r45-10-")
    try:
        hostile = base / os.fsdecode(b"h\xff\xfe")
        hostile.mkdir()
        main = hostile / "main"
        env = {**os.environ, "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@x",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x"}
        subprocess.run(["git", "init", "-q", "-b", "main", str(main)],
                       check=True)
        (main / "f.txt").write_text("x\n")
        subprocess.run(["git", "-C", str(main), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(main), "commit", "-qm", "b",
                        "--no-verify"], check=True, env=env)
        wt = hostile / "wt"
        subprocess.run(["git", "-C", str(main), "worktree", "add", "-q",
                        str(wt), "-b", "topic"], check=True, env=env)
        (wt / "f.txt").write_text("topic\n")
        subprocess.run(["git", "-C", str(wt), "commit", "-qam", "t",
                        "--no-verify"], check=True, env=env)
        (main / "f.txt").write_text("main\n")
        subprocess.run(["git", "-C", str(main), "commit", "-qam", "m",
                        "--no-verify"], check=True, env=env)
        subprocess.run(["git", "-C", str(wt), "rebase", "main"],
                       capture_output=True)  # stops on the conflict
        assert (main / ".git" / "worktrees" / "wt" /
                "rebase-merge").is_dir()
        # the attribution's other legs, keyed to the WORKTREE repo
        sid = "sess-rr45-10"
        jd = wt / ".rebase-agent" / "sessions" / sid
        jd.mkdir(parents=True)
        (jd / "journal.jsonl").write_text(
            '{"event_type": "session_started", "session_id": "' + sid
            + '"}\n')
        subprocess.run(
            ["git", "-C", str(wt), "update-ref",
             f"refs/rebase-agent/{sid}/start", "HEAD"], check=True)
        got = _try_abort_capybase_rebase(GitBackend(str(wt)), wt)
        assert got == sid, (
            f"the hostile-path worktree rebase must attribute -> {got!r}")
    finally:
        shutil.rmtree(base, ignore_errors=True)


# ---------------------------------------------------------------------------
# RR45-11/15 — the cut-consumer sweep (RF-920)
# ---------------------------------------------------------------------------

def test_rr45_11_full_key_set_bounds_the_containment_proof():
    """The report's probe class, through the REAL probe: >60 distinct
    error keys with the oracle-ONLY keys sorted past the truncation
    boundary (zzz_* sorts past aaa_*). Under the [:60] cut the
    oracle's truncated key set equals the sides' shared set — the
    containment 'proved' content-independence and the row misrouted
    to INFRA_LOST; on the FULL set the oracle's extra keys break
    containment and the arm declines (the content-matters law — a
    resolution COULD still fix the oracle-only errors)."""
    from types import SimpleNamespace
    import importlib.util
    import sys
    name = "lerw_rr45_11"
    spec = importlib.util.spec_from_file_location(
        name, REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)

    shared = [f"aaa_sibling.c:{i}:3: error: undeclared_{i:03d}"
              for i in range(60)]
    oracle_only = [f"zzz_oracle.c:{i}:3: error: oracle_{i:03d}"
                   for i in range(10)]

    def leg(extra):
        return "\n".join(shared + extra) + "\n"

    calls = {"n": 0}

    def fake(cmd, **kw):
        calls["n"] += 1
        if calls["n"] == 1:      # current
            out = leg([])
        elif calls["n"] == 2:    # replayed
            out = leg([])
        else:                    # oracle
            out = leg(oracle_only)
        return SimpleNamespace(returncode=2, stdout="", stderr=out)

    case = m.Case(
        id="big/keys", path="src/conf.c", language="cpp", base="b\n",
        current="c\n", replayed="r\n", expected_resolved="o\n",
        marker_original="<<<<<<<\n", dataset="d",
        merge_sha="x")
    import tempfile
    repo = Path(tempfile.mkdtemp()) / "r"
    target = repo / case.path
    target.parent.mkdir(parents=True)
    target.write_text("<<<<<<<\n")
    m._DETECTED_BUILD_CMD[case.id] = "cmake --build build"
    m._run_shell_tree = fake
    # RR46-11: the sibling test_rr45_10's shape — the teardown rides a
    # finally so a failing assert cannot leak the mkdtemp scratch.
    import shutil
    try:
        probe = m._toolchain_era_probe(repo, case, has_crate=True)
        # the full-set law: the oracle's extra keys break containment —
        # the arm DECLINES (a resolution could fix the oracle-only
        # errors)
        assert probe["tree_unbuildable"] is False
        # and the arms' inputs carry the FULL sets (the cut's second
        # consumer, RR45-15: the calibration exemption alias)
        assert len(probe["probes"]["oracle"]["cc_keys"]) == 70
        assert len(probe["probes"]["current"]["cc_keys"]) == 60
        assert probe["probes"]["oracle"]["errors"] == \
            probe["probes"]["oracle"]["cc_keys"]
    finally:
        shutil.rmtree(repo.parent)


# ---------------------------------------------------------------------------
# RR45-12 — the continuation walk's BOF exit (RF-904's rider)
# ---------------------------------------------------------------------------

def test_rr45_12_bof_chain_without_directive_is_not_continuation():
    """The probed drift: ["int a; \\\\", "int b;"] read True at idx 1 —
    the backslash chain reaches top-of-file without ever finding a
    #-line (its own docstring requires the chain to reach a
    directive), so the matcher declined a genuine prototype candidate
    (a lost repair, conservative). Only cap exhaustion keeps the
    conservative True."""
    import sys
    sys.path.insert(0, str(REPO / "src"))
    try:  # RR46-08
        from capybase.verification import _pp_continuation
    finally:
        sys.path.pop(0)
    assert _pp_continuation(["int a; \\", "int b;"], 1) is False
    # the four documented laws unchanged
    assert _pp_continuation(["x;", "#define A \\", "b;"], 2) is True
    assert _pp_continuation(["a;", "b;"], 1) is False
    assert _pp_continuation(["#define A \\", "b;"], 0) is False
    assert _pp_continuation(
        ["#define X \\", "a; \\"] + ["c; \\"] * 70, 70) is True


# ---------------------------------------------------------------------------
# RR45-14 — the verdict-guard table-scope law (RF-919)
# ---------------------------------------------------------------------------

def test_rr45_14_verdict_less_base_row_excluded(tmp_path):
    """The report's probe (driven twice, output quoted verbatim): a
    verdict-less BASE row (verdict defaults to "" in any prior export)
    entered the census and the denominator — 'real-conflict PASS:
    1/2 = 50.0%' with the blank verdict key falling out of ORDER into
    the stray-verdict block, rc=0. The belt covers every input table."""
    import json
    import subprocess
    import sys
    base = tmp_path / "base.json"
    base.write_text(json.dumps([
        {"id": "php-0100", "verdict": "PASS", "terminal_reason": ""},
        {"id": "php-0101", "verdict": "",
         "reason": "harness crashed mid-case", "terminal_reason": ""},
    ]))
    out = tmp_path / "merged.json"
    r = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "merge_harvest_tables.py"),
         "--base", str(base), "--out", str(out)],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "real-conflict PASS: 1/1 = 100.0%" in r.stdout, r.stdout
    assert "verdict-less BASE rows skipped: 1" in r.stdout
    merged = json.loads(out.read_text())
    assert [row["id"] for row in merged] == ["php-0100"]
