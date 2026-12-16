"""TRIAL-R42 improvement-candidate pins (IC1/IC2/IC7/IC7b/IC3/IC4).

Every pin here was driven red against the pre-fix code before its fix
landed (the trial's own flight artifacts are the fixtures' provenance;
the corpus-shaped fixtures are re-created under synthetic names):

- IC1: php-history-0018 — the NEWS header banner is a column-0 run of
  79 ``|``; ``_is_marker`` prefix-matched it as the diff3 base marker
  and the whole-file markers gate false-fired twice on a buffer with
  zero real blocks (parse_marker_blocks: 0), forcing an escalation the
  harness fresh-gate then overrode.
- IC2: sea-orm-history-0027 — the post-accept intent-coverage restore
  re-inserted the current side's stale trait-method signature (still
  returning the pre-merge error type) beside the merged one (duplicate
  definition; the modification was invisible to a guard that only
  understands assignment LHS).
- IC7: structural.duplicate_definitions is method-blind — the shipped
  sea-orm buffer (two signatures of one trait method in a single trait)
  returned [].
- IC7b: the whole-file repair draw dispatched with an EMPTY
  validator-feedback list ("(no specific failures reported)") — a
  model draw with zero actionable information.
- IC3: the R1 fail-closed law had no exit when the project oracle
  never ran at all (cargo offline) — the post-accept repair could not
  be certified AND could not be reverted.
- IC4: dead_gate's failure-key vocabulary is compiler diagnostics
  only; the R1 policy message is not one.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.adapters.parsers import (  # noqa: E402
    MarkerBlock,
    _is_marker,
    contains_markers,
    parse_marker_blocks,
)


# ---------------------------------------------------------------------------
# IC1 — the exact-7 marker law, carried to BASE/CURRENT/REPLAYED
# ---------------------------------------------------------------------------

#: A changelog header banner in the php-src NEWS shape (php-history-0018:
#: a column-0 run of 79 `|`), under a synthetic project name.
_PHP_NEWS_BANNER = "|" * 79

#: The head of a gate buffer shaped like the one the false-fail ran on
#: (flight 2d71d0156388, snapshots/gate-buffer-NEWS.r0): banner + clean
#: content, zero conflict blocks anywhere in the file.
_PHP_NEWS_BUFFER_HEAD = (
    "LOOM                                                                    CHANGES\n"
    + _PHP_NEWS_BANNER
    + "\n"
    + "19 Apr 2026, Loom 2.6.0\n"
    + "\n"
    + "- Weaving:\n"
    + "  . Fixed a skipped pick when a treadle count of zero is read. (Mira)\n"
)


def test_ic1_php_news_banner_is_not_a_marker() -> None:
    # Pre-fix: prefix-matched _MARK_BASE ("|||||||") -> the whole-file
    # markers gate false-fired on a fully-resolved buffer (twice).
    assert _is_marker(_PHP_NEWS_BANNER) is None


def test_ic1_php_news_gate_buffer_is_marker_free() -> None:
    # The false-fail victim's shape: banner + resolved content, and
    # the block parser agrees there is nothing to splice.
    assert contains_markers(_PHP_NEWS_BUFFER_HEAD) is False
    assert parse_marker_blocks(_PHP_NEWS_BUFFER_HEAD) == []


def test_ic1_exact_seven_with_git_labels_still_marks() -> None:
    assert _is_marker("<<<<<<< HEAD") == "<<<<<<<"
    assert _is_marker("<<<<<<<") == "<<<<<<<"
    assert _is_marker("<<<<<<< /tmp/x.cur") == "<<<<<<<"
    assert _is_marker("||||||| merged common ancestors") == "|||||||"
    assert _is_marker(">>>>>>>") == ">>>>>>>"
    assert _is_marker(">>>>>>> deadbeef (Add overload)") == ">>>>>>>"
    assert _is_marker("=======") == "======="  # the S27-10 divider law held


def test_ic1_long_same_char_runs_are_banners_everywhere() -> None:
    assert _is_marker("<" * 20 + " HEAD") is None
    assert _is_marker(">" * 9) is None
    assert _is_marker("|" * 10 + " merged common ancestors") is None
    assert _is_marker("=" * 32) is None  # RST underline (S27-10)


def test_ic1_crlf_marker_lines_still_mark() -> None:
    assert _is_marker("<<<<<<< HEAD\r") == "<<<<<<<"
    assert _is_marker("|||||||\r") == "|||||||"


def test_ic1_real_diff3_block_still_parses() -> None:
    text = (
        "before\n"
        "<<<<<<< HEAD\n"
        "current body\n"
        "||||||| merged common ancestors\n"
        "base body\n"
        "=======\n"
        "replayed body\n"
        ">>>>>>> topic-branch\n"
        "after\n"
    )
    blocks = parse_marker_blocks(text)
    assert len(blocks) == 1
    b = blocks[0]
    assert isinstance(b, MarkerBlock)
    assert b.current_text == "current body"
    assert b.base_text == "base body"
    assert b.replayed_text == "replayed body"
    assert contains_markers(text) is True


# ---------------------------------------------------------------------------
# IC2 — the post-accept restore never re-adds a variant the candidate holds
# ---------------------------------------------------------------------------

from capybase.deterministic_rungs import _try_restore_common_lines  # noqa: E402

#: sea-orm-history-0027 unit src/executor/query.rs:1:0 — the flight's
#: attempt-0 prompt (flight 89c162ac75c4), re-created under synthetic
#: names. Current's signature is a MODIFIED base line (``;``-terminated,
#: the bound moved into the trait head); replayed keeps the bound and
#: swaps the error type.
_SEA_BASE = (
    "pub trait ReadSetting {\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ConfigError>\n"
    "    where\n"
    "        Self: Clone;"
)
_SEA_CURRENT = (
    "pub trait ReadSetting: Clone {\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ConfigError>;"
)
_SEA_REPLAYED = (
    "pub struct ReadError;\n"
    "\n"
    "impl From<ReadError> for ConfigError {\n"
    "    fn from(_: ReadError) -> ConfigError {\n"
    "        ConfigError::Missing\n"
    "    }\n"
    "}\n"
    "\n"
    "pub trait ReadSetting {\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError>\n"
    "    where\n"
    "        Self: Clone;"
)
#: The accepted answer's shape (candidate 41c672; the retry ddc453 was
#: byte-identical) — consistent with every impl in the file.
_SEA_CANDIDATE = (
    "pub struct ReadError;\n"
    "\n"
    "impl From<ReadError> for ConfigError {\n"
    "    fn from(_: ReadError) -> ConfigError {\n"
    "        ConfigError::Missing\n"
    "    }\n"
    "}\n"
    "\n"
    "pub trait ReadSetting: Clone {\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError>;\n"
    "}"
)


def test_ic2_sea_orm_restore_never_duplicates_the_merged_signature() -> None:
    # Pre-fix: Phase-2 restored current's `fn read_setting ...
    # ConfigError;` beside the merged ReadError signature (two
    # `fn read_setting` in one trait).
    out = _try_restore_common_lines(
        _SEA_CANDIDATE, _SEA_BASE, _SEA_CURRENT, _SEA_REPLAYED, "rust")
    text = out if out is not None else _SEA_CANDIDATE
    assert text.count("fn read_setting(") == 1, text


def test_ic2_declaration_identity_blocks_a_second_variant() -> None:
    # The candidate already declares (fn, helper); current's own variant of
    # the declaration is one-side-specific (absent from base and replayed)
    # and must not be restored beside it.
    base = "fn main() {\n}\n"
    current = "fn main() {\n}\npub fn helper() -> u32 { 1 }\n"
    replayed = "fn main() {\n}\nfn other() {}\n"
    candidate = "fn main() {\n}\nfn other() {}\npub fn helper(x: u32) -> u32 { x }\n"
    out = _try_restore_common_lines(candidate, base, current, replayed, "rust")
    text = out if out is not None else candidate
    assert text.count("fn helper(") == 1, text


def test_ic2_punctuation_family_blocks_a_duplicate_statement() -> None:
    # Current terminated base's call with ';' (a MODIFICATION of the base
    # line); the candidate already holds the base form of that same line —
    # restoring current's variant would run the call twice.
    base = "void f() {\n    process(config)\n}\n"
    current = "void f() {\n    process(config);\n}\n"
    replayed = "void f() {\n    init();\n}\n"
    candidate = "void f() {\n    init();\n    process(config)\n}\n"
    out = _try_restore_common_lines(candidate, base, current, replayed, "c")
    text = out if out is not None else candidate
    assert text.count("process(config)") == 1, text


def test_ic2_control_a_genuinely_dropped_addition_is_still_restored() -> None:
    # A one-side ADDITION the candidate dropped (no variant of it anywhere
    # in the candidate) is the restore's legitimate job — still restored.
    base = "fn main() {\n    a();\n}\n"
    current = "fn main() {\n    a();\n    log_start();\n}\n"
    replayed = "fn main() {\n    a();\n    b();\n}\n"
    candidate = "fn main() {\n    a();\n    b();\n}\n"
    out = _try_restore_common_lines(candidate, base, current, replayed, "rust")
    assert out is not None and "log_start();" in out


def test_ic2_control_a_dropped_side_modification_is_still_restored() -> None:
    # Replayed DELETED the slot, current modified it (base `x()` -> `x();`),
    # and the candidate dropped it entirely: no variant of the line is in
    # the candidate, so the coverage restore stands (the guard only blocks
    # when the candidate already carries the same line family).
    base = "fn f() {\n    x()\n    keep();\n}\n"
    current = "fn f() {\n    x();\n    keep();\n}\n"
    replayed = "fn f() {\n    keep();\n}\n"
    candidate = "fn f() {\n    keep();\n}\n"
    out = _try_restore_common_lines(candidate, base, current, replayed, "rust")
    assert out is not None and "x();" in out


def test_a_directive_the_answer_kept_under_another_comment_is_not_dropped() -> None:
    """Both sides close a guard with ``#endif /* NAME */`` and the answer
    closes it with ``#endif``. The restore read the commented line as
    dropped and inserted it above the answer's own: two closes for one
    open, and the whole-file gate refused a valid answer. A line is
    dropped only when no line of the answer is the same line modulo
    whitespace and a trailing comment."""
    base = "#ifdef HAVE_UNISTD_H\n#include <unistd.h>\n#endif /* HAVE_UNISTD_H */\n"
    candidate = "#ifdef HAVE_UNISTD_H\n#include <unistd.h>\n#endif\n"
    out = _try_restore_common_lines(candidate, base, base, base, "c")
    assert out is None, out


def test_a_declaration_the_answer_kept_under_another_comment_is_not_dropped() -> None:
    """Each side wrote the same new declaration with its own ``//`` comment
    and the answer kept the declaration alone. Both commented lines read as
    one-side additions the answer lacked, and were restored beside it: the
    same name declared three times. They are the answer's line."""
    base = "int height;\n"
    current = "int height;\nint width;  // in cells\n"
    replayed = "int height;\nint width;  // in columns\n"
    candidate = "int height;\nint width;\n"
    out = _try_restore_common_lines(candidate, base, current, replayed, "cpp")
    assert out is None, out


