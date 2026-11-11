"""TRIAL-R46 improvement-candidate pins (the trial's forensics).

Every pin was driven red against the pre-fix code before its fix
landed; the flight artifacts (/var/tmp/m15abc/flightsR46) are the
fixtures' provenance:

- IC20 (php-history-0051, the ESCALATE): git auto-merged the
  zend_string refactor's DEFINITIONS to the new signatures while the
  conflicted DECLARATION region resolved (deterministic delete_side)
  to current's stale prototypes — the refactor split across its own
  decl/def, gcc answering ``conflicting types for '_const_string'`` at
  the definition. The blockdedup repair chased the wrong
  interpretation (deleted two live bodies) and the case escalated; the
  definition is the truth, so the repair rewrites the declaration from
  it — verified at the real stop: r0 fails with exactly that one
  error, the repaired buffer compiles rc=0.
"""

from __future__ import annotations

import ast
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

import inspect
import textwrap

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit

# ---------------------------------------------------------------------------
# IC20 — the decl/def signature coherence repair
# ---------------------------------------------------------------------------

# ext/reflection/php_reflection.c around 0051's block: the stale
# declaration (current's old signature) above, the definition
# (replayed's new signature, auto-merged as clean context) below —
# verbatim shapes from the flight's composed r0.
_R46_0051_BUFFER = "\n".join((
    "/* record dump helpers */",
    "static int emit_entry(const char *tag, record *rec, out_buf *out);",
    "",
    "static int scan_block(node_list *items, out_buf *out);",
    "",
    "static int emit_entry(const tag_t *tag, record *rec, out_buf *out)",
    "{",
    "\treturn rec->kind;",
    "}",
"",
))
# the flight's diagnostic pair, re-anchored to the reduced buffer's own
# line numbers (the definition at line 6)
_R46_0051_MSGS = (
    "ext/reflection/php_reflection.c:6:13: error: conflicting types for "
    "'_const_string'; have 'void(smart_str *, const zend_string *, zval *, "
    "const char *)'; "
    "line 5: function '_const_string' defined more than once in the same "
    "scope (at lines 2, 5)"
)


def test_ic20_the_0051_shape_rewrites_the_stale_declaration():
    # HEAD had no such repair: the loop fell to blockdedup, which read
    # the diagnostic as a redefinition and deleted live code
    from capybase.verification import _decl_def_signature_repair
    out = _decl_def_signature_repair(_R46_0051_BUFFER, _R46_0051_MSGS, "c")
    assert out is not None
    new, info = out
    assert info == {"symbol": "emit_entry", "decl_line": 2, "def_line": 6}
    lines = new.split("\n")
    assert lines[1] == (
        "static int emit_entry(const tag_t *tag, record *rec, out_buf *out);")
    # exactly one line changes — the definition is untouched
    diffs = [(i, a, b) for i, (a, b) in enumerate(
        zip(_R46_0051_BUFFER.split("\n"), lines)) if a != b]
    assert diffs == [(1, _R46_0051_BUFFER.split("\n")[1], lines[1])]


def test_ic20_controls_decline_the_wrong_shapes():
    from capybase.verification import _decl_def_signature_repair
    # not the diagnostic class
    assert _decl_def_signature_repair(
        _R46_0051_BUFFER, "file.c:9:1: error: expected ';'", "c") is None
    # non-C-family
    assert _decl_def_signature_repair(
        _R46_0051_BUFFER, _R46_0051_MSGS, "python") is None
    # already coherent: the declaration matches the definition
    coherent = _R46_0051_BUFFER.replace(
        "const char *tag, record *rec",
        "const tag_t *tag, record *rec", 1)
    assert _decl_def_signature_repair(coherent, _R46_0051_MSGS, "c") is None
    # no earlier one-line declaration exists: the stale prototype is
    # REPLACED by a non-declaration line (the old slice-shift control
    # declined at the def-line guard before the decl-search exhaustion
    # path it claimed to pin — RR43-28)
    nodecl = _R46_0051_BUFFER.replace(
        "static int emit_entry(const char *tag, record *rec, out_buf *out);",
        "// the declaration is gone", 1)
    assert _decl_def_signature_repair(nodecl, _R46_0051_MSGS, "c") is None
    # multi-line parameter list on the definition — conservative bail
    multiline = _R46_0051_BUFFER.replace(
        "static int emit_entry(const tag_t *tag, record *rec, out_buf *out)",
        "static int emit_entry(const tag_t *tag,\n"
        "\trecord *rec, out_buf *out)", 1)
    assert _decl_def_signature_repair(multiline, _R46_0051_MSGS, "c") is None


