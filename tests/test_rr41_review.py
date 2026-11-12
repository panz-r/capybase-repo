"""Round 41 REVIEW-PASS pins (over a1f31f05..16f6f95f — my own audit
plus three read-only reviewers: escaper adversarial, src batches,
scripts tier). Each pin is RED at HEAD 16f6f95f (stash-verified) and
green after."""

from __future__ import annotations

import json
import subprocess
import sys
from types import SimpleNamespace as NS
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
# The escaper's review findings
# ---------------------------------------------------------------------------

def test_escaper_tail_fragment_never_loses_to_the_swallow():
    """The reviewer's F1: the -tails tiebreak assumed tails are minted
    only by fake readings — a LEGITIMATE code fragment ending
    mid-string whose string holds a closing bracket (`send("}`) reads
    as a tail, the true reading drew (keys, -1) against the swallow's
    (keys, 0), and the swallow won SILENTLY where the parent commit
    parsed the truth. A tail now pairs only with a preceding value
    that reads as its HEAD (odd quotes AND an unclosed opener of the
    tail's over-closed type)."""
    from capybase.adapters.parsers import parse_resolution_json
    data, _ = parse_resolution_json(
        '{"search": "d = {"a": "x", "reason": "y"}", '
        '"replace": "send("}"}')
    assert data == {"search": 'd = {"a": "x", "reason": "y"}',
                    "replace": 'send("}'}, data


def test_escaper_genuine_multi_object_shapes_survive():
    """The reviewer's F2/F3/F4: the fold's three verifier rules (a
    punctuation-led gap, an opener sharing its line with code, a
    net-positive gap) over-fired on GENUINE multi-object responses the
    pre-fold code parsed — a comma-joined pair, a same-line `} {`, a
    bracketed-prose preamble each LOST the answer object behind a
    benign 'prose-wrapped' label. The minted-object shapes those rules
    aimed at are carried by the search's structure tracking and the
    split-pair penalty; the verifier keeps only the
    never-decoded-container nesting rule (JSON-token gaps)."""
    from capybase.adapters.parsers import parse_resolution_json
    want = {"search": 'f("a", "b'}
    for raw in (
            '{"a": 1},\n{"search": "f("a", "b"}',
            '{"a": 1} {"search": "f("a", "b"}',
            'The mapping { old -> new\n{"search": "f("a", "b"}'):
        data, _ = parse_resolution_json(raw)
        assert data == want, (raw[:30], data)
    # the fake-key and minted-fragment classes stay fixed (controls)
    data, _ = parse_resolution_json(
        '{"code": "d = {"a": "x", "explanation": "y"}", "e": 1}')
    assert data == {"code": 'd = {"a": "x", "explanation": "y"}',
                    "e": 1}
    body = 'd0 = {"a": "x", "reason": "y0", "n": 1}; ' \
           'd1 = {"a": "x", "reason": "y1", "n": 1};'
    data, _ = parse_resolution_json(
        '{"resolved_text": "' + body + '", "e": 1}')
    assert data == {"resolved_text": body, "e": 1}


def test_escaper_chain_starvation_and_perf_budget_capped():
    """The reviewer's F6/F5: a fake-key CHAIN followed by a NON-CODE
    trailing field starved the flat 128-leaf budget inside the fake
    subtree (k>=100 silently returned the truncated split); the fix
    scales the budget with the field count — but UNCAPPED it let the
    all-bare array's DFS wander 16k leaves (77s at 2000 entries). The
    cap holds both: the k=100 chain parses, the 2000-entry array stays
    fast, and the >50K-char glue walks are untracked past 4K (the
    quadratic cliff)."""
    import time
    from capybase.adapters.parsers import parse_resolution_json
    shape = 'd%d = {"a": "x", "reason": "y%d", "n": 1};'
    body = " ".join(shape % (i, i) for i in range(100))
    data, _ = parse_resolution_json(
        '{"resolved_text": "' + body + '", "e": 1}')
    assert data.get("resolved_text") == body
    items = ['{"search": "a%d", "replace": "printf("}", x)"}' % i
             for i in range(2000)]
    raw = '{"changes": [' + ", ".join(items) + '], "explanation": "b"}'
    t0 = time.perf_counter()
    data, _ = parse_resolution_json(raw)
    dt = time.perf_counter() - t0
    assert len(data["changes"]) == 2000 and dt < 5.0, dt