def test_a_comment_opener_inside_a_string_is_no_trailing_comment() -> None:
    """Control: ``/* */`` inside a string literal is text. Two lines that
    differ only there are different lines, and the dropped one is
    restored."""
    base = 'static const char *a = "x";\n'
    current = base + 'static const char *p = "/*(nested)*/";\n'
    candidate = base + 'static const char *q = "/*(other)*/";\n'
    out = _try_restore_common_lines(candidate, base, current, base, "c")
    assert out is not None and 'p = "/*(nested)*/"' in out, out


def test_a_dropped_line_that_carries_a_comment_is_still_restored() -> None:
    """Control: the answer has no line of the dropped one's family. Its
    comment does not save it from being dropped, and it is restored as
    before."""
    base = "fn main() {\n    a();\n}\n"
    current = "fn main() {\n    a();\n    log_start(); // begins the log\n}\n"
    candidate = "fn main() {\n    a();\n}\n"
    out = _try_restore_common_lines(candidate, base, current, base, "rust")
    assert out is not None and "log_start();" in out, out


#: an errno list, in the shape of libuv-history-0082 under synthetic names:
#: upstream aligned the backslashes and added one entry; the replayed commit
#: added two entries in the base's spacing. The last entry's text reaches the
#: alignment column, so its line is the same in every text.
_LIST_COL = 62


