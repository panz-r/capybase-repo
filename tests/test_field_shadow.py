"""Named-field shadow harness (reuse-design stage 2, item 5a — RR51-11).

Stage 3 SWITCHED: the engine (`merge_keyed_collection` + the
production `_field_codec()`) runs the lifecycle and
`propose_named_field_union` is a thin adapter over it — the engine is
authoritative (the old docstrings claimed the reverse). The A/B below
compares the ADAPTER (old) against the raw engine + production codec
(new) on the same inputs: agreement pins the adapter's wire mapping
(PrimitiveResult -> ImportUnionResult), not an old-code-vs-new-code
shadow. The stage-2 LOCAL replica this file carried is DELETED — it
had drifted from production (no RR16-21 trailing-comma span logic, no
RR21-15 backward comment scan) and the comparison was validating the
replica, not any production path; the universal codec contract is
pinned by test_codec_conformance.py.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.keyed_collection import merge_keyed_collection
from capybase.named_field_union import propose_named_field_union


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel=classify_channel(line), status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


SHADOW_CASES = [
    ("field_insert", "struct State<S> {\n    stream: S,\n}\n",
     "struct State<S> {\n    stream: S,\n    _marker: PhantomData<fn() -> S>,\n}\n",
     [_ob("    _marker: PhantomData<fn() -> S>,")]),
    ("collision", "struct S {\n    x: u32,\n}\n",
     "struct S {\n    x: String,\n}\n",
     [_ob("    x: String,")]),
    ("idempotent", "struct S {\n    a: u32,\n    b: u32,\n}\n",
     "struct S {\n    a: u32,\n    b: u32,\n}\n",
     [_ob("    b: u32,")]),
    ("no_destination", "fn main(){}\n",
     "struct Foo {\n    x: u32,\n}\n",
     [_ob("    x: u32,")]),
    ("no_other_side", "struct S {}\n", "", [_ob("    x: u32,")]),
    ("multiple_fields", "struct S {\n    a: u32,\n}\n",
     "struct S {\n    a: u32,\n    b: u32,\n    c: String,\n}\n",
     [_ob("    b: u32,"), _ob("    c: String,")]),
]


@pytest.mark.parametrize("name,resolved,other,missing", SHADOW_CASES)
def test_shadow_field_agrees(name, resolved, other, missing):
    from capybase.named_field_union import _field_codec  # RR51-11: the production codec
    old = propose_named_field_union(resolved, missing, other_side_text=other)
    new = merge_keyed_collection(
        _field_codec(), resolved, missing, other_side_text=other,
        mechanism_id="rust.field_engine/v0")
    old_status = str(old.status).lower()
    new_status = new.status.value
    assert old_status == new_status, (
        f"{name}: old={old_status} new={new_status} "
        f"reason={new.certificate.get('reason', '')[:80]}")
    if old_status == "applied":
        assert old.text == new.candidate, (
            f"{name}: texts differ:\n  old: {old.text[:100]}\n"
            f"  new: {new.candidate[:100]}")


def test_rr6_31_function_args_never_transplant_as_fields():
    """RR6-31 (fails pre-fix): _FIELD_RE matches multi-line fn
    signature parameters too, and the backward walk to the struct
    header was depth-blind — it crossed the function's context and the
    PRECEDING struct's closing brace, binding the parameter to that
    struct and splicing a function argument in as a struct field
    (severe syntax/type corruption). The walk is brace-bounded now: a
    net closer on the way up means the line lives outside every
    preceding struct; a genuine field's walk reaches its own header
    (struct S { reads as -1, the opener)."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    text = "pub struct Limits {\n    max: u32,\n}\n"
    # VICTIM: the param rides a fn signature AFTER the struct closed
    context = (
        "pub struct Limits {\n    max: u32,\n}\n\n"
        "pub fn wait(\n    timeout: Duration,\n) -> bool {\n    true\n}\n")
    out = codec.try_edit(text, "    timeout: Duration,", context)
    assert out is None, f"a function argument must not splice; got {out!r}"
    # CONTROL: the field genuinely inside the struct body still splices
    context2 = "pub struct Limits {\n    max: u32,\n    timeout: Duration,\n}\n"
    out2 = codec.try_edit(text, "    timeout: Duration,", context2)
    assert out2 is not None and "timeout: Duration" in out2[2]


def test_rr13_16_exact_obligation_line_names_its_struct():
    """RR13-16 (fails pre-fix): the field lookup matched the BARE NAME
    first — with two structs carrying the same field name (Header.id:
    u64 and the obligation's id: String for Entry), the walk bound
    Header and the insert landed in the WRONG struct (probe pre-fix:
    Header gained id: String; Entry never received it). The
    exact-normalized obligation line is matched first; the bare-name
    fallback stays for formatting drift."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    context = ("struct Header {\n    id: u64,\n}\n\n"
               "struct Entry {\n    id: String,\n    name: String,\n}\n")
    text = ("struct Header {\n    ver: u32,\n}\n\n"
            "struct Entry {\n    name: String,\n}\n")
    out = codec.try_edit(text, "    id: String,", context)
    assert out is not None
    edited = text[:out[0]] + out[2] + text[out[1]:]
    assert "id: String" in edited.split("struct Entry")[1]   # Entry
    assert "id: String" not in edited.split("struct Entry")[0]


def test_rr14_16_exact_item_line_binds_its_own_container():
    """RR14-16 (fails pre-fix): the item lookup matched the BARE NAME
    — with two impls carrying same-name methods (Request::new and
    Response::new), the FIRST one captured the binding and the
    destination container was impl Request while the obligation named
    Response's method (probe pre-fix: close idx 2 = Request's brace).
    The EXACT-normalized item line is matched first (the RR13-16
    named_field_union law); the bare-name fallback stays second for
    true formatting drift."""
    from capybase.keyed_item_union import _find_destination_container
    cand = ("impl Request {\n"
            "    pub fn new(url: &str) -> Self { Request {} }\n"
            "}\n"
            "impl Response {\n"
            "}\n")
    other = ("impl Request {\n"
             "    pub fn new(url: &str) -> Self { Request {} }\n"
             "}\n"
             "impl Response {\n"
             "    pub fn new(status: u16) -> Self { Response {} }\n"
             "}\n")
    item = "    pub fn new(status: u16) -> Self { Response {} }"
    # victim: binds impl Response's close (idx 4), not Request's (idx 2)
    assert _find_destination_container(cand, item, other) == (4, "    ")
    # control: a single container still binds it
    assert _find_destination_container(
        "impl A {\n}\n", "    fn id(&self) {}\n",
        "impl A {\n    fn id(&self) {}\n}\n") == (1, "    ")
    # control: true interior drift falls back to the bare-name law
    drift = "pub fn  new(status: u16) -> Self { Response {} }"
    out = _find_destination_container(cand, drift, other)
    assert out is not None   # today's fallback behavior preserved


def test_rr14_17_container_heads_cover_generics_visibility_unsafe():
    """RR14-17 (fails pre-fix): the container-header detector used
    bare startswith("impl ")/("mod ")/("trait ") prefix tests —
    generic impls (impl<T: Clone> — no space before the bracket),
    visibility-qualified mods/traits (pub mod, pub(crate) mod, pub
    trait), and unsafe impls all failed the test, container_header
    stayed None, and the Tier-A codec declined (the item silently
    routed away). The head regex admits the modifier prefixes and
    impl<|impl-spaces alike."""
    from capybase.keyed_item_union import _find_destination_container
    shapes = {
        "generic impl": ("impl<T: Clone> Container<T> {",
                         "    pub fn is_empty(&self) -> bool { false }"),
        "pub mod": ("pub mod api {", "    pub fn route() {}"),
        "pub trait": ("pub trait Send {", "    fn send(&self);"),
        "unsafe impl": ("unsafe impl Foo {", "    fn raw(&self) {}"),
        "pub(crate) mod": ("pub(crate) mod inner {", "    fn helper() {}"),
    }
    for name, (head, item) in shapes.items():
        other = head + "\n" + item + "\n}\n"
        cand = head + "\n}\n"
        assert _find_destination_container(cand, item, other) == \
            (1, "    "), name
    # controls: the plain impl; an fn line is never a container head
    assert _find_destination_container(
        "impl Foo {\n}\n", "    fn a(&self) {}\n",
        "impl Foo {\n    fn a(&self) {}\n}\n") == (1, "    ")


def test_rr14_21_single_line_struct_declines_not_corrupts():
    """RR14-21 (fails pre-fix): close_line == header_idx on a
    single-line struct (pub struct Point { x: f32, y: f32 }) — the
    insert at close_line placed the field BEFORE the struct header
    (probe pre-fix: '    z: f32,\\npub struct Point {...}' — a syntax
    error). Expanding a single-line struct needs an AST reformatter
    this codec is not; the codec declines and the item routes on."""
    from capybase.named_field_union import _field_codec
    codec = _field_codec()
    cand = "pub struct Point { x: f32, y: f32 }\nfn main() {}\n"
    ctx = "struct Point {\n    x: f32,\n    y: f32,\n    z: f32,\n}\n"
    assert codec.try_edit(cand, "    z: f32,", ctx) is None
    # control: the multi-line candidate still unions, inside the braces
    cand2 = "pub struct Point {\n    x: f32,\n}\n"
    out = codec.try_edit(cand2, "    z: f32,", ctx)
    s, e, r = out
    merged = cand2[:s] + r + cand2[e:]
    assert "    z: f32," in merged and merged.index("z: f32,") > \
        merged.index("struct Point")