def test_ic20_the_rung_builds_the_whole_file_candidate():
    from capybase.deterministic_rungs import _try_decl_signature_repair

    class _F:
        def __init__(self, m):
            self.message = m

    S = lambda l, t: ConflictSide(label=l, text=t)
    unit = ConflictUnit(
        session_id="s", step_index=0, path=_R46_0051_PATH,
        unit_id=_R46_0051_PATH + ":1:0", language="c",
        base=S("BASE", "int f() {\n    return 0;\n}\n"),
        current=S("CURRENT_UPSTREAM_SIDE", "int f() {\n    return 1;\n}\n"),
        replayed=S("REPLAYED_COMMIT_SIDE", "int f() {\n    return 2;\n}\n"),
        original_worktree_text=_R46_0051_BUFFER, marker_span=(0, 9),
        structural_metadata={})
    old_cand = CandidateResolution(
        candidate_id=_R46_0051_PATH + ":1:0:structural",
        unit_id=unit.unit_id, resolved_text=_R46_0051_BUFFER,
        model_name="deterministic", prompt_version="structural",
        provenance="structural")
    det = _try_decl_signature_repair(
        [_F(_R46_0051_MSGS)], _R46_0051_BUFFER, [(unit, old_cand)], 0)
    assert det is not None
    wf_unit, wf_cand = det[0]
    assert wf_unit.marker_span is None and wf_unit.unit_kind == "whole_file"
    assert wf_cand.candidate_id.endswith(":declsig")
    # RR43-28 (RF-887): the old substring check pre-existed in the
    # unrepaired buffer (the definition's own line — any content
    # mutation passed); assert the DECLARATION REWRITE itself
    lines = wf_cand.resolved_text.split("\n")
    assert lines[1] == (
        "static int emit_entry(const tag_t *tag, record *rec, out_buf *out);"), lines[1]
    assert lines[1] != _R46_0051_BUFFER.split("\n")[1]  # it CHANGED
    # a non-conflicting-types failure never reaches the helper
    assert _try_decl_signature_repair(
        [_F("file.c:9:1: error: expected ';'")], _R46_0051_BUFFER,
        [(unit, old_cand)], 0) is None


def test_ic20_the_beam_runs_the_rung_before_blockdedup():
    # the RR42-20 pattern plus the ORDER that failed 0051: blockdedup
    # read the conflicting-types diagnostic first and deleted live
    # bodies — declsig must precede it in the beam
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator)
    tree = ast.parse(src)
    calls = {name: [n.lineno for n in ast.walk(tree)
                    if isinstance(n, ast.Call)
                    and getattr(n.func, "id", "") == name]
             for name in ("_try_decl_signature_repair",
                          "_try_identical_block_dedup")}
    # RR43-28 (RF-887): both call lists asserted non-empty FIRST — the
    # old `all(d < b ...)` was vacuously true over an empty blockdedup
    # list (and lexical source order is not execution order; the
    # min/max form pins the actual beam seat)
    assert calls["_try_decl_signature_repair"], \
        "the repair beam must call the declsig rung"
    assert calls["_try_identical_block_dedup"], \
        "the repair beam must call the blockdedup rung"
    assert min(calls["_try_decl_signature_repair"]) < min(
        calls["_try_identical_block_dedup"]), \
        "declsig must run BEFORE blockdedup (the 0051 misfire order)"