def _entry(name: str, num: int, message: str, aligned: bool) -> str:
    text = f'    A({name}, {num}, "{message}")'
    return text.ljust(_LIST_COL - 1) + " \\" if aligned else text + " \\"


_LIST_BASE = ("#define UV_ERRNO_LIST(A) \\\n"
              + _entry("EBADF", 9, "Bad file descriptor", False) + "\n"
              + _entry("EAGAIN", 11, "Resource temporarily unavailable", False)
              + "\n"
              + '    A(EINVAL, 22, "Invalid argument")\n')
_LIST_CURRENT = (
    "#define UV_ERRNO_LIST(A)".ljust(_LIST_COL - 1) + " \\\n"
    + _entry("EBADF", 9, "Bad file descriptor", True) + "\n"
    + _entry("EAGAIN", 11, "Resource temporarily unavailable", True) + "\n"
    + _entry("ESPIPE", 29, "Illegal seek", True) + "\n"
    + '    A(EINVAL, 22, "Invalid argument")\n')
_LIST_REPLAYED = (
    _LIST_BASE[:-len('    A(EINVAL, 22, "Invalid argument")\n')]
    + _entry("ESPIPE", 29, "Illegal seek", False) + "\n"
    + _entry("EDOM", 33, "Math argument out of domain of func", False) + "\n"
    + '    A(EINVAL, 22, "Invalid argument")\n')
#: the answer: upstream's spacing, the replayed commit's second entry kept
_LIST_CANDIDATE = (
    _LIST_CURRENT[:-len('    A(EINVAL, 22, "Invalid argument")\n')]
    + _entry("EDOM", 33, "Math argument out of domain of func", True) + "\n"
    + '    A(EINVAL, 22, "Invalid argument")\n')


def test_an_entry_the_answer_kept_in_another_spacing_is_not_put_back() -> None:
    """The answer kept both of the replayed commit's entries, in upstream's
    spacing. Each read as a one-side addition the answer lacked — the
    lines differ in their inner spacing only — and was put back beside its
    own near-copy: in a macro list that is a redeclaration. A line is
    dropped only when no line of the answer is its own tokens."""
    out = _try_restore_common_lines(
        _LIST_CANDIDATE, _LIST_BASE, _LIST_CURRENT, _LIST_REPLAYED, "c")
    assert out is None, out