# ---------------------------------------------------------------------------
# The families tier's review findings
# ---------------------------------------------------------------------------

def test_fstring_interpolation_is_live_code_for_the_appliers():
    """The src reviewer: _code_mask blanked f-string interpolations
    whole — a rename's applier SKIPPED the interpolation site and
    shipped a PARTIAL rewrite with the stale symbol alive in executing
    code (`f"got {fetch_data(url)} rows"`), at every production seat.
    The interpolation rides verbatim now (the validator path's own
    law); a docstring mention still never matches."""
    from capybase.families import apply_family, mine_families
    from capybase.repair_graph import CandidateEdit
    fam = mine_families([CandidateEdit(
        id="e", file="a.py", span=(1, 1), before="fetch_data(url)",
        after="load_data(url)", provenance="resolver")])[0][0]
    text = ('a = fetch_data(url)\n'
            'msg = f"got {fetch_data(url)} rows"\n')
    new_text, changed, why = apply_family(text, fam, "python")
    assert new_text == ('a = load_data(url)\n'
                        'msg = f"got {load_data(url)} rows"\n'), \
        (new_text, why)
    assert changed == (1, 2)
    prose = '"""call fetch_data(url) first"""\nx = fetch_data(url)\n'
    nt2, ch2, _ = apply_family(prose, fam, "python")
    assert nt2 == '"""call fetch_data(url) first"""\n' \
                  'x = load_data(url)\n' and ch2 == (2,)


def test_import_update_branch_speaks_the_one_grid():
    """My own audit: RR41-08's one-grid law was landed on the shape
    branch while the IMPORT_UPDATE branch of the SAME function kept
    splitlines(keepends=True) — a form feed reported the import line
    one off. The branch rides split("\\n") now with the RR37-59 EOL
    law preserved byte-for-byte (mid-list the join supplies the \\n;
    an unterminated last line still gains its ending; a CRLF injection
    keeps the file's convention)."""
    from capybase.families import IMPORT_UPDATE, \
        TransformationFamily, apply_family
    fam = TransformationFamily(
        kind=IMPORT_UPDATE, old="import old", new="import new",
        symbol="new", evidence=(), exemplars=(("import old",
                                               "import new"),),
        source_files=("a.py",), sightings=1)
    nt, ch, _ = apply_family(
        "x = 1\nb\x0c\nimport old\nafter = 2\n", fam, "python")
    assert nt == "x = 1\nb\x0c\nimport new\nafter = 2\n" and ch == (3,)
    nt2, ch2, _ = apply_family("import old\r\nz = 1\r\n", fam,
                               "python")
    assert nt2 == "import new\r\nz = 1\r\n" and ch2 == (1,)
    nt3, ch3, _ = apply_family("a = 1\r\nb = 2\r\n", fam, "python")
    assert nt3 == "import new\r\na = 1\r\nb = 2\r\n" and ch3 == (1,)
    nt4, ch4, _ = apply_family("x = 1\nimport old", fam, "python")
    assert nt4 == "x = 1\nimport new\n" and ch4 == (2,)


# ---------------------------------------------------------------------------
# The jury resolver's review finding
# ---------------------------------------------------------------------------