# ---------------------------------------------------------------------------
# IC19 — per-case process isolation for multi-case runs
# ---------------------------------------------------------------------------

def test_ic19_isolation_on_by_default_and_env_off(monkeypatch):
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "_lerw_ic19", Path("scripts/live_eval_realworld.py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["_lerw_ic19"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        # RR43-28 residual: dataclass creation requires the
        # registration — pop it after (the leak was the point)
        sys.modules.pop("_lerw_ic19", None)
    assert m._PER_CASE_ISOLATION is True
    # RR43-28 (RF-887): the REAL env-off leg — the old test read the
    # ambient env and never exercised the documented off switch
    monkeypatch.setenv("CAPYBASE_CASE_ISOLATION", "0")
    spec2 = importlib.util.spec_from_file_location(
        "_lerw_ic19_off", Path("scripts/live_eval_realworld.py"))
    m2 = importlib.util.module_from_spec(spec2)
    sys.modules["_lerw_ic19_off"] = m2
    try:
        spec2.loader.exec_module(m2)
    finally:
        sys.modules.pop("_lerw_ic19_off", None)
    assert m2._PER_CASE_ISOLATION is False
    # the ceiling default: 16G, far above every legit session, far below
    # the 22.5G firehose
    assert m._CASE_AS_LIMIT == 16 * 1024 ** 3
    # the child marker + the two knobs are quoted names in the harness —
    # the IC5 unknown-env gate reads exactly this file's literals
    src = Path("scripts/live_eval_realworld.py").read_text()
    for name in ("CAPYBASE_CASE_CHILD", "CAPYBASE_CASE_ISOLATION",
                 "CAPYBASE_CASE_AS_LIMIT"):
        assert f'"{name}"' in src, f"{name} must be a quoted literal"


def test_ic19_child_invocation_shape(monkeypatch, tmp_path):
    # the helper re-execs THIS script with --case <id> under the
    # RLIMIT_AS ceiling and the child marker; a written row comes back
    # as a CaseResult; a dead child (rc != 0, no row) reads (None,
    # death_note). RR43-22..26 re-authored the pin against the new
    # contract: the cmd is built from the PARENT'S ARGV posture (not
    # the synthetic args namespace), the parent wall is asserted, and
    # the dead-child drive is real.
    import importlib.util
    import sys
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "_lerw_ic19b", Path("scripts/live_eval_realworld.py"))
    m = importlib.util.module_from_spec(spec)
    sys.modules["_lerw_ic19b"] = m
    try:
        spec.loader.exec_module(m)
    finally:
        sys.modules.pop("_lerw_ic19b", None)

    seen = {}

    class _Proc:
        returncode = 0

    def _fake_run(cmd, env, preexec_fn, timeout):
        seen["cmd"] = cmd
        seen["env"] = env
        seen["ceiling"] = preexec_fn
        seen["timeout"] = timeout
        out = Path(cmd[cmd.index("--out") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(m.json.dumps([{
            "id": "php-history-0059", "language": "c",
            "dataset": "php-history", "verdict": "PASS",
            "matches_oracle": 1.0, "elapsed": 13.0}]))
        return _Proc()

    # the helper imports subprocess inside itself — patch the module
    import subprocess as _sp
    monkeypatch.setattr(_sp, "run", _fake_run)
    monkeypatch.setattr(
        sys, "argv",
        ["live_eval_realworld.py", "--provider", "test-provider",
         "--out", "/tmp/parent-out.json", "--case", "php-history-0059",
         "--case-timeout", "2300",
         "--preserve-flights", "/tmp/flights-x"])

    class _Args:
        provider = "test-provider"
        case_timeout = 2300
        preserve_flights = "/tmp/flights-x"
    r, death = m._run_case_isolated_child(
        m.Case(id="php-history-0059", dataset="php-history", language="c",
               path="main/php_version.h", base="b", current="c",
               replayed="r", expected_resolved="e",
               marker_original="m"),
        _Args())
    assert death == "" and r is not None
    assert r.verdict == "PASS" and r.id == "php-history-0059"
    assert "--case" in seen["cmd"] and "php-history-0059" in seen["cmd"]
    assert seen["env"]["CAPYBASE_CASE_CHILD"] == "1"
    assert callable(seen["ceiling"])  # the RLIMIT_AS preexec
    # RR43-23: the parent's OWN flags ride verbatim — the argv posture
    assert "--provider" in seen["cmd"]
    assert "test-provider" in seen["cmd"]
    assert "--preserve-flights" in seen["cmd"]
    # RR43-25: the parent wall sits OUTSIDE the child's own legal wall
    # (2300 + max(300, 1150) grace = 3450, + 600 spawn overhead)
    assert seen["timeout"] == 4050
    # the parent's --out and multi-case --case list never ride
    assert "/tmp/parent-out.json" not in seen["cmd"]


# ---------------------------------------------------------------------------
# IC21 — the count budget may not starve the model leg (duckdb-0099)
# ---------------------------------------------------------------------------

def test_ic21_the_model_turn_grant_and_beam_skip():
    # the flights' census: 100 of 105 eligible f1 tier-1 takeovers ran
    # with phase2_model_used=False; 0099's chain consumed the count
    # budget deterministically and the loop broke before the model leg
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator)
    # the grant exists, is NOT tiered-gated (the default posture has
    # only the count budget — max_whole_file_repair_seconds=0), and is
    # bounded to one round by wf_retries
    assert "whole_file_repair_model_turn_granted" in src
    gi = src.index("if (not _phase2_model_used")
    grant_block = src[gi:gi + 900]
    assert "wf_retries < wf_budget + 1" in grant_block
    assert "_phase2_budget > 0" not in grant_block
    assert "_model_turn_granted = True" in grant_block
    # the granted round's repair skips the deterministic beam (the
    # first replay's grant was eaten by symbol_inject before the model)
    assert "skip_deterministic=(\n                                _det_unchanged or _model_turn_granted)," in src
    # one round only: cleared right after the repair call returns
    # (the FIRST occurrence is the per-file init — index the second);
    # RR44-04 (RF-908): the composition writer that followed is GONE —
    # the seat now clears the grant and refreshes the local from the
    # attempt-seat mirror (the only True-writer)
    c1 = src.index("_model_turn_granted = False")
    ci = src.index("_model_turn_granted = False", c1 + 10)
    assert 'if getattr(self, "_phase2_model_used", False):' \
           in src[ci:ci + 400]


def test_ic21_the_phase2_accounting_is_mode_honest():
    # the flag must be set whenever a model round ran — not only in
    # tiered mode (the old gate left it False forever in the default
    # posture, so the F1 eligibility check, the journal field, and the
    # grant all read a lie)
    import ast
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator)
    tree = ast.parse(src)
    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node
    honest = False
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign)
                and any(getattr(t, "id", "") == "_phase2_model_used"
                        for t in node.targets)
                and getattr(node.value, "value", None) is True):
            # walk up: no enclosing If may test on _phase2_budget
            p = parents.get(id(node))
            gated = False
            while p is not None:
                if isinstance(p, ast.If):
                    test_src = ast.unparse(p.test)
                    if "_phase2_budget" in test_src:
                        gated = True
                        break
                p = parents.get(id(p))
            if not gated:
                honest = True
    assert honest, (
        "the _phase2_model_used accounting must not sit under a "
        "_phase2_budget gate")