def test_the_same_tokens_are_one_line_in_a_language_that_reads_no_spacing(
) -> None:
    """A line's tokens, string literals whole, are its identity where no
    rule of the language reads the whitespace between them."""
    from capybase.deterministic_rungs import _restore_would_duplicate

    # a space before the parenthesis, and a second space after the comma
    kept = ['  XX (ECANCELED,  125, "Operation canceled"),   \\']
    assert _restore_would_duplicate('XX(ECANCELED, 125, "Operation canceled"), \\',
                                    kept, "c")
    assert _restore_would_duplicate('XX(ECANCELED, 125, "Operation canceled"), \\',
                                    kept, "cpp")
    assert _restore_would_duplicate("use std::sync::Arc;", ["use std :: sync :: Arc ;"],
                                    "rust")
    assert _restore_would_duplicate("$n = count($rows);", ["$n = count ($rows);"],
                                    "php")
    # a space inside a run of punctuation splits the run: another token
    # run, so not this identity — the line is restored as before
    assert not _restore_would_duplicate("x[(i)] = 1;", ["x[ (i)] = 1;"], "c")
    # the alias of a language reads its rule
    assert _restore_would_duplicate('XX(ECANCELED, 125, "Operation canceled"), \\',
                                    kept, "c++")
    # a string literal's own text is exact
    assert not _restore_would_duplicate('XX(ECANCELED, 125, "Operation cancel"), \\',
                                        kept, "c")
    # no variant of the line: still the restore's job
    assert not _restore_would_duplicate('XX(EDOM, 33, "Math argument"), \\', kept, "c")


def test_pythons_lines_keep_their_spacing_as_their_own() -> None:
    """Control: Python reads the whitespace at a line's start as its block
    structure, so it gains no token identity: the three identities stand,
    and a line differing in its inner spacing is restored as before."""
    from capybase.deterministic_rungs import _restore_would_duplicate

    kept = ["x = compute( 1 )"]
    assert not _restore_would_duplicate("x = compute(1)", kept, "python")
    assert not _restore_would_duplicate("x = compute(1)", kept, None)
    # the identities that held before still hold
    assert _restore_would_duplicate("x = compute(1)", ["  x = compute(1)  # one"],
                                    "python")


def test_restore_common_lines_never_inserts_unreachable_dead_code() -> None:
    """php-history-0036: _try_restore_common_lines inserted `return fast;`
    directly after `return NULL;` inside the same block, injecting both
    unreachable dead code and an undeclared variable from the other side's
    algorithm. Neither inserting live code after an unconditional exit nor
    inserting an unconditional exit before live code in the same block is
    a valid restoration."""
    base = "if (limit) {\n    return NULL;\n}\n"
    current = "if (++depth > max_depth) {\n    return NULL;\n}\n"
    replayed = "if (!fast) {\n    return NULL;\n    return fast;\n}\n"
    candidate = "if (++depth > max_depth) {\n    return NULL;\n}\n"
    out = _try_restore_common_lines(candidate, base, current, replayed, "c")
    assert out is None or "return fast;" not in out, out

    # Also refuse inserting an unconditional return ahead of live statements.
    base2 = "void f(int x) {\n    work(x);\n}\n"
    cur2 = "void f(int x) {\n    return;\n    work(x);\n}\n"
    cand2 = "void f(int x) {\n    work(x);\n}\n"
    out2 = _try_restore_common_lines(cand2, base2, cur2, base2, "c")
    assert out2 is None or "return;" not in out2, out2


def test_a_guard_refusal_is_counted_as_such_not_as_no_position() -> None:
    """A position the sides offered and the dead-code guard refused is its
    own count in the decline record. Folded into ``no_position`` it read as
    "no insertion point in the sides" — the wrong reason for a line that
    had one."""
    base = "if (limit) {\n    return NULL;\n}\n"
    current = "if (++depth > max_depth) {\n    return NULL;\n}\n"
    replayed = "if (!fast) {\n    return NULL;\n    return fast;\n}\n"
    candidate = "if (++depth > max_depth) {\n    return NULL;\n}\n"
    decline = []
    out = _try_restore_common_lines(
        candidate, base, current, replayed, "c", decline=decline)
    assert out is None, out
    # two lines lacked, one trial unbalanced, one refused by the guard
    assert decline == [{"dropped": 2, "unbalanced": 1, "no_position": 0,
                        "dead_code_refused": 1}], decline


# ---------------------------------------------------------------------------
# IC7 — the duplicate-definition finder sees same-named trait/impl members
# ---------------------------------------------------------------------------

from capybase.adapters import structural  # noqa: E402

#: The shipped sea-orm-0027 trait shape (final/resolved, lines 34-37),
#: under synthetic names: two bodiless signatures of one trait method in
#: ONE trait — E0428 in rustc.
_SEA_SHIPPED_TRAIT = (
    "use crate::ConfigError;\n"
    "\n"
    "pub enum ReadError {\n"
    "    Absent,\n"
    "    Malformed(String),\n"
    "}\n"
    "\n"
    "pub trait ReadSetting: Clone {\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ConfigError>;\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError>;\n"
    "}\n"
)


def _dupe_names(found) -> set[str]:
    return {name for _kind, name, _rows in (found or [])}


def test_ic7_two_bodiless_trait_signatures_are_a_duplicate() -> None:
    # Pre-fix: [] — the parser's associated-item emitter dedups by name per
    # container, so the IR never held the second signature.
    found = structural.duplicate_definitions(_SEA_SHIPPED_TRAIT, "rust")
    assert "read_setting" in _dupe_names(found), found
    rows = next(r for _k, n, r in found if n == "read_setting")
    assert rows == [9, 10]  # 1-based rows of both occurrences


