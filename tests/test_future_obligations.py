"""Tests for future obligations (#9 step 3).

Future obligations are derived structurally from future source-commit patches
(never from the LLM): symbol survival, imports, and config-key edits a later
commit depends on. The validation rejects a candidate that locally satisfies
both sides but drops a symbol a later commit still needs.
"""

from __future__ import annotations

from capybase.future_obligations import (
    FutureObligation,
    extract_future_obligations,
    obligations_satisfied,
)
from capybase.history import ReplayCommit


def _commit(oid, subject="later"):
    return ReplayCommit(
        oid=oid, parent_oid="p", subject=subject, body_summary="",
        touched_files=["cfg.py"], diffstat={}, patch_id="", index=1,
    )


def _patch(body: str) -> bytes:
    """Wrap added lines as a minimal unified diff (only ``+`` lines matter)."""
    lines = body.split("\n")
    added = "\n".join("+" + l for l in lines)
    return f"--- a/cfg.py\n+++ b/cfg.py\n@@ -1,1 +1,{len(lines)} @@\n{added}\n".encode()


# ---------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------


def test_no_future_commits_yields_no_obligations():
    obls = extract_future_obligations(
        resolved_text="def foo():\n    pass\n",
        future_commits=[], patches={},
    )
    assert obls.empty


def test_symbol_survival_derived_when_future_commit_references_defined_symbol():
    """A future commit calling parse_config → survival obligation."""
    resolved = "def parse_config():\n    return {}\n"
    fut = _commit("f1", "use config")
    # The future commit references parse_config (a call) but doesn't define it.
    patch = _patch("x = parse_config()\n")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut], patches={"f1": patch},
    )
    kinds = {(o.kind, o.symbol) for o in obls.obligations}
    assert ("symbol_survival", "parse_config") in kinds
    assert "parse_config" in obls.required_symbols


def test_import_obligation_derived_for_python_import():
    """A future commit importing a name the region defines → import obligation."""
    resolved = "def normalize_path(p):\n    return p\n"
    fut = _commit("f1", "add importer")
    patch = _patch("from utils import normalize_path\n")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut], patches={"f1": patch},
    )
    kinds = {(o.kind, o.symbol) for o in obls.obligations}
    assert ("import", "normalize_path") in kinds
    assert "normalize_path" in obls.required_symbols


def test_self_definition_does_not_create_survival_obligation():
    """A future commit that DEFINES its own helper doesn't depend on us for it."""
    resolved = "def helper():\n    pass\n"
    fut = _commit("f1", "add own helper")
    # The future commit defines its OWN helper with the same name — no survival
    # obligation, because it doesn't depend on our resolution for it.
    patch = _patch("def helper():\n    return 1\n")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut], patches={"f1": patch},
    )
    assert ("symbol_survival", "helper") not in {
        (o.kind, o.symbol) for o in obls.obligations
    }


def test_key_edit_obligation_is_advisory_not_required():
    """A future commit editing a config key → advisory key_edit (not required)."""
    resolved = "strict_mode = false\n"
    fut = _commit("f1", "toggle strict")
    # RR17-09: key edits are earned by the FILE class — the fixture
    # header names a config file (the old .py header predates the
    # file-class law)
    patch = _patch("strict_mode = true\n").replace(
        b"cfg.py", b"settings.toml")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut], patches={"f1": patch},
    )
    key_edits = [o for o in obls.obligations if o.kind == "key_edit"]
    assert any(o.key == "strict_mode" for o in key_edits)
    # Key edits are advisory — not in required_symbols.
    assert "strict_mode" not in obls.required_symbols
    assert "strict_mode" in obls.expected_keys


def test_obligations_deduped_across_commits():
    """Two future commits referencing the same symbol → one survival obligation."""
    resolved = "def parse():\n    pass\n"
    f1 = _commit("f1", "use 1")
    f2 = _commit("f2", "use 2")
    patches = {
        "f1": _patch("a = parse()\n"),
        "f2": _patch("b = parse()\n"),
    }
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[f1, f2], patches=patches,
    )
    survivals = [o for o in obls.obligations if o.kind == "symbol_survival" and o.symbol == "parse"]
    assert len(survivals) == 1


def test_render_block_lists_obligations():
    resolved = "def parse_config():\n    pass\n"
    fut = _commit("f1", "use config")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut],
        patches={"f1": _patch("x = parse_config()\n")},
    )
    block = obls.render_block()
    assert "Future obligations" in block
    assert "parse_config" in block
    assert "use config" in block  # the commit subject appears


def test_render_block_empty_when_no_obligations():
    obls = extract_future_obligations(
        resolved_text="def foo():\n    pass\n", future_commits=[], patches={},
    )
    assert obls.render_block() == ""


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------