# ---------------------------------------------------------------------------
# IC21b — the proximal seed + the entry-truth flag
# ---------------------------------------------------------------------------

def test_ic21b_proximal_seed_rides_the_reporting_offset():
    # duckdb-0099: the merge's composed range was [19,19]; gcc's
    # operator=/not-declared errors landed at 22-23 — dropped by the
    # exact-bounds law, the seed came back empty, the exhausted merge's
    # model round never ran. A site within the tolerance rides the seed
    # UNLESS another unit's strict range owns it.
    from capybase.cross_unit import _repair_seed_subset

    class _F:
        def __init__(self, line, msg=None):
            self.message = msg or f"x.cpp:{line}:17: error: 'result' was not declared"
            self.detail = {"line": line}

    # exact in-range rides as before
    seed, st = _repair_seed_subset([_F(19)], (19, 19))
    assert len(seed) == 1 and st["proximal"] == 0
    # 3 lines past the range (0099's shape): rides, counted proximal
    seed, st = _repair_seed_subset([_F(22)], (19, 19))
    assert len(seed) == 1 and st["proximal"] == 1 and st["dropped"] == 0
    # beyond the tolerance: dropped as before
    seed, st = _repair_seed_subset([_F(30)], (19, 19))
    assert seed == [] and st["dropped"] == 1
    # another unit's strict range owns the tolerant site: not ours
    seed, st = _repair_seed_subset([_F(22)], (19, 19), other_ranges=[(21, 24)])
    assert seed == [] and st["dropped"] == 1
    # a site before the range rides the same law
    seed, st = _repair_seed_subset([_F(15)], (19, 19))
    assert len(seed) == 1 and st["proximal"] == 1