def test_ic7_braced_twin_in_one_impl_still_reported_once() -> None:
    src = (
        "struct S;\n"
        "impl S {\n"
        "    fn go(&self) -> u32 { 1 }\n"
        "    fn go(&self) -> u32 { 2 }\n"
        "}\n"
    )
    found = structural.duplicate_definitions(src, "rust")
    hits = [f for f in found if f[1] == "go"]
    assert len(hits) == 1, found


def test_ic7_control_same_name_in_sibling_impls_is_legal() -> None:
    # The shipped sea-orm-0027 file carries 7 signatures of one method
    # across distinct impls — legal, never a finding.
    src = (
        "pub trait ReadSetting: Clone {\n"
        "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError>;\n"
        "}\n"
        "impl ReadSetting for u16 {\n"
        "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError> { todo!() }\n"
        "}\n"
        "impl ReadSetting for i128 {\n"
        "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError> { todo!() }\n"
        "}\n"
    )
    assert "read_setting" not in _dupe_names(
        structural.duplicate_definitions(src, "rust"))


def test_ic7_control_cfg_gated_alternatives_are_legal() -> None:
    src = (
        "impl Conn {\n"
        "    #[cfg(feature = \"mysql\")]\n"
        "    fn connect(&self) -> u8 { 1 }\n"
        "    #[cfg(not(feature = \"mysql\"))]\n"
        "    #[inline]\n"
        "    fn connect(&self) -> u8 { 2 }\n"
        "}\n"
    )
    assert "connect" not in _dupe_names(
        structural.duplicate_definitions(src, "rust"))


def test_ic7_control_macro_template_arms_never_count() -> None:
    src = (
        "macro_rules! read_setting_for {\n"
        "    ( $t: ty ) => {\n"
        "        impl ReadSetting for $t {\n"
        "            fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError> { todo!() }\n"
        "        }\n"
        "    };\n"
        "    ( $a: ty, $b: ty ) => {\n"
        "        impl ReadSetting for ($a, $b) {\n"
        "            fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError> { todo!() }\n"
        "        }\n"
        "    };\n"
        "}\n"
    )
    assert "read_setting" not in _dupe_names(
        structural.duplicate_definitions(src, "rust"))


def test_ic7_control_nested_fn_inside_a_method_is_its_own_scope() -> None:
    src = (
        "impl S {\n"
        "    fn outer(&self) {\n"
        "        fn helper() {}\n"
        "        helper();\n"
        "    }\n"
        "    fn helper(&self) {}\n"
        "}\n"
    )
    assert "helper" not in _dupe_names(
        structural.duplicate_definitions(src, "rust"))


# ---------------------------------------------------------------------------
# IC8 — the R2 `use` dedup keys on BLOCK identity, not indentation
# ---------------------------------------------------------------------------

from capybase.verification import _dedup_rust_use_statements  # noqa: E402

#: The sea-orm-0027 gate-buffer shape (reduced; lines re-created under
#: synthetic names): each match arm opens its OWN block with a
#: block-scoped `use` of the same trait at the SAME indentation. The
#: oracle carries all of them (10 in the real file).
_SEA_ARMS = (
    "impl ReadSetting for Ratio {\n"
    "    fn read_setting(tree: &ConfigTree, key: &str) -> Result<Self, ReadError> {\n"
    "        match &tree.source {\n"
    "            ConfigSource::Folder(dir) => {\n"
    "                use crate::text::Lines;\n"
    "                dir.load(key)\n"
    "            }\n"
    "            ConfigSource::Archive(dir) => {\n"
    "                use crate::text::Lines;\n"
    "                let raw = dir.load(key)?;\n"
    "                todo!()\n"
    "            }\n"
    "        }\n"
    "    }\n"
    "}\n"
)


def test_ic8_block_scoped_uses_in_sibling_arms_are_not_duplicates() -> None:
    # Pre-fix: the (indent, attrs, canonical) key collided across sibling
    # blocks and the second arm's block-scoped use was deleted (8 of 10 in
    # the live gate buffer) — the trait it brought into scope no longer
    # resolved there.
    assert _dedup_rust_use_statements(_SEA_ARMS) is None


def test_ic8_control_duplicate_in_one_block_still_deduped() -> None:
    src = (
        "fn f() {\n"
        "    use std::fmt;\n"
        "    use std::fmt;\n"
        "    let _ = 1;\n"
        "}\n"
    )
    out = _dedup_rust_use_statements(src)
    assert out is not None and out.count("use std::fmt;") == 1


def test_ic8_control_top_level_reexport_duplicate_still_deduped() -> None:
    # R2's own class (sea-orm-0021): a union-merged re-export list repeated.
    src = (
        "pub use crate::entity::{Model, Column};\n"
        "pub use crate::query::Select;\n"
        "pub use crate::entity::{Column, Model};\n"
        "\n"
        "fn main() {}\n"
    )
    out = _dedup_rust_use_statements(src)
    assert out is not None and out.count("pub use crate::entity::") == 1


def test_ic8_control_same_use_in_two_modules_is_legal() -> None:
    src = (
        "mod a {\n"
        "    use std::fmt;\n"
        "}\n"
        "mod b {\n"
        "    use std::fmt;\n"
        "}\n"
    )
    assert _dedup_rust_use_statements(src) is None


