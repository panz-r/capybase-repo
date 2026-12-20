"""Tests for the deterministic keyed-item union editor."""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.keyed_item_union import propose_keyed_item_union
from capybase.import_union import STATUS_APPLIED, STATUS_NOT_APPLICABLE


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


class TestProposeKeyedItemUnion:

    def test_method_insertion(self):
        """A method dropped by copying one side is transplanted into the impl."""
        resolved = "impl Client {\n    fn encode(&self) -> Vec<u8> {\n        vec![]\n    }\n}\n"
        other = ("impl Client {\n    fn encode(&self) -> Vec<u8> {\n        vec![]\n    }\n\n"
                 "    fn decode(&self, data: &[u8]) {\n        // decode\n    }\n}\n")
        r = propose_keyed_item_union(
            resolved, [_ob("    fn decode(&self, data: &[u8]) {")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "fn decode" in r.text
        assert "fn encode" in r.text  # existing method preserved
        assert r.text.count("impl Client") == 1  # no duplicate impl

    def test_same_name_collision_refused(self):
        """Same method name → NOT_APPLICABLE (exclusive semantic choice)."""
        resolved = "impl Client {\n    fn encode(&self) {}\n}\n"
        other = "impl Client {\n    fn encode(&self) -> Vec<u8> { vec![] }\n}\n"
        r = propose_keyed_item_union(
            resolved, [_ob("    fn encode(&self) -> Vec<u8> {")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_test_function_insertion(self):
        """Distinct #[test] functions in a test module are unioned."""
        resolved = "mod tests {\n    #[test]\n    fn test_basic() {\n        assert!(true);\n    }\n}\n"
        other = ("mod tests {\n    #[test]\n    fn test_basic() {\n        assert!(true);\n    }\n\n"
                 "    #[test]\n    fn test_advanced() {\n        assert!(true);\n    }\n}\n")
        r = propose_keyed_item_union(
            resolved, [_ob("    fn test_advanced() {")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "test_advanced" in r.text
        assert "test_basic" in r.text  # preserved
        # The #[test] attribute is included (subtree extraction walks backwards).
        assert r.text.count("#[test]") == 2

    def test_idempotent_reapply(self):
        resolved = "impl Foo {\n    fn a(&self) {}\n}\n"
        other = "impl Foo {\n    fn a(&self) {}\n    fn b(&self) {}\n}\n"
        r1 = propose_keyed_item_union(
            resolved, [_ob("    fn b(&self) {")],
            other_side_text=other,
        )
        assert r1.status == STATUS_APPLIED
        r2 = propose_keyed_item_union(
            r1.text, [_ob("    fn b(&self) {")],
            other_side_text=other,
        )
        assert r2.status == STATUS_NOT_APPLICABLE

    def test_macro_refused(self):
        """``macro_rules!`` is opaque — never auto-inserted."""
        resolved = "fn main(){}\n"
        other = "macro_rules! foo {\n    () => {};\n}\n"
        r = propose_keyed_item_union(
            resolved, [_ob("macro_rules! foo {")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_no_destination_container(self):
        """When the candidate has no matching impl block, NOT_APPLICABLE."""
        resolved = "fn main(){}\n"
        other = "impl Foo {\n    fn bar(&self) {}\n}\n"
        r = propose_keyed_item_union(
            resolved, [_ob("    fn bar(&self) {")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_no_other_side_text(self):
        """Without other-side context, can't locate the destination."""
        r = propose_keyed_item_union(
            "impl Foo { }", [_ob("    fn bar(&self) {}")],
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_certificate_shape(self):
        resolved = "impl Foo {\n    fn a(&self) {}\n}\n"
        other = "impl Foo {\n    fn a(&self) {}\n    fn b(&self) {}\n}\n"
        r = propose_keyed_item_union(
            resolved, [_ob("    fn b(&self) {")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "rust.keyed_item_union/v1"
        assert cert["risk_tier"] == "A"
        assert cert["preconditions"]["no_name_collision"] is True

    def test_ignores_import_lines(self):
        """Import lines are handled by import_union, not keyed_item_union."""
        resolved = "impl Foo {\n    fn a() {}\n}\n"
        other = "impl Foo {\n    fn a() {}\n}\nuse std::io;\n"
        r = propose_keyed_item_union(
            resolved, [_ob("use std::io;")],
            other_side_text=other,
        )
        assert r.status == STATUS_NOT_APPLICABLE

    def test_empty_obligations(self):
        r = propose_keyed_item_union("fn main(){}", [])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_associated_const_insertion(self):
        """An associated const in a trait/impl is transplanted."""
        resolved = "trait Service {\n    const NAME: &'static str;\n}\n"
        other = "trait Service {\n    const NAME: &'static str;\n    const VERSION: u32;\n}\n"
        r = propose_keyed_item_union(
            resolved, [_ob("    const VERSION: u32;")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "VERSION" in r.text

    def test_rr_n44_free_fn_after_closed_impl_stays_top_level(self):
        """RR-N-44 leg 1: the old backward header scan broke at the FIRST
        impl/mod/trait line above the item regardless of closures — an
        impl that CLOSED before a top-level free fn claimed it, and the
        fn was transplanted INSIDE the impl as an associated method
        (corrupting the Rust: it became a method of the type). The
        depth-aware scan skips headers whose block closed before the
        item; the fn lands at EOF, top level, unindented."""
        resolved = (
            "impl Client {\n"
            "    fn encode(&self) -> Vec<u8> {\n"
            "        vec![]\n"
            "    }\n"
            "}\n"
        )
        other = (
            "impl Client {\n"
            "    fn encode(&self) -> Vec<u8> {\n"
            "        vec![]\n"
            "    }\n"
            "}\n"
            "\n"
            "fn helper() {\n"
            "    // free helper\n"
            "}\n"
        )
        r = propose_keyed_item_union(
            resolved, [_ob("fn helper() {")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        assert "fn helper" in r.text
        assert "fn encode" in r.text
        # top level: helper lands AFTER the impl's FINAL closing brace
        # (the '}\n\n' anchor — the impl's closer plus the blank
        # separator; a weaker first-'}' anchor would admit a
        # pathological unindented in-impl insertion), at column 0 —
        # never inside the impl (pre-fix: before its `}`, indented
        # as a method)
        impl_close = r.text.index("}\n\n")
        assert r.text.index("fn helper") > impl_close
        assert "\nfn helper" in r.text

    def test_rr_n44_mod_member_below_closed_inner_impl_lands_in_mod(self):
        """RR-N-44 leg 2: a mod member below a CLOSED inner impl — the
        depth-blind scan claimed the inner impl (the first header line
        above), planting the mod member inside it as a method of the
        inner type. The depth-aware scan skips the closed inner impl and
        finds the mod; the indent is the item's own other-side
        indentation (mod-member level), not the inner impl's members'."""
        resolved = (
            "mod m {\n"
            "    impl I {\n"
            "        fn i() {}\n"
            "    }\n"
            "}\n"
        )
        other = (
            "mod m {\n"
            "    impl I {\n"
            "        fn i() {}\n"
            "    }\n"
            "\n"
            "    fn x() {}\n"
            "}\n"
        )
        r = propose_keyed_item_union(
            resolved, [_ob("    fn x() {}")],
            other_side_text=other,
        )
        assert r.status == STATUS_APPLIED
        # inside mod m — after impl I's closer, before the mod's final
        # brace — never inside impl I
        impl_close = r.text.index("    }\n")
        mod_close = r.text.rindex("}")
        assert impl_close < r.text.index("fn x") < mod_close
        # mod-member indent (4), not the inner impl's members' (8)
        assert "\n    fn x" in r.text


def test_unrelated_container_same_item_name_does_not_suppress():
    """Claim-3 fix for keyed items: a method named ``process`` in an
    UNRELATED impl must not suppress inserting a different ``process``
    method into its own impl — scope-qualified collision."""
    resolved = """impl Handler {
    fn handle(&self) {}
}

impl Processor {
    fn process(&self) {}
}"""
    other = """impl Handler {
    fn handle(&self) {}

    fn process(&self) {
        // handler-specific process
    }
}

impl Processor {
    fn process(&self) {}
}"""
    r = propose_keyed_item_union(
        resolved, [_ob("    fn process(&self) {")],
        other_side_text=other,
    )
    # RR45-18 (RF-887): the old positive leg was CONDITIONAL and its
    # only count was file-wide — a transplant into the WRONG impl
    # (Processor, duplicating there) also counted 2, and any
    # non-"already present" decline passed vacuously. The status is
    # unconditional and the assertion is CONTAINER-SCOPED: the
    # transplanted body lands inside the HANDLER impl block.
    assert r.status == STATUS_APPLIED, (
        f"the destination-scoped insertion must apply: {r.certificate}")
    lines = r.text.splitlines()
    handler_start = next(i for i, l in enumerate(lines)
                         if l.startswith("impl Handler"))
    handler_end = next(i for i, l in enumerate(
        lines[handler_start + 1:], handler_start + 1)
        if l.startswith("}"))
    handler_block = lines[handler_start:handler_end]
    assert sum(1 for l in handler_block if "fn process" in l) == 1, (
        "the transplanted process sits INSIDE the Handler impl")
    assert any("handler-specific process" in l or
               "// handler-specific" in l
               for l in handler_block), handler_block
    # and the Processor impl keeps exactly its own one
    proc_start = next(i for i, l in enumerate(lines)
                      if l.startswith("impl Processor"))
    proc_block = lines[proc_start:]
    assert sum(1 for l in proc_block if "fn process" in l) == 1


# ---------------------------------------------------------------------------
# RR-N-59 — the subtree search runs on MASKED text from the
# DECLARATION start; the bodyless branch returns through the
# semicolon's line. The old raw-text search-from-collect_start
# amputated bodies on semicolon-bearing comments/attributes, and the
# old bodyless return truncated multi-line signatures at the fn line.
# ---------------------------------------------------------------------------

def test_rr_n59_semicolon_in_doc_comment_keeps_body():
    """THE amputation leg: '/// Parses header; allocates buffer.' put
    a `;` before the function's `{` in the raw search, took the
    bodyless branch, and returned an UNCLOSED HEADER (no body, no
    closing brace — brace imbalance, cargo check failure)."""
    from capybase.keyed_item_union import _extract_item_subtree
    other = (
        "impl S {\n"
        "    /// Parses header; allocates buffer.\n"
        "    fn parse(&self) -> u32 {\n"
        "        42\n"
        "    }\n"
        "}\n"
    )
    sub = _extract_item_subtree(other, "    fn parse(&self) -> u32 {")
    assert sub is not None
    assert sub.rstrip().endswith("}")
    assert "42" in sub
    assert "/// Parses header" in sub  # the collected doc rides


def test_rr_n59_semicolon_in_attribute_string_keeps_body():
    """An attribute string with a semicolon (#[doc = "config;
    default"]) — the same class, masked with the doc comment."""
    from capybase.keyed_item_union import _extract_item_subtree
    other = (
        '#[doc = "config; default"]\n'
        "fn parse(&self) -> u32 {\n"
        "    42\n"
        "}\n"
    )
    sub = _extract_item_subtree(other, "fn parse(&self) -> u32 {")
    assert sub is not None
    assert sub.rstrip().endswith("}")
    assert sub.startswith('#[doc')


def test_rr_n59_multiline_bodyless_signature_preserved():
    """The truncation leg: the old bodyless return stopped at the
    DECLARATION line — a multi-line trait method lost its arguments,
    return type, and the terminating `;`. The subtree now runs
    through the semicolon's line."""
    from capybase.keyed_item_union import _extract_item_subtree
    other = (
        "trait Handler {\n"
        "    fn process_request(\n"
        "        &self,\n"
        "        request: Request,\n"
        "    ) -> Result<Response, Error>;\n"
        "}\n"
    )
    sub = _extract_item_subtree(other, "    fn process_request(")
    assert sub is not None
    assert sub.rstrip().endswith(";")
    assert "request: Request" in sub
    assert "Result<Response, Error>" in sub


def test_rr_n59_plain_shapes_unchanged():
    """Controls: a plain fn, a single-line bodyless method, and the
    attribute collection — all byte-identical to the old behavior."""
    from capybase.keyed_item_union import _extract_item_subtree
    assert _extract_item_subtree(
        "fn plain() {\n    1\n}\n", "fn plain() {") == "fn plain() {\n    1\n}"
    assert _extract_item_subtree(
        "trait T {\n    fn one(&self);\n}\n",
        "    fn one(&self);") == "    fn one(&self);"
    assert _extract_item_subtree(
        "#[test]\nfn t_basic() {\n    assert!(true);\n}\n",
        "fn t_basic() {") == "#[test]\nfn t_basic() {\n    assert!(true);\n}"


def test_rr5_27_array_type_semicolon_does_not_amputate():
    """RR5-27 (fails pre-fix): the item-subtree extractor's terminating
    `;` search was depth-blind — the `;` inside an array return type
    (`-> [u8; 32]`) preceded the body's `{`, took the bodyless branch,
    and AMPUTATED the function at its signature line (the transplanted
    item shipped without its body and failed cargo). The top-level
    `;` is now the first one at bracket depth 0; bodyless items
    (their `;` genuinely top-level) keep today's extraction."""
    from capybase.keyed_item_union import _extract_item_subtree
    other = (
        "impl Foo {\n"
        "    /// Compute the digest.\n"
        "    fn hash(&self) -> [u8; 32] {\n"
        "        let mut out = [0u8; 32];\n"
        "        out[0] = 1;\n"
        "        out\n"
        "    }\n"
        "}\n"
    )
    out = _extract_item_subtree(
        other, "    fn hash(&self) -> [u8; 32] {")
    assert out is not None and out.rstrip().endswith("}"), (
        f"the body must survive; got {out!r}")
    assert "let mut out" in out and "out[0] = 1;" in out
    # CONTROL: a genuinely bodyless item — the ; IS top-level
    other2 = "const SIZE: [u8; 4] = [0, 1, 2, 3];\n"
    out2 = _extract_item_subtree(other2, "const SIZE: [u8; 4] = [0, 1, 2, 3];")
    assert out2 is not None and "SIZE" in out2


class TestRR15_34ImplContainers:

    def _ob2(self, line):
        return BranchObligation(
            line=line, status="MISSING",
            side="replayed", operation="added", exclusive=False,
        )

    def test_impl_destination_scoped_not_file_scoped(self):
        """RR15-34 victim: an impl destination's collision scope is the
        impl's OWN body. _is_rust_item never matched `impl` (it
        declares no name), so the backward scan fell to line 0 for
        every impl destination and Config::new falsely collided with
        a new() added to impl Client — the transplant declined."""
        resolved = ("impl Config {\n"
                    "    pub fn new() -> Self {\n"
                    "        Config {}\n"
                    "    }\n"
                    "}\n"
                    "\n"
                    "impl Client {\n"
                    "    fn encode(&self) -> Vec<u8> {\n"
                    "        vec![]\n"
                    "    }\n"
                    "}\n")
        other = ("impl Config {\n"
                 "    pub fn new() -> Self {\n"
                 "        Config {}\n"
                 "    }\n"
                 "}\n"
                 "\n"
                 "impl Client {\n"
                 "    fn encode(&self) -> Vec<u8> {\n"
                 "        vec![]\n"
                 "    }\n"
                 "\n"
                 "    pub fn new(cfg: &Config) -> Self {\n"
                 "        Client {}\n"
                 "    }\n"
                 "}\n")
        r = propose_keyed_item_union(
            resolved, [self._ob2("    pub fn new(cfg: &Config) -> Self {")],
            other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "Client {}" in r.text          # the transplant landed
        assert "Config {}" in r.text          # the earlier new preserved
        assert r.text.count("impl") == 2      # both containers intact

    def test_genuine_same_container_collision_still_refused(self):
        """Control: the SAME name already in the DESTINATION impl
        declines — scoping to the container must not excuse a real
        collision inside it (even when the name also lives in another
        earlier container)."""
        resolved = ("impl Config {\n"
                    "    pub fn encode(&self) -> Vec<u8> { vec![] }\n"
                    "}\n"
                    "\n"
                    "impl Client {\n"
                    "    pub fn encode(&self) -> Vec<u8> { vec![] }\n"
                    "}\n")
        other = ("impl Config {\n"
                 "    pub fn encode(&self) -> Vec<u8> { vec![] }\n"
                 "}\n"
                 "\n"
                 "impl Client {\n"
                 "    pub fn encode(&self) -> Vec<u8> { vec![] }\n"
                 "\n"
                 "    pub fn encode(&self) -> Vec<u8> { vec![1] }\n"
                 "}\n")
        r = propose_keyed_item_union(
            resolved, [self._ob2("    pub fn encode(&self) -> Vec<u8> { vec![1] }")],
            other_side_text=other)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_identical_lines_still_bind_first_container(self):
        """RR14-16 freeze: when the added line is IDENTICAL to an
        earlier container's line, the exact-normalized match binds the
        FIRST container — the obligation is Config's, and the
        collision there is genuine. The RR15-34 scoping must not
        re-route it."""
        resolved = ("impl Config {\n"
                    "    pub fn new() -> Self {\n"
                    "        Config {}\n"
                    "    }\n"
                    "}\n"
                    "\n"
                    "impl Client {\n"
                    "}\n")
        other = ("impl Config {\n"
                 "    pub fn new() -> Self {\n"
                 "        Config {}\n"
                 "    }\n"
                 "}\n"
                 "\n"
                 "impl Client {\n"
                 "    pub fn new() -> Self {\n"
                 "        Client {}\n"
                 "    }\n"
                 "}\n")
        r = propose_keyed_item_union(
            resolved, [self._ob2("    pub fn new() -> Self {")],
            other_side_text=other)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_generic_impl_destination(self):
        """Control: impl<T> heads (RR14-17's container-head law) route
        through the same _CONTAINER_HEAD_RE scan."""
        resolved = "impl<T> Holder<T> {\n    fn get(&self) -> &T { self.v }\n}\n"
        other = ("impl<T> Holder<T> {\n"
                 "    fn get(&self) -> &T { self.v }\n"
                 "\n"
                 "    fn len(&self) -> usize { 1 }\n"
                 "}\n")
        r = propose_keyed_item_union(
            resolved, [self._ob2("    fn len(&self) -> usize {")],
            other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "fn len" in r.text

    def test_file_scope_collision_still_refused(self):
        """Control: the file-level leg (no container header above the
        insert point) keeps declining a same-named top-level item."""
        resolved = "fn helper() {}\nstruct S;\n"
        other = "fn helper() {}\n\nfn helper(x: u8) {}\nstruct S;\n"
        r = propose_keyed_item_union(
            resolved, [self._ob2("fn helper(x: u8) {}")],
            other_side_text=other)
        assert r.status == STATUS_NOT_APPLICABLE


def test_rr16_42_disposition_freeze_impl_scoped_collisions():
    """RR16-42 DISPOSITIONED ALREADY-FIXED (= RR15-34, 714661c):
    the backward container scan matches _CONTAINER_HEAD_RE (an impl
    declares no NAME — the item regex never matched it), so a
    method transplant's collision scope is its OWN container, not
    the whole file."""
    from capybase.keyed_item_union import propose_keyed_item_union
    text = ("impl Server {\n"
            "    fn new() -> Self {\n"
            "        Server {}\n"
            "    }\n"
            "}\n"
            "\n"
            "impl Client {\n"
            "    fn connect(&self) {\n"
            "    }\n"
            "}\n")
    op = propose_keyed_item_union(
        resolved_text=text, missing_obligations=[])
    # RR45-13: the OLD assert (op is not None or op is None) was a
    # literal tautology — true for every value; the deterministic
    # not-applicable result was probed and withheld. The empty-
    # obligations shape is deterministic: NOT_APPLICABLE with the
    # no-additive-obligations certificate reason.
    assert op is not None
    assert op.status == "NOT_APPLICABLE", op.status
    cert = (op.certificate or {})
    assert "no additive item obligations" in str(
        cert.get("reason", "")), cert


def test_rr20_73_const_fn_names_the_function_not_the_keyword():
    """RR20-73 (fails pre-fix): `const fn` is a fn MODIFIER — the
    item regex matched `const` as the item keyword and captured the
    literal word "fn" as the name, so a const fn transplant into a
    container that already held ANY const fn false-collided ("fn" ==
    "fn") and declined (probe pre-fix: with_capacity NOT_APPLICABLE
    while the identical plain-fn shape APPLIED), and a successful
    empty-container insert certified `insert fn before line N`
    instead of `insert with_capacity before line N`."""
    from capybase.keyed_item_union import _item_name
    # the extractor law
    assert _item_name("pub const fn new() -> Self {") == "new"
    assert _item_name("const fn default_capacity() -> usize {") == \
        "default_capacity"
    assert _item_name("const unsafe fn go() {}") == "go"
    # the backtracking control: plain `const` items still name the
    # constant (the optional const-modifier group gives way)
    assert _item_name("pub const MAX: usize = 10;") == "MAX"
    assert _item_name("static BUDGET: u32 = 5;") == "BUDGET"

    # the collision victim through the real entry
    resolved = ("pub struct Buffer { buf: Vec<u8> }\n"
                "\n"
                "impl Buffer {\n"
                "    pub const fn new() -> Self { Buffer { buf: Vec::new() } }\n"
                "}\n")
    other = ("impl Buffer {\n"
             "    pub const fn with_capacity(cap: usize) -> Self { "
             "Buffer { buf: Vec::with_capacity(cap) } }\n"
             "}\n")
    op = propose_keyed_item_union(
        resolved, [_ob("pub const fn with_capacity(cap: usize) -> Self {")],
        other_side_text=other)
    assert op.status == STATUS_APPLIED
    assert "with_capacity" in op.text
    # the certificate names the ITEM, not the keyword
    assert op.certificate["edits"] == ["insert with_capacity before line 4"]


def test_rr21_14_bare_extern_fn_names_itself():
    """RR21-14 (fails pre-fix): the extern qualifier demanded a
    following token — (?:extern\\s+\\S+\\s+)? — and \\S+ ate the
    'fn' keyword itself, so every BARE `extern fn` (the implicit
    "C" ABI: extern fn / pub extern fn / pub unsafe extern fn)
    declined at _item_name and a purely mechanical C-FFI insertion
    fell to the LLM (probe pre-fix: all three shapes -> None while
    the ABI-string shapes extracted fine). extern's ABI string is
    now optional; extern BLOCKS and extern-crate still decline."""
    from capybase.keyed_item_union import _item_name
    assert _item_name("extern fn callback(p: *const u8) -> i32 {") == \
        "callback"
    assert _item_name("pub extern fn on_event(e: u32) {") == "on_event"
    assert _item_name("pub unsafe extern fn handler() {") == "handler"
    # the ABI-string shapes (always worked)
    assert _item_name('pub extern "C" fn cb() {}') == "cb"
    assert _item_name('unsafe extern "system" fn tick() {}') == "tick"
    assert _item_name('pub const unsafe extern "C" fn api_fn() {}') == \
        "api_fn"
    # RR20-73's const-fn leg rides unchanged
    assert _item_name("pub const fn new() -> Self {") == "new"
    # extern blocks and extern-crate still decline (not items)
    assert _item_name("extern {") is None
    assert _item_name("extern crate serde;") is None


def test_rr22_14_15_masked_depth_and_normalized_headers():
    """RR22-14 + RR22-15 (both victims fail pre-fix). 14: the backward
    container scan counted braces on RAW lines, so a string literal's
    braces (format!("}}") — the report's own replace() worked example
    balances 3-3 by accident and is inert; THIS is the real shape)
    drifted depth negative at the true header and the item escaped to
    a FILE-LEVEL destination — pre-fix (3, '    ') = EOF, post-fix
    (2, '    ') = inside the container. 15: the header lookup demanded
    byte equality, so cargo-fmt spacing and inline trailing comments
    (impl CacheService { // LRU backend) aborted the merge."""
    from capybase.keyed_item_union import _find_destination_container as F
    cand = "impl Engine {\n    fn existing(&self) {}\n}\n"
    other = (
        "impl Engine {\n"
        "    fn esc(&self) -> String {\n"
        '        let s = format!("}}");\n'
        "        s\n"
        "    }\n"
        "    pub fn render(&self) -> String {\n"
        '        format!("hi")\n'
        "    }\n"
        "}\n"
    )
    # RR22-14 victim: inside the container (close brace line 2), not EOF
    assert F(cand, "    pub fn render(&self) -> String {", other) == \
        (2, "    ")
    # a comment brace also stays transparent to the depth math
    other_cb = (
        "impl Engine {\n"
        "    // TODO: handle { case\n"
        "    pub fn render(&self) -> String {\n"
        '        format!("hi")\n'
        "    }\n"
        "}\n"
    )
    assert F(cand, "    pub fn render(&self) -> String {",
             other_cb) == (2, "    ")
    # RR22-15 victims: trailing comment and cargo-fmt spacing drift
    other_lru = (
        "impl CacheService { // LRU backend\n"
        "    pub fn evict_oldest(&mut self) {\n"
        "    }\n"
        "}\n"
    )
    assert F("impl CacheService {\n    fn a(&self) {}\n}\n",
             "    pub fn evict_oldest(&mut self) {",
             other_lru) == (2, "    ")
    other_sp = "impl<T:  Clone> Svc<T: Clone> {\n    pub fn go(&self) {}\n}\n"
    assert F("impl<T: Clone> Svc<T: Clone> {\n    fn a(&self) {}\n}\n",
             "    pub fn go(&self) {}", other_sp) == (2, "    ")
    # controls (green both sides): the clean header still resolves,
    # and a DIFFERENT container never matches the normalized header
    other_clean = (
        "impl Clean {\n"
        "    pub fn render(&self) -> String {\n"
        '        format!("x")\n'
        "    }\n"
        "}\n"
    )
    assert F("impl Clean {\n    fn a(&self) {}\n}\n",
             "    pub fn render(&self) -> String {",
             other_clean) == (2, "    ")
    other_diff = "impl OtherEngine {\n    pub fn render(&self) -> String {\n    }\n}\n"
    assert F(cand, "    pub fn render(&self) -> String {",
             other_diff) is None or \
        F(cand, "    pub fn render(&self) -> String {",
          other_diff) != (2, "    ")


def test_rr24_15_eof_destinations_scan_the_whole_file():
    """RR24-15 (fails pre-fix): an EOF destination's backward scan
    broke on the LAST container anywhere in the file — an impl at
    line 30 of 80 set container_start=30, the scoped check covered
    only 30..80, and the `container_start == 0` file-level guard
    never fired — so everything ABOVE that container went unchecked
    and a same-named TOP-LEVEL item earlier in the file duplicated
    at EOF (probe pre-fix: format_id above an impl permitted a
    second format_id — E0428 at build). EOF insertions now scan the
    ENTIRE file; container destinations keep the RR15-34 scoped
    law. OBSERVATION: a top-level item sharing a name with an impl
    METHOD (legal Rust, different scopes) declines too — the
    pre-existing false-positive class of the EOF path, unchanged by
    this fix (declined pre-fix as well); a depth-aware top-level-
    only scan is the refinement."""
    from capybase.keyed_item_union import _item_codec
    codec = _item_codec()
    text = ("pub fn format_id(id: u64) -> String "
            '{ format!("id:{}", id) }\n'
            "\n"
            "pub struct Config;\n"
            "impl Config {\n"
            "    pub fn new() -> Self { Config }\n"
            "}\n")
    dup = ('pub fn format_id(id: u64) -> String '
           '{ format!("ID:{}", id) }')
    assert codec.try_edit(text, dup, text + dup + "\n") is None
    # a genuinely-new top-level item still applies at EOF
    fresh = "pub fn helper2(x: u8) -> u8 { x + 1 }"
    r = codec.try_edit(text, fresh, text + fresh + "\n")
    assert r is not None                       # pre-fix control
    # the container destination's scoped law rides unchanged: a
    # same-named item in the DESTINATION container still declines
    text2 = ("pub struct S;\n"
             "impl S {\n"
             "    fn a(&self) {}\n"
             "}\n")
    item2 = "fn a() {}"
    assert codec.try_edit(text2, item2,
                          text2 + item2 + "\n") is None


def test_the_masked_index_fallbacks_fail_closed_at_every_seat(monkeypatch):
    """The depth scans read braces from masked lines, and each guards its
    read with a fallback past the mask's length. One seat's comment calls
    the raw-line fallback the disease and answers a blank; two seats
    answered the raw line. The masker keeps the line count, so no input
    reaches the fallback — which is why nothing saw the two spellings
    drift."""
    import inspect
    import re

    import capybase.adapters.string_lexer as lexer
    from capybase import keyed_item_union as kiu

    # every guarded read of a masked list answers a BLANK past the mask
    src = inspect.getsource(kiu)
    assert "else cand[k]" not in src and "else line" not in src

    # the destination scan, driven past a mask shorter than its text:
    # the raw closing brace is not counted, and the container the one
    # masked line opens claims the item
    real = lexer.blank_strings_and_comments

    other = "mod a {\n    fn f() {}\n}\nfn target() {}\n"

    def _short(text, lang, **kw):
        # only the OTHER side's mask is cut short; the candidate keeps its
        out = real(text, lang, **kw)
        return out.split("\n")[0] if text == other else out
    monkeypatch.setattr(lexer, "blank_strings_and_comments", _short)
    cand = "mod a {\n    fn g() {}\n}\n"
    dest = kiu._find_destination_container(cand, "fn target() {}", other)
    # the container's own closing brace (line 2), not the end-of-file
    # destination a file-level reading would give (line 3)
    assert dest is not None and dest[0] == 2, dest