def test_ic21b_the_flag_is_set_where_a_call_is_attempted():
    # the third replay's model leg ran FIVE CEGIS rounds (all rejected)
    # while the flag stayed False — truth is not acceptance. RR43-44
    # (RF-902) narrowed it further: not ENTRY either — the two decline
    # gates (repair_seed_declined / repair_draw_declined) return with
    # ZERO model calls, and an entry-time flag there suppressed the
    # coherence reopen's round-2 model slot and broke the tiered loop
    # early on a file the model never saw. The flag sets only past
    # BOTH decline gates, where a call is actually attempted.
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._whole_file_repair)
    i = src.index("self._wf_model_resolved.add(path)")
    j = src.index('"repair_draw_declined"')
    k = src.index("self._phase2_model_used = True")
    assert i < j < k, "the flag must set AFTER the decline gates"
    # no entry-time assignment remains between the wf_model_resolved
    # seat and the first decline gate (the enter-decline class stays
    # False — the slot stays available)
    assert "self._phase2_model_used = True" not in src[i:j]
    # the flag precedes both call routes: the region round and the
    # direct re-resolve
    assert k < src.index("self._whole_file_region_round(")
    assert k < src.index("outcome = self._resolve_unit(")
    # and the caller refreshes its local from the mirror after each
    # repair call, so the grant never buys a round for a model that
    # just escalated
    msrc = inspect.getsource(Orchestrator)
    j1 = msrc.index("_model_turn_granted = False")
    j2 = msrc.index("_model_turn_granted = False", j1 + 10)
    refresh = msrc[j2:j2 + 400]
    assert 'getattr(self, "_phase2_model_used", False)' in refresh


# ---------------------------------------------------------------------------
# IC16 — the full oracle screen beyond compile_commands
# ---------------------------------------------------------------------------

def test_ic16_full_oracle_routes_to_the_runs_probe(monkeypatch, tmp_path):
    # the screen's materialization already PREPARED the tree, so the
    # full check reuses the run's own oracle probe verbatim
    import importlib
    vs = _load("_r46_selval", "scripts/validate_selection.py")
    lerw = sys.modules["live_eval_realworld"]
    called = {}

    def _fake_oracle_builds(repo, case, crate):
        called["case"] = case.id
        return True

    monkeypatch.setattr(lerw, "_oracle_builds", _fake_oracle_builds)
    monkeypatch.setattr(lerw, "_crate_source_for", lambda c: None)

    class _C:
        id = "sqlite-history-0067"
    out = vs.oracle_builds_full(tmp_path, _C())
    assert out == ("ok", "oracle builds at the stop (full probe)")
    assert called["case"] == "sqlite-history-0067"
    # the False and None legs keep the cheap check's honesty contract
    monkeypatch.setattr(
        lerw, "_oracle_builds", lambda *a: False)
    assert vs.oracle_builds_full(tmp_path, _C())[0] == "oracle_unbuildable"
    monkeypatch.setattr(
        lerw, "_oracle_builds", lambda *a: None)
    assert vs.oracle_builds_full(tmp_path, _C())[0] is None
    monkeypatch.setattr(
        lerw, "_oracle_builds", lambda *a: 1 / 0)
    assert vs.oracle_builds_full(tmp_path, _C()) == (
        None, "probe error: ZeroDivisionError")


