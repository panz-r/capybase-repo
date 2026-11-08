"""Round 39 (REVIEW-REPORT-27) Extension III — RR39-76..86 (11
findings).
"""

from __future__ import annotations

import math
from types import SimpleNamespace


def test_rr39_76_crlf_blank_lines_normalize_identically():
    from capybase.exact_reuse import _normalize_preimage
    lf = "def f():\n    x = 1\n    \n    return x\n"
    crlf = "def f():\r\n    x = 1\r\n    \r\n    return x\r\n"
    assert _normalize_preimage(lf) == _normalize_preimage(crlf), (
        "preimage equality ignores the terminator convention "
        "(pre-fix: the indented blank line kept its \\r)")


def test_rr39_77_check_apply_tri_state_annotation():
    import inspect
    from capybase.git_backend import GitBackend
    sig = inspect.signature(GitBackend.check_apply)
    assert sig.return_annotation in (bool | None, "bool | None"), (
        "check_apply declares its tri-state (None = the check could "
        "not run)")


def test_rr39_78_heavy_modify_no_longer_double_counts():
    from capybase.classifier import _classify_nontrivial, _HEAVY_MODIFY_ENTITIES
    # a small clean 3-entity refactor on ONE function: size small,
    # no overlaps, severity medium — pre-fix touches_def +
    # heavy_modify double-counted to strong=2 and escalated to hard
    out = _classify_nontrivial(
        size=8, touches_def=True, same_line_overlap=False,
        same_symbol_overlap=False, severity="medium",
        merge_kind="both_modify", modify_delete=False,
        ops_modified=_HEAVY_MODIFY_ENTITIES, reasons=[])
    assert out != "hard", (
        f"a single-factor heavy modify stays out of the hard band "
        f"(got {out}; pre-fix: touches_def double-counted)")


def test_rr39_79_worker_tunnels_base_exceptions():
    import inspect
    from capybase.adapters import llm_openai as L
    src = inspect.getsource(L)
    assert "except BaseException as exc:" in src, (
        "the daemon worker tunnels BaseException — a KeyboardInterrupt "
        "in the reader died silently and the main thread blocked the "
        "full generation window")


def test_rr39_80_single_line_fence_pair_is_closed():
    from capybase.adapters.llm_openai import _try_parse_complete
    # a one-line fenced JSON payload must not read as an unclosed
    # block (pre-fix: the stream ran to network timeout)
    single = '```json {"resolved_text": "x"} ```\n'
    parsed, _parts = _try_parse_complete(single)
    assert parsed, (
        "the single-line fence pair parses (pre-fix: _open stayed "
        "True and the stream read to network timeout)")