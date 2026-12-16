"""Tests for the deterministic import-union editor (``capybase.import_union``).

Covers the §15 test matrix from the structural-merge-layer analysis:
grouped+grouped, grouped+separate, nested groups, ``self``, aliases,
duplicate-identical, same-name-different-path (collision), ``_`` alias
coexistence, globs, ``pub use``, ``cfg`` attributes, comments-in-group,
deletion-vs-addition, branch-formatting-difference, idempotency, and the
local-validity round-trip / brace-balance ``BLOCKED`` path.

Also covers the integration with change_accounting: a BranchObligation set
that mirrors what the orchestrator actually feeds in (a candidate that
copied one side and dropped an import leaf).
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.import_union import (
    ImportLeaf,
    ImportUnionResult,
    parse_use_leaves,
    propose_import_union,
    STATUS_APPLIED,
    STATUS_NOT_APPLICABLE,
    STATUS_BLOCKED,
    STATUS_AMBIGUOUS,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ob(line: str, *, exclusive: bool = False, operation: str = "added") -> BranchObligation:
    """A BranchObligation for a missing import line, as the orchestrator builds."""
    return BranchObligation(
        line=line,
        status="MISSING",
        side="replayed",
        operation=operation,
        exclusive=exclusive,
    )


def _leaf(path, binding, kind="name", visibility="", cfg="", alias=""):
    """Build an ImportLeaf for direct assertions."""
    return ImportLeaf(
        path=tuple(path) if isinstance(path, (list, tuple)) else (path,),
        binding=binding, visibility=visibility, cfg=cfg, kind=kind, alias=alias,
    )


# ---------------------------------------------------------------------------
# parse_use_leaves — the use-tree parser
# ---------------------------------------------------------------------------


class TestParseUseLeaves:
    """The parser decomposes a single-line ``use`` statement into canonical leaves."""

    def test_grouped_import(self):
        leaves = parse_use_leaves("use util::{MapErrLayer, Oneshot};")
        assert leaves is not None
        assert len(leaves) == 2
        assert leaves[0].path == ("util", "MapErrLayer")
        assert leaves[0].binding == "MapErrLayer"
        assert leaves[0].kind == "name"

    def test_separate_import(self):
        leaves = parse_use_leaves("use util::BoxCloneService;")
        assert leaves is not None
        assert leaves[0].path == ("util", "BoxCloneService")

    def test_deep_path(self):
        leaves = parse_use_leaves("use std::collections::HashMap;")
        assert leaves is not None
        assert leaves[0].path == ("std", "collections", "HashMap")
        assert leaves[0].binding == "HashMap"

    def test_self_in_group(self):
        leaves = parse_use_leaves("use foo::{self, Client};")
        assert leaves is not None
        # self → path (foo,), binding "foo"
        self_leaf = next(l for l in leaves if l.kind == "self")
        assert self_leaf.path == ("foo",)
        assert self_leaf.binding == "foo"
        # Client → path (foo, Client)
        client = next(l for l in leaves if l.binding == "Client")
        assert client.path == ("foo", "Client")

    def test_bare_self(self):
        leaves = parse_use_leaves("use foo::self;")
        assert leaves is not None
        assert leaves[0].kind == "self"
        assert leaves[0].binding == "foo"

    def test_rename(self):
        leaves = parse_use_leaves("use foo::Client as FooClient;")
        assert leaves is not None
        assert leaves[0].path == ("foo", "Client")
        assert leaves[0].binding == "FooClient"
        assert leaves[0].kind == "rename"
        assert leaves[0].alias == "FooClient"

    def test_underscore_alias(self):
        leaves = parse_use_leaves("use foo::Trait as _;")
        assert leaves is not None
        assert leaves[0].path == ("foo", "Trait")
        assert leaves[0].binding == "_"
        assert leaves[0].kind == "rename"
        assert leaves[0].alias == "_"

    def test_glob_parses_as_glob_leaf(self):
        # RR15-31: globs PARSE (kind="glob") — the old parser left the
        # trailing "::" and rejected every glob form; the CODEC still
        # declines glob leaves by policy (contains_glob), but with an
        # honest certificate instead of "unparseable use tree".
        leaves = parse_use_leaves("use foo::*;")
        assert leaves is not None
        assert leaves[0].kind == "glob"
        assert leaves[0].path == ("foo",)
        assert leaves[0].raw_path_text == "foo::*"

    def test_pub_visibility(self):
        leaves = parse_use_leaves("pub use foo::Client;")
        assert leaves is not None
        assert leaves[0].visibility == "pub"

    def test_pub_crate_visibility(self):
        leaves = parse_use_leaves("pub(crate) use foo::Client;")
        assert leaves is not None
        assert leaves[0].visibility == "pub(crate)"

    def test_cfg_attribute(self):
        leaves = parse_use_leaves('#[cfg(feature = "x")] use foo::Client;')
        assert leaves is not None
        assert leaves[0].cfg == '#[cfg(feature = "x")]'

    def test_nested_group_parsed_for_reading(self):
        # Nested groups (``a::{b::{C, D}, E}``) ARE parsed for reading — the
        # parser recurses and produces full-path leaves. The safety concern is
        # about EDITING them (``_merge_into_group_line`` refuses); reading is
        # safe and necessary for collision detection.
        leaves = parse_use_leaves("use crate::a::{b::{C, D}, E};")
        assert leaves is not None
        assert len(leaves) == 3
        paths = {l.path for l in leaves}
        assert ("crate", "a", "b", "C") in paths
        assert ("crate", "a", "b", "D") in paths
        assert ("crate", "a", "E") in paths

    def test_missing_semicolon_returns_none(self):
        assert parse_use_leaves("use foo::{A, B}") is None

    def test_not_a_use_statement(self):
        assert parse_use_leaves("let x = 5;") is None
        assert parse_use_leaves("fn main() {}") is None
        assert parse_use_leaves("") is None

    def test_raw_identifier(self):
        leaves = parse_use_leaves("use foo::r#type;")
        assert leaves is not None
        assert leaves[0].binding == "r#type"

    def test_rename_in_group(self):
        leaves = parse_use_leaves("use foo::{X as Y, Z};")
        assert leaves is not None
        assert len(leaves) == 2
        y = next(l for l in leaves if l.alias == "Y")
        assert y.path == ("foo", "X")
        z = next(l for l in leaves if l.binding == "Z")
        assert z.path == ("foo", "Z")


# ---------------------------------------------------------------------------
# propose_import_union — the §15 cases
# ---------------------------------------------------------------------------


class TestProposeImportUnion:
    """The union proposer's safe-auto-union gate + surgical edit."""

    # --- The canonical convergence case ---

    def test_canonical_group_extend(self):
        """The tokio-style pattern: candidate has ``util::{A, B}``, dropped
        ``util::BoxCloneService``. The group is extended surgically."""
        resolved = "use util::{MapErrLayer, Oneshot};\n\nfn main() {}"
        missing = [_ob("use util::BoxCloneService;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "BoxCloneService" in r.text
        assert "MapErrLayer" in r.text  # existing members preserved
        assert r.text.count("\n") == 2  # line count preserved
        cert = r.certificate
        assert cert["primitive"] == "rust.use_leaf_union/v1"
        assert cert["risk_tier"] == "A"
        # RR33-23: closed_obligations speaks the claim filter's
        # vocabulary (normalized obligation LINES, the four line-
        # keyed siblings' channel); the leaf paths ride closed_paths.
        assert "use util::BoxCloneService;" in cert["closed_obligations"]
        assert "util::BoxCloneService" in cert["closed_paths"]
        assert cert["preconditions"]["binding_collision"] is False
        assert cert["before_hash"] != cert["after_hash"]

    def test_group_extend_preserves_member_order(self):
        """Existing group members keep their order; the new leaf is appended."""
        resolved = "use util::{Alpha, Beta};\nfn main(){}"
        missing = [_ob("use util::Gamma;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        line0 = r.text.split("\n")[0]
        # Alpha and Beta preserved in order, Gamma appended.
        assert line0.index("Alpha") < line0.index("Beta") < line0.index("Gamma")

    def test_group_extend_preserves_formatting(self):
        """Spaced-out groups (``{ A , B }``) keep their spacing style."""
        resolved = "use util::{ MapErrLayer , Oneshot };\nfn main(){}"
        missing = [_ob("use util::BoxCloneService;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        line0 = r.text.split("\n")[0]
        # The existing spaced style is preserved; the new member is appended.
        assert "MapErrLayer" in line0 and "Oneshot" in line0 and "BoxCloneService" in line0

    # --- Grouped + separate ---

    def test_separate_line_destination(self):
        """When the destination is a separate ``use PATH::X;`` (not a group),
        the missing leaf is added as an adjacent separate ``use`` line."""
        resolved = "use util::MapErrLayer;\nfn main(){}"
        missing = [_ob("use util::Oneshot;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "use util::MapErrLayer;" in r.text
        assert "use util::Oneshot;" in r.text
        # The new line is AFTER the destination (imports cluster).
        assert r.text.index("MapErrLayer") < r.text.index("Oneshot;")

    # --- self, aliases ---

    def test_self_plus_name_addition(self):
        """``use util::{self, MapErrLayer}`` + missing ``util::Oneshot`` → the
        ``self`` is preserved and ``Oneshot`` is appended."""
        resolved = "use util::{self, MapErrLayer};\nfn main(){}"
        missing = [_ob("use util::Oneshot;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "self" in r.text
        assert "Oneshot" in r.text

    def test_rename_destination_plus_name_addition(self):
        """A rename destination (``Client as FooClient``) + missing ``NewType``
        → the rename is preserved and ``NewType`` is added (separate line, since
        extending a single-leaf separate use line creates a new line)."""
        resolved = "use util::Client as FooClient;\nfn main(){}"
        missing = [_ob("use util::NewType;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "Client as FooClient" in r.text
        assert "NewType" in r.text

    # --- Duplicate / idempotency ---

    def test_duplicate_identical_is_noop(self):
        """A missing import whose leaves are ALL already present → NOT_APPLICABLE
        (idempotent: nothing to add)."""
        resolved = "use util::{MapErrLayer, Oneshot};\nfn main(){}"
        missing = [_ob("use util::{MapErrLayer, Oneshot};")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE
        assert r.text == resolved  # untouched

    def test_idempotent_reapply(self):
        """Re-running the editor on its own output is a no-op — the inserted
        leaf is no longer 'missing'."""
        resolved = "use util::{MapErrLayer, Oneshot};\nfn main(){}"
        missing = [_ob("use util::BoxCloneService;")]
        r1 = propose_import_union(resolved, missing)
        assert r1.status == STATUS_APPLIED
        # Re-apply on the edited text.
        r2 = propose_import_union(r1.text, missing)
        assert r2.status == STATUS_NOT_APPLICABLE
        assert r2.text == r1.text  # unchanged

    # --- Collisions ---

    def test_collision_same_binding_different_path(self):
        """``a::Client`` present + ``b::Client`` missing → NOT_APPLICABLE (no
        compatible destination with prefix ``b``, and the binding collides)."""
        resolved = "use a::Client;\nfn main(){}"
        missing = [_ob("use b::Client;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE
        assert r.text == resolved

    def test_same_leaf_within_group_is_idempotent(self):
        """RR53-14 (renamed from test_collision_within_group — the name
        promised in-group collision refusal while the body's own
        comment concedes it proves IDEMPOTENCY; both halves were
        subsumed). The REAL binding collision is pinned at
        test_rr_n23_file_wide_binding_collision below."""
        resolved = "use util::{Client};\nfn main(){}"
        missing = [_ob("use util::Client;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE  # already present

    # --- _ alias coexistence ---

    def test_underscore_alias_coexist_same_group(self):
        """Multiple ``Trait as _`` imports from different paths in the same
        group are NOT collisions (``_`` doesn't bind a name) — they coexist."""
        resolved = "use util::{TraitA as _};\nfn main(){}"
        missing = [_ob("use util::TraitB as _;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "TraitA as _" in r.text
        assert "TraitB as _" in r.text

    # --- globs ---

    def test_glob_source_skipped(self):
        """A glob obligation resolves NOT_APPLICABLE and never
        auto-unions. RR53-10: the docstring's causal claim ("a glob is
        not parseable") is FALSE since RR15-31 — globs parse into
        kind="glob" leaves and the CODEC declines by policy
        (contains_glob); the cited "real pin" test_glob_union_declined
        existed nowhere but the citation (a dangling witness); and the
        body was byte-for-byte subsumed by test_rr15_31's tail (the
        identical scenario under the honest policy framing) — this
        shadow now carries the pointer and the policy truth."""
        resolved = "use foo::Bar;\nfn main(){}"
        missing = [_ob("use foo::*;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE
        assert "*" not in r.text  # no glob added (unqualified, RR44-16)

    # --- pub / visibility ---

    def test_pub_visibility_match(self):
        """``pub use util::{A, B}`` + ``pub use util::C`` → matched visibility,
        unioned."""
        resolved = "pub use util::{A, B};\nfn main(){}"
        missing = [_ob("pub use util::C;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert r.text.split("\n")[0].startswith("pub use")

    def test_pub_crate_visibility_match(self):
        resolved = "pub(crate) use util::{A, B};\nfn main(){}"
        missing = [_ob("pub(crate) use util::C;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED

    def test_visibility_mismatch_refused(self):
        """``pub use util::Client`` + private ``use util::NewType`` → visibility
        mismatch → NOT_APPLICABLE (safety)."""
        resolved = "pub use foo::Client;\nfn main(){}"
        missing = [_ob("use foo::NewType;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    # --- cfg ---

    def test_cfg_match(self):
        """Same ``#[cfg(...)]`` on source and destination → cfg domains match,
        unioned."""
        resolved = '#[cfg(feature = "x")] use util::{A, B};\nfn main(){}'
        missing = [_ob('#[cfg(feature = "x")] use util::C;')]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert '#[cfg(feature = "x")]' in r.text
        assert "C" in r.text

    def test_cfg_mismatch_refused(self):
        """Destination gated by cfg, source not (or vice versa) → different cfg
        domains → NOT_APPLICABLE (the unconditional import changes semantics)."""
        resolved = '#[cfg(feature = "x")] use util::A;\nfn main(){}'
        missing = [_ob("use util::B;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    # --- RR-N-23: file-wide bindings + per-leaf gates ---

    def test_rr_n23_file_wide_binding_collision(self):
        """RR-N-23 leg 1: the collision check was DESTINATION-LOCAL —
        ``a::Client`` on its own line plus ``b::{X}`` as the
        destination meant the b-group's leaves bound no ``Client``,
        and the union merged ``b::Client`` in beside the standing
        ``a::Client`` (the ambiguous re-import, E0252). The check
        now scans every use line in the file — presence already
        was file-wide (already_present); the asymmetry was the
        defect. The declined certificate carries the engine's
        unresolved item names (the codec's precondition flags ride
        the APPLIED certificate only — the wire contract)."""
        resolved = "use a::Client;\nuse b::{X};\nfn main(){}"
        missing = [_ob("use b::Client;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE
        assert r.text == resolved          # nothing inserted
        assert any("b::Client" in u
                   for u in r.certificate["unresolved"])

    def test_rr_n23_mismatch_leaf_does_not_poison_later_leaves(self):
        """RR-N-23 leg 2: the decline gates read the ACCUMULATED
        precondition state — one visibility-mismatch leaf set
        same_visibility=False and every subsequent leaf declined
        with it (clean unions silently forfeited; the engine holds
        ONE codec across all items). The gate now reads per-leaf
        locals; the CERTIFICATE keeps the accumulation — the
        mismatch is still reported, honestly, after a partial
        apply."""
        resolved = "pub use m1::{A};\nuse m2::{X};\nfn main(){}"
        # leaf 1: private use into a pub destination → mismatch,
        # declined on its own merits; leaf 2: clean group-extend.
        missing = [_ob("use m1::B;"), _ob("use m2::Y;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "m2::Y" in r.text or "Y" in r.text.split("\n")[1]
        assert "A" in r.text                # destination untouched
        cert = r.certificate
        assert cert["preconditions"][
            "same_visibility"] is False     # honest: leaf 1 mismatched
        assert cert["preconditions"][
            "binding_collision"] is False   # honest: no collision
        assert any("m1::B" in u for u in cert["unresolved"])

    # --- nested groups (source and dest) ---

    def test_nested_group_source_skipped(self):
        """A nested-group source (``use a::{b::{C, D}};``) — EVOLVED
        by RR24-14: this pin froze the parser's old incapacity
        ('not parseable → skipped'), but parse_use_leaves long since
        learned to FLATTEN nested groups (leaves C and D extract),
        and RR24-14's computed common-prefix destination matching
        completed the path — the obligation now APPLIES as valid
        flattened separate lines (roundtrip-vetted by the codec's
        own verifier), not silently skipped."""
        resolved = "use a::X;\nfn main(){}"
        missing = [_ob("use a::{b::{C, D}};")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "use a::b::C;" in r.text
        assert "use a::b::D;" in r.text

    def test_nested_group_destination_refused_on_edit(self):
        """Extending a nested-group DESTINATION is refused at edit time (the
        surgical splice can't safely target the right brace — it would hit the
        inner group's closing brace, not the outer's). The group is parsed for
        reading (collision detection works), but ``_merge_into_group_line``
        refuses to edit it."""
        from capybase.import_union import _merge_into_group_line
        dest = "use util::{a::{C, D}, E};"
        dest_leaves = parse_use_leaves(dest)
        assert dest_leaves is not None  # readable
        # A leaf targeting the OUTER group (util) — but dest has nested groups.
        to_add = parse_use_leaves("use util::F;")
        assert to_add is not None
        merged = _merge_into_group_line(dest, dest_leaves, to_add)
        # The edit is refused: nested group present in the body.
        assert merged is None

    # --- no destination ---

    def test_no_destination_use_lines(self):
        """Candidate with NO use statements → NOT_APPLICABLE (nowhere to insert)."""
        resolved = "fn main() {}"
        missing = [_ob("use util::X;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_no_additive_obligations(self):
        """Empty obligation list → NOT_APPLICABLE."""
        r = propose_import_union("use foo::Bar;\nfn main(){}", [])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_exclusive_obligation_ignored(self):
        """An EXCLUSIVE import obligation (a CHOICE, not an addition) is never
        unioned — left for the model."""
        resolved = "use a::Client;\nfn main(){}"
        missing = [_ob("use b::Client;", exclusive=True)]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_non_additive_obligation_ignored(self):
        """A removed-line obligation is not an addition; ignored."""
        resolved = "use a::Client;\nfn main(){}"
        missing = [_ob("use a::Client;", operation="removed")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    # --- certificate / contract ---

    def test_certificate_shape(self):
        """The APPLIED certificate records the transaction for the journal."""
        resolved = "use util::{A, B};\nfn main(){}"
        missing = [_ob("use util::C;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "rust.use_leaf_union/v1"
        assert cert["risk_tier"] == "A"
        # RR33-23: the filter's vocabulary (normalized lines); the
        # leaf path rides the closed_paths forensic key.
        assert cert["closed_obligations"] == ["use util::C;"]
        assert cert["closed_paths"] == ["util::C"]
        assert cert["remaining_obligations"] == 0
        assert isinstance(cert["edits"], list) and len(cert["edits"]) >= 1
        assert set(cert["preconditions"]) == {
            "same_visibility", "same_cfg_domain",
            "binding_collision", "contains_glob",
        }
        assert len(cert["before_hash"]) == 16
        assert len(cert["after_hash"]) == 16
        assert cert["before_hash"] != cert["after_hash"]


# ---------------------------------------------------------------------------
# Robustness / transactional safety
# ---------------------------------------------------------------------------


class TestRobustness:
    """The editor never breaks the resolution loop, even on bad input."""

    def test_none_obligations(self):
        r = propose_import_union("use foo::Bar;\nfn main(){}", None)
        assert r.status == STATUS_NOT_APPLICABLE
        assert r.text == "use foo::Bar;\nfn main(){}"

    def test_empty_resolved_text(self):
        r = propose_import_union("", [_ob("use foo::Bar;")])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_non_use_obligation_ignored(self):
        """A non-import executable line is not an import obligation."""
        resolved = "use foo::Bar;\nfn main(){}"
        missing = [_ob("let x = 5;")]
        r = propose_import_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_internal_error_is_blocked_not_raised(self):
        """A garbage obligation object that would cause an error is caught and
        mapped to BLOCKED — never raised."""
        class Bad:
            channel = "executable"
            operation = "added"
            exclusive = False
            line = None  # defused at the early empty-line filter
        r = propose_import_union("use foo::Bar;\nfn main(){}", [Bad()])
        assert r.status == STATUS_NOT_APPLICABLE

        # RR53-14: the BLOCKED mapping the test NAMES was never
        # exercised — the old Bad was defused at the early filter and
        # the tolerant `in (NOT_APPLICABLE, BLOCKED)` passed on the
        # filtered path. A hostile object that RAISES on attribute
        # access (the engine's never-crash except maps it) pins the
        # real BLOCKED (probed). The status is a real MISSING one: an
        # object without it is waved through by the filter's status leg
        # before its hostile line is ever read.
        class Bad2:
            channel = "executable"
            operation = "added"
            status = "MISSING"
            exclusive = False
            @property
            def line(self):
                raise ValueError("hostile obligation")
        r2 = propose_import_union("use foo::Bar;\nfn main(){}", [Bad2()])
        assert r2.status == STATUS_BLOCKED, r2.status


# ---------------------------------------------------------------------------
# Integration: change_accounting → import_union
# ---------------------------------------------------------------------------


class TestChangeAccountingIntegration:
    """The realistic flow: derive_missing_obligations feeds propose_import_union."""

    def test_convergence_case_recovered(self):
        """The exact pattern from the Rust shadow run: the model copied CURRENT
        (which has ``util::{MapErrLayer, Oneshot}``), dropping REPLAYED's
        ``util::BoxCloneService``. Change-accounting flags the missing import;
        the union editor inserts it."""
        base = "use util::{MapErrLayer, Oneshot};\n\nfn main() { /* uses Oneshot */ }"
        current = "use util::{MapErrLayer, Oneshot};\n\nfn main() { /* uses Oneshot */ }"
        # REPLAYED added BoxCloneService to the group.
        replayed = "use util::{MapErrLayer, Oneshot, BoxCloneService};\n\nfn main() { /* uses Oneshot */ }"
        # The model copied CURRENT verbatim.
        resolved = current
        from capybase.change_accounting import derive_missing_obligations
        obligations = derive_missing_obligations(base, current, replayed, resolved)
        assert any("BoxCloneService" in o.line for o in obligations)
        r = propose_import_union(resolved, obligations)
        assert r.status == STATUS_APPLIED
        assert "BoxCloneService" in r.text
        assert "MapErrLayer" in r.text and "Oneshot" in r.text

    def test_pure_comment_change_not_an_import_obligation(self):
        """When the dropped side's only change is a comment, change-accounting
        defers it; no import obligation reaches the union editor."""
        base = "use foo::Bar;\n\n// old comment\nfn main(){}"
        current = "use foo::Bar;\n\n// old comment\nfn main(){}"
        replayed = "use foo::Bar;\n\n// new comment\nfn main(){}"
        resolved = current
        from capybase.change_accounting import derive_missing_obligations
        obligations = derive_missing_obligations(base, current, replayed, resolved)
        # Comment-only changes are deferred, not executable obligations.
        assert obligations == []
        r = propose_import_union(resolved, obligations)
        assert r.status == STATUS_NOT_APPLICABLE


# ---------------------------------------------------------------------------
# RR-N-59/60 — a nested ``use`` keeps its indentation. The old parse
# absorbed the leading whitespace and both reconstructors rebuilt from
# empty, moving indented use lines to column 0 on modification and
# inserting column-0 lines inside indented blocks.
# ---------------------------------------------------------------------------

def test_rr_n60_group_merge_keeps_indent():
    """The merge leg: extending an indented group inside ``mod tests``
    rebuilt the line at column 0 (the parse's ^\\s* absorbed the
    indent; _reconstruct_head started empty)."""
    resolved = "mod tests {\n    use util::{Alpha, Beta};\n}\n"
    r = propose_import_union(resolved, [_ob("use util::Gamma;")])
    assert r.status == STATUS_APPLIED
    merged = next(l for l in r.text.splitlines() if "Gamma" in l)
    assert merged == "    use util::{Alpha, Beta, Gamma};", merged


def test_rr_n60_separate_add_keeps_indent():
    """The add-line leg: a new ``use`` adjacent to an indented
    separate destination was constructed at column 0 — a top-level
    statement spliced inside the indented block."""
    resolved = "mod tests {\n    use util::Alpha;\n}\n"
    r = propose_import_union(resolved, [_ob("use util::Beta;")])
    assert r.status == STATUS_APPLIED
    added = next(l for l in r.text.splitlines() if "Beta" in l)
    assert added == "    use util::Beta;", added


# ---------------------------------------------------------------------------
# REVIEW-REPORT §5.3 item 2 — the typed use-header model. The bare 5-tuple
# crossed a module boundary (file_linker), and RR-N-60's indent prepend
# silently repurposed file_linker's positional parsed[0] — the model freeze.
# ---------------------------------------------------------------------------


def test_s53_2_parsed_use_header_typed_model():
    """The parse returns ParsedUseHeader (a NamedTuple): named access
    works at the cross-module boundary, the field order is frozen as the
    contract, and positional unpacking stays byte-identical (the zero-
    behavior migration — every in-module unpack site unchanged)."""
    from capybase.import_union import ParsedUseHeader, _parse_visibility_and_attrs
    # the field order IS the contract (an in-module positional unpack
    # depends on it; a reorder must fail this pin, not a live splice)
    assert ParsedUseHeader._fields == ("indent", "vis", "cfg", "body",
                                       "trailing")
    h = _parse_visibility_and_attrs("    pub use std::io;")
    assert isinstance(h, ParsedUseHeader)
    assert h.indent == "    "
    assert h.vis == "pub"
    assert h.cfg == ""
    assert h.body == "std::io"
    assert h.trailing == ";"
    # positional unpacking — the form every in-module consumer uses — is
    # unchanged (NamedTuple is a tuple)
    indent, vis, cfg, body, trailing = h
    assert (indent, vis, cfg, body, trailing) == (
        "    ", "pub", "", "std::io", ";")


def test_s53_2_file_linker_reads_vis_by_name():
    """The boundary hazard frozen shut (the F-01/F-24 getsource wiring
    precedent): file_linker's dedup-visibility read is NAMED access —
    the bare positional index is the demonstrated silent-repurposing
    site (RR-N-60's review turned parsed[0] from the visibility into
    the indent with no error)."""
    import inspect
    from capybase import file_linker
    src = inspect.getsource(file_linker)
    assert "parsed.vis" in src
    assert "parsed[0]" not in src and "parsed[1]" not in src, (
        "file_linker must read the parse result by name, never by "
        "positional index")


# ---------------------------------------------------------------------------
# RR-N-65 — a rename obligation's BINDING rides the added line. The old
# separate-line construction joined the bare path (the alias stripped,
# the wrong symbol imported) and the roundtrip certified it on the PATH
# alone. The glob half of the report is unreachable today — RR53-10
# corrects the old claim here ("no glob form parses"): since RR15-31
# every glob form PARSES as a kind="glob" leaf; what stands is that
# the CODEC declines glob leaves by policy (contains_glob — the
# deliberate interaction-risk stance), so the codec-level auto-union
# path never sees them. The tail law still renders globs so the
# renderer and the parser's model agree.
# ---------------------------------------------------------------------------

def test_rr_n65_rename_leaf_parses_with_its_binding():
    leaves = parse_use_leaves("use std::io::Result as IoResult;")
    assert leaves is not None
    l = leaves[0]
    assert (l.path, l.binding, l.kind, l.alias) == (
        ("std", "io", "Result"), "IoResult", "rename", "IoResult")


def test_rr15_31_glob_forms_parse():
    """RR15-31 supersedes RR-N-65's registered observation ("every
    glob-bearing line is unparseable"): the glob tail now strips its
    trailing separator, every glob form parses as a kind="glob" leaf
    (top-level, star-only, group-embedded — with correctly joined
    raw_path_text), and the CODEC's own glob decline (the deliberate
    interaction-risk policy) is reachable with its contains_glob
    precondition instead of STATUS_AMBIGUOUS "unparseable use tree"."""
    top = parse_use_leaves("use std::collections::hash_map::*;")
    assert top and top[0].kind == "glob" \
        and top[0].path == ("std", "collections", "hash_map") \
        and top[0].raw_path_text == "std::collections::hash_map::*"
    star = parse_use_leaves("use std::*;")
    assert star and star[0].kind == "glob" and star[0].path == ("std",)
    grp = parse_use_leaves("use std::collections::{hash_map::*};")
    assert grp and grp[0].kind == "glob" \
        and grp[0].path == ("std", "collections", "hash_map") \
        and grp[0].raw_path_text == "std::collections::hash_map::*"
    # a glob BEFORE the tail is a different, still-refused shape
    assert parse_use_leaves("use crate::mod::*::sub;") is None
    # the codec declines globs BY POLICY, certificate-honest
    from types import SimpleNamespace as NS
    from capybase.import_union import propose_import_union
    ob = NS(line="use std::io::*;", operation="added",
            status="MISSING", exclusive=False)
    r = propose_import_union("use std::fmt;\nfn main() {}\n", [ob])
    assert r.status == "NOT_APPLICABLE"  # the policy decline
    assert r.text == "use std::fmt;\nfn main() {}\n"  # untouched


def test_rr_n65_rename_obligation_keeps_its_alias():
    """THE victim: the separate-line fallback stripped ``as IoResult``
    and certified STATUS_APPLIED — the file references IoResult, the
    import binds Result (E0412; E0252 if Result was already bound)."""
    r = propose_import_union(
        "use std::io::Error;\nfn f() {}\n",
        [_ob("use std::io::Result as IoResult;")])
    assert r.status == STATUS_APPLIED
    added = next(l for l in r.text.splitlines() if "Result" in l)
    assert added == "use std::io::Result as IoResult;", added


def test_rr_n65_alias_and_indent_together():
    """RR-N-60's indent fix survives the alias fix: the indented
    destination yields an indented rename line."""
    r = propose_import_union(
        "mod tests {\n    use std::io::Error;\n    fn f() {}\n}\n",
        [_ob("use std::io::Result as IoResult;")])
    assert r.status == STATUS_APPLIED
    added = next(l for l in r.text.splitlines() if "Result" in l)
    assert added == "    use std::io::Result as IoResult;", added


def test_rr_n65_roundtrip_demands_the_full_leaf_identity():
    """The certification leg: the path-only roundtrip true-confirmed an
    alias-stripped line (``use std::io::Result;`` parses back to the
    same PATH the rename obligation closed). Full identity — (path,
    alias, kind) — declines; a matching rename line confirms; the
    plain-name closure still confirms (kind rides the key, so a glob
    closure could never be satisfied by a name import)."""
    from capybase.import_union import _roundtrip_confirms
    rename = _leaf(["std", "io", "Result"], "IoResult",
                   kind="rename", alias="IoResult")
    # the alias-STRIPPED text: same path, wrong leaf — must NOT confirm
    assert _roundtrip_confirms(
        "use std::io::Error;\nuse std::io::Result;\n", [rename]) is False
    # the true rename line confirms
    assert _roundtrip_confirms(
        "use std::io::Result as IoResult;\n", [rename]) is True
    plain = _leaf(["std", "io", "Error"], "Error")
    assert _roundtrip_confirms(
        "use std::io::Error;\n", [plain]) is True


def test_rr14_28_scoped_visibility_preserved_verbatim():
    """RR14-28 (fails pre-fix): the old normalization special-cased
    pub(crate) and STRIPPED parens from every other scope —
    pub(super) became the invalid token `pubsuper`, the rendered
    `pubsuper use ...` failed the round-trip parse, and the union
    rolled back BLOCKED. The visibility is kept verbatim
    (whitespace-collapsed); pub(super)/pub(self)/pub(in path) are
    legal Rust grammar and a symmetric scoped union APPLIES."""
    from capybase.import_union import (
        propose_import_union, _parse_visibility_and_attrs as P)
    from types import SimpleNamespace as NS
    for line, vis in (
            ("pub(super) use a::B;", "pub(super)"),
            ("pub(self) use a::B;", "pub(self)"),
            ("pub(in crate::svc) use a::B;", "pub(in crate::svc)"),
            ("pub use a::B;", "pub"),
            ("pub(crate) use a::B;", "pub(crate)"),
            ("use a::B;", "")):
        assert P(line).vis == vis, line
    # end-to-end: the symmetric scoped union applies, visibility intact
    ob = NS(line="pub(super) use crate::model::NewType;",
            operation="added", status="MISSING", exclusive=False)
    cand = "pub(super) use crate::model::{Config};\nfn main() {}\n"
    r = propose_import_union(cand, [ob])
    assert r.status == "APPLIED"
    assert "pub(super) use crate::model::{Config, NewType};" in r.text


def test_rr20_75_leading_root_colon_paths_parse():
    """RR20-75 (fails pre-fix): a leading `::` is Rust's
    root/uniform-path marker (use ::std::sync::Arc; — macro-generated
    and root-disambiguated code), but _path_segments split it into an
    EMPTY first segment and declined — the whole import block went
    unparseable and a 100% deterministic merge fell NOT_APPLICABLE
    (probe pre-fix through the real propose_import_union: a
    root-colon candidate OR a root-colon obligation both declined
    while the plain-path control APPLIED). Exactly two leading colons
    are the marker and are stripped; single/triple colons stay
    malformed and decline."""
    from capybase.import_union import (
        _path_segments, parse_use_leaves, propose_import_union,
        STATUS_APPLIED,
    )
    from capybase.change_accounting import BranchObligation, classify_channel

    assert _path_segments("::std::collections::HashMap") == \
        ["std", "collections", "HashMap"]
    assert _path_segments("::serde") == ["serde"]
    # malformed colon shapes still decline (conservative)
    assert _path_segments(":std") is None
    assert _path_segments(":::std") is None
    assert _path_segments("std::") is None
    leaves = parse_use_leaves("use ::std::sync::Mutex;")
    assert leaves and leaves[0].path == ("std", "sync", "Mutex")
    group = parse_use_leaves("use ::serde::{Deserialize, Serialize};")
    assert group and [l.binding for l in group] == ["Deserialize",
                                                    "Serialize"]

    def ob(line):
        return BranchObligation(
            line=line, status="MISSING",
            side="replayed", operation="added", exclusive=False)

    # both legs through the real entry: root-colon candidate block,
    # and plain candidate with a root-colon obligation
    r1 = propose_import_union(
        "use ::std::sync::Arc;\n", [ob("use ::std::sync::Mutex;")])
    assert r1.status == STATUS_APPLIED
    assert "Mutex" in r1.text
    r2 = propose_import_union(
        "use std::sync::Arc;\n", [ob("use ::std::sync::Mutex;")])
    assert r2.status == STATUS_APPLIED
    assert "Mutex" in r2.text


def test_rr21_13_raw_path_text_keeps_its_delimiters():
    """RR21-13 (fails pre-fix): two composition sites concatenated
    the accumulated raw_prefix onto child paths WITHOUT the '::'
    delimiter — the brace-group prefix glued "std"+"io" into "stdio"
    (corrupting every leaf under a nested group: probe pre-fix
    'use std::{io::{self, Read}}' -> raws 'stdioself'/'stdio::Read')
    and the self leaf glued "std::io"+"self" into "std::ioself".
    path/binding were always correct (the dedup channel keys on the
    path tuple — calibrated); raw_path_text is the display/splice
    text and now reads like Rust."""
    from capybase.import_union import parse_use_leaves
    leaves = parse_use_leaves("use std::{io::{self, Read}};")
    assert [(l.kind, l.raw_path_text) for l in leaves] == [
        ("self", "std::io::self"), ("name", "std::io::Read")]
    assert [l.path for l in leaves] == [
        ("std", "io"), ("std", "io", "Read")]
    assert parse_use_leaves("use std::{io::self};")[0].raw_path_text == \
        "std::io::self"
    assert parse_use_leaves(
        "use std::io::{self, Read};")[0].raw_path_text == \
        "std::io::self"
    # deep nesting rides the same law
    deep = parse_use_leaves("use a::b::{c::d::{e, f}, g};")
    assert [l.raw_path_text for l in deep] == [
        "a::b::c::d::e", "a::b::c::d::f", "a::b::g"]
    # single-level groups unchanged (always correct)
    pair = parse_use_leaves("use std::{io, fs};")
    assert [l.raw_path_text for l in pair] == ["std::io", "std::fs"]


def test_rr24_13_presence_is_full_identity_over_every_leaf():
    """RR24-13 (fails pre-fix): already_present matched the FIRST
    leaf's PATH alone — a renamed alias read present under its
    unaliased twin (Display as FmtDisplay vs plain Display → the
    obligation dropped, E0412 at every FmtDisplay reference) and a
    brace group with its first leaf present discarded the missing
    siblings (use io::{Read, Write} with Read present dropped
    Write). Presence is now (path, alias, kind) identity over
    EVERY leaf of the item — all must be present."""
    from capybase.import_union import _import_codec
    codec = _import_codec()
    text = "use std::fmt::Display;\nuse std::io::Read;\n"
    # leg 1: the renamed alias is NOT present under its twin
    assert codec.already_present(
        text, "use std::fmt::Display as FmtDisplay;") is False
    # leg 2: the group with a missing sibling is NOT present
    assert codec.already_present(
        text, "use std::io::{Read, Write};") is False
    # controls: genuinely-present shapes still read present
    assert codec.already_present(text, "use std::io::Read;") is True
    assert codec.already_present(
        "use std::fmt::Display as F;\n",
        "use std::fmt::Display as F;") is True
    # a renamed twin does NOT satisfy a PLAIN obligation either
    # (the identity is symmetric — the alias is part of it)
    assert codec.already_present(
        "use std::fmt::Display as F;\n",
        "use std::fmt::Display;") is False
    # and the missing-name shape stays not-present
    assert codec.already_present(text, "use std::io::Write;") is False


def test_rr24_14_the_longest_common_prefix_wins():
    """RR24-14 — the report's exact PoC CALIBRATED to
    NON-REPRODUCING (its step 3 invented a match the condition
    never produced: an exact-head line was already picked, live
    probe pre-fix), but the disease was real one layer down: the
    tie-break was DEAD CODE. match_len was the constant len(prefix)
    — never varying, so the docstring's own 'prefer the longest
    matching prefix' law could not execute (first match always
    won) — and a destination sharing only a PARTIAL path head was
    never a candidate (None → a separate use line where rustfmt's
    grouping merges it). The common-prefix length is now COMPUTED
    per destination: partial overlaps are candidates, the deepest
    wins, no overlap stays None."""
    from capybase.import_union import _best_destination
    dest = ["use std::collections::BTreeMap;",
            "use std::collections::hash_map::{Entry};"]
    # exact-head destinations: the most specific still wins (this
    # also worked pre-fix — the report's PoC, verified)
    assert _best_destination(
        dest, ("std", "collections", "hash_map")) == \
        "use std::collections::hash_map::{Entry};"
    # deeper beats shallower ACROSS partial overlaps (the live
    # tie-break the old dead code could not express)
    assert _best_destination(
        ["use std::x::q;", "use std::collections::hash_map::E;"],
        ("std", "collections", "hash_map")) == \
        "use std::collections::hash_map::E;"
    # a partial-overlap-only destination is now a candidate
    # (pre-fix: None — the merge fell back to a separate line)
    assert _best_destination(
        ["use std::collections::BTreeMap;"],
        ("std", "collections", "hash_map")) == \
        "use std::collections::BTreeMap;"
    # equal depth keeps the deterministic first match
    assert _best_destination(
        ["use a::b::X;", "use a::b::c::Y;"], ("a", "b")) == \
        "use a::b::X;"
    # no overlap at all still declines
    assert _best_destination(
        ["use tokio::sync::mpsc;"], ("std", "io")) is None


def test_a_group_obligation_is_closed_once():
    """The certificate's ``closed_obligations`` is named by obligation and
    was built by closure: a ``use`` line bringing two leaves had each
    leaf's closure append the line, so one obligation was certified
    closed twice. The only product reader dedups the list; a reader of
    the journal's certificate does not. Closed once per obligation, in
    first-closed order; the leaf paths keep the per-closure grain."""
    r = propose_import_union(
        "use std::io;\nfn main(){}", [_ob("use std::io::{Read, Write};")])
    assert r.status == STATUS_APPLIED
    assert r.certificate["closed_obligations"] == [
        "use std::io::{Read, Write};"]
    assert r.certificate["closed_paths"] == [
        "std::io::Read", "std::io::Write"]