def _span(original: str) -> tuple[int, int]:
    lines = original.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("<<<<<<<"))
    end = next(i for i, ln in enumerate(lines) if ln.startswith(">>>>>>>"))
    return (start, end)

# ---------------------------------------------------------------------------
# IC3 — an exit when the ONLY oracle is dead: the parse floor certifies
# PARSE-LEVEL repairs under a precompile-fatal cargo
# ---------------------------------------------------------------------------

from capybase.config import ValidationConfig  # noqa: E402
from capybase.verification import VerificationEngine  # noqa: E402
from capybase.verification import VerificationFailure  # noqa: E402

#: The sea-orm-0027 shape, reduced: a clean rust file whose splice leaves
#: one extra '}' (the model's own boundary error), inside a cargo project
#: whose deps cannot download.
_RUST_ORIG = (
    "fn main() {\n"
    "    let x = 1;\n"
    "<<<<<<< H\n"
    "    println!(\"{}\", x + 1);\n"
    "=======\n"
    "    println!(\"{}\", x + 2);\n"
    ">>>>>>> b\n"
    "}\n"
)
_RUST_SPILL = '    println!("{}", x + 1);\n}\n'  # carries main's own close


def _resolve_cargo_and_rustfmt(name):
    import shutil
    if str(name).endswith("rustfmt"):
        return shutil.which("rustfmt")
    if str(name).endswith("cargo"):
        return "/usr/bin/cargo"
    return None


def _needs_rustfmt() -> None:
    import shutil
    if shutil.which("rustfmt") is None:
        import pytest
        pytest.skip("rustfmt not available (the parse floor's parser)")


def _verify_rust(tmp_path, monkeypatch, resolved: str):
    (tmp_path / "Cargo.toml").write_text(
        "[package]\nname = 'x'\nversion = '0.1.0'\nedition = '2021'\n")
    import capybase.verification as ver_mod
    import capybase.adapters.lsp as lsp_mod
    from capybase.adapters.lsp import Diagnostics, Diagnostic

    def _dead_cargo(self, path, original, whole, repo_root, hard, features):
        # TRIAL-R41 fix 6's abstain arm: both runs died downloading deps,
        # the candidate added no fatal of its own -> UNKNOWN + the fatal
        # marker + the parse floor.
        features["syntax_checked"] = False
        features.pop("syntax_passed", None)
        features["syntax_outcome"] = "unknown"
        features["syntax_tool"] = "cargo"
        features["cargo_precompile_fatal"] = (
            "error: failed to download `sea-strum v0.21.0`")
        ok, msg = ver_mod._rust_parse_floor(
            whole, repo_root, path)
        features["parse_floor"] = (
            "pass" if ok else "unavailable" if ok is None else "fail")
        if ok is False:
            features["syntax_checked"] = True
            features["syntax_passed"] = False
            hard.append(VerificationFailure(
                validator="syntax", severity="error",
                message=f"rust parse floor: {msg}", detail={}))
        return True, None

    monkeypatch.setattr(
        VerificationEngine, "_run_cargo_syntax_check", _dead_cargo)
    # cargo RESOLVES (it ran and died downloading in the real trial); the
    # standalone rustc second opinion stays unreachable — the cargo arm
    # took the file (used_cargo=True). rustfmt (the floor's parser)
    # resolves for real.
    monkeypatch.setattr(lsp_mod, "_resolve", _resolve_cargo_and_rustfmt)
    eng = VerificationEngine.default(ValidationConfig())
    return eng.verify_file(
        "src/x.rs", "rust", _RUST_ORIG, [(_span(_RUST_ORIG), resolved)],
        repo_root=str(tmp_path),
    )


def test_ic3_dead_oracle_floor_certifies_the_parse_level_repair(tmp_path, monkeypatch):
    # The brace rung repairs the spilled close; cargo is dead for everyone
    # (precompile fatal); the parse floor passes on the repaired text.
    # Pre-IC3: coherence_repair_unverified -> not passed (REPAIR_FAILURE
    # escalation — the sea-orm outcome). Post-IC3: passed, with the honest
    # floor-stamped unknown contract.
    _needs_rustfmt()
    res = _verify_rust(tmp_path, monkeypatch, _RUST_SPILL)
    assert res.features.get("coherence_repair_applied"), res.features
    assert res.passed, [f.message for f in res.hard_failures]
    assert res.features.get("syntax_outcome") == "unknown"
    assert res.features.get("syntax_floor_certified") is True
    assert res.features.get("syntax_tool") == "cargo"


def test_ic3_dead_oracle_floor_failure_still_fails_closed(tmp_path, monkeypatch):
    # The same dead oracle, but the splice is parse garbage the floor
    # rejects: the R1 law stands unchanged (fix 6's own fail arm).
    import capybase.verification as ver_mod
    real_floor = ver_mod._rust_parse_floor
    monkeypatch.setattr(
        ver_mod, "_rust_parse_floor",
        lambda src, root, path: (False, "expected item, found `}`"))
    res = _verify_rust(tmp_path, monkeypatch, _RUST_SPILL)
    assert not res.passed, [f.message for f in res.hard_failures]
    assert any("parse floor" in f.message for f in res.hard_failures)
    assert res.features.get("syntax_floor_certified") is None
    monkeypatch.setattr(ver_mod, "_rust_parse_floor", real_floor)


