"""Sprint-20 S20.6 — micro-CEGIS at the compiler-authority gate.

protobuf-0065 class: the buffer sits within ~0.4% of the oracle and the
pre_continue build fails with errors positively attributed to a merged
file (P4's escalation shape). Before the honest stop, one bounded repair
round: deterministic duplicate deletion for 'redefinition of X' (the
base-verbatim copy a parent side deleted) and a tiny LLM SEARCH/REPLACE
micro-patch for missing-symbol errors — each re-gated by the same
command; no progress escalates exactly as before.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from capybase.orchestrator import (
    Orchestrator,
    _micro_delete_base_verbatim_duplicate,
    _micro_extract_brace_block,
    _micro_symbol_decls,
)


# ---------------------------------------------------------------------------
# Deterministic core (pure functions)
# ---------------------------------------------------------------------------

_DUP_BUF = """int helper(int x) { return x + 1; }

int ok_thing(void) { return 2; }

int helper(int x) { return x + 1; }
"""

_BASE = _DUP_BUF  # base carries one helper... (both copies identical here)


def test_extract_brace_block_finds_span():
    lines = ["int a;", "", "int helper(int x) {", "  return x;", "}", "int b;"]
    span = _micro_extract_brace_block(lines, 3)  # error line at the signature
    assert span == (2, 4)


def test_extract_brace_block_multiline_header():
    lines = ["int helper(int x,", "         int y) {", "  return x + y;", "}"]
    span = _micro_extract_brace_block(lines, 2)
    assert span == (0, 3)  # header continuation included


def test_duplicate_delete_removes_parent_deleted_copy():
    # buffer has TWO identical helper blocks; base had ONE; replayed
    # deleted its copy, current kept it → the merge resurrected one.
    base = "int helper(int x) { return x + 1; }\nint ok_thing(void) { return 2; }\n"
    cur = "int helper(int x) { return x + 1; }\nint ok_thing(void) { return 2; }\n"
    rep = "int ok_thing(void) { return 2; }\n"  # replayed DELETED helper
    out = _micro_delete_base_verbatim_duplicate(
        _DUP_BUF, "helper", 5, base, cur, rep)
    assert out is not None
    new_buffer, provenance = out
    assert "replayed_deleted_base_copy" in provenance
    assert new_buffer.count("int helper(") == 1  # exactly one copy remains


def test_duplicate_delete_repairs_a_crlf_file_as_it_does_an_lf_one():
    """The same duplicate, byte for byte, in the file's own line ending.
    A candidate block was rebuilt from its lines with a bare newline
    between them, so on a CRLF file a multi-line block never matched the
    CRLF base: the base-verbatim test failed on both copies and the stage
    declined, and the step then spent the symbol-injection and the model
    stages on a repair this rung could have made."""
    body = ("int helper(int x) {\n    return x + 1;\n}\n\n"
            "int ok_thing(void) {\n    return 2;\n}\n\n"
            "int helper(int x) {\n    return x + 1;\n}\n")
    for eol in ("\n", "\r\n"):
        buf = body.replace("\n", eol)
        base = ("int helper(int x) {\n    return x + 1;\n}\n\n"
                "int ok_thing(void) {\n    return 2;\n}\n").replace("\n", eol)
        rep = "int ok_thing(void) {\n    return 2;\n}\n".replace("\n", eol)
        out = _micro_delete_base_verbatim_duplicate(
            buf, "helper", 9, base, base, rep)     # replayed DELETED helper
        assert out is not None, repr(eol)
        new_buffer, provenance = out
        assert "replayed_deleted_base_copy" in provenance, repr(eol)
        assert new_buffer.count("int helper(") == 1, repr(eol)
        # the file keeps its convention
        assert new_buffer.count(eol) == new_buffer.count("\n"), repr(eol)


def test_duplicate_delete_declines_when_both_parents_kept():
    # Both sides kept helper: the duplicate is splice noise, but deleting
    # a copy neither parent removed is a guess — decline.
    out = _micro_delete_base_verbatim_duplicate(
        _DUP_BUF, "helper", 5, _BASE, _DUP_BUF, _DUP_BUF)
    assert out is None


def test_duplicate_delete_declines_when_not_base_verbatim():
    buf = _DUP_BUF.replace("x + 1", "x + 2", 1)  # one copy modified
    base = "int helper(int x) { return x + 1; }\n"
    out = _micro_delete_base_verbatim_duplicate(
        buf, "helper", 5, base, buf, "int ok_thing(void) { return 2; }\n")
    # the modified copy is not base-verbatim; the verbatim one qualifies
    # only if a parent deleted it — here replayed deleted helper entirely:
    # verbatim copy IS absent from replayed → deletes the verbatim copy.
    # RR45-07 (RF-887, the sibling's discrimination standard): count==1
    # alone cannot distinguish WHICH copy was deleted — a change-losing
    # regression (the MODIFIED copy deleted, the verbatim one kept)
    # also counts one. The MODIFIED copy must SURVIVE (the sibling
    # seat's "the NEW definition must survive") and the base-verbatim
    # body must be GONE.
    assert out is not None and out[0].count("int helper(") == 1
    assert "x + 2" in out[0], "the MODIFIED copy must survive"
    assert "x + 1;" not in out[0], "the base-verbatim copy must be gone"


def test_symbol_decls_collects_declaration_lines():
    decls = _micro_symbol_decls(
        "tokenizer_", "void f();\n  Tokenizer tokenizer_;\n// tokenizer_ gone\n",
        "tokenizer_ = tok;\n")
    assert "Tokenizer tokenizer_;" in decls
    assert not any("//" in d for d in decls)


# ---------------------------------------------------------------------------
# Wiring — the rung on a fake orchestrator
# ---------------------------------------------------------------------------


class _RecJournal:
    def __init__(self):
        self.events = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))


class _FakeEngine:
    def __init__(self, payload: str):
        self._payload = payload
        self.config = SimpleNamespace(max_tokens=1024)

    def raw_complete(self, prompt, json_mode=True, max_tokens=1024):
        return SimpleNamespace(text=self._payload)


class _FakeGit:
    def __init__(self, repo: Path, stages: dict[int, str]):
        self.repo = str(repo)
        self._stages = stages
        self.staged: list[str] = []

    def read_stage_blob(self, path: str, stage: int) -> bytes:
        return self._stages[stage].encode()

    def stage_paths(self, paths):
        self.staged.extend(paths)

    def write_worktree_file(self, path: str, data: bytes) -> None:
        # the backend's atomic write; the stand-in answers a plain write
        (Path(self.repo) / path).write_bytes(data)


def _micro_orch(tmp_path, *, engine=None, flag=True, gate_results=None):
    orch = object.__new__(Orchestrator)
    orch.resolution_engine = engine
    orch.journal = _RecJournal()
    orch.step = 1
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "text_format.cc").write_text(
        "void f() { tokenizer_.Next(); }\n")
    orch.git = _FakeGit(repo, {
        1: "void f() { tokenizer_.Next(); }\n",   # base
        2: "void f() { tokenizer_.Next(); }\n",   # current
        3: ("Tokenizer tokenizer_;\nvoid f() { tokenizer_.Next(); }\n"),  # rep added
    })
    orch.verification = None
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_micro_cegis=flag))
    written = {}
    orch._write_worktree_only = (
        lambda path, buffer, accepted=None: written.__setitem__(path, buffer))
    staged: list[str] = []
    orch.git.stage_paths = staged.extend
    gate_iter = iter(gate_results or [])
    orch._run_tests = lambda label, result: next(gate_iter, False)
    result = SimpleNamespace(
        units_by_path={"src/text_format.cc": []})
    return orch, result, written, staged


_ERR = ("/r/src/text_format.cc:1:12: error: 'tokenizer_' does not name a type")


def test_micro_cegis_missing_symbol_patch_repairs_and_re_gates(tmp_path):
    payload = ('{"edits": [{"search": "void f() { tokenizer_.Next(); }", '
               '"replace": "Tokenizer tokenizer_;\\nvoid f() { tokenizer_.Next(); }"}]}')
    orch, result, written, staged = _micro_orch(
        tmp_path, engine=_FakeEngine(payload), gate_results=[True])
    orch._last_attributed_merge_errors = [_ERR]
    orch._last_gate_cmd = "make -j4"
    assert orch._try_micro_cegis(result) is True
    assert "Tokenizer tokenizer_;" in written["src/text_format.cc"]
    kinds = [e for e in orch.journal.events if e[0] == "micro_cegis_patch"]
    # C1 (s22): the deterministic symbol-inject stage runs BEFORE the model
    # micro-patch and wins here (same decl, no model call); the model patch
    # remains the fallback when no side carries the declaration.
    assert kinds and kinds[0][1]["kind"] in ("symbol_inject", "missing_symbol")
    if kinds[0][1]["kind"] == "symbol_inject":
        assert kinds[0][1]["decl"] == "Tokenizer tokenizer_;"
    assert any(e[0] == "micro_cegis_succeeded" for e in orch.journal.events)
    # Defect-review pin: the patched path must be STAGED — rebase --continue
    # commits the index, so an unstaged patch would ship the pre-patch splice.
    assert staged == ["src/text_format.cc"]


def test_micro_cegis_declines_when_re_gate_still_fails(tmp_path):
    payload = ('{"edits": [{"search": "void f() { tokenizer_.Next(); }", '
               '"replace": "void f() { tok.Next(); }"}]}')
    orch, result, _, _s = _micro_orch(
        tmp_path, engine=_FakeEngine(payload), gate_results=[False])
    assert _s == []  # no staging on a failed re-gate
    orch._last_attributed_merge_errors = [_ERR]
    assert orch._try_micro_cegis(result) is False
    assert any(e[0] == "micro_cegis_declined" for e in orch.journal.events)



def test_micro_cegis_no_errors_no_op(tmp_path):
    orch, result, _, _ = _micro_orch(tmp_path, gate_results=[])
    orch._last_attributed_merge_errors = []
    assert orch._try_micro_cegis(result) is False


def test_micro_cegis_duplicate_stage_fires_deterministically(tmp_path):
    repo = tmp_path / "r2"
    (repo / "src").mkdir(parents=True)
    dup_buf = ("int helper(int x) { return x + 1; }\n"
               "int ok_thing(void) { return 2; }\n"
               "int helper(int x) { return x + 1; }\n")
    (repo / "src" / "dup.cc").write_text(dup_buf)
    orch = object.__new__(Orchestrator)
    orch.resolution_engine = None
    orch.journal = _RecJournal()
    orch.step = 1
    orch.git = _FakeGit(repo, {
        1: "int helper(int x) { return x + 1; }\nint ok_thing(void) { return 2; }\n",
        2: "int helper(int x) { return x + 1; }\nint ok_thing(void) { return 2; }\n",
        3: "int ok_thing(void) { return 2; }\n",  # replayed deleted helper
    })
    orch.verification = None
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_micro_cegis=True))
    written = {}
    orch._write_worktree_only = (
        lambda path, buffer, accepted=None: written.__setitem__(path, buffer))
    orch._run_tests = lambda label, result: True
    result = SimpleNamespace(units_by_path={"src/dup.cc": []})
    orch._last_attributed_merge_errors = [
        "/r2/src/dup.cc:3:5: error: redefinition of 'helper'"]
    assert orch._try_micro_cegis(result) is True
    assert written["src/dup.cc"].count("int helper(") == 1
    assert orch.git.staged == ["src/dup.cc"]   # the repair is staged to ship
    kinds = [e for e in orch.journal.events if e[0] == "micro_cegis_patch"]
    assert kinds and kinds[0][1]["kind"] == "duplicate_delete"


# ---------------------------------------------------------------------------
# RR-F-04: the entry snapshots — un-shipped stage edits never persist
# ---------------------------------------------------------------------------


def _rollback_orch(tmp_path, *, gate_results):
    """A disk-writing micro-CEGIS fixture: _write_worktree_only WRITES
    (the rollback's restore must be observable on disk); the repo file
    carries the base-verbatim duplicate the redefinition error names,
    and replayed carries the missing symbol's declaration."""
    from pathlib import Path as _P
    orch = object.__new__(Orchestrator)
    orch.resolution_engine = None
    orch.journal = _RecJournal()
    orch.step = 1
    repo = tmp_path / "rr4"
    (repo / "src").mkdir(parents=True)
    _dup_buf = ("int helper(int x) { return x + 1; }\n"
                "int ok_thing(void) { return 2; }\n"
                "int helper(int x) { return x + 1; }\n")
    (repo / "src" / "dup.cc").write_text(_dup_buf)
    orch.git = _FakeGit(repo, {
        1: "int helper(int x) { return x + 1; }\n"
           "int ok_thing(void) { return 2; }\n",
        2: "int helper(int x) { return x + 1; }\n"
           "int ok_thing(void) { return 2; }\n",
        3: "int ok_thing(void) { return 2; }\nTokenizer tokenizer_;\n",
    })
    orch.git.stage_paths = lambda ps: None
    orch.verification = None
    orch.config = SimpleNamespace(
        future=SimpleNamespace(enable_micro_cegis=True))
    orch._write_worktree_only = (
        lambda path, buffer, accepted=None:
        (repo / path).write_text(buffer, encoding="utf-8"))
    gate_iter = iter(gate_results)
    orch._run_tests = lambda label, result: next(gate_iter, False)
    result = SimpleNamespace(units_by_path={"src/dup.cc": []})
    return orch, result, repo, _dup_buf


_DUP_ERR = "/rr4/src/dup.cc:3:5: error: redefinition of 'helper'"
_MISSING_ERR = "/rr4/src/dup.cc:1:1: error: 'tokenizer_' does not name a type"


def test_decline_restores_the_entry_tree_and_resets_the_list(tmp_path):
    """RR-F-04 leg 1: the duplicate stage's edit lands on disk, its
    re-gate FAILS, and the decline hands back the PRE-SEAM tree — the
    failed deletion is undone and _micro_patched_paths is empty (the
    old flow left the corrupted tree for every downstream arm)."""
    orch, result, repo, dup_buf = _rollback_orch(
        tmp_path, gate_results=[False])
    orch._last_attributed_merge_errors = [_DUP_ERR]
    assert orch._try_micro_cegis(result) is False
    assert (repo / "src/dup.cc").read_text(encoding="utf-8") == dup_buf
    assert orch._micro_patched_paths == []
    names = [e[0] for e in orch.journal.events]
    assert "micro_cegis_stage_rollback" in names
    assert names.count("micro_cegis_stage_rollback") == 1  # at decline


def test_a_declined_re_gate_does_not_leave_its_verdict_standing(tmp_path):
    """The seam gate said one thing; the duplicate stage's edit lands, its
    re-gate says another, and the stage rolls back. The tree goes back, and
    so does the verdict on it: the causal ladder that runs next reads the
    delta and the command of the gate that stalled. An inconclusive re-gate
    used to erase the delta there and silence the ladder for a step whose
    seam gate had roots."""
    from capybase.test_execution import gate_stash
    from tests.gate_verdict import gate_said

    orch, result, repo, dup_buf = _rollback_orch(tmp_path, gate_results=[])
    gate_said(orch, _DUP_ERR)
    seam_delta = SimpleNamespace(root_new_diagnostics=["the seam's own root"])
    orch._last_causal_delta = seam_delta
    orch._last_gate_cmd = "make"                 # the gate that stalled
    entry = gate_stash(orch)

    def _run_tests(label, result, **kw):
        gate_said(orch, _MISSING_ERR)         # the re-gate's own words…
        orch._last_causal_delta = None        # …and no delta of its own
        return False
    orch._run_tests = _run_tests
    orch._last_attributed_merge_errors = [_DUP_ERR]
    assert orch._try_micro_cegis(result) is False
    assert (repo / "src/dup.cc").read_text(encoding="utf-8") == dup_buf
    assert gate_stash(orch) == entry
    # by identity, as the causal ladder's own restore hands them back
    assert orch._last_causal_delta is seam_delta
    assert orch._last_gate_cmd == "make"


def test_a_shipped_repair_keeps_its_own_gates_verdict(tmp_path):
    """The stage's re-gate passes and the tree ships: the verdict that
    stands is that gate's, and nothing is put back over it."""
    from tests.gate_verdict import gate_said

    orch, result, repo, _dup_buf = _rollback_orch(tmp_path, gate_results=[])
    gate_said(orch, _DUP_ERR)

    def _run_tests(label, result, **kw):
        orch._last_gate_reason = None
        orch._last_tests_compiler_indictment = False
        orch._last_gate_error_lines = []
        orch._last_causal_delta = "the passing gate's"
        return True
    orch._run_tests = _run_tests
    orch._last_attributed_merge_errors = [_DUP_ERR]
    assert orch._try_micro_cegis(result) is True
    assert orch._last_causal_delta == "the passing gate's"
    assert orch._last_tests_compiler_indictment is False


def test_stages_are_isolated_on_the_pristine_buffer(tmp_path):
    """RR-F-04 leg 1: stage 1's failed edit must not ride into stage
    1b's ship — the rollback hands the symbol-inject stage the ENTRY
    buffer (both duplicate copies intact), and only ITS edit ships."""
    orch, result, repo, _dup_buf = _rollback_orch(
        tmp_path, gate_results=[False, True])
    orch._last_attributed_merge_errors = [_DUP_ERR, _MISSING_ERR]
    assert orch._try_micro_cegis(result) is True
    text = (repo / "src/dup.cc").read_text(encoding="utf-8")
    # the failed duplicate-deletion is GONE; the injection stands
    assert text.count("int helper(") == 2
    assert "Tokenizer tokenizer_;" in text


def test_micro_re_gate_stage_flag_contract():
    """RR-F-04 leg 3: the REAL gate — stage=True (default) stages and
    CONSUMES the list; stage=False stages nothing and keeps the list
    (the read-only probe flavor); a failed gate never stages."""
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    staged: list[str] = []

    class _G:
        repo = "/x"

        @staticmethod
        def stage_paths(ps):
            staged.extend(ps)

    orch.git = _G()
    orch._run_tests = lambda label, result: True
    orch._micro_patched_paths = ["a"]
    assert orch._micro_re_gate(None) is True
    assert staged == ["a"]
    assert orch._micro_patched_paths == []          # shipped = consumed
    orch._micro_patched_paths = ["b"]
    assert orch._micro_re_gate(None, stage=False) is True
    assert staged == ["a"]                          # the probe staged nothing
    assert orch._micro_patched_paths == ["b"]       # entries intact
    orch._run_tests = lambda label, result: False
    assert orch._micro_re_gate(None) is False
    assert staged == ["a"]                          # failure never stages
    assert orch._micro_patched_paths == ["b"]       # the caller owns cleanup


def test_rf06_review_micro_trio_and_linker_pair_unicode_quotes():
    """RF-06 review pass (fails pre-fix): the micro-CEGIS extraction
    trio was the last ASCII-quote-only diagnostic family outside the
    report's three named modules — under a standard UTF-8 locale the
    OPTIONAL ASCII quote class could not step over the U+2018 opener,
    so the identifier never matched (micro-CEGIS blind on those
    hosts), and the linker pair CAPTURED the Unicode quotes inside
    the symbol (sym='‘foo’' — a corrupted fingerprint). Both quote
    eras everywhere; the sym class excludes U+2018/U+2019."""
    from capybase.orchestrator import (
        _MICRO_REDEF_RE, _MICRO_UNUSED_RE, _MICRO_MISSING_RE)
    from capybase.causal_validation import (
        _LINKER_UNDEF_RE, _LINKER_DUP_RE)
    U, R = "\u2018", "\u2019"
    # victims: the UTF-8 shapes (None pre-fix; quoted symbols pre-fix)
    assert _MICRO_REDEF_RE.search(
        f"src/f.c:3:5: error: redefinition of {U}dup_fn{R}").group(1) \
        == "dup_fn"
    assert _MICRO_UNUSED_RE.search(
        f"warning: {U}json_parse_double{R} defined but not used").group(1) \
        == "json_parse_double"
    assert _MICRO_MISSING_RE.search(
        f"error: {U}Node{R} does not name a type").group(1) == "Node"
    assert _LINKER_UNDEF_RE.search(
        f"undefined reference to {U}foo{R} in function {U}bar{R}"
    ).group("sym") == "foo"
    assert _LINKER_DUP_RE.search(
        f"ld: duplicate symbol {U}foo{R} in a.o").group("sym") == "foo"
    # controls: ASCII and unquoted eras byte-identical
    assert _MICRO_REDEF_RE.search(
        "redefinition of 'dup_fn'").group(1) == "dup_fn"
    assert _MICRO_UNUSED_RE.search(
        "'json_parse_double' defined but not used").group(1) \
        == "json_parse_double"
    assert _MICRO_MISSING_RE.search(
        "'Node' does not name a type").group(1) == "Node"
    assert _LINKER_UNDEF_RE.search(
        "undefined reference to 'foo' in function 'bar'").group("sym") \
        == "foo"
    assert _LINKER_DUP_RE.search(
        "duplicate symbol 'foo' in bar.o").group("sym") == "foo"
    assert _LINKER_UNDEF_RE.search(
        "unresolved symbol: zed").group("sym") == "zed"
    # control: the RR3-13 plural-English refusal still holds
    assert _LINKER_UNDEF_RE.search(
        "no undefined references to 'x' were found") is None


class _RecEngine(_FakeEngine):
    """The fake engine with a record of what each ask carried."""

    def __init__(self, payload, *, max_tokens=1024, context_window=8192):
        super().__init__(payload)
        self.config = SimpleNamespace(max_tokens=max_tokens,
                                      context_window=context_window)
        self.asks: list = []
        self.prompts: list = []

    def raw_complete(self, prompt, **kw):
        self.prompts.append(prompt)
        self.asks.append(kw.get("max_tokens"))
        return SimpleNamespace(text=self._payload)


_MICRO_EDITS = ('{"edits": [{"search": "void f() { tokenizer_.Next(); }", '
                '"replace": "Tokenizer tokenizer_;\\n'
                'void f() { tokenizer_.Next(); }"}]}')

_MICRO_PATHS = ["src/text_format.cc"]


def test_the_micro_patch_ask_stays_inside_the_window(tmp_path):
    """The missing-symbol patch's ask spelled its budget as the greater
    of 2048 and the configured maximum with no term for the window — on
    a server that refuses a budget above the window it died whatever the
    prompt's size. The budget is capped by what the window leaves."""
    from capybase.conflict_model import estimate_tokens
    engine = _RecEngine(_MICRO_EDITS, max_tokens=60000)
    orch, result, written, staged = _micro_orch(tmp_path, engine=engine)
    orch._micro_patched_paths = []
    assert orch._micro_patch_missing_symbols(_MICRO_PATHS, [_ERR]) is True
    asked, = engine.asks
    assert 2048 <= asked <= 8192 - estimate_tokens(engine.prompts[0])


def test_an_over_window_micro_patch_prompt_declines_before_the_call(tmp_path):
    """A prompt that cannot stand beside the floor reply in the window
    makes no call: the patch declines by name, with the estimates, and
    nothing is written."""
    engine = _RecEngine(_MICRO_EDITS, max_tokens=1024, context_window=1024)
    orch, result, written, staged = _micro_orch(tmp_path, engine=engine)
    orch._micro_patched_paths = []
    assert orch._micro_patch_missing_symbols(_MICRO_PATHS, [_ERR]) is False
    assert engine.asks == []                 # the doomed call never ran
    assert written == {}
    failed = [p for e, p in orch.journal.events
              if e == "micro_cegis_patch_failed"]
    assert failed and failed[-1]["reason"] == "prompt_over_window"
    assert failed[-1]["window"] == 1024 and failed[-1]["output_tokens~"] == 2048
    assert failed[-1]["prompt_tokens~"] + 2048 > 1024 - 256