def test_ic16_probe_falls_back_only_on_inconclusive_c_family(monkeypatch):
    vs = _load("_r46_selval2", "scripts/validate_selection.py")
    full = {"n": 0}

    def _fake_full(repo, case):
        full["n"] += 1
        return ("ok", "oracle builds at the stop (full probe)")

    monkeypatch.setattr(vs, "oracle_builds_full", _fake_full)
    monkeypatch.setattr(
        vs, "oracle_builds_at_stop", lambda repo, case: (None, "no compile_commands entry (inconclusive)"))

    class _C:
        id = "php-history-0037"
        language = "c"

    # the materialization is spied out — probe's own path is the target
    monkeypatch.setattr(
        vs, "_materialize_case", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(vs, "_crate_source_for", lambda c: None)
    v, d = vs.probe(_C(), series=False, oracle_build=True,
                    oracle_build_full=True)
    assert v == "ok" and full["n"] == 1
    # flag off: the cheap inconclusive stands (today's behavior)
    full["n"] = 0
    v, d = vs.probe(_C(), series=False, oracle_build=True)
    assert v == "ok" and full["n"] == 0
    # non-C stops never pay the full probe
    _C.language = "python"
    v, d = vs.probe(_C(), series=False, oracle_build=True,
                    oracle_build_full=True)
    assert v == "ok" and full["n"] == 0


# ---------------------------------------------------------------------------
# IC22 — parameter coherence (duckdb-0121's dropped uint32_t &alloc_size)
# ---------------------------------------------------------------------------

# The 0121 shape verbatim: current's Update signature declares the
# parameter; replayed's refactor dropped it; the body's uses live in
# context past the block; the model's merge dropped it too and PASSED
# unit validation.
_IC22_CURRENT = "\n".join((
    "static Value pack(Value *self, const Value &input,",
    "                  unsigned long &budget) {",
))
_IC22_REPLAYED = "\n".join((
    "static string_t *Update(string_t *mode, const string_t &key, idx_t &len) {",
))
_IC22_MERGED = _IC22_REPLAYED  # the model's drop
_IC22_MSG = ("../../mode.cpp:173:25: error: 'alloc_size' was not declared "
             "in this scope")


def _ic22_accepted():
    from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
    unit = ConflictUnit(
        session_id="s", step_index=0, path="mode.cpp",
        unit_id="mode.cpp:1:0", language="cpp",
        base=ConflictSide(label="BASE", text="static string_t *Update(string_t *mode, const string_t &key, idx_t &len) {"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_IC22_CURRENT),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_IC22_REPLAYED),
        original_worktree_text="x\n", marker_span=(0, 1), structural_metadata={})
    cand = CandidateResolution(
        candidate_id="mode.cpp:1:0:m", unit_id=unit.unit_id,
        model_name="m", resolved_text=_IC22_MERGED, prompt_version="p",
        provenance="plain_llm")
    return [(unit, cand)]


def test_ic22_the_0121_shape_restores_the_declaring_side():
    # HEAD had no such repair: the rung family ends at symbol_inject
    # (which cannot inject a parameter) and the whole-file swaps
    from capybase.deterministic_rungs import _try_parameter_coherence_repair

    class _F:
        message = _IC22_MSG

    det = _try_parameter_coherence_repair([_F()], "x\n", _ic22_accepted(), 0)
    assert det is not None
    unit, cand = det[0]
    assert cand.resolved_text == _IC22_CURRENT
    assert cand.candidate_id.endswith(":paramsig-current")
    assert cand.provenance == "deterministic_parameter_coherence"


