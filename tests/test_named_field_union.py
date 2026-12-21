"""Tests for the deterministic named-field union editor."""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.named_field_union import propose_named_field_union
from capybase.import_union import STATUS_APPLIED, STATUS_NOT_APPLICABLE


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


class TestProposeNamedFieldUnion:

    def test_field_insertion(self):
        """A struct field dropped by copying one side is inserted."""
        resolved = "struct State<S> {\n    stream: S,\n}\n"
        other = "struct State<S> {\n    stream: S,\n    _marker: PhantomData<fn() -> S>,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    _marker: PhantomData<fn() -> S>,")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "_marker" in r.text
        assert "stream" in r.text  # existing field preserved
        # The field is BEFORE the closing brace, not after.
        assert r.text.index("_marker") < r.text.index("}")

    def test_same_field_name_collision(self):
        """Same field name → NOT_APPLICABLE (exclusive semantic choice)."""
        resolved = "struct S {\n    x: u32,\n}\n"
        other = "struct S {\n    x: String,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    x: String,")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_idempotent_reapply(self):
        resolved = "struct S {\n    a: u32,\n}\n"
        other = "struct S {\n    a: u32,\n    b: u32,\n}\n"
        r1 = propose_named_field_union(
            resolved, [_ob("    b: u32,")],
            other_side_text=other,
        )
        assert r1.status == STATUS_APPLIED
        r2 = propose_named_field_union(
            r1.text, [_ob("    b: u32,")],
            other_side_text=other,
        )
        assert r2.status == STATUS_NOT_APPLICABLE

    def test_rr_n46_prefix_named_struct_does_not_steal_the_field(self):
        """RR-N-46: the candidate struct search tested substring
        containment (``struct_name in cl``) — with ``ContextManager``
        before ``Context`` in the file, ``"Context" in "pub struct
        ContextManager {"`` was True and Context's dropped field was
        inserted into ContextManager (silent struct layout corruption /
        compile failure). The match is now on the EXACT identifier."""
        resolved = (
            "pub struct ContextManager {\n"
            "    pub name: String,\n"
            "}\n"
            "\n"
            "pub struct Context {\n"
            "    pub id: u64,\n"
            "}\n"
        )
        other = (
            "pub struct ContextManager {\n"
            "    pub name: String,\n"
            "}\n"
            "\n"
            "pub struct Context {\n"
            "    pub id: u64,\n"
            "    pub deadline: Instant,\n"
            "}\n"
        )
        r = propose_named_field_union(
            resolved, [_ob("    pub deadline: Instant,")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        # the field lands in Context (after its header, before its closer)
        ctx = r.text.index("pub struct Context {")
        ctx_close = r.text.index("}", ctx)
        deadline = r.text.index("pub deadline: Instant,")
        assert ctx < deadline < ctx_close
        # ContextManager's block is byte-identical to the input — the
        # field never entered it (pre-fix: inserted right after
        # ``pub name: String,`` inside ContextManager)
        assert "pub struct ContextManager {\n    pub name: String,\n}" in r.text

    def test_repr_c_tier_b(self):
        """``#[repr(C)]`` structs get an order_sensitive_attribute risk_flag."""
        resolved = "#[repr(C)]\nstruct Layout {\n    a: u32,\n}\n"
        other = "#[repr(C)]\nstruct Layout {\n    a: u32,\n    b: u32,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    b: u32,")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "order_sensitive_attribute" in r.certificate.get("risk_flags", [])

    def test_no_destination_struct(self):
        """When the candidate has no matching struct, NOT_APPLICABLE."""
        resolved = "fn main(){}\n"
        other = "struct Foo {\n    x: u32,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    x: u32,")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_no_other_side_text(self):
        r = propose_named_field_union("struct S {}\n", [_ob("    x: u32,")])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_multiple_fields(self):
        """Multiple missing fields are all inserted."""
        resolved = "struct S {\n    a: u32,\n}\n"
        other = "struct S {\n    a: u32,\n    b: u32,\n    c: String,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    b: u32,"), _ob("    c: String,")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "b: u32" in r.text
        assert "c: String" in r.text
        assert "a: u32" in r.text

    def test_certificate_shape(self):
        resolved = "struct S {\n    a: u32,\n}\n"
        other = "struct S {\n    a: u32,\n    b: u32,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    b: u32,")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "rust.named_field_union/v1"
        assert cert["risk_tier"] == "A"
        assert cert["preconditions"]["no_name_collision"] is True

    def test_ignores_non_field_obligations(self):
        """Function/method obligations are not acted on."""
        resolved = "struct S {\n    a: u32,\n}\n"
        other = "struct S {\n    a: u32,\n}\nfn foo() {}\n"
        r = propose_named_field_union(
            resolved, [_ob("fn foo() {}")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_empty_obligations(self):
        r = propose_named_field_union("struct S {}\n", [])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_pub_field(self):
        """``pub`` fields are correctly parsed."""
        resolved = "pub struct Config {\n    name: String,\n}\n"
        other = "pub struct Config {\n    name: String,\n    pub timeout: u64,\n}\n"
        r = propose_named_field_union(
            resolved, [_ob("    pub timeout: u64,")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "timeout" in r.text
        assert "name" in r.text


def test_unrelated_struct_same_field_name_does_not_suppress():
    """Reuse-design claim 3 (verified): a field named ``timeout`` in an
    UNRELATED struct must not suppress inserting a different ``timeout``
    field into its own struct — scope-qualified collision."""
    from capybase.named_field_union import propose_named_field_union

    class Obligation:
        operation = "added"
        status = "MISSING"
        exclusive = False
        line = "    timeout: Duration,"

    other_side = """pub struct ServerConfig {
    host: String,
    timeout: Duration,
}

pub struct ClientConfig {
    retries: u32,
}"""

    candidate = """pub struct ServerConfig {
    host: String,
}

pub struct ClientConfig {
    retries: u32,
    timeout: Duration,  // UNRELATED struct has the same field name
}"""

    result = propose_named_field_union(
        candidate, [Obligation()], other_side_text=other_side)
    # The timeout field MUST be inserted into ServerConfig — the
    # ClientConfig timeout is a different entity (different scope).
    # RR43-45 (RF-887): the vocabulary is import_union's — the old
    # `== "applied"` never matched STATUS_APPLIED ("APPLIED") and this
    # branch never executed
    assert result.status == STATUS_APPLIED
    if result.status == STATUS_APPLIED:
        lines = result.text.splitlines()
        # timeout appears in BOTH structs now.
        timeout_count = sum(1 for l in lines if "timeout" in l)
        assert timeout_count >= 2, (
            f"expected timeout in both structs, got {timeout_count}: {result.text}")
    else:
        # If it declined, the certificate should say why — but the
        # decline must NOT be "already present" (that's the old bug).
        assert "already present" not in str(result.certificate), (
            f"declined with the OLD global-scan reason: {result.certificate}")


def test_rr15_45_generic_fn_bounds_are_not_tuple_structs():
    """RR15-45: _is_tuple_struct scanned the RAW header for '(' before
    '{' — a named-field struct whose generic bounds carry parens
    (struct H<F: Fn(i32) -> i32> {) was misclassified as a tuple
    struct and named_field_union declined the deterministic merge
    (probe pre-fix: True on the report's exact header). Generic
    parameters are stripped (innermost-first) before the scan."""
    from capybase.named_field_union import _is_tuple_struct

    assert _is_tuple_struct(
        "pub struct TaskRunner<F: FnOnce() -> Result<()>> {") is False
    assert _is_tuple_struct(
        "struct Handler<F: Fn(i32) -> i32> {") is False
    assert _is_tuple_struct("struct S<A: Trait<B>, C> {") is False
    # controls: true tuple structs still detected — plain, generic,
    # and generic-with-tuple-in-bounds
    assert _is_tuple_struct("struct Foo(i32);") is True
    assert _is_tuple_struct("struct Wrapper<T>(T, i32);") is True
    assert _is_tuple_struct("struct Foo<T: Trait<(i32,)>> (T);") is True
    # non-struct headers and plain named structs unchanged
    assert _is_tuple_struct("not a struct") is False
    assert _is_tuple_struct("pub struct Config {") is False


def test_rr15_45_generic_named_struct_union_no_longer_declines():
    """End-to-end: a missing named field on a generic named-field
    struct with Fn bounds unions deterministically (pre-fix the
    tuple misclassification declined the merge — an LLM call for a
    Tier-A shape)."""
    from capybase.change_accounting import BranchObligation, classify_channel
    from capybase.named_field_union import propose_named_field_union

    def ob(line):
        return BranchObligation(
            line=line, status="MISSING",
            side="replayed", operation="added", exclusive=False)

    resolved = ("pub struct TaskRunner<F: FnOnce() -> Result<()>> {\n"
                "    pub name: String,\n"
                "}\n")
    other = ("pub struct TaskRunner<F: FnOnce() -> Result<()>> {\n"
             "    pub name: String,\n"
             "    pub retries: u8,\n"
             "}\n")
    r = propose_named_field_union(
        resolved, [ob("    pub retries: u8,")], other_side_text=other)
    from capybase.import_union import STATUS_APPLIED
    assert r.status == STATUS_APPLIED
    assert "retries" in r.text


def test_rr16_21_missing_trailing_comma_and_doc_comment_braces():
    """RR16-21: (leg 1) Rust's last-field trailing comma is optional —
    inserting a field under a comma-less last field spliced without a
    separator ('expected ',', found retries'; probe pre-fix: the
    inserted field landed comma-less under 'pub timeout: u64'). The
    comma rides IN THE EDIT SPAN (the engine splices against the
    original text). (leg 2) the backward header walk counted braces on
    RAW lines — a doc comment carrying braces corrupted the depth."""
    from capybase.change_accounting import BranchObligation, classify_channel
    from capybase.named_field_union import propose_named_field_union
    from capybase.import_union import STATUS_APPLIED

    def ob(line):
        return BranchObligation(
            line=line, status="MISSING",
            side="replayed", operation="added", exclusive=False)

    # leg 1: the comma-less struct gets the separator
    cand = "pub struct Session {\n    pub timeout: u64\n}\n"
    other = ("pub struct Session {\n    pub timeout: u64,\n"
             "    pub retries: u32,\n}\n")
    r = propose_named_field_union(cand, [ob("    pub retries: u32,")],
                                  other_side_text=other)
    assert r.status == STATUS_APPLIED
    assert r.text == ("pub struct Session {\n    pub timeout: u64,\n"
                      "    pub retries: u32,\n}\n")

    # control: comma-present structs byte-identical
    cand2 = "pub struct S {\n    a: u32,\n}\n"
    other2 = "pub struct S {\n    a: u32,\n    b: u8,\n}\n"
    r2 = propose_named_field_union(cand2, [ob("    b: u8,")],
                                   other_side_text=other2)
    assert r2.text == "pub struct S {\n    a: u32,\n    b: u8,\n}\n"

    # leg 2: doc-comment braces in the header walk
    cand3 = "/// Session config {inner}\npub struct Cfg {\n    x: u32,\n}\n"
    other3 = ("/// Session config {inner}\npub struct Cfg {\n"
              "    x: u32,\n    y: u8,\n}\n")
    r3 = propose_named_field_union(cand3, [ob("    y: u8,")],
                                   other_side_text=other3)
    assert r3.status == STATUS_APPLIED
    assert "    y: u8,\n" in r3.text


def test_rr18_42_mask_covers_block_comments_and_string_attributes():
    """RR18-42 (fails pre-fix on the net-unbalanced shapes): the
    backward struct walk stripped comments via line.split('//')[0]
    — blind to block comments ('/* drop } */'), doc-comment lines,
    and string literals in attributes (#[doc = "maps key -> }"]):
    any NET-unbalanced brace inside them incremented the walk's
    depth and aborted the header search (NOT_APPLICABLE, field
    never inserted). NOTE: the report's own serde example
    ('{token_v2}') is brace-BALANCED — net zero, never a victim;
    the disease is the net-unbalanced content, pinned here."""
    from capybase.change_accounting import BranchObligation, classify_channel

    def ob(line):
        return BranchObligation(
            line=line,
            status="MISSING", side="replayed",
            operation="added", exclusive=False)

    cand = "pub struct UserProfile {\n    pub name: String,\n}\n"
    for attr in ('    #[doc = "maps key -> }"]\n',
                 "    /* drop } */\n",
                 "    /// uses } internally\n"):
        other = ("pub struct UserProfile {\n    pub name: String,\n"
                 + attr + "    pub user_token: String,\n}\n")
        r = propose_named_field_union(
            cand, [ob("    pub user_token: String,")],
            other_side_text=other)
        assert r.status == STATUS_APPLIED, (attr, r.certificate)
        assert "pub user_token: String," in r.text
    # the brace-balanced attribute shape (the report's example)
    # stays green both sides — a control
    other3 = ('pub struct UserProfile {\n    pub name: String,\n'
              '    #[serde(rename = "{token_v2}")]\n'
              '    pub user_token: String,\n}\n')
    r3 = propose_named_field_union(
        cand, [ob("    pub user_token: String,")],
        other_side_text=other3)
    assert r3.status == STATUS_APPLIED


def test_rr20_74_where_clause_bounds_are_not_tuple_parens():
    """RR20-74 (fails pre-fix): RR15-45 stripped angle-bracket trait
    bounds, but the same Fn-parens live in trailing WHERE clauses
    (``struct Worker<F> where F: Fn(Job) -> Result<()> {``) which
    angle stripping can't touch — the classifier saw Fn's parens,
    called the named-field struct a TUPLE struct, and the union
    declined (probe pre-fix: NOT_APPLICABLE while the byte-identical
    struct without the where clause APPLIED). ``where`` is reserved
    in Rust, so cutting the head at \\bwhere\\b never eats a real
    identifier."""
    from capybase.named_field_union import _is_tuple_struct
    # the classifier law
    assert _is_tuple_struct(
        "pub struct Worker<F> where F: Fn(Job) -> Result<()> {") is False
    assert _is_tuple_struct(
        "pub struct Wrapper<T> where T: (Send + Sync) {") is False
    # true tuple structs stay tuple (parens in the HEAD, pre-where)
    assert _is_tuple_struct("struct Point(f64, f64);") is True
    assert _is_tuple_struct("struct Pair<A, B>(A, B);") is True
    # the RR15-45 angle leg is untouched
    assert _is_tuple_struct("struct H<F: Fn(i32) -> i32> {") is False

    # the victim through the real entry
    ob = BranchObligation(
        line="pub timeout: Duration,", status="MISSING",
        side="replayed", operation="added", exclusive=False)
    header = "pub struct Service<H> where H: Fn(Request) -> Response {"
    resolved = f"{header}\n    pub name: String,\n}}\n"
    other = f"{header}\n    pub name: String,\n    pub timeout: Duration,\n}}\n"
    r = propose_named_field_union(
        resolved, [ob], other_side_text=other)
    assert r.status == STATUS_APPLIED
    assert "pub timeout: Duration," in r.text


def test_rr21_15_comma_lands_on_the_field_not_the_comment():
    """RR21-15 (fails pre-fix): the missing-trailing-comma splice
    assumed the line before the closing brace was the preceding
    FIELD — a trailing comment/attribute/blank there received the
    comma ('// end of basic options,' — probe pre-fix) while the
    real field stayed uncomma'd: a guaranteed syntax error. The
    comma now rides the preceding FIELD, found by scanning backward
    past non-field lines, which re-emit verbatim between."""
    ob = BranchObligation(
        line="    retries: u32,", status="MISSING",
        side="replayed", operation="added", exclusive=False)
    other = "struct Config {\n    timeout_ms: u64,\n    retries: u32,\n}\n"
    # the victim: trailing comment
    cand = ("struct Config {\n"
            "    timeout_ms: u64\n"
            "    // end of basic options\n"
            "}\n")
    r = propose_named_field_union(cand, [ob], other_side_text=other)
    assert r.status == STATUS_APPLIED
    assert r.text == ("struct Config {\n"
                      "    timeout_ms: u64,\n"
                      "    // end of basic options\n"
                      "    retries: u32,\n"
                      "}\n")
    # attribute before the brace rides the same law
    cand2 = ("struct Config {\n"
             "    timeout_ms: u64\n"
             "    #[serde(skip)]\n"
             "}\n")
    r2 = propose_named_field_union(cand2, [ob], other_side_text=other)
    assert r2.text == ("struct Config {\n"
                       "    timeout_ms: u64,\n"
                       "    #[serde(skip)]\n"
                       "    retries: u32,\n"
                       "}\n")
    # controls: the plain RR16-21 shape and an already-comma'd field
    r3 = propose_named_field_union(
        "struct Config {\n    timeout_ms: u64\n}\n", [ob],
        other_side_text=other)
    assert r3.text == ("struct Config {\n    timeout_ms: u64,\n"
                       "    retries: u32,\n}\n")
    r4 = propose_named_field_union(
        "struct Config {\n    timeout_ms: u64,\n    // note\n}\n",
        [ob], other_side_text=other)
    assert r4.text == ("struct Config {\n    timeout_ms: u64,\n"
                       "    // note\n    retries: u32,\n}\n")


def test_rr22_18_struct_field_splice_keeps_the_files_eol():
    """RR22-18 (fails pre-fix): both return paths of the struct field
    codec hardcoded bare '\\n' — on a CRLF file (Windows-native repos,
    eol=crlf gitattributes) the spliced comma and field seeded MIXED
    line endings (git whitespace rejections, patch-application
    failures). The splice now uses the file's own eol; LF files are
    byte-identical to before."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    # the CRLF victim: comma-path splice stays uniformly CRLF
    text = "pub struct Config {\r\n    pub timeout: u64\r\n}\r\n"
    ctx = ("pub struct Config {\r\n    pub timeout: u64\r\n"
           "    pub retries: u32\r\n}\r\n")
    start, end, repl = codec.try_edit(text, "    pub retries: u32,", ctx)
    out = text[:start] + repl + text[end:]
    assert out == ("pub struct Config {\r\n"
                   "    pub timeout: u64,\r\n"
                   "    pub retries: u32,\r\n"
                   "}\r\n")
    assert "\n" not in out.replace("\r\n", "")  # no bare LF anywhere
    # the LF control: byte-identical to the historical splice
    text2 = "pub struct Config {\n    pub timeout: u64\n}\n"
    ctx2 = ("pub struct Config {\n    pub timeout: u64\n"
            "    pub retries: u32\n}\n")
    s2, e2, r2 = codec.try_edit(text2, "    pub retries: u32,", ctx2)
    out2 = text2[:s2] + r2 + text2[e2:]
    assert out2 == ("pub struct Config {\n"
                    "    pub timeout: u64,\n"
                    "    pub retries: u32,\n"
                    "}\n")


def test_rr23_29_commented_out_struct_headers_do_not_hijack_the_bind():
    """RR23-29 (fails pre-fix): the struct-header hunt in the
    candidate ran on the PLAIN text — a commented-out copy of the
    struct (a legacy definition kept as a /* ... */ block or a //
    line) bound header_idx to the DEAD header, and the
    scope-qualified collision check then conflated the comment's
    fields with the live struct's: a commented field matching the
    obligation name falsely ABORTED the whole insertion (probe
    pre-fix: None — the obligation dropped, the exact "no safe
    insertion" lie). The hunt now runs on the MASKED text (whole
    text at once — per-line masking cannot track a block comment's
    interior), the attr scan reads masked lines (a "repr" mention
    in a comment is not an attribute), and REAL same-name fields
    still decline honestly."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    ctx = ("struct Config {\n"
           "    active: bool,\n"
           "    new_field: String,\n"
           "}\n")
    # the victim: a block-commented legacy copy carries the SAME
    # field name as the obligation — the live struct wants it
    cand = ("/*\n"
            "struct Config {\n"
            "    new_field: i32,\n"
            "}\n"
            "*/\n"
            "\n"
            "struct Config {\n"
            "    active: bool,\n"
            "}\n")
    r = codec.try_edit(cand, "    new_field: String,", ctx)
    assert r is not None                     # pre-fix: None (false abort)
    lo, hi, repl = r
    out = cand[:lo] + repl + cand[hi:]
    assert out == ("/*\n"
                   "struct Config {\n"
                   "    new_field: i32,\n"
                   "}\n"
                   "*/\n"
                   "\n"
                   "struct Config {\n"
                   "    active: bool,\n"
                   "    new_field: String,\n"
                   "}\n")
    # the header INSIDE the comment (opener on its own line) — the
    # interior line carries no comment marker, so only whole-text
    # masking catches it
    cand_interior = ("/*\n"
                     "struct Config {\n"
                     "    other: i32,\n"
                     "}\n"
                     "*/\n"
                     "struct Config {\n"
                     "    active: bool,\n"
                     "}\n")
    r2 = codec.try_edit(cand_interior, "    new_field: String,", ctx)
    assert r2 is not None
    lo2, hi2, repl2 = r2
    out2 = cand_interior[:lo2] + repl2 + cand_interior[hi2:]
    assert "other: i32" in out2 and out2.count("new_field: String") == 1
    assert out2.index("active: bool") < out2.index("new_field: String")
    # the line-comment hijack shape
    cand_line = ("// struct Config { new_field: i32 }\n"
                 "struct Config {\n"
                 "    active: bool,\n"
                 "}\n")
    r3 = codec.try_edit(cand_line, "    new_field: String,", ctx)
    assert r3 is not None
    lo3, hi3, repl3 = r3
    out3 = cand_line[:lo3] + repl3 + cand_line[hi3:]
    assert out3 == ("// struct Config { new_field: i32 }\n"
                    "struct Config {\n"
                    "    active: bool,\n"
                    "    new_field: String,\n"
                    "}\n")
    # controls: plain insertion unchanged; a REAL same-name field
    # in the live struct still declines (the honest collision)
    plain = "struct Config {\n    active: bool,\n}\n"
    r4 = codec.try_edit(plain, "    new_field: String,", ctx)
    assert r4 is not None
    real = "struct Config {\n    active: bool,\n    new_field: i32,\n}\n"
    assert codec.try_edit(real, "    new_field: String,", ctx) is None


def test_review_pass_formfed_comments_stay_index_aligned():
    """REVIEW PASS, RR23-29's followup (fails pre-review-fix): the
    header hunt moved to the MASKED text, but all three line lists
    still used str.splitlines() — which also breaks on \\x0b/\\x0c/
    \\x85/\\u2028, characters the MASKER BLANKS inside comments. A
    comment "lined" by form feeds desynced the masked indices from
    the plain ones: the live header's masked index named the
    COMMENTED header's plain line, and the false decline RR23-29
    fixed came BACK (probe pre-review-fix: None) — or worse, after
    a partial fix, the splice landed INSIDE the comment (the
    keepends offset list was a third, equally desynced split). All
    three lists now split on "\\n" only (the masker preserves every
    \\n, so alignment is by construction)."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    ctx = ("struct Config {\n"
           "    active: bool,\n"
           "    new_field: String,\n"
           "}\n")
    # the whole legacy block "lined" by form feeds inside one comment
    cand = ("/*\x0cstruct Config {\x0c    new_field: i32,\x0c}\x0c*/\n"
            "struct Config {\n"
            "    active: bool,\n"
            "}\n")
    r = codec.try_edit(cand, "    new_field: String,", ctx)
    assert r is not None                    # pre-review-fix: None
    lo, hi, repl = r
    out = cand[:lo] + repl + cand[hi:]
    # the field lands in the LIVE struct (never inside the comment)
    assert out == ("/*\x0cstruct Config {\x0c    new_field: i32,\x0c}"
                   "\x0c*/\n"
                   "struct Config {\n"
                   "    active: bool,\n"
                   "    new_field: String,\n"
                   "}\n")
    # the comma-path splice is offset-exact under the same shapes
    cand2 = ("/*\x0cold {\x0c*/\n"
             "struct Config {\n"
             "    active: bool\n"        # no trailing comma
             "}\n")
    r2 = codec.try_edit(cand2, "    new_field: String,", ctx)
    assert r2 is not None
    lo2, hi2, repl2 = r2
    out2 = cand2[:lo2] + repl2 + cand2[hi2:]
    assert out2 == ("/*\x0cold {\x0c*/\n"
                    "struct Config {\n"
                    "    active: bool,\n"
                    "    new_field: String,\n"
                    "}\n")
    # CRLF files (RR22-18's law) ride the same list untouched
    text3 = "pub struct Config {\r\n    pub a: u64\r\n}\r\n"
    ctx3 = ("pub struct Config {\r\n    pub a: u64\r\n"
            "    pub b: u32\r\n}\r\n")
    s3, e3, r3 = codec.try_edit(text3, "    pub b: u32,", ctx3)
    out3 = text3[:s3] + r3 + text3[e3:]
    assert out3 == ("pub struct Config {\r\n    pub a: u64,\r\n"
                    "    pub b: u32,\r\n}\r\n")


def test_a_field_commented_out_inside_the_live_struct_is_no_collision():
    """The header hunt reads the masked text, where a commented-out
    header is dead code. The collision scan inside the found struct read
    the plain lines, so a field-shaped line inside a block comment in
    the live struct counted as the field being present and the union
    declined. Reproduced through the real union before the fix: the
    struct holding only the commented copy answered exactly as the
    struct holding the field."""
    other = ("pub struct Config {\n    pub a: u32,\n"
             "    pub retries: u64,\n}\n")
    commented = ("pub struct Config {\n    pub a: u32,\n    /*\n"
                 "    pub retries: u64,\n    */\n}\n")
    r = propose_named_field_union(
        commented, [_ob("    pub retries: u64,")], other_side_text=other)
    assert r.status == STATUS_APPLIED, r.status
    # the comment is untouched and the field lands in the live struct
    assert r.text == (
        "pub struct Config {\n    pub a: u32,\n    /*\n"
        "    pub retries: u64,\n    */\n"
        "    pub retries: u64,\n}\n")
    # the honest collision: the field alive in the struct still declines
    live = ("pub struct Config {\n    pub a: u32,\n"
            "    pub retries: u32,\n}\n")
    r2 = propose_named_field_union(
        live, [_ob("    pub retries: u64,")], other_side_text=other)
    assert r2.status == STATUS_NOT_APPLICABLE
    assert r2.text == live
