"""REVIEW-REPORT-22 Round 34 — Phase 5 pins: the closing-count
catch (three findings skipped between the phases — RR34-17, 18, 21,
found by the discipline's own closing-count check at 37-of-40)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def test_rr34_17_multiline_derive_rides_the_files_eol():
    """RR34-17 (fails pre-fix): the multiline derive-block insertion
    hardcoded '\\n' trait lines between CRLF content — the RR24-42
    pin's mixed-endings shape (safecrlf rejects the staged file).
    The single-line rewrite was accidentally CRLF-safe (the \\r
    rides the regex's trailing \\s*); this is the block branch."""
    from capybase.attribute_meta_union import (
        propose_attribute_meta_union,
    )
    from capybase.change_accounting import BranchObligation

    resolved = (
        "#[derive(\r\n    Debug,\r\n    Clone,\r\n)]\r\n"
        "struct User {\r\n    id: u32,\r\n}\r\n"
    )
    missing = [BranchObligation(
        line="#[derive(Serialize)]", channel="directive",
        status="MISSING", side="replayed", operation="added")]
    r = propose_attribute_meta_union(resolved, missing)
    assert r.text is not None and "Serialize" in r.text
    # every line ending is CRLF — no bare-LF seeding inside the
    # block (pre-fix: 'Serialize,\\n' was the file's only LF line)
    assert r.text.count("\r\n") == r.text.count("\n")


def test_rr34_18_comment_interiors_do_not_satisfy_idempotency():
    """RR34-18 (fails pre-fix): the idempotency membership read RAW
    splitlines — a candidate line shadowed by a doc comment
    ('/// let secret = 42;') classified already-present and the
    deterministic transplant returned NOT_APPLICABLE 'idempotent'
    over evidence that exists only in a comment."""
    from capybase.block_insertion import (
        STATUS_APPLIED, propose_block_insertion,
    )
    from capybase.change_accounting import BranchObligation

    def _ob(line):
        return BranchObligation(
            line=line, channel="executable", status="MISSING",
            side="replayed", operation="added", exclusive=False)

    resolved = (
        "/// docs for the module\n"
        "/// let secret = 42;\n"
        "fn real() {\n    let other = 1;\n}\n"
    )
    missing = [_ob("fn injected() {"), _ob("    let secret = 42;"),
               _ob("}")]
    other = ("fn real() {\n    let other = 1;\n}\n\n"
             "fn injected() {\n    let secret = 42;\n}\n")
    r = propose_block_insertion(resolved, missing,
                                other_side_text=other)
    assert r.status == STATUS_APPLIED, (r.status, r.certificate)
    assert "fn injected()" in (r.text or "")
    # control (green both sides): the genuinely-present line in CODE
    # still satisfies idempotency -> NOT_APPLICABLE
    from capybase.block_insertion import STATUS_NOT_APPLICABLE
    missing2 = [_ob("    let other = 1;")]
    r2 = propose_block_insertion(
        resolved, missing2,
        other_side_text="fn real() {\n    let other = 1;\n}\n")
    assert r2.status == STATUS_NOT_APPLICABLE, r2.status


def test_rr34_21_competing_objects_carry_the_file_qualified_key():
    """RR34-21 (fails pre-fix): the competition ledger keyed by bare
    obj.symbol — two live claims for the same helper in DIFFERENT
    files overwrote, len(objs) > 1 never fired, and no
    competing_objects difference was emitted while the splitter
    treated the identical pair as a contradiction: the graph split
    but the discriminating-evidence acquisition was never told."""
    from capybase.decisions import ComponentClaim, SourceAnchor
    from capybase.hypothesis import HypothesisGraph

    def _claim(pred, obj_path):
        return ComponentClaim(
            subject=SourceAnchor(repo_path="caller.cpp",
                                 symbol="caller"),
            predicate=pred,
            obj=SourceAnchor(repo_path=obj_path, symbol="helper"))

    class _CV:
        def __init__(self, claim):
            self.claim = claim
            self.verdict = "SUPPORTED"

    g = HypothesisGraph()

    class _H:
        def __init__(self, claims):
            self.claims = claims

    g.add(_H([_CV(_claim("CALLS", "io.cpp")),
              _CV(_claim("CALLS", "net.cpp"))]))
    diffs = g.unresolved_differences()
    comp = [d for d in diffs if d["kind"] == "competing_objects"]
    assert comp, diffs
    cands = dict(comp[0]["candidates"])
    assert "io.cpp:helper" in cands and "net.cpp:helper" in cands
