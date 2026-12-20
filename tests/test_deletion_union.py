"""Tests for the deterministic deletion-application editor.

Covers the DROPPED_DELETION convergence pattern: the model copied a side
that kept lines the other side intended to delete. The editor removes them
mechanically — symmetric to the import-union editor.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.deletion_union import propose_deletion_application
from capybase.import_union import (
    STATUS_APPLIED, STATUS_NOT_APPLICABLE, STATUS_BLOCKED,
    STATUS_AMBIGUOUS,
)


def _del_ob(line: str) -> BranchObligation:
    """A DROPPED_DELETION obligation — the model kept a line that should be removed."""
    return BranchObligation(
        line=line,
        status="DROPPED_DELETION", side="replayed",
        operation="removed", exclusive=False,
    )


def _add_ob(line: str) -> BranchObligation:
    """An additive MISSING obligation (for testing that deletions ignore additions)."""
    return BranchObligation(
        line=line,
        status="MISSING", side="replayed",
        operation="added", exclusive=False,
    )


class TestProposeDeletionApplication:
    """The deletion editor's safety gate + surgical line removal."""

    def test_canonical_deletion(self):
        """The tokio-0037/0046 pattern: candidate has an import the other side
        deleted. The editor removes it."""
        resolved = (
            "use crate::loom::treadles::{self, Pedal, Lever};\n"
            "\n"
            "use std::collections::LinkedList;\n"
            "fn main() {}"
        )
        missing = [_del_ob("use crate::loom::treadles::{self, Pedal, Lever};")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "loom::treadles" not in r.text
        assert "LinkedList" in r.text  # other lines preserved
        cert = r.certificate
        assert cert["primitive"] == "rust.deletion_application/v1"
        assert cert["risk_tier"] == "A"
        assert cert["before_hash"] != cert["after_hash"]

    def test_a_carrier_file_hashes_through_the_carriers(self):
        """A candidate carrying a lone surrogate (a byte that is not UTF-8,
        carried through the front door's surrogateescape). The two hash
        seats encoded strictly: the before-hash fell to "" and the
        after-hash raised out of the body into the blanket handler, which
        reported an internal error and rolled back an exact-matched,
        brace-checked deletion. The hashes carry the carriers, as block
        insertion's do."""
        resolved = (
            "import os\n"
            "# caf\udce9 kept line\n"
            "def main():\n    pass\n"
        )
        r = propose_deletion_application(resolved, [_del_ob("import os")])
        assert r.status == STATUS_APPLIED              # pre-fix: BLOCKED
        assert "import os" not in r.text
        assert "caf\udce9 kept line" in r.text
        assert r.certificate["before_hash"] not in ("", r.certificate["after_hash"])

    def test_idempotent_reapply(self):
        """Re-running on the edited text is a no-op — the line is already gone."""
        resolved = "use crate::foo::Bar;\nfn main(){}"
        missing = [_del_ob("use crate::foo::Bar;")]
        r1 = propose_deletion_application(resolved, missing)
        assert r1.status == STATUS_APPLIED
        r2 = propose_deletion_application(r1.text, missing)
        assert r2.status == STATUS_NOT_APPLICABLE
        assert r2.text == r1.text

    def test_line_not_present(self):
        """When the deletion line isn't in the candidate, NOT_APPLICABLE."""
        resolved = "use std::io::Read;\nfn main(){}"
        missing = [_del_ob("use crate::foo::Bar;")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE
        assert r.text == resolved  # untouched

    def test_brace_imbalance_blocks(self):
        """Removing a line that opens a brace → brace imbalance → BLOCKED."""
        # Removing `fn foo() {` would leave an unmatched `}`.
        resolved = "fn foo() {\n    let x = 5;\n}\n"
        missing = [_del_ob("fn foo() {")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_BLOCKED
        assert r.text == resolved  # untouched (transactional rollback)

    def test_brace_safe_deletion(self):
        """Removing a complete statement inside a block is safe (braces stay balanced)."""
        resolved = "fn foo() {\n    let x = 5;\n    let y = 10;\n}\n"
        missing = [_del_ob("    let x = 5;")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "let x" not in r.text
        assert "let y" in r.text

    def test_whitespace_normalized_match(self):
        """A deletion line matches even with different indentation."""
        resolved = "    use crate::foo::Bar;\nfn main(){}"
        missing = [_del_ob("use crate::foo::Bar;")]  # no leading spaces in obligation
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "foo::Bar" not in r.text

    def test_multiple_deletions(self):
        """Multiple deletion lines are all removed in one pass."""
        resolved = "use a::A;\nuse b::B;\nuse c::C;\nfn main(){}"
        missing = [_del_ob("use a::A;"), _del_ob("use c::C;")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "a::A" not in r.text
        assert "c::C" not in r.text
        assert "b::B" in r.text  # middle line preserved

    def test_ignores_additions(self):
        """An additive MISSING obligation is NOT acted on — only DROPPED_DELETION."""
        resolved = "use crate::foo::Bar;\nfn main(){}"
        missing = [_del_ob("use crate::foo::Bar;"), _add_ob("use std::sync::Arc;")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "foo::Bar" not in r.text
        assert "Arc" not in r.text  # addition NOT applied by this primitive

    def test_empty_obligations(self):
        """Empty obligation list → NOT_APPLICABLE."""
        r = propose_deletion_application("fn main(){}", [])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_none_obligations(self):
        """None obligation list → NOT_APPLICABLE (robustness)."""
        r = propose_deletion_application("fn main(){}", None)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_certificate_shape(self):
        resolved = "use a::A;\nfn main(){}"
        missing = [_del_ob("use a::A;")]
        r = propose_deletion_application(resolved, missing)
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "rust.deletion_application/v1"
        assert cert["risk_tier"] == "A"
        assert cert["preconditions"]["exact_match"] is True
        assert cert["preconditions"]["brace_balanced"] is True
        assert len(cert["before_hash"]) == 16
        assert len(cert["after_hash"]) == 16


class TestChangeAccountingIntegration:
    """The realistic flow: derive_missing_obligations → propose_deletion_application."""

    def test_dropped_deletion_case_recovered(self):
        """The tokio-0037 pattern: one side deleted an import; the model kept it.
        Change-accounting flags DROPPED_DELETION; the editor removes it."""
        base_hunk = "use crate::loom::treadles::{self, Pedal, Lever};\n\nfn main() {}"
        current = "use crate::loom::treadles::{self, Pedal, Lever};\n\nfn main() {}"
        # REPLAYED deleted the import.
        replayed = "\nfn main() {}"
        # The model copied CURRENT (kept the import).
        resolved = current
        from capybase.change_accounting import derive_missing_obligations
        obligations = derive_missing_obligations(base_hunk, current, replayed, resolved)
        dropped = [o for o in obligations if o.status == "DROPPED_DELETION"]
        assert len(dropped) >= 1
        r = propose_deletion_application(resolved, obligations)
        assert r.status == STATUS_APPLIED
        assert "loom::treadles" not in r.text
        assert "fn main" in r.text


class TestRRF33:
    """RR-F-33: deletions anchor to UNIQUE occurrences — a recurring
    statement ('break;', 'return None;') matched EVERY site in the file
    and the purge deleted code the deletion never touched (brace-neutral,
    so the gate passed and the mutilation shipped as APPLIED)."""

    def test_recurring_line_is_ambiguous_not_purged(self):
        candidate = (
            "fn foo() {\n"
            "    loop {\n"
            "        break;\n"
            "    }\n"
            "}\n"
            "fn bar() {\n"
            "    if x {\n"
            "        break;\n"
            "    }\n"
            "}\n"
        )
        ob = _del_ob("break;")
        res = propose_deletion_application(candidate, [ob])
        assert res.status == STATUS_AMBIGUOUS
        assert res.text == candidate          # untouched
        assert "break;" in res.certificate["ambiguous_lines"][0]

    def test_unique_line_still_deletes(self):
        candidate = "fn a() {\n    let dead = 1;\n}\nfn b() {\n    let x = 2;\n}\n"
        ob = _del_ob("    let dead = 1;")
        res = propose_deletion_application(candidate, [ob])
        assert res.status == STATUS_APPLIED
        assert "let dead" not in res.text
        assert "let x = 2;" in res.text       # the neighbor untouched

    def test_multi_line_block_each_unique_deletes_all(self):
        candidate = ("fn a() {\n    let dead1 = 1;\n    let dead2 = 2;\n}\n"
                     "fn b() {\n    let live = 3;\n}\n")
        obs = [_del_ob(l)
               for l in ("    let dead1 = 1;", "    let dead2 = 2;")]
        res = propose_deletion_application(candidate, obs)
        assert res.status == STATUS_APPLIED
        assert "dead1" not in res.text and "dead2" not in res.text
        assert "let live = 3;" in res.text


def test_rr14_11_remaining_obligations_counts_unmatched():
    """RR14-11 (fails pre-fix): the certificate hardcoded
    remaining_obligations: 0 — when a dropped-deletion line was
    already absent from the candidate (partially unmatched), the
    orchestrator read the deletion phase COMPLETE with an obligation
    still outstanding. The count is len(to_delete) - len(closed)."""
    from capybase.deletion_union import propose_deletion_application
    from types import SimpleNamespace as NS

    def ob(line):
        return NS(status="DROPPED_DELETION", line=line)

    text = "fn a() {\n    keep();\n    drop_me();\n}\n"
    r = propose_deletion_application(
        text, [ob("    drop_me();"), ob("    gone_already();")])
    assert r.certificate["closed_obligations"] == ["drop_me();"]
    assert r.certificate["remaining_obligations"] == 1
    # control: all deletions matched -> 0 remains
    r2 = propose_deletion_application(text, [ob("    drop_me();")])
    assert r2.certificate["remaining_obligations"] == 0


def test_rr16_02_mechanical_edits_pass_bracket_gates_on_string_files():
    """RR16-02/27/45 (one disease, five sites): the naive whole-file
    brackets_balanced gate (documented as a FRAGMENT pre-filter) blocked
    purely mechanical Tier-A edits on any file whose strings or comments
    carry unbalanced brackets (probe pre-fix: deleting 'let unused_var'
    from a file with a regex r"\\{...\\}" and '// todo: closure {' ->
    BLOCKED). The gates now follow the language-free delta law: a
    bracket-NEUTRAL edit cannot change the file's balance state (pass by
    construction); a bracket-shifting edit still faces the masked
    whole-file check; the masked check (which HAS the path) masks with
    the real language."""
    from capybase.change_accounting import BranchObligation, classify_channel
    from capybase.deletion_union import propose_deletion_application
    from capybase.import_union import STATUS_APPLIED, STATUS_BLOCKED
    from capybase.brace_utils import (
        brackets_balanced_masked, edit_preserves_balance)
    from capybase.cross_commit import _language_for_path

    def ob(line):
        return BranchObligation(
            line=line,
            status="DROPPED_DELETION", side="replayed",
            operation="deleted", exclusive=False)

    text = ("fn main() {\n"
            "    let re = Regex::new(r\"\\{(\\w+)\\}\")?;\n"
            "    let unused_var = 1;\n"
            "    // todo: add closure {\n"
            "    work();\n"
            "}\n")
    r = propose_deletion_application(text, [ob("    let unused_var = 1;\n")])
    assert r.status == STATUS_APPLIED
    assert "unused_var" not in r.text

    # control: a bracket-SHIFTING deletion (an opener line) still blocks
    r2 = propose_deletion_application(
        "fn a() {\n    work();\n}\nfn b() {\n    x();\n}\n",
        [ob("fn b() {\n")])
    assert r2.status == STATUS_BLOCKED

    # the delta law itself
    assert edit_preserves_balance("let x = 1;", "", "any { content")
    assert edit_preserves_balance("", "fn q() {}", "fn q() {}")
    assert edit_preserves_balance("", "fn q() {", "fn q() {") is False

    # the masked check masks with the path's real language
    rust = 'fn f() {\n    let s = "unbalanced { in string";\n    work();\n}\n'
    assert brackets_balanced_masked(rust, _language_for_path("a.rs"))
    assert not brackets_balanced_masked(
        "fn f() {\n    x();\n", _language_for_path("a.rs"))


def test_rr16_02_review_scattered_neutral_deletions_cannot_break_nesting():
    """ROUND-16 REVIEW CATCH: the delta law's first cut passed every
    count-neutral edit unconditionally — but brackets_balanced is a
    STACK, and count-neutrality does not preserve NESTING: deleting
    an 'if a {' line here and a '}'-carrying line there (each chunk
    unbalanced, the concatenation balanced, the joint delta zero)
    left the file as '} {' — exactly the mutilation the old naive
    gate caught and the review victim reproduces (BLOCKED now). The
    law passes by construction only when every removed/added CHUNK
    is properly nested standalone; a neutral edit with unbalanced
    chunks falls to the masked whole-file check."""
    from capybase.change_accounting import BranchObligation, classify_channel
    from capybase.deletion_union import (
        propose_deletion_application,
    )
    from capybase.import_union import STATUS_BLOCKED
    from capybase.brace_utils import edit_preserves_balance

    def ob(line):
        return BranchObligation(
            line=line,
            status="DROPPED_DELETION", side="replayed",
            operation="deleted", exclusive=False)

    text = ("fn top() {\n"
            "    if a {\n"           # DELETED: an open
            "        inner();\n"
            "    }\n"
            "    let z = q }\n"      # DELETED: a close (unique text)
            "}\n")
    r = propose_deletion_application(
        text, [ob("    if a {\n"), ob("    let z = q }\n")])
    assert r.status == STATUS_BLOCKED

    # the unit law: balanced chunks pass by construction; a neutral
    # edit with an unbalanced chunk rides the masked whole-file check
    assert edit_preserves_balance(
        ["let x = 1;\n", "let y = (2)\n"], "", "any text")
    assert not edit_preserves_balance(     # cross-pair interleave window
        "", "} ] [ {", "a } ] [ { b")
    assert not edit_preserves_balance(     # scattered chunks, broken file
        ["if a {\n", "let z = q }\n"], "", "fn t() {\n}\nif u {\n")


def test_rr18_31_rust_comment_braces_do_not_block_deletion():
    """RR18-31 (fails pre-fix): the brace gate called
    edit_preserves_balance with per-line chunks and no language —
    a multi-line statement's lines are individually unbalanced
    (forcing the whole-file fallback), and the fallback's Family-B
    default does not mask `//` comments, so `// e.g. fn foo() {`
    counted as CODE and every deletion in the file falsely BLOCKED
    as 'brace imbalance after deletion'."""
    from capybase.change_accounting import BranchObligation

    def ob(l):
        return BranchObligation(
            line=l, status="DROPPED_DELETION",
            side="current")

    src = ("fn main() {\n"
           "    // e.g. fn foo() {\n"
           "    let (a,\n"
           "        b) = fetch_pair();\n"
           "    let z = 1;\n"
           "}\n")
    obs = [ob("    let (a,"), ob("        b) = fetch_pair();")]
    r = propose_deletion_application(src, obs, language="rust")
    assert r.status == "APPLIED", r.certificate
    assert "// e.g. fn foo() {" in r.text  # the comment survives
    # the fast path now covers the contiguous multi-line statement
    # even without the language (one balanced run chunk)
    r0 = propose_deletion_application(src, obs)
    assert r0.status == "APPLIED", r0.certificate


def test_rr18_31_scattered_and_loadbearing_deletions_still_block():
    """The chunking is per CONTIGUOUS RUN: a scattered balanced
    pair (an opener removed here, a closer removed there) and a
    load-bearing deletion keep blocking — the single-join shape
    the blueprint proposed would pass the `} {` interleave."""
    from capybase.change_accounting import BranchObligation

    def ob(l):
        return BranchObligation(
            line=l, status="DROPPED_DELETION",
            side="current")

    scattered = ("fn a() {\n    q(\n    1);\n}\n"
                 "fn b() {\n    w)\n}\n")
    r = propose_deletion_application(
        scattered, [ob("    q("), ob("    w)")], language="rust")
    assert r.status == "BLOCKED"
    assert (r.certificate or {}).get("reason") == \
        "brace imbalance after deletion"

    loadbearing = ("fn main() {\n"
                   "    // e.g. fn foo() {\n"
                   "    if cond {\n"
                   "        work();\n"
                   "    }\n"
                   "}\n")
    r2 = propose_deletion_application(
        loadbearing, [ob("    if cond {")], language="rust")
    assert r2.status == "BLOCKED"


def test_rr22_32_frequency_matched_repeats_delete():
    """RR22-32 (fails pre-fix): the ambiguity gate flagged ANY line
    occurring multiple times in the candidate — but a dead block
    carrying repeated lines (two pass statements, repeated dividers)
    targets ALL occurrences 1:1, and there is no site selection to
    be ambiguous about. Only a PARTIAL match (candidate 2, deleting
    1) stays ambiguous — the RR-era site-selection law."""
    resolved = (
        "class Stub:\n"
        "    pass\n"
        "    pass\n"
        "\n"
        "def live():\n"
        "    return 1\n"
    )
    missing = [_del_ob("    pass"), _del_ob("    pass"),
               _del_ob("class Stub:")]
    r = propose_deletion_application(resolved, missing)
    assert r.status == STATUS_APPLIED, r.certificate
    assert "pass" not in r.text
    assert "def live()" in r.text
    # the partial-match control: candidate 2, deleting 1 -> AMBIGUOUS
    missing2 = [_del_ob("    pass")]
    r2 = propose_deletion_application(resolved, missing2)
    assert r2.status == STATUS_AMBIGUOUS
    assert "multiple times" in r2.certificate["reason"]


def test_rr26_21_malformed_lines_skip_partial_stays_applied_rollback_hash_is_real():
    """RR26-21 (Leg B adopted — fails pre-fix; Leg A REJECTED with this
    pin as the freeze): (B) a non-STRING obligation line (an int line
    number misread as line text) crashed at .strip() and the blanket
    except laundered it into BLOCKED 'internal error' with an EMPTY
    before_hash — a hash field that sometimes isn't a hash, breaking
    the certificate's audit contract. A malformed record is now SKIPPED
    (never str-coerced: a coerced 999 matching a literal '999' line
    would delete on a guess, and this primitive's law is
    exact-match-or-nothing), the hash initializes BEFORE the try, and
    a genuine internal error carries the REAL pre-state hash. (A)
    REJECTED both legs, frozen here: blank-line obligations never occur
    (the producer's own channel filter classifies them 'formatting' and
    skips — probed), and PARTIAL application stays APPLIED — every
    removal is exact-matched and brace-checked on its own, the only
    caller claims closed_obligations per-obligation (the residue rides
    _remaining to the next rung), and remaining_obligations stays the
    honest channel (RR14-11); downgrading to BLOCKED would discard the
    sound partial edit wholesale."""
    from types import SimpleNamespace
    import hashlib
    from capybase.deletion_union import propose_deletion_application

    text = "present_line\nkeep_line"
    # Leg B: the malformed record skips (pre-fix: BLOCKED 'internal
    # error' with before_hash='') — alone it is not actionable
    ob_bad = SimpleNamespace(status="DROPPED_DELETION", line=999)
    r = propose_deletion_application("some_text", [ob_bad])
    assert r.status == "NOT_APPLICABLE"
    assert "no dropped-deletion" in r.certificate["reason"]
    # in a MIXED batch the valid deletion still fires
    ob1 = SimpleNamespace(status="DROPPED_DELETION", line="present_line")
    r2 = propose_deletion_application(text, [ob_bad, ob1])
    assert r2.status == "APPLIED" and r2.text == "keep_line"
    assert r2.certificate["closed_obligations"] == ["present_line"]

    # the rollback certificate carries the REAL hash: an iterable that
    # fails mid-loop forces the transactional except (pre-fix: '')
    def exploding():
        yield SimpleNamespace(status="DROPPED_DELETION",
                              line="present_line")
        raise RuntimeError("boom mid-batch")
    r3 = propose_deletion_application(text, exploding())
    assert r3.status == "BLOCKED"
    assert r3.certificate["before_hash"] == hashlib.sha256(
        text.encode("utf-8")).hexdigest()[:16]

    # Leg A freeze: partial application stays APPLIED with the honest
    # count — closed names exactly what it deleted, remaining the rest
    ob2 = SimpleNamespace(status="DROPPED_DELETION", line="absent_line")
    rp = propose_deletion_application(text, [ob1, ob2])
    assert rp.status == "APPLIED"
    assert rp.text == "keep_line"
    assert rp.certificate["remaining_obligations"] == 1
    assert rp.certificate["closed_obligations"] == ["present_line"]

    # review residual (fails pre-residual-fix): a NON-STR resolved_text
    # escaped run() uncaught — the hoisted before_hash sat outside every
    # handler (AttributeError 'int' object has no attribute 'encode'),
    # violating the never-raises contract; it declines as BLOCKED now
    r_ns = propose_deletion_application(123, [ob1])
    assert r_ns.status == "BLOCKED"