def test_candidate_keeping_symbol_passes():
    resolved = "def parse_config():\n    return {}\n"
    fut = _commit("f1", "use config")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut],
        patches={"f1": _patch("x = parse_config()\n")},
    )
    # Candidate still defines parse_config.
    candidate = "def parse_config():\n    return {'a': 1}\n"
    ok, dropped = obligations_satisfied(obls, candidate)
    assert ok
    assert dropped == []


def test_candidate_dropping_symbol_fails():
    """A candidate that deletes parse_config violates the survival obligation."""
    resolved = "def parse_config():\n    return {}\n"
    fut = _commit("f1", "use config")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut],
        patches={"f1": _patch("x = parse_config()\n")},
    )
    # Candidate dropped parse_config entirely.
    candidate = "# config removed\npass\n"
    ok, dropped = obligations_satisfied(obls, candidate)
    assert not ok
    assert "parse_config" in dropped


def test_candidate_renaming_symbol_fails():
    """A candidate that RENAMES parse_config breaks the later call."""
    resolved = "def parse_config():\n    return {}\n"
    fut = _commit("f1", "use config")
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[fut],
        patches={"f1": _patch("x = parse_config()\n")},
    )
    candidate = "def load_config():\n    return {}\n"
    ok, dropped = obligations_satisfied(obls, candidate)
    assert not ok
    assert "parse_config" in dropped


def test_no_required_symbols_always_satisfied():
    obls = extract_future_obligations(
        resolved_text="x = 1\n", future_commits=[], patches={},
    )
    ok, dropped = obligations_satisfied(obls, "anything")
    assert ok and dropped == []


# ---------------------------------------------------------------------------
# RR-F-40: the future-obligations region must be HUNK-scoped. For
# marker-block units the extractor pairs the WHOLE-FILE stage-1 base
# with per-hunk current/replayed slices — feeding that base made every
# symbol in the file look region-provided, and future commits touching
# ANY of them minted obligations this hunk could never satisfy.
# ---------------------------------------------------------------------------

def _rr_f40_unit(marker_span, base_text, cur_text, rep_text, refined=None):
    from types import SimpleNamespace as NS
    from capybase.conflict_model import ConflictSide, ConflictUnit

    meta = {}
    if refined is not None:
        meta["diff3_refined"] = refined
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base_text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur_text),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=rep_text),
        original_worktree_text="wt",
        marker_span=marker_span,
        structural_metadata=meta,
    )


def _rr_f40_orch():
    from types import SimpleNamespace as NS
    from capybase.orchestrator import Orchestrator

    o = Orchestrator.__new__(Orchestrator)
    o._history_service = NS()
    o._history_plan = NS()
    o._history_context_for = lambda unit: NS(
        future_source_commits_touching_region=[
            NS(oid="C1", subject="touch both symbols")])
    o.git = NS(commit_patch=lambda oid: (
        b"@@ -1,2 +1,4 @@\n"
        b" context\n"
        b"+    process_order(x)\n"
        b"+    helper(y)\n"))
    return o


_RR_F40_WHOLE_BASE = (
    "def helper():\n    return 1\n"
    "# ... 395 lines ...\n"
    "def process_order():\n    return 2\n"
)
_RR_F40_HUNK = "def helper():\n    return 1\n"


def test_rr_f40_marker_hunk_region_excludes_whole_file_base():
    """THE discriminator (fallback path): the hunk defines helper; the
    whole-file base also defines process_order (line 400). The future
    commit references BOTH — only helper is the region's to provide."""
    unit = _rr_f40_unit(
        (0, 2), _RR_F40_WHOLE_BASE, _RR_F40_HUNK, _RR_F40_HUNK)
    obls = _rr_f40_orch()._compute_future_obligations(unit)
    syms = {o.symbol for o in obls.obligations if o.kind == "symbol_survival"}
    assert syms == {"helper"}      # process_order was never the hunk's


def test_rr_f40_refined_region_is_hunk_scoped():
    """The refined path: diff3_refined sides are already hunk-scoped —
    the refined BASE may carry helper's hunk lines, never the file."""
    unit = _rr_f40_unit(
        (0, 2), _RR_F40_WHOLE_BASE, _RR_F40_HUNK, _RR_F40_HUNK,
        refined={"current": _RR_F40_HUNK, "base": _RR_F40_HUNK,
                 "replayed": _RR_F40_HUNK})
    obls = _rr_f40_orch()._compute_future_obligations(unit)
    syms = {o.symbol for o in obls.obligations if o.kind == "symbol_survival"}
    assert syms == {"helper"}


