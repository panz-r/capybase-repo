"""Named-field shadow-mode port (reuse-design stage 2, item 5a).

The existing `propose_named_field_union` stays authoritative; the
engine (`merge_keyed_collection` + a struct-field codec) runs alongside
on the SAME inputs. Shadow agreement is the bar.
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.deterministic_model import PrimitiveStatus
from capybase.keyed_collection import merge_keyed_collection, shadow_compare
from capybase.named_field_union import propose_named_field_union


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel=classify_channel(line), status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


class StructFieldCodec:
    """Rust struct-field insertion through the CollectionCodec protocol.

    Implements the SAME edit shape as `_try_insert_field`: find the
    destination struct by walking the other side back from the field,
    locate the same struct in the candidate, insert before the closing
    brace. Scope-qualified collision (claim-3 fix).
    """

    #: Matches ``struct Name<...> {`` or ``struct Name {``.
    _HEADER = __import__("re").compile(
        r"^\s*(?:pub\s+)?struct\s+(\w+)")
    _TUPLE = __import__("re").compile(r"\(.*\)\s*;?\s*$")

    def applicable_obligations(self, obligations):
        out = []
        for ob in obligations or []:
            if getattr(ob, "operation", "") != "added":
                continue
            if getattr(ob, "status", "") != "MISSING":
                continue
            if getattr(ob, "exclusive", False):
                continue
            line = getattr(ob, "line", "") or ""
            if not line.strip():
                continue
            ch = classify_channel(line)
            if ch in ("comment", "formatting", "directive"):
                continue
            # Must look like a struct field: name: Type,
            if not __import__("re").match(r"^\s*\w+\s*:\s*[^,]+,", line):
                continue
            out.append(line)
        return out

    def already_present(self, text, item, context=""):
        """Scope-qualified (claim-3 fix): the field name must exist in
        the DESTINATION struct, not anywhere in the file."""
        field_name = item.strip().split(":")[0].strip()
        struct_name = self._find_struct(item, text)
        if struct_name is None:
            return False  # can't determine — let try_edit decide
        lines = text.splitlines()
        header_idx = self._find_header(lines, struct_name)
        if header_idx is None:
            return False
        close = self._find_close(lines, header_idx)
        if close is None:
            return False
        for k in range(header_idx + 1, close):
            fn = lines[k].strip().split(":")[0].strip()
            if fn == field_name:
                return True
        return False

    def try_edit(self, text, item, context):
        """Insert the field before the destination struct's closing brace."""
        import re
        field_name = item.strip().split(":")[0].strip()
        if not context:
            return None
        other_lines = context.splitlines()
        # Find the field in the other side, then walk back to the struct.
        field_idx = None
        for i, ol in enumerate(other_lines):
            if ol.strip().split(":")[0].strip() == field_name:
                field_idx = i
                break
        if field_idx is None:
            return None
        struct_name = None
        for j in range(field_idx - 1, -1, -1):
            m = self._HEADER.match(other_lines[j])
            if m:
                struct_name = m.group(1)
                header = other_lines[j]
                break
        if struct_name is None:
            return None
        if self._TUPLE.search(header or ""):
            return None  # tuple struct — positional, not named
        # Find the same struct in the candidate.
        cand_lines = text.splitlines()
        header_idx = self._find_header(cand_lines, struct_name)
        if header_idx is None:
            return None
        close = self._find_close(cand_lines, header_idx)
        if close is None:
            return None
        # Scope-qualified collision check.
        for k in range(header_idx + 1, close):
            fn = cand_lines[k].strip().split(":")[0].strip()
            if fn == field_name:
                return None  # genuine collision in THIS struct
        # Insert before the closing brace.
        indent = self._detect_indent(cand_lines, header_idx, close)
        insert_line = indent + item.strip()
        if not insert_line.endswith(","):
            insert_line += ","
        pos = sum(len(l) + 1 for l in cand_lines[:close])
        pos = min(pos, len(text))
        return (pos, pos, insert_line + "\n")

    def local_validity(self, text):
        return text.count("{") == text.count("}")

    def _find_header(self, lines, struct_name):
        for i, l in enumerate(lines):
            m = self._HEADER.match(l)
            if m and m.group(1) == struct_name:
                return i
        return None

    def _find_close(self, lines, header_idx):
        depth = 0
        for i in range(header_idx, len(lines)):
            depth += lines[i].count("{") - lines[i].count("}")
            if depth == 0 and i > header_idx:
                return i
        return None

    def _detect_indent(self, lines, header, close):
        for k in range(header + 1, close):
            stripped = lines[k].lstrip()
            if stripped:
                return lines[k][:len(lines[k]) - len(stripped)]
        return "    "

    def _find_struct(self, item, text):
        # Simplified: return None (already_present defers to try_edit's
        # scope-qualified check when the struct can't be pre-determined).
        return None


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
    old = propose_named_field_union(resolved, missing, other_side_text=other)
    new = merge_keyed_collection(
        StructFieldCodec(), resolved, missing, other_side_text=other,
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