def test_resolver_anchors_ctor_initializer_lists_and_kandr():
    """The src reviewer: the Allman lookahead inspected only the NEXT
    non-blank line — a ctor initializer list (`Task(int id)\\n    :
    id_(id)\\n    {`), a K&R parameter block, a `noexcept` on its own
    line each starved the packet of SIG and CODE evidence entirely (a
    bigger loss than the wrong-region disease the resolver fixes).
    The lookahead walks forward through lines that can neither open a
    body nor end the statement, bounded."""
    import capybase.adapters.abstract_parser  # break the import cycle
    from capybase.jury_evidence import _resolve_definition_line
    code = ("class Task {\npublic:\n    Task(int id)\n"
            "        : id_(id), name_(\"task\")\n    {\n"
            "        start(id);\n    }\n};\n"
            "void caller(void) { Task t(1); }\n")
    assert _resolve_definition_line(code, "Task", "cpp") == 2
    kr = "int kr(a, b)\nint a; int b;\n{\n    return a + b;\n}\n"
    assert _resolve_definition_line(kr, "kr", "c") == 0
    nz = "void f(int v)\nnoexcept\n{\n    return;\n}\n"
    assert _resolve_definition_line(nz, "f", "cpp") == 0
    # the refusals hold: declarations and control anchors stay out
    assert _resolve_definition_line(
        "int d(void);\nint x = d(a);\n", "d", "c") is None
    assert _resolve_definition_line(
        "void run(void) {\n    if (twice(x)) {\n        y();\n"
        "    }\n}\n", "twice", "c") is None


# ---------------------------------------------------------------------------
# The skeleton recursion's review finding
# ---------------------------------------------------------------------------

def test_nested_member_with_braces_is_not_a_nested_definition():
    """The src reviewer: a paren-free, `=`-free, class-keyword-led
    member buffer was assumed to be a nested DEFINITION — `struct
    timeval tv {};` (an elaborated-type-specifier MEMBER with a {}
    initializer) minted a phantom `W3::timeval` for a type never
    defined at that scope. Exactly one plain ident may follow the
    keyword in the pre-colon prefix (attribute spans skipped — their
    idents leaked into the NAME too); base-clause and typedef nestings
    keep their names."""
    from capybase.adapters.cpp_skeleton import extract_skeleton
    assert extract_skeleton(
        "class W3 { public: struct timeval tv {}; "
        "void tick(void); };").structs == ["W3"]
    assert extract_skeleton(
        "class Outer { class Inner { public: void inner_method(int q); };"
        " void outer_method(int w); };").structs == \
        ["Outer", "Outer::Inner"]
    assert extract_skeleton(
        "class H { class [[deprecated]] Old { void m(); }; };"
    ).structs == ["H", "H::Old"]
    assert extract_skeleton(
        "class H { class B : public Base { void m(); }; };"
    ).structs == ["H", "H::B"]


# ---------------------------------------------------------------------------
# The misc set's review findings
# ---------------------------------------------------------------------------

def test_safe_int_never_crashes_on_infinity():
    """The src reviewer: int(inf) raises OverflowError — outside the
    wall's caught tuple — and a torn journal's bare Infinity (json
    accepts it) crashed the whole census sweep at the seat whose
    docstring claims 'never crashes'."""
    from capybase.repair_census import _safe_int, census
    assert _safe_int(float("inf")) == 0
    assert _safe_int(float("nan")) == 0
    import tempfile
    d = Path(tempfile.mkdtemp())
    (d / "journal.jsonl").write_text(
        '{"event_type": "repair_clusters", "session_id": "s", '
        '"payload": {"roots": 4, "edits": Infinity}}\n')
    out = census([d])          # pre-fix: OverflowError out of the sweep
    assert out["funnel"]["repair_clusters"]["roots"] == 4