def test_ic3_control_no_oracle_at_all_still_fails_closed(tmp_path, monkeypatch):
    # The R1 doctrine's own pin (S28-281 class): tools absent, no fatal
    # marker, nothing certified — the repaired candidate is NOT accepted
    # on coherence alone.
    (tmp_path / "Cargo.toml").write_text(
        "[package]\nname = 'x'\nversion = '0.1.0'\nedition = '2021'\n")
    import capybase.adapters.lsp as lsp_mod
    monkeypatch.setattr(
        lsp_mod, "_has_cargo_manifest", lambda _r: False)
    monkeypatch.setattr(
        lsp_mod, "nearest_cargo_manifest_dir", lambda _r, _p: None)
    monkeypatch.setattr(lsp_mod, "_resolve", lambda _n: None)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/x.rs", "rust", _RUST_ORIG, [(_span(_RUST_ORIG), _RUST_SPILL)],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_applied"), res.features
    assert not res.passed
    assert res.features.get("coherence_repair_unverified") is True
    assert res.features.get("syntax_floor_certified") is None


def test_ic3_control_semantic_repair_not_floor_certified(tmp_path, monkeypatch):
    # R2's use dedup rides the same feature flag but is SEMANTIC: under a
    # dead oracle the floor's parse pass does not certify it — the R1
    # hold must stand (the IC8 case is moot post-IC8 for sibling blocks,
    # but a SAME-block duplicate dedup under a dead oracle stays
    # provisional).
    _needs_rustfmt()
    (tmp_path / "Cargo.toml").write_text(
        "[package]\nname = 'x'\nversion = '0.1.0'\nedition = '2021'\n")
    import capybase.verification as ver_mod
    import capybase.adapters.lsp as lsp_mod

    orig = (
        "fn f() {\n"
        "    use std::fmt;\n"
        "<<<<<<< H\n"
        "    use std::fmt;\n"
        "    let a = 1;\n"
        "=======\n"
        "    let b = 2;\n"
        ">>>>>>> b\n"
        "}\n"
    )
    # resolved: carries the duplicate use -> R2 dedups (semantic repair)
    resolved = "    use std::fmt;\n    use std::fmt;\n    let a = 1;\n    let b = 2;\n"

    def _dead_cargo(self, path, original, whole, repo_root, hard, features):
        features["syntax_checked"] = False
        features.pop("syntax_passed", None)
        features["syntax_outcome"] = "unknown"
        features["syntax_tool"] = "cargo"
        features["cargo_precompile_fatal"] = "error: failed to download `x`"
        ok, msg = ver_mod._rust_parse_floor(whole, repo_root, path)
        features["parse_floor"] = (
            "pass" if ok else "unavailable" if ok is None else "fail")
        if ok is False:
            features["syntax_checked"] = True
            features["syntax_passed"] = False
            hard.append(VerificationFailure(
                validator="syntax", severity="error",
                message=f"rust parse floor: {msg}", detail={}))
        return True, None

    monkeypatch.setattr(
        VerificationEngine, "_run_cargo_syntax_check", _dead_cargo)
    monkeypatch.setattr(lsp_mod, "_resolve", _resolve_cargo_and_rustfmt)
    eng = VerificationEngine.default(ValidationConfig())
    res = eng.verify_file(
        "src/x.rs", "rust", orig, [(_span(orig), resolved)],
        repo_root=str(tmp_path),
    )
    assert res.features.get("coherence_repair_applied"), res.features
    assert not res.passed, "semantic repair accepted on a parse floor"
    assert res.features.get("coherence_repair_unverified") is True
    assert res.features.get("syntax_floor_certified") is None


# ---------------------------------------------------------------------------
# IC7b — no model draw without a content-addressable failure line
# ---------------------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402

from capybase.conflict_model import (  # noqa: E402
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.orchestrator import Orchestrator  # noqa: E402

_R1_POLICY = (
    "coherence repair applied without compiler verification (syntax stage "
    "did not run or did not pass on the repaired text); provisional "
    "candidate is not accepted on coherence alone")


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _wf_orch(monkeypatch):
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )
    orch.verification = SimpleNamespace(
        verify_file=lambda *a, **k: SimpleNamespace(
            passed=False, hard_failures=[]))
    sides = {"current": "fn a() {}\n", "replayed": "fn b() {}\n"}
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: (sides, ""))
    monkeypatch.setattr(orch, "_micro_stage_sides",
                        lambda path: (sides, ""), raising=False)
    monkeypatch.setattr(
        Orchestrator, "_try_symbol_injection_repair",
        lambda self, *a, **k: None)
    monkeypatch.setattr(
        "capybase.orchestrator._try_gcc_fixit_repair", lambda *a, **k: None)
    monkeypatch.setattr(
        "capybase.orchestrator._whole_file_side_candidates", lambda u: [])
    monkeypatch.setattr(
        "capybase.orchestrator._try_boundary_echo_strip",
        lambda *a, **k: None)
    calls = []

    def _resolve_unit(self, unit, **kw):
        calls.append([getattr(f, "validator", "") for f in
                      kw.get("seed_failures") or []])
        return SimpleNamespace(accepted=None, escalated=True,
                               reason="stub: no candidate")

    monkeypatch.setattr(Orchestrator, "_resolve_unit", _resolve_unit)
    return orch, calls