def test_rr_f40_whole_file_unit_keeps_the_union():
    """The no-regression guard: whole-file units (marker_span None —
    the AU/UA shapes) keep the union — their region IS the file."""
    unit = _rr_f40_unit(
        None, _RR_F40_WHOLE_BASE, _RR_F40_HUNK, _RR_F40_HUNK)
    obls = _rr_f40_orch()._compute_future_obligations(unit)
    syms = {o.symbol for o in obls.obligations if o.kind == "symbol_survival"}
    assert "process_order" in syms and "helper" in syms


def test_rr17_09_one_dependency_one_obligation_and_keys_need_configs():
    """RR17-09: two budget diseases in the eight-slot obligation cap.
    (1) An imported symbol emitted BOTH an import and a
    symbol_survival obligation — one dependency, two slots (probe
    pre-fix: process_data appeared twice). The reference set drops
    the imports. (2) _KEY_RE matches every local assignment —
    `i = 0` / `total = fn()` in a CODE patch flooded the advisory
    key-edit list; keys are EARNED by the file class now (the diff
    header's destination path must be a config suffix)."""
    from types import SimpleNamespace as NS
    from capybase.future_obligations import extract_future_obligations

    resolved = "def process_data(x):\n    return x\n"
    code_patch = (
        "diff --git a/caller.py b/caller.py\n"
        "--- a/caller.py\n+++ b/caller.py\n"
        "@@ -1,2 +1,4 @@\n"
        "+from lib import process_data\n"
        "+i = 0\n"
        "+total = process_data(i)\n").encode()
    obls = extract_future_obligations(
        resolved_text=resolved,
        future_commits=[NS(oid="c1", subject="use it")],
        patches={"c1": code_patch})
    got = [(o.kind, o.symbol or o.key) for o in obls.obligations]
    # ONE obligation for the one dependency; NO key edits from code
    assert got == [("import", "process_data")]     # pre-fix: 4 rows
    # the config shape still yields its key
    cfg = (
        "diff --git a/conf.toml b/conf.toml\n"
        "--- a/conf.toml\n+++ b/conf.toml\n"
        "@@ -1 +1,2 @@\n+max_retries = 3\n").encode()
    obls2 = extract_future_obligations(
        resolved_text="def f():\n    pass\n",
        future_commits=[NS(oid="c2", subject="tune")],
        patches={"c2": cfg})
    got2 = [(o.kind, o.symbol or o.key) for o in obls2.obligations]
    assert got2 == [("key_edit", "max_retries")]


def test_rr24_17_nested_group_imports_yield_every_leaf():
    """RR24-17 (fails pre-fix; the report's PoC ALSO fed an
    unrealistic '+use' prefix that no production caller passes —
    _patch_added_text strips the + before this sees it — and its
    blueprint was INEFFECTIVE for its own victim: the depth-aware
    split alone still yields the item 'atomic::{AtomicBool,
    Ordering}' whose tail 'AtomicBool, Ordering' is not a symbol;
    the leaves need recursive descent, not just top-level
    splitting): the old flat comma split mangled nested groups
    ('atomic::{AtomicBool' / 'Ordering}') and lost every nested
    leaf — survival obligations for AtomicBool and Ordering never
    recorded, candidates that dropped them passed acceptance, and
    later commits failed E0432. Top-level splitting + recursive
    leaf descent now yields every leaf (nested 2- and 3-level,
    flat, single, and alias shapes)."""
    from capybase.future_obligations import _imports_from_added
    defined = {"AtomicBool", "Ordering", "Arc"}
    # the victim: the nested group loses nothing
    got = _imports_from_added(
        "use std::sync::{atomic::{AtomicBool, Ordering}, Arc};\n",
        defined)
    assert got == {"AtomicBool", "Ordering", "Arc"}   # pre: {Arc}
    # flat / single / alias controls unchanged
    assert _imports_from_added(
        "use std::sync::{Arc, Ordering};\n", defined) == \
        {"Arc", "Ordering"}
    assert _imports_from_added(
        "use std::sync::Arc;\n", defined) == {"Arc"}
    assert _imports_from_added(
        "use std::sync::{Arc as A, atomic::Ordering};\n",
        defined) == {"Arc", "Ordering"}
    # three levels deep
    assert _imports_from_added(
        "use crate::{m::{n::{Deep}, mid}, Top};\n",
        {"Deep", "mid", "Top"}) == {"Deep", "mid", "Top"}