def test_preflight_refuses_an_unmeasurable_disk_probe(monkeypatch):
    """The scripts reviewer (a broken promise): the first form assigned
    the UNMEASURABLE message and fell through — no print, no False;
    the probe sailed the batch exactly like the old inf, against the
    commit's own claim. The refusal fires now (overridable only by
    --allow-low-disk, like the low-disk refusal). Only the df leg is
    stubbed — the endpoint probe stays live and would pass, so a True
    at the old code is the fail-open itself, not collateral."""
    B = _load("rsb_rev41", "scripts/run_scenario_batch.py")
    B.cleanup_orphan_worktrees = lambda: 0
    import subprocess as sp
    real_run = sp.run

    def _df_only(*a, **k):
        if a and "df" in (a[0] or []):
            return sp.CompletedProcess(["df"], 1, stdout="")
        return real_run(*a, **k)

    monkeypatch.setattr(sp, "run", _df_only)
    # the endpoint leg resolves a provider we do not have — stub it to
    # SUCCESS so a green preflight at the old code means the DISK gate
    # let it through (the exact fail-open), and capybase.config /
    # llm_openai imports stay untouched
    class _Ok:
        def complete(self, *a, **k):
            return type("R", (), {"text": "ok"})()
    import capybase.provider_config as pc
    monkeypatch.setattr(
        pc, "resolve_provider", lambda name: NS())
    monkeypatch.setattr(
        pc, "apply_to_config", lambda cfg, r: (cfg, {}, None))
    import capybase.adapters.llm_openai as lo
    monkeypatch.setattr(lo, "OpenAICompatibleClient", _Ok)
    import contextlib as _cx
    import io as _io
    buf = _io.StringIO()
    with _cx.redirect_stdout(buf):
        rc = B.preflight("stub", ["smoke"], allow_low_disk=False)
    # the DISCRIMINATING assert: the named refusal is PRINTED (the
    # committed form assigned the message and fell through — no
    # print; a later-stage False is not the disk gate)
    assert "UNMEASURABLE" in buf.getvalue(), buf.getvalue()[-200:]
    assert rc is False


def test_lora_nan_and_out_of_domain_risk_scores_are_excluded(tmp_path):
    """The scripts reviewer: float('nan') sailed every comparison (nan
    < min_confidence is False) and exported a NaN-confidence row; a
    negative risk_score minted confidence 1.2 past the gate. The
    field's own documented domain (0..1) walls both."""
    repo = tmp_path / "repo"
    sess = repo / ".rebase-agent" / "sessions" / "s1"
    (sess / "prompts").mkdir(parents=True)
    (sess / "responses").mkdir(parents=True)
    (sess / "prompts" / "u1.attempt0.txt").write_text("P1")
    (sess / "responses" / "u1.attempt1.txt").write_text('{"r": 1}')
    store = tmp_path / "store.jsonl"
    store.write_text("".join(json.dumps(r) + "\n" for r in [
        {"outcome": "accepted", "risk_score": 0.5,
         "session_id": "s1", "unit_id": "u1", "example": {}},
        {"outcome": "accepted", "risk_score": float("nan"),
         "session_id": "s1", "unit_id": "u1", "example": {}},
        {"outcome": "accepted", "risk_score": -0.2,
         "session_id": "s1", "unit_id": "u1", "example": {}},
    ]))
    out = tmp_path / "out.jsonl"
    r = subprocess.run(
        [sys.executable, str(REPO / "scripts/export-lora-dataset.py"),
         "--repo", str(repo), "--store", str(store),
         "--out", str(out)],
        capture_output=True, text=True)
    assert r.returncode == 0
    lines = [json.loads(l) for l in
             out.read_text().splitlines() if l.strip()]
    assert len(lines) == 1, len(lines)      # only the honest 0.5 row


def test_diff3_oversized_skip_is_named_not_conflated():
    """The scripts reviewer: the oversized-base skip (>50K chars,
    diff3 never ran) counted under the same 'diff3-failed' census
    label as genuine errors. The skip names itself."""
    S = _load("ssc_rev41", "scripts/structural_sweep_cpp.py")
    case = {"id": "big", "marker_original":
            "<<<<<<<\na\n=======\nb\n>>>>>>>\n",
            "conflict_path": "x.cpp", "base": "z" * 60_000,
            "current": "a\n", "replayed": "b\n"}
    why: list[str] = []
    units = S._build_units(case, use_diff3=True, fail_reason=why)
    assert units == []
    assert why == ["base oversized (diff3 skipped)"], why


