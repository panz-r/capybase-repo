"""Tests for the deterministic attribute/meta-list union editor."""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation
from capybase.attribute_meta_union import propose_attribute_meta_union
from capybase.import_union import STATUS_APPLIED, STATUS_NOT_APPLICABLE


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel="directive", status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


class TestProposeAttributeMetaUnion:

    def test_builtin_derive_union(self):
        """Two divergent #[derive(...)] with built-in traits → union."""
        resolved = "#[derive(Debug, Clone)]\nstruct S { x: u32 }"
        missing = [_ob("#[derive(Debug, PartialEq)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "PartialEq" in r.text
        assert "Debug" in r.text and "Clone" in r.text  # preserved
        assert "risk_flags" not in r.certificate  # all built-in

    def test_external_derive_tier_b(self):
        """External (non-built-in) derives get a risk_flag."""
        resolved = "#[derive(Debug)]\nstruct S {}"
        missing = [_ob("#[derive(Serialize)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "Serialize" in r.text
        assert "risk_flags" in r.certificate
        assert any("Serialize" in f for f in r.certificate["risk_flags"])

    def test_allow_lint_union(self):
        """#[allow(...)] lists union when lint level matches."""
        resolved = "#[allow(dead_code)]\nfn main(){}"
        missing = [_ob("#[allow(unused_variables)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "dead_code" in r.text
        assert "unused_variables" in r.text

    def test_warn_lint_union(self):
        """#[warn(...)] lists union when lint level matches."""
        resolved = "#[warn(unused_imports)]\nfn main(){}"
        missing = [_ob("#[warn(deprecated)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert "deprecated" in r.text

    def test_deny_never_unioned(self):
        """#[deny(...)] is never unioned (cannot be overridden)."""
        resolved = "#[deny(unsafe_code)]\nfn main(){}"
        missing = [_ob("#[deny(unused_variables)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_forbid_never_unioned(self):
        """#[forbid(...)] is never unioned."""
        resolved = "#[forbid(unsafe_code)]\nfn main(){}"
        missing = [_ob("#[forbid(unused_variables)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_cfg_never_unioned(self):
        """#[cfg(...)] is opaque — never unioned."""
        resolved = '#[cfg(feature = "x")]\nfn main(){}'
        missing = [_ob('#[cfg(feature = "y")]')]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_repr_never_unioned(self):
        """#[repr(...)] is opaque — never unioned."""
        resolved = "#[repr(C)]\nstruct S {}"
        missing = [_ob("#[repr(packed)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_lint_level_mismatch_refused(self):
        """#[allow(x)] + #[deny(x)] are different levels → NOT_APPLICABLE."""
        resolved = "#[allow(dead_code)]\nfn main(){}"
        missing = [_ob("#[deny(dead_code)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_idempotent_reapply(self):
        resolved = "#[derive(Debug)]\nstruct S {}"
        missing = [_ob("#[derive(Clone)]")]
        r1 = propose_attribute_meta_union(resolved, missing)
        assert r1.status == STATUS_APPLIED
        r2 = propose_attribute_meta_union(r1.text, missing)
        assert r2.status == STATUS_NOT_APPLICABLE
        assert r2.text == r1.text

    def test_all_traits_already_present(self):
        """When all derive traits are already in the candidate, NOT_APPLICABLE."""
        resolved = "#[derive(Debug, Clone, Serialize)]\nstruct S {}"
        missing = [_ob("#[derive(Clone, Serialize)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_certificate_shape(self):
        resolved = "#[derive(Debug)]\nstruct S {}"
        missing = [_ob("#[derive(Clone)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "rust.attribute_meta_union/v1"
        assert cert["risk_tier"] == "A"
        assert len(cert["before_hash"]) == 16
        assert len(cert["after_hash"]) == 16

    def test_ignores_non_directive_obligations(self):
        """Executable obligations are not acted on."""
        resolved = "#[derive(Debug)]\nstruct S {}"
        missing = [BranchObligation(
            line="let x = 5;", channel="executable", status="MISSING",
            side="replayed", operation="added", exclusive=False,
        )]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_rr_n48_context_anchors_derive_to_its_container(self):
        """RR-N-48: the union site is anchored to the container the
        missing attribute sat on in the other side — the old first-match
        spliced Metrics' Default into Config's derive (an unwanted derive
        that may not compile, the target never receiving it). With the
        other side's text, Default lands on Metrics and Config is
        byte-identical. (Fails pre-fix: other_side_text didn't exist.)"""
        resolved = (
            "#[derive(Debug, Clone)]\npub struct Config {\n"
            "    pub name: String,\n}\n"
            "\n"
            "#[derive(Debug)]\npub struct Metrics {\n"
            "    pub count: u64,\n}\n"
        )
        other = (
            "#[derive(Debug, Clone)]\npub struct Config {\n"
            "    pub name: String,\n}\n"
            "\n"
            "#[derive(Debug, Default)]\npub struct Metrics {\n"
            "    pub count: u64,\n}\n"
        )
        missing = [_ob("#[derive(Debug, Default)]")]
        r = propose_attribute_meta_union(
            resolved, missing, other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "#[derive(Debug, Clone)]\npub struct Config {" in r.text
        assert "#[derive(Debug, Default)]\npub struct Metrics {" in r.text

    def test_rr_n48_ambiguous_sites_decline_without_context(self):
        """Without the other side's text, a candidate with MULTIPLE
        attribute sites declines — the site is undecidable, and the old
        first-match corrupted the wrong struct. Single-site files (every
        pre-existing pin) still union."""
        resolved = (
            "#[derive(Debug, Clone)]\npub struct Config {\n"
            "    pub name: String,\n}\n"
            "\n"
            "#[derive(Debug)]\npub struct Metrics {\n"
            "    pub count: u64,\n}\n"
        )
        missing = [_ob("#[derive(Debug, Default)]")]
        r = propose_attribute_meta_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_rr_n48_context_anchors_lint_to_its_item(self):
        """The lint leg shares the anchoring: a missing #[allow] for the
        SECOND fn lands on the second fn's line — not the first's."""
        resolved = (
            "#[allow(dead_code)]\nfn a() {}\n"
            "\n"
            "#[allow(dead_code)]\nfn b() {}\n"
        )
        other = (
            "#[allow(dead_code)]\nfn a() {}\n"
            "\n"
            "#[allow(dead_code, unused_imports)]\nfn b() {}\n"
        )
        missing = [_ob("#[allow(dead_code, unused_imports)]")]
        r = propose_attribute_meta_union(
            resolved, missing, other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "#[allow(dead_code)]\nfn a() {" in r.text
        assert "#[allow(dead_code, unused_imports)]\nfn b() {" in r.text


def test_rr10_46_rust_comments_and_the_inner_bang():
    """RR10-46 (fails pre-fix): the attribute regexes anchored the
    trailing comment as Python '#...' — a Rust trailing comment
    ('#[derive(Debug)] // serialize') matched the LOOSE change-
    accounting gate but not the STRICT codec regex, and the union
    crashed with AttributeError on None.group. The reconstructions
    also hardcoded '#[' — an inner '#![allow(...)]' site rebuilt as an
    OUTER attribute (a syntax error at crate root). Comments are Rust
    '//' now, the bang is captured and reproduced, and the anchor's
    attribute-stack walk recognizes inner '#![' sites."""
    from capybase.attribute_meta_union import _attribute_codec
    codec = _attribute_codec()
    # VICTIM 1: commented derive — unions, comment and spacing intact
    out = codec.try_edit("#[derive(Debug)] // serialize\nfn f() {}\n",
                         "#[derive(Clone)]",
                         "#[derive(Clone)]\nfn f() {}\n")
    assert out is not None, "the commented derive must not crash or decline"
    assert out[2] == "#[derive(Debug, Clone)] // serialize\n"
    # VICTIM 2: INNER lint — the bang survives the reconstruction
    out2 = codec.try_edit("#![allow(dead_code)]\nfn f() {}\n",
                          "#![allow(unused)]",
                          "#![allow(unused)]\nfn f() {}\n")
    assert out2 is not None, "an inner lint site must union"
    assert out2[2] == "#![allow(dead_code, unused)]\n"
    # a commented lint line keeps its comment
    out3 = codec.try_edit("#[allow(dead_code)] // keep\nfn f() {}\n",
                          "#[allow(unused)]",
                          "#[allow(unused)]\nfn f() {}\n")
    assert out3[2] == "#[allow(dead_code, unused)] // keep\n"


def test_rr13_15_trailing_tokens_decline_not_crash():
    """RR13-15 (fails pre-fix with AttributeError): the LOOSE
    change-accounting derive gate has no end anchor, so a derive line
    with trailing tokens (a struct header on the same line) entered
    the union — the STRICT codec regex (end-anchored since RR10-46)
    returned None and .group(3) crashed with an unhandled
    AttributeError. The strict-miss shape declines the union."""
    from capybase.attribute_meta_union import _attribute_codec
    codec = _attribute_codec()
    out = codec.try_edit(
        "#[derive(Debug)]\nfn f() {}\n",
        "#[derive(Clone)] pub struct Foo {",
        "#[derive(Clone)] pub struct Foo {\nfn f() {}\n")
    assert out is None
    # CONTROL: the clean single-attribute line still unions
    out2 = codec.try_edit("#[derive(Debug)]\nfn f() {}\n",
                          "#[derive(Clone)]",
                          "#[derive(Clone)]\nfn f() {}\n")
    assert out2 is not None


def test_rr14_18_interleaved_docs_ride_the_attribute_stack():
    """RR14-18 (fails pre-fix): the stack walk treated doc comments as
    stack terminators — walking DOWN stopped at a /// and made the
    COMMENT the anchor (not the declaration), and walking UP broke at
    a /// between the derive and the item, never inspecting the
    derive above it — idiomatic interleaved stacks declined the union
    and the obligation derive was dropped. Comments ride the stack
    both ways now."""
    from capybase.attribute_meta_union import _attribute_codec
    codec = _attribute_codec()

    def merged(cand, ob, ctx):
        out = codec.try_edit(cand, ob, ctx)
        if out is None:
            return None
        s, e, r = out
        return cand[:s] + r + cand[e:]

    # victim 1: the candidate's own doc sits between its derive and
    # the struct (walk-UP broke at the ///)
    ctx = "#[derive(Debug)]\npub struct Config {\n    timeout: u32,\n}\n"
    cand = ("#[derive(Clone)]\n/// Configuration settings.\n"
            "pub struct Config {\n    timeout: u32,\n}\n")
    m = merged(cand, "#[derive(Debug)]\n", ctx)
    assert m is not None and m.splitlines()[0] == "#[derive(Clone, Debug)]"
    # victim 2: the context's stack carries the doc (walk-DOWN made
    # the comment the anchor, absent from the plain candidate)
    ctx3 = "#[derive(Debug)]\n/// doc line.\npub struct Config {\n}\n"
    cand3 = "#[derive(Clone)]\npub struct Config {\n}\n"
    m3 = merged(cand3, "#[derive(Debug)]\n", ctx3)
    assert m3 is not None and m3.splitlines()[0] == "#[derive(Clone, Debug)]"
    # control: the plain adjacent stack is unchanged
    ctx2 = "#[derive(Debug)]\npub struct Config {\n}\n"
    cand2 = "#[derive(Clone)]\npub struct Config {\n}\n"
    m2 = merged(cand2, "#[derive(Debug)]\n", ctx2)
    assert m2.splitlines()[0] == "#[derive(Clone, Debug)]"


def test_rr15_35_candidate_block_comment_declines_not_crashes():
    """RR15-35: the CANDIDATE leg of RR13-15's law. The loose
    change-accounting gate (_is_derive_attr, no end anchor) admits a
    derive line with a trailing block comment; the STRICT codec regex
    (end-anchored, // or # trailing only) rejects it — and
    _try_union_one_attribute called .group(3) on that None
    (AttributeError, live-probed pre-fix). The codec must DECLINE the
    pair shape, not raise."""
    from capybase.attribute_meta_union import _try_union_one_attribute

    lines = ["#[derive(Debug)] /* flags */\n",
             "struct Client {\n",
             "}\n"]
    context = "#[derive(Debug, Clone)] /* flags */\nstruct Client {\n}\n"
    out = _try_union_one_attribute(lines, "#[derive(Clone)]\n", context, [])
    assert out is None  # structured decline, no exception

    # control: the plain shape (no trailing tokens) still unions
    lines2 = ["#[derive(Debug)]\n", "struct Client {\n", "}\n"]
    out2 = _try_union_one_attribute(lines2, "#[derive(Clone)]\n",
                                    context, [])
    assert out2 is not None
    assert out2[0].strip() == "#[derive(Debug, Clone)]"


def test_rr15_35_wire_outcome_stable():
    """The engine already wrapped the AttributeError into a decline —
    the wire outcome (NOT_APPLICABLE, text untouched) is frozen so the
    fix is provably behavior-neutral at the boundary while removing
    the exception-as-control-flow inside it."""
    from capybase.change_accounting import BranchObligation, classify_channel
    from capybase.attribute_meta_union import propose_attribute_meta_union

    ob = BranchObligation(line="#[derive(Clone)]",
                          channel=classify_channel("#[derive(Clone)]"),
                          status="MISSING", side="replayed",
                          operation="added", exclusive=False)
    resolved = ("#[derive(Debug)] /* flags */\n"
                "struct Client {\n"
                "    x: u8,\n"
                "}\n")
    other = ("#[derive(Debug, Clone)] /* flags */\n"
             "struct Client {\n"
             "    x: u8,\n"
             "}\n")
    r = propose_attribute_meta_union(resolved, [ob], other_side_text=other)
    assert r.status == "NOT_APPLICABLE"
    assert r.text == resolved


def test_rr17_49_a_blank_line_between_stack_and_item_rides_the_stack():
    """RR17-49 (fails pre-fix): rustfmt and hand-written Rust
    routinely separate a derive stack from its item with a blank
    line — the DOWN walk stopped at the blank (anchor None →
    decline) and the UP walk broke at it (derives above never
    inspected), so the anchored union silently degraded to the LLM
    for exactly that formatting. A blank attaches the stack to the
    item (Rust's own attribute semantics); both walks tolerate it."""
    resolved = ("#[derive(Debug)]\n\npub struct Metrics {\n"
                "    pub count: u64,\n}\n")
    other = ("#[derive(Debug, Default)]\n\npub struct Metrics {\n"
             "    pub count: u64,\n}\n")
    r = propose_attribute_meta_union(
        resolved, [_ob("#[derive(Debug, Default)]")],
        other_side_text=other)
    assert r.status == STATUS_APPLIED      # pre-fix: NOT_APPLICABLE
    assert "#[derive(Debug, Default)]" in r.text
    # the item's own lines are byte-preserved around the splice
    assert "pub struct Metrics {" in r.text

    # the blank rides on the CANDIDIDE-side up-walk too: derive
    # above the blank on the target struct's stack is found
    resolved2 = ("#[allow(dead_code)]\n\nfn b() {}\n")
    other2 = ("#[allow(dead_code, unused_imports)]\n\nfn b() {}\n")
    r2 = propose_attribute_meta_union(
        resolved2, [_ob("#[allow(dead_code, unused_imports)]")],
        other_side_text=other2)
    assert r2.status == STATUS_APPLIED
    assert "#[allow(dead_code, unused_imports)]" in r2.text


def test_rr18_50_sibling_attribute_does_not_satisfy_the_target():
    """RR18-50 (fails pre-fix on both legs): whole-file line
    membership was the idempotency gate AND the first context
    occurrence was the anchor — a SIBLING container carrying the
    IDENTICAL attribute line (two structs with #[derive(Debug,
    Clone)]) satisfied the membership check pre-fix ('all directive
    lines already present' — the target never served), and even
    with the check gone the first-occurrence anchor bound the
    sibling's already-complete site and the union died as 'all
    traits already present'. The retry serves the next anchored
    container that actually lacks the traits."""
    resolved = ("#[derive(Debug, Clone)]\n"
                "pub struct ClientConfig {\n    a: u8,\n}\n"
                "\n#[derive(Debug)]\n"
                "pub struct ServerConfig {\n    b: u8,\n}\n")
    other = ("#[derive(Debug, Clone)]\n"
             "pub struct ClientConfig {\n    a: u8,\n}\n"
             "\n#[derive(Debug, Clone)]\n"
             "pub struct ServerConfig {\n    b: u8,\n}\n")
    r = propose_attribute_meta_union(
        resolved, [_ob("#[derive(Debug, Clone)]")],
        other_side_text=other)
    assert r.status == STATUS_APPLIED
    lines = r.text.splitlines()
    sidx = lines.index("pub struct ServerConfig {")
    assert lines[sidx - 1] == "#[derive(Debug, Clone)]"
    cidx = lines.index("pub struct ClientConfig {")
    assert lines[cidx - 1] == "#[derive(Debug, Clone)]"  # untouched

    # the lint sibling leg
    resolved3 = ("#[allow(dead_code, unused)]\nfn a() {}\n"
                 "\n#[allow(dead_code)]\nfn b() {}\n")
    other3 = ("#[allow(dead_code, unused)]\nfn a() {}\n"
              "\n#[allow(dead_code, unused)]\nfn b() {}\n")
    r3 = propose_attribute_meta_union(
        resolved3, [_ob("#[allow(dead_code, unused)]")],
        other_side_text=other3)
    assert r3.status == STATUS_APPLIED
    assert r3.text.splitlines().index("fn b() {}") - 1 >= 0
    assert "unused" in r3.text.splitlines()[
        r3.text.splitlines().index("fn b() {}") - 1]

    # idempotency is the ANCHORED site now: everything truly
    # present on BOTH containers declines honestly
    r2 = propose_attribute_meta_union(
        r.text, [_ob("#[derive(Debug, Clone)]")],
        other_side_text=other)
    assert r2.status == STATUS_NOT_APPLICABLE
    assert (r2.certificate or {}).get("reason") == \
        "no attributes could be safely unioned"


def test_rr18_50_review_two_complete_siblings_then_the_third():
    """REVIEW CATCH on RR18-50: the retry was single-shot — with TWO
    already-complete siblings anchored before the container that
    lacked the trait, the one retry consumed the second sibling and
    the third container went unserved (probe pre-catch:
    NOT_APPLICABLE). The loop serves every anchored container until
    one lacks something."""
    resolved = ("#[derive(Debug, Clone)]\nstruct A { a: u8 }\n"
                "\n#[derive(Debug, Clone)]\nstruct B { b: u8 }\n"
                "\n#[derive(Debug)]\nstruct C { c: u8 }\n")
    other = resolved.replace("#[derive(Debug)]\nstruct C",
                             "#[derive(Debug, Clone)]\nstruct C")
    r = propose_attribute_meta_union(
        resolved, [_ob("#[derive(Debug, Clone)]")],
        other_side_text=other)
    assert r.status == STATUS_APPLIED
    lines = r.text.splitlines()
    assert lines[lines.index("struct C { c: u8 }") - 1] == \
        "#[derive(Debug, Clone)]"
    assert lines[lines.index("struct A { a: u8 }") - 1] == \
        "#[derive(Debug, Clone)]"  # A, B untouched in content


def test_rr20_48_multiline_derive_blocks_union():
    """RR20-48 (fails pre-fix: the rustfmt multiline opener
    '#[derive(' failed the single-line regex — the anchored site
    never matched and the deterministic Tier-A union declined every
    multiline derive in the file, burning LLM calls on a mechanical
    trait union): the missing traits append as BLOCK LINES before
    the closer, preserving the multiline shape (collapsing would be
    RR20-35's disease in reverse); the single-line form unchanged."""
    from capybase.change_accounting import BranchObligation
    from capybase.attribute_meta_union import propose_attribute_meta_union

    resolved = (
        "#[derive(\n    Debug,\n    Clone,\n)]\nstruct User {\n    id: u32,\n}\n"
    )
    missing = [BranchObligation(
        line="#[derive(Serialize)]", channel="directive",
        status="MISSING", side="replayed", operation="added")]
    r = propose_attribute_meta_union(resolved, missing)
    assert r.text is not None
    assert "Serialize" in r.text
    # the multiline shape survives — traits stay on their own lines
    assert "    Debug,\n" in r.text and "    Clone,\n" in r.text
    assert "Serialize," in r.text.split(")]")[0]
    # the single-line form is unchanged (control)
    resolved2 = "#[derive(Debug)]\nstruct V {\n}\n"
    r2 = propose_attribute_meta_union(resolved2, [
        BranchObligation(line="#[derive(Clone)]", channel="directive",
                         status="MISSING", side="replayed",
                         operation="added")])
    assert r2.text is not None and "Clone" in r2.text


def test_rr21_37_multiline_blocks_keep_their_closer():
    """RR21-37 (fails pre-fix at an APPLIED corruption): RR20-48's
    multiline derive handling INSERTS trait lines before the ')]'
    closer — but try_edit located the change with zip(before,
    edited), a single-line replacement: the first differing line
    (the closer) was swapped for the first inserted trait and the
    block's remainder DROPPED (probe pre-fix: APPLIED with the ')'
    closer GONE — 'Serialize,' where ')]' belonged, syntax
    corruption shipped as a successful union). The edit span now
    covers the full changed region (difflib opcodes, bounding
    range). The blueprint's traversal-extension leg was REJECTED:
    RR20-48's opener-shape sites already anchor multiline blocks,
    and the proposed ','/')]'-suffix walk would climb into foreign
    code lines."""
    cand = ("#[derive(\n"
            "    Debug,\n"
            "    Clone,\n"
            ")]\n"
            "struct ServerConfig {\n"
            "    port: u16,\n"
            "}\n")
    r = propose_attribute_meta_union(cand, [_ob("#[derive(Serialize)]")])
    assert r.status == STATUS_APPLIED
    assert r.text == ("#[derive(\n"
                      "    Debug,\n"
                      "    Clone,\n"
                      "    Serialize,\n"
                      ")]\n"
                      "struct ServerConfig {\n"
                      "    port: u16,\n"
                      "}\n")
    # the single-line shape is byte-identical to before
    cand2 = "#[derive(Debug, Clone)]\nstruct S { x: u32 }\n"
    r2 = propose_attribute_meta_union(cand2, [_ob("#[derive(Serialize)]")])
    assert r2.text == "#[derive(Debug, Clone, Serialize)]\nstruct S { x: u32 }\n"


def test_rr23_02_lint_polarity_is_part_of_the_site_identity():
    """RR23-02 (fails pre-fix — both directions APPLIED the wrong
    merge): _lint_site matched on lint LEVEL alone, so an outer
    #[allow(dead_code)] obligation anchored onto the crate-root
    #![allow(clippy::all)] (dead_code suppressed crate-wide) and an
    inner #![allow(non_snake_case)] obligation anchored onto a
    struct's #[allow(unused)] (crate suppression demoted to one item,
    or rustc's 'an inner attribute is wanted here'). The bang is
    polarity — part of the site's identity."""
    res = propose_attribute_meta_union(
        "#![allow(clippy::all)]\n\npub fn a() {}\n",
        [_ob("#[allow(dead_code)]")])
    assert res.status == STATUS_NOT_APPLICABLE
    res2 = propose_attribute_meta_union(
        "#[allow(unused)]\nstruct S;\n",
        [_ob("#![allow(non_snake_case)]")])
    assert res2.status == STATUS_NOT_APPLICABLE
    # controls (green both sides): matching polarity still unions
    r3 = propose_attribute_meta_union(
        "#[allow(unused)]\nstruct S;\n", [_ob("#[allow(dead_code)]")])
    assert r3.status == STATUS_APPLIED
    assert "dead_code" in r3.text
    r4 = propose_attribute_meta_union(
        "#![allow(clippy::all)]\nfn a() {}\n",
        [_ob("#![allow(dead_code)]")])
    assert r4.status == STATUS_APPLIED
    assert "#![allow(clippy::all, dead_code)]" in r4.text