def _wf_accepted():
    unit = ConflictUnit(
        session_id="s", step_index=1, path="src/q.rs", language="rust",
        conflict_type="UU", unit_id="src/q.rs:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="fn a() {}\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="fn a() {}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="fn b() {}\n"),
        original_worktree_text="fn a() {}\n",
        marker_span=(0, 1),
    )
    cand = CandidateResolution(
        candidate_id="src/q.rs:1:0:41c672", unit_id=unit.unit_id,
        model_name="m", resolved_text="fn a() {}\nfn b() {}",
        prompt_version="p", provenance="plain_llm",
        self_reported_confidence=0.95, explanation="")
    return [(unit, cand)]


def test_ic7b_policy_only_failures_never_dispatch_a_model_draw(monkeypatch):
    # sea-orm-0027's repair draw: the R1 policy failure was the ONLY
    # failure; the prompt rendered "(no specific failures reported)" and
    # the model paid a 20.9s draw to return its own text.
    orch, calls = _wf_orch(monkeypatch)
    pol = SimpleNamespace(validator="coherence", message=_R1_POLICY,
                          severity="error", detail={})
    out = orch._whole_file_repair(
        "src/q.rs", _wf_accepted(), "fn a() {}\n", [pol])
    assert calls == [], calls
    assert out is None
    assert any(et == "repair_draw_declined"
               and p.get("reason") == "no_content_addressable_failure"
               for et, p in orch.journal.events), orch.journal.events


def test_ic7b_policy_left_alone_by_the_seed_subset_never_dispatches(monkeypatch):
    # The S30-195 seed routing keeps the site-less policy note; the
    # IC7b core law stands — the note ALONE never draws a model call.
    # The old companion assertion (a boundary-sited duplicate_definition
    # also never dispatches) is SUPERSEDED by TRIAL-R46 IC21b's
    # reporting-offset tolerance: in this single-unit file the seam
    # echo at the boundary is the merge's to own (no other unit's range
    # claims it), so the seed legally rides and the draw legally fires
    # (pinned from the other side in test_trial_r46_fixes).
    orch, calls = _wf_orch(monkeypatch)
    pol = SimpleNamespace(validator="coherence", message=_R1_POLICY,
                          severity="error", detail={})
    out = orch._whole_file_repair(
        "src/q.rs", _wf_accepted(), "fn a() {}\n", [pol])
    assert calls == [], calls
    assert out is None
    # IC21b: the boundary duplicate now rides the seed (single unit, no
    # other owner) — exactly one dispatch, carrying the real failure
    orch2, calls2 = _wf_orch(monkeypatch)
    boundary = SimpleNamespace(
        validator="duplicate_definition",
        message="line 2: method 'try_get' defined more than once in the "
                "same scope (at lines 1, 2)",
        severity="error", detail={})
    orch2._whole_file_repair(
        "src/q.rs", _wf_accepted(), "fn a() {}\n", [pol, boundary])
    assert len(calls2) == 1, calls2
    assert "duplicate_definition" in calls2[0]


def test_ic7b_control_a_real_seeded_failure_still_dispatches(monkeypatch):
    orch, calls = _wf_orch(monkeypatch)
    pol = SimpleNamespace(validator="coherence", message=_R1_POLICY,
                          severity="error", detail={})
    real = SimpleNamespace(
        validator="duplicate_definition",
        message="method 'try_get' defined more than once in the same scope",
        severity="error", detail={})
    orch._whole_file_repair(
        "src/q.rs", _wf_accepted(), "fn a() {}\n", [pol, real])
    assert len(calls) == 1, calls
    assert "duplicate_definition" in calls[0]


# ---------------------------------------------------------------------------
# IC4 — REJECTED on the evidence; the law it would have broken, pinned
# ---------------------------------------------------------------------------

from capybase import dead_gate  # noqa: E402


def test_ic4_rejected_the_r1_policy_note_never_enters_a_dead_set() -> None:
    # The ledger's IC4 asked dead_gate to treat the R1 policy note as a
    # verifier-blocked failure when both pristine sides carry it. The
    # note is CONSTANT text: "both sides fail identically" would hold for
    # ANY two buffers that each needed some coherence repair, and
    # downgrading it would accept a repaired merge on coherence alone —
    # the R1 doctrine's one prohibition. sea-orm-0027's both-sides R1
    # failures were caused by R2 mutating the pristine sides themselves
    # (IC8: current 19 -> 2 scoped uses, replayed 10 -> 2, the oracle
    # 10 -> 2); post-IC8 R2 is a no-op on all three. The fail-closed
    # vocabulary stands.
    assert dead_gate.failure_keys([_R1_POLICY]) is None
    assert dead_gate.detect(
        "src/executor/query.rs",
        {"current": [_R1_POLICY], "replayed": [_R1_POLICY]}) is None


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