def test_rf868_residue_gone_and_all_unwired_sweep_exits_nonzero():
    """The scripts reviewer's residue list: the excision left the dead
    imports INSIDE run_scenario, the module-level shutil, the
    _flights_copied flag, the _lang_of_path helper, and a module
    docstring still narrating 'Orchestrator.run() resolves the
    conflict' — RF-868's own standard, partially met. And an
    all-HARNESS_UNWIRED sweep exited 0 (RR41-20's own critique,
    applied to this tier): nothing measured read as a clean run."""
    src = (REPO / "scripts/live_eval_scenarios.py").read_text()
    for dead in ("from capybase.config import Config",
                 "from capybase.resolution_engine import "
                 "ResolutionEngine",
                 "contains_markers",
                 # RR46-65 SUPERSEDES the shutil entry: the twin-parity
                 # cleanup (rmtree on the clone-None path) legitimately
                 # uses `import shutil as _sh` INSIDE the finally — the
                 # old law pinned the deleted orchestrator stage's
                 # module-level residue; the new inline use is the fix
                 "_flights_copied",
                 "def _lang_of_path"):
        assert dead not in src, dead
    assert "HARNESS_UNWIRED" in src.split('"""')[1]  # the docstring
    # RR42-24: the exit fold is pinned BEHAVIORALLY below
    # (test_rr42_24_all_unwired_sweep_exits_nonzero) — the old
    # `"nothing" in src and "return 1" in src` substrings were green
    # pre-fix (both appeared before the fold existed)
    # the fourth intake cap (RF-867's sweep missed one in the very
    # file it declared clean)
    fsrc = (REPO / "scripts/attribution_funnel.py").read_text()
    assert "[:5]" not in fsrc and "[:6]" not in fsrc


def test_rr42_24_all_unwired_sweep_exits_nonzero(tmp_path, monkeypatch):
    """RR42-24: the RR41-20 exit fold DRIVEN — main() with stubbed
    scenario rows (no git, no network, no provider): an all-UNWIRED sweep
    measured nothing and must exit 1; one measured row exits 0 with the
    unwired rows noted. The old substring asserts could not discriminate
    a conditioned-out fold."""
    import types
    S = _load("les_rr42_24", "scripts/live_eval_scenarios.py")
    fake_L = types.ModuleType("live_eval_realworld")
    fake_L.resolve_provider = lambda **kw: object()
    fake_L._config_for = lambda case: NS(model=NS())
    monkeypatch.setitem(sys.modules, "live_eval_realworld", fake_L)
    import capybase.adapters.llm_openai as llm
    monkeypatch.setattr(llm, "OpenAICompatibleClient", lambda model: object())
    scs = [{"id": f"sc-{i}", "dataset": "d", "conflict_steps": []}
           for i in range(2)]
    monkeypatch.setattr(S, "select_scenarios", lambda *a, **k: scs)
    out = tmp_path / "out.json"

    def _run(rows):
        it = iter(rows)
        monkeypatch.setattr(S, "run_scenario",
                            lambda sc, client, **kw: dict(next(it), id=sc["id"]))
        monkeypatch.setattr(sys, "argv", ["les", "--dataset", "d",
                                          "--out", str(out)])
        return S.main()

    unwired = {"verdict": "ESCALATE", "terminal_reason": "HARNESS_UNWIRED"}
    assert _run([unwired, unwired]) == 1
    measured = {"verdict": "PASS", "terminal_reason": ""}
    assert _run([unwired, measured]) == 0
    assert len(json.loads(out.read_text())) == 2