def test_ic22_controls_decline_the_wrong_shapes():
    from capybase.deterministic_rungs import _try_parameter_coherence_repair

    class _F:
        def __init__(self, m):
            self.message = m

    # not the not-declared class
    assert _try_parameter_coherence_repair(
        [_F("mode.cpp:9:1: error: expected ';'")], "x\n",
        _ic22_accepted(), 0) is None
    # symbol declared in BOTH sides' signatures — ambiguous, not ours
    both = _ic22_accepted()
    u, c = both[0]
    both[0] = (u.model_copy(update={
        "replayed": u.replayed.model_copy(
            update={"text": _IC22_CURRENT})}), c)
    assert _try_parameter_coherence_repair(
        [_F(_IC22_MSG)], "x\n", both, 0) is None
    # symbol in NEITHER side — symbol_inject's class, not ours
    neither = _ic22_accepted()
    u, c = neither[0]
    neither[0] = (u.model_copy(update={
        "current": u.current.model_copy(update={"text": _IC22_REPLAYED})}), c)
    assert _try_parameter_coherence_repair(
        [_F(_IC22_MSG)], "x\n", neither, 0) is None
    # a bare call-site mention is not a declaration: `foo(alloc_size)`
    # with no Type before it must not trip the rung
    callsite = _ic22_accepted()
    u, c = callsite[0]
    callsite[0] = (u.model_copy(update={
        "current": u.current.model_copy(update={
            "text": "result = Update(mode, alloc_size, key, len);"})}), c)
    assert _try_parameter_coherence_repair(
        [_F(_IC22_MSG)], "x\n", callsite, 0) is None


def test_ic22_the_beam_runs_the_rung_before_blockdedup():
    import ast as _ast
    import inspect as _inspect
    from capybase.orchestrator import Orchestrator
    src = _inspect.getsource(Orchestrator)
    tree = _ast.parse(src)
    calls = {name: [n.lineno for n in _ast.walk(tree)
                    if isinstance(n, _ast.Call)
                    and getattr(n.func, "id", "") == name]
             for name in ("_try_parameter_coherence_repair",
                          "_try_identical_block_dedup")}
    assert calls["_try_parameter_coherence_repair"], \
        "the repair beam must call the paramsig rung"
    assert all(p < b
               for p in calls["_try_parameter_coherence_repair"]
               for b in calls["_try_identical_block_dedup"]), \
        "paramsig must run BEFORE blockdedup"


def test_ic22_the_member_twin_and_the_unattributed_fault():
    # the replay exposed BOTH residual defects: the rung returned None
    # on fault_idx=-1 (attribution failed; the declaring unit sat one
    # index away), and the SECOND coherence error ('Matches' is not a
    # member of ...) was outside the not-declared class
    from capybase.deterministic_rungs import _try_parameter_coherence_repair

    class _F:
        def __init__(self, m):
            self.message = m

    acc = _ic22_accepted()
    # fault_idx -1 (failed attribution) must NOT stop the rung
    det = _try_parameter_coherence_repair(
        [_F(_IC22_MSG)], "x\n", acc, -1)
    assert det is not None and det[0][1].resolved_text == _IC22_CURRENT
    # the member twin: 'X' is not a member of 'Y' where a side's slice
    # DEFINES X as a member
    member = _ic22_accepted()
    u, c = member[0]
    member[0] = (u.model_copy(update={
        "current": u.current.model_copy(update={
            "text": "static bool Matches(const Cell &a, const Cell &b) {\n"
                    "\treturn a.id == b.id;\n}"})}), c)
    det = _try_parameter_coherence_repair(
        [_F("codec.cpp:298:59: error: \u2018Matches\u2019 is not a member of "
            "\u2018demo::{anonymous}::CodecOps\u2019")],
        "x\n", member, 0)
    assert det is not None
    assert "Matches" in det[0][1].resolved_text
