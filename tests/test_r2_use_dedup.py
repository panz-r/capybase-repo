"""R2 (sprint-22): exact-duplicate `use` statement dedup (rust).

Union-merged re-export lists can carry the same use line twice; rustc
rejects each duplicate with "defined multiple times" (sea-orm-0021: 17
errors). The sweep removes later exact duplicates, scope-aware, and
rides the coherence_repair_applied feature so R1's propagation and
fail-closed guard cover the deduped text.
"""

from capybase.config import ValidationConfig
from capybase.verification import (
    VerificationEngine,
    _dedup_rust_use_statements,
)


def test_exact_duplicates_removed():
    text = (
        "use brewkit::batch::prelude::*;\n"
        "use crate::brew::KegName;\n"
        "use crate::brew::KegName;\n"
        "use crate::brew::KegTrait;\n"
        "\n"
        "pub struct Foo;\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("use crate::brew::KegName;") == 1
    # order preserved, other lines untouched
    assert out.splitlines()[0] == "use brewkit::batch::prelude::*;"
    assert out.splitlines()[-1] == "pub struct Foo;"


def test_scope_aware_function_body_use_kept():
    text = (
        "use a::b;\n"
        "fn f() {\n"
        "    use a::b;\n"
        "}\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is None  # different scopes — nothing to remove


def test_no_duplicates_returns_none():
    assert _dedup_rust_use_statements("use a::b;\nfn f() {}\n") is None
    assert _dedup_rust_use_statements("fn f() {}\n") is None


def test_dedup_marks_repair_and_propagates(tmp_path):
    """verify_file: a spliced buffer with duplicate use lines is deduped,
    the repair is flagged, and the deduped text comes back on
    resolved_text (R1 propagation) for the caller to write."""
    original = (
        "mod m {\n"
        "<<<<<<< H\n"
        "    use crate::entity::EntityName;\n"
        "=======\n"
        "    use crate::entity::EntityName;\n"
        ">>>>>>> b\n"
        "}\n"
    )
    lines = original.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("<<<<<<<"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(">>>>>>>"))
    resolved = (
        "    use crate::entity::EntityName;\n"
        "    use crate::entity::EntityName;\n"
    )
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/prelude.rs", "rust", original, [((start, end), resolved)],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_applied"), res.features
    assert res.resolved_text is not None
    assert _dedup_rust_use_statements(res.resolved_text) is None  # deduped
    # the duplicate is gone from the returned text
    assert res.resolved_text.count("use crate::entity::EntityName;") == 1


# ---------------------------------------------------------------------------
# P1c (sprint-24): canonical-form dedup — pub use, multi-line groups,
# reordered items, cfg-attribute context
# ---------------------------------------------------------------------------

def test_pub_use_exact_duplicate_removed():
    """The original sweep only matched ``use `` — pub re-exports (the
    sea-orm class) were invisible to it."""
    text = (
        "pub use leafcard::Node as Card;\n"
        "pub use hourdial::WallTime as Timestamp;\n"
        "pub use leafcard::Node as Card;\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use leafcard::Node as Card;") == 1


def test_reordered_group_items_dedup():
    """{b, c} ≡ {c, b} — same bindings, different order. The later copy
    goes."""
    text = (
        "pub use crate::{Alpha, Beta};\n"
        "fn f() {}\n"
        "pub use crate::{ Beta, Alpha };\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use crate::") == 1
    assert "fn f() {}" in out


def test_multiline_group_vs_singleline_dedup():
    """A multi-line grouped re-export ≡ its single-line form after
    whitespace collapse + item sort."""
    text = (
        "pub use crate::{\n"
        "    error::*, ActiveModelTrait, ColumnTrait,\n"
        "};\n"
        "fn f() {}\n"
        "pub use crate::{ ColumnTrait, error::*, ActiveModelTrait };\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use crate::{") == 1
    assert "fn f() {}" in out


def test_cfg_gated_groups_do_not_collide():
    """The sea-orm-0021 oracle shape: two ``pub use crate::{...}`` groups
    distinguished ONLY by #[cfg(feature)] — different bindings, both must
    survive."""
    text = (
        "#[cfg(feature = \"macros\")]\n"
        "pub use crate::{\n"
        "    DeriveActiveModel, DeriveColumn,\n"
        "};\n"
        "\n"
        "pub use crate::{\n"
        "    error::*, ActiveModelTrait, ColumnTrait,\n"
        "};\n"
    )
    assert _dedup_rust_use_statements(text) is None


def test_same_cfg_same_items_dedup():
    """Two cfg-gated re-exports with IDENTICAL attributes and paths — the
    later copy is redundant."""
    text = (
        "#[cfg(feature = \"extras-cards\")]\n"
        "pub use leafcard::Node as Card;\n"
        "\n"
        "#[cfg(feature = \"extras-cards\")]\n"
        "pub use leafcard::Node as Card;\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use leafcard::Node as Card;") == 1
    assert out.count('#[cfg(feature = "extras-cards")]') == 1


def test_sea_orm_oracle_untouched():
    """A prelude with the sea-orm-0021 layout, under synthetic names: no
    dedup (all groups are cfg-distinct or bind different names)."""
    text = (
        "pub use crate::{\n"
        "    brew::*, FermentPlan, Gravity, Hop, Keg,\n"
        "    KegTrait, MashStep, Tun, Wort,\n"
        "};\n"
        "\n"
        "#[cfg(feature = \"derive\")]\n"
        "pub use crate::{\n"
        "    DeriveKeg, DeriveTun,\n"
        "    DeriveBatch, DeriveRecipe,\n"
        "};\n"
        "\n"
        "#[cfg(feature = \"extras-cards\")]\n"
        "pub use leafcard::Node as Card;\n"
        "\n"
        "#[cfg(feature = \"extras-clock\")]\n"
        "pub use hourdial::WallTime as Timestamp;\n"
    )
    assert _dedup_rust_use_statements(text) is None


def test_union_merged_double_group_dedups():
    """The actual merge failure shape: a union splice emits the same
    cfg-distinct-free group twice with slightly different formatting."""
    text = (
        "pub use crate::{\n"
        "    brew::*, KegTrait, MashTrait,\n"
        "};\n"
        "\n"
        "pub use crate::{ MashTrait, brew::*, KegTrait };\n"
        "\n"
        "#[cfg(feature = \"extras-cards\")]\n"
        "pub use leafcard::Node as Card;\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use crate::{") == 1
    assert out.count("Node as Card") == 1


def test_subset_group_absorbed_by_larger_union():
    """Cycle-G: the sea-orm cascade shape — a union group plus a residual
    side fragment whose items are a SUBSET. The smaller is redundant
    (every name it binds is bound by the larger); rustc would reject both
    as 'defined multiple times'."""
    text = (
        "#[cfg(feature = \"macros\")]\n"
        "pub use crate::{\n"
        "    DeriveActiveModel, DeriveColumn, DeriveEntity,\n"
        "};\n"
        "\n"
        "#[cfg(feature = \"macros\")]\n"
        "pub use crate::{ DeriveActiveModel, DeriveColumn };\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use crate::{") == 1
    assert out.count("DeriveActiveModel") == 1


def test_superset_absorbs_earlier_subset():
    """The mirror direction: the smaller group comes FIRST, the union
    second. The earlier subset is absorbed (dropped retroactively)."""
    text = (
        "#[cfg(feature = \"macros\")]\n"
        "pub use crate::{ DeriveActiveModel };\n"
        "\n"
        "#[cfg(feature = \"macros\")]\n"
        "pub use crate::{\n"
        "    DeriveActiveModel, DeriveColumn, DeriveEntity,\n"
        "};\n"
    )
    out = _dedup_rust_use_statements(text)
    assert out is not None
    assert out.count("pub use crate::{") == 1


def test_disjoint_groups_not_collapsed():
    """Same prefix, no overlap — both stay (they bind different names)."""
    text = (
        "pub use crate::{Alpha, Beta};\n"
        "pub use crate::{Gamma, Delta};\n"
    )
    assert _dedup_rust_use_statements(text) is None


def test_partial_overlap_both_stay():
    """Partial overlap (neither is a subset) — both stay; dropping either
    would lose bindings. (Union-vs-intersection is NOT decided here.)"""
    text = (
        "pub use crate::{Alpha, Beta};\n"
        "pub use crate::{Beta, Gamma};\n"
    )
    assert _dedup_rust_use_statements(text) is None


def test_subset_with_different_cfg_not_collapsed():
    """A cfg-gated subset is NOT absorbed by an ungated superset —
    different binding conditions."""
    text = (
        "pub use crate::{Alpha, Beta};\n"
        "#[cfg(feature = \"x\")]\n"
        "pub use crate::{Alpha};\n"
    )
    assert _dedup_rust_use_statements(text) is None


def test_rr15_39_trailing_comment_never_bundles_the_next_statement():
    """RR15-39 leg 1: the logical-statement terminator test read
    ``endswith(';')`` on the RAW line — ``use a::B; // shared`` ends
    with 'shared', and the swallow loop pulled the FOLLOWING statement
    into the use span. Two live harms (probe pre-fix): a duplicate use
    hidden inside a preceding commented use's span never collided with
    its twin (the 'defined multiple times' error stood), and on a key
    collision the swallowed statement was deleted with the duplicate.
    Comments are stripped before the terminator test now."""
    from capybase.verification import _dedup_rust_use_statements

    # the missed-dedup victim: use a::D's duplicate pair must collide
    # even when a commented use precedes it (pre-fix: None — no dedup)
    t = "use a::B; // shared handle\nuse a::D;\nuse a::D;\n"
    assert _dedup_rust_use_statements(t) == \
        "use a::B; // shared handle\nuse a::D;\n"

    # the report's own shape: the fns are never part of any use span
    # — only the duplicate use line drops (pre-fix: both swallowed
    # spans keyed differently, or a twin was deleted)
    t2 = "use a::B; // c\nfn keep_me() {}\nuse a::B; // c\nfn keep_me2() {}\n"
    assert _dedup_rust_use_statements(t2) == \
        "use a::B; // c\nfn keep_me() {}\nfn keep_me2() {}\n"


def test_rr15_39_multiline_attribute_drops_with_its_duplicate():
    """RR15-39 leg 2: the attribute backward scan required every
    attribute line to start with #[ — a multi-line cfg's closer `)]`
    stopped it, so a dropped duplicate orphaned the attribute above it
    (live probe pre-fix: the use deleted, the #[cfg(\\n...\\n)] left
    dangling). The walk is a state machine now: a ]-ending non-#[ line
    is a multi-line CLOSER, its opener must be found above, and an
    unfinished walk reverts to the last complete attribute boundary.
    THE BLUEPRINT'S WALK WAS REJECTED: its continuation test
    (``not prev.endswith(']')``) absorbs any preceding code line not
    ending in ] — a statement above the attribute included."""
    from capybase.verification import _dedup_rust_use_statements

    # victim: both duplicates carry the same multi-line attribute —
    # the second drops WITH its attribute, fn kept, no orphan
    t = ('#[cfg(\n    feature = "foo"\n)]\nuse bar::Baz;\n\n'
         'fn keep() {}\n\n'
         '#[cfg(\n    feature = "foo"\n)]\nuse bar::Baz;\n')
    assert _dedup_rust_use_statements(t) == \
        '#[cfg(\n    feature = "foo"\n)]\nuse bar::Baz;\n\nfn keep() {}\n\n'

    # a stray ] line above a use must NEVER absorb preceding code
    # (the revert law — pre-fix the scan stopped at it harmlessly,
    # the blueprint's walk would have eaten fn code_above)
    t2 = "fn code_above() {}\n]\nuse x::Y;\nuse x::Y;\n"
    assert _dedup_rust_use_statements(t2) == \
        "fn code_above() {}\n]\nuse x::Y;\n"

    # controls: attributed vs bare never collide (attrs are identity)
    assert _dedup_rust_use_statements(
        '#[cfg(test)]\nuse x::Y;\nuse x::Y;\n') is None
    # stacked attributes (single + multi-line) parse as one attrs block
    assert _dedup_rust_use_statements(
        '#[cfg(a)]\n#[cfg(\n    b\n)]\nuse x::Y;\n\n'
        '#[cfg(a)]\n#[cfg(\n    b\n)]\nuse x::Y;\n') is not None


def test_review_block_comment_tail_does_not_hide_duplicates():
    """Review pass over RR15-39: the terminator strip handled // only —
    a trailing /* ... */ block comment kept the swallow alive and hid
    the next statement's duplicate pair from dedup exactly like the
    line-comment victim (probe pre-extension: None). Both comment
    forms strip now; multi-line use groups are untouched."""
    from capybase.verification import _dedup_rust_use_statements

    t = "use a::B; /* shared */\nuse a::D;\nuse a::D;\n"
    assert _dedup_rust_use_statements(t) == "use a::B; /* shared */\nuse a::D;\n"
    # multi-line group spanning a /* inside braces still parses as one stmt
    t2 = "use a::{\n    B, /* keep */\n};\nuse a::{B};\n"
    r2 = _dedup_rust_use_statements(t2)
    assert r2 is None or "use a::{" in r2  # no corruption either way