def test_rr24_31_imported_names_count_as_kept():
    """RR24-31 (fails pre-fix): _defined_symbols extracted only
    fn/def/class/struct signatures — a candidate that keeps a
    required symbol available via IMPORT (the definition moved
    elsewhere, or the symbol is external) flagged a FALSE drop and
    was downgraded from Tier-A. An import provides the name as
    surely as a definition does."""
    from capybase.future_obligations import (
        FutureObligation, FutureObligations, obligations_satisfied,
        _defined_symbols)

    def chk(text, sym):
        ob = FutureObligation(kind="import", symbol=sym,
                              commit_subject="s", required=True)
        return obligations_satisfied(
            FutureObligations(obligations=[ob]), text)

    # victims (all false-flagged pre-fix)
    assert chk("use std::collections::HashMap;\n"
               "pub fn process() {\n    let mut m = HashMap::new();\n}\n",
               "HashMap") == (True, [])
    assert chk("from bar import baz\n\ndef f():\n    return baz\n",
               "baz") == (True, [])
    assert chk("import foo\n\ndef f():\n    return foo\n",
               "foo") == (True, [])
    assert chk("use std::collections::hash_map::{RandomState, Entry};\n"
               "fn q() { }", "Entry") == (True, [])
    assert chk("use std::io::Result as IoResult;\nfn q() { }",
               "Result") == (True, [])
    # honest decline: the symbol is REALLY gone (no def, no import)
    assert chk("pub fn other() { }\n", "HashMap") == (False, ["HashMap"])
    # the fold: _defined_symbols carries imported leaves
    assert "HashMap" in _defined_symbols(
        "use std::collections::HashMap;\nfn q() { }\n")
    # python star import is not a name
    assert "*" not in _defined_symbols("from m import *\n")


def test_a_definition_head_in_the_future_commit_is_not_a_dependency():
    """``is this a definition`` carries the one shared keyword family: a
    future commit's own ``interface Repo {`` defines Repo. The narrow
    local list (no interface/type/function/func) read that head as an
    external dependency and over-derived a survival obligation for a
    symbol the commit itself provides."""
    from capybase.future_obligations import _references_in_added
    added = "interface Repo {\n    fn fetch(&self) -> bool;\n}\n"
    assert _references_in_added(added, {"Repo"}) == set()
    # a use that is not a definition head still derives the obligation,
    # and this site's own `let` addition still marks its binding
    assert _references_in_added(
        "let r = Repo::new();\n", {"Repo"}) == {"Repo"}


def test_the_def_scan_reads_the_shared_visibility_prefix():
    """The self-definition scan rides branch_intent._PREFIX — the
    visibility prefix's one home, which carries Rust's QUALIFIED
    pub (pub(crate)/pub(super)/pub(in path)) and TypeScript's
    export/export default — while keeping this site's own `let`
    addition. The inline bare prefix ('(?:pub\\s+|async\\s+)*') matched
    neither, so a future commit's own 'pub(crate) fn parse_config()'
    read as a USE of the symbol: the symbol stayed a survival
    candidate and a required obligation was minted for a symbol the
    commit itself provides (the import regex in this same file
    already spells the qualified pub form)."""
    from capybase.future_obligations import _references_in_added
    defined = {"parse_config"}
    # the commit's own definition is not a dependency on our
    # resolution: no reference survives the scan
    assert _references_in_added(
        "pub(crate) fn parse_config() -> u32 { 0 }\n",
        defined) == set()
    assert _references_in_added(
        "export function parse_config(): void {}\n",
        defined) == set()
    # a genuine use still derives the obligation (control)
    assert _references_in_added(
        "let cfg = parse_config();\n", defined) == {"parse_config"}


def test_patch_is_config_reads_the_quoted_header():
    """git QUOTES any path holding a space/tab/quote/backslash/
    non-ASCII (branch_intent's header law, whose parser carries both
    forms); _patch_is_config's two bare-path regexes matched no
    quoted header, so a config edit at 'docs/my conf.toml' took no
    key-edit obligations — the model-facing "must preserve" block
    and the expected-keys feature quietly missed a real edit (the
    edits are advisory, nothing blocks)."""
    from capybase.future_obligations import _patch_is_config
    quoted = (b'diff --git "a/docs/my conf.toml" "b/docs/my conf.toml"\n'
              b'index 0000000..1111111 100644\n'
              b'--- "a/docs/my conf.toml"\n'
              b'+++ "b/docs/my conf.toml"\n'
              b'@@ -1 +1 @@\n'
              b'-port = 1\n'
              b'+port = 2\n')
    assert _patch_is_config(quoted) is True
    # the +++ fallback quotes too
    assert _patch_is_config(
        b'+++ "b/docs/my conf.toml"\n@@ -1 +1 @@\n+port = 2\n') is True
    # the unquoted forms keep answering (controls)
    assert _patch_is_config(quoted.replace(b'"', b'')) is True
    assert _patch_is_config(
        b'diff --git a/src/main.rs b/src/main.rs\n') is False
