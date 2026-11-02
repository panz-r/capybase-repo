"""Tests for the whole-file import deduplication linker."""

from __future__ import annotations

import pytest

from capybase.file_linker import deduplicate_imports


class TestDeduplicateImports:

    def test_exact_duplicate_removed(self):
        """An exact duplicate `use` line is removed."""
        text = "use std::io::Read;\nuse std::io::Read;\nfn main(){}\n"
        result, count = deduplicate_imports(text)
        assert count == 1
        assert result.count("use std::io::Read;") == 1
        assert "fn main(){}" in result

    def test_different_imports_not_deduped(self):
        """Different imports are all preserved."""
        text = "use std::io::Read;\nuse std::io::Write;\nfn main(){}\n"
        result, count = deduplicate_imports(text)
        assert count == 0
        assert "Read" in result and "Write" in result

    def test_partial_group_dedup(self):
        """A group with some duplicate members keeps only the fresh ones."""
        text = "use std::{io, fmt};\nuse std::{io, sync::Arc};\nfn main(){}\n"
        result, count = deduplicate_imports(text)
        assert count == 1  # the second line was edited
        # io should appear once (from the first line); Arc should appear once
        assert result.count("io") >= 1
        assert "Arc" in result

    def test_idempotent(self):
        """Re-running on deduplicated text produces no changes."""
        text = "use std::io::Read;\nuse std::io::Read;\nfn main(){}\n"
        result1, count1 = deduplicate_imports(text)
        result2, count2 = deduplicate_imports(result1)
        assert count2 == 0
        assert result2 == result1

    def test_no_imports(self):
        """Text without imports is unchanged."""
        text = "fn main(){}\nstruct Foo {}\n"
        result, count = deduplicate_imports(text)
        assert count == 0
        assert result == text

    def test_empty_text(self):
        result, count = deduplicate_imports("")
        assert count == 0
        assert result == ""

    def test_pub_use_dedup(self):
        """pub use statements are also deduplicated."""
        text = "pub use crate::foo::Bar;\npub use crate::foo::Bar;\nfn main(){}\n"
        result, count = deduplicate_imports(text)
        assert count == 1
        assert result.count("pub use crate::foo::Bar;") == 1

    def test_different_visibility_not_deduped(self):
        """use and pub use of the same path are NOT duplicates (different visibility)."""
        text = "use std::io::Read;\npub use std::io::Read;\nfn main(){}\n"
        result, count = deduplicate_imports(text)
        assert count == 0
        assert "use std::io::Read;" in result
        assert "pub use std::io::Read;" in result

    def test_brace_balance_safety(self):
        """The dedup doesn't break brace balance."""
        text = (
            "use std::collections::{HashMap, BTreeMap};\n"
            "use std::collections::{HashMap, HashSet};\n"
            "fn main() {\n"
            "    let x = HashMap::new();\n"
            "}\n"
        )
        result, count = deduplicate_imports(text)
        # Result must have balanced braces
        assert result.count("{") == result.count("}")

    def test_code_preserved(self):
        """Code lines are never modified."""
        text = (
            "use std::io::Read;\n"
            "use std::io::Read;\n"
            "fn process(data: &[u8]) -> usize {\n"
            "    data.len()\n"
            "}\n"
        )
        result, count = deduplicate_imports(text)
        assert count == 1
        assert "fn process" in result
        assert "data.len()" in result

    def test_multiple_duplicates(self):
        """Multiple duplicates of the same import are all removed."""
        text = "use std::io::Read;\nuse std::io::Read;\nuse std::io::Read;\nfn main(){}\n"
        result, count = deduplicate_imports(text)
        assert count == 2  # two removed
        assert result.count("use std::io::Read;") == 1

    def test_first_occurrence_kept(self):
        """The first occurrence is kept; later ones are removed."""
        text = (
            "// header comment\n"
            "use crate::Module;\n"
            "// mid comment\n"
            "use crate::Module;\n"
            "fn main(){}\n"
        )
        result, count = deduplicate_imports(text)
        assert count == 1
        assert result.count("use crate::Module;") == 1
        # The first occurrence (after the header comment) should be the one kept
        assert result.index("header comment") < result.index("use crate::Module;")

    def test_non_rust_language_skipped(self):
        """Non-Rust files are not processed."""
        text = "import os\nimport os\n"
        result, count = deduplicate_imports(text, language="python")
        assert count == 0
        assert result == text

    def test_reallocates_splice_collision(self):
        """Simulates the real splice-collision: unit adds an import that
        already exists elsewhere in the file."""
        # File has `use http::StatusCode;` at line 3
        # Unit resolution adds `use http::StatusCode;` in its resolved text
        text = (
            "use std::io;\n"
            "use http::StatusCode;\n"
            "\n"
            "use http::StatusCode;\n"  # duplicate from unit resolution
            "fn handler() -> StatusCode {\n"
            "    StatusCode::OK\n"
            "}\n"
        )
        result, count = deduplicate_imports(text)
        assert count == 1
        assert result.count("use http::StatusCode;") == 1
        assert "StatusCode::OK" in result


def test_verify_file_whole_text_overrides_splice(tmp_path):
    """V8 WHOLE_FILE_FAILED regression: the orchestrator computed
    deduplicate_imports(buffer) and updated the local buffer, but verify_file
    re-spliced the un-deduped per-unit spans and failed on the same duplicates
    the dedup just removed. The whole_text parameter lets the caller pass the
    already-deduped final text so verify_file validates what gets written to
    disk instead of a re-splice.

    This test proves the override is honored: the validated text is the
    deduped buffer, not a re-splice of the (duplicate-bearing) spans."""
    from capybase.verification import VerificationEngine, ValidationConfig

    # E0432/E0433 suppression: standalone rustc on a snippet can't resolve
    # external crates (`use <external>::Path`); crate-path errors are
    # undecidable without the crate and are suppressed on this path.
    engine = VerificationEngine([], ValidationConfig(
        rust_suppress_codes=["E0432", "E0433"]))

    original = (
        "use std::io;\n"
        "use std::collections::HashMap;\n"
        "<<<<<<< HEAD\n"
        "// placeholder\n"
        "=======\n"
        "// placeholder\n"
        ">>>>>>> replayed\n"
        "fn handler(m: HashMap<String, String>) -> usize {\n"
        "    m.len()\n"
        "}\n"
    )
    # The per-unit resolution re-states the import that exists just below the
    # span. Splicing this produces a duplicate `use std::collections::HashMap;`.
    # NOTE: the splice filler must be VALID Rust — the whole-file syntax
    # check (standalone rustc) runs before any duplicate-import diagnostic,
    # and a parse error on the filler fails both paths identically.
    spans_and_texts = [((2, 6), "use std::collections::HashMap;\n// placeholder")]
    # Dedup the spliced result (what the orchestrator does).
    spliced = (
        "use std::io;\nuse std::collections::HashMap;\nuse std::collections::HashMap;\n"
        "// placeholder\nfn handler(m: HashMap<String, String>) -> usize {\n    m.len()\n}\n"
    )
    deduped, count = deduplicate_imports(spliced, "rust")
    assert count == 1, "dedup should remove the duplicate import"
    assert deduped.count("use std::collections::HashMap;") == 1
    # whole_text override: verify_file must validate the deduped text, not a
    # re-splice. The deduped text has the duplicate import removed.
    result_override = engine.verify_file(
        "test.rs", "rust", original, spans_and_texts,
        whole_text=deduped,
    )
    # Without whole_text: verify_file re-splices the spans, re-introducing the
    # duplicate `use std::collections::HashMap;`. The structural duplicate-definition
    # check flags it. This is the V8 bug: the dedup ran, but verify_file
    # validated the un-deduped splice and failed on the same duplicate.
    result_resplice = engine.verify_file(
        "test.rs", "rust", original, spans_and_texts,
    )
    # The contrast proves the override works: the resplice sees 2 occurrences
    # (the duplicate the dedup removed), the override sees 1.
    resplice_text = original.split("\n")
    # Reconstruct what each path validated by counting the import in the result.
    # The override path must NOT have a duplicate-import hard failure that the
    # resplice path DOES have.
    override_msgs = " ".join(f.message for f in result_override.hard_failures)
    resplice_msgs = " ".join(f.message for f in result_resplice.hard_failures)
    # R2 (sprint-22) updated the contract: the resplice no longer FAILS on
    # an exact-duplicate import — verify_file's use-dedup rung repairs it
    # (marked via coherence_repair_applied, propagated on resolved_text per
    # R1). The override remains the cleaner path (no repair needed), and the
    # test's V8 core still holds: both validated texts are duplicate-free.
    assert not result_resplice.hard_failures, (
        f"resplice should pass (R2 dedups the duplicate import), got: {resplice_msgs!r}"
    )
    assert result_resplice.features.get("coherence_repair_applied"), (
        "R2 use-dedup should have fired on the duplicate-bearing resplice"
    )
    assert result_resplice.resolved_text is not None
    assert result_resplice.resolved_text.count(
        "use std::collections::HashMap;") == 1
    assert not result_override.features.get("coherence_repair_applied"), (
        "the already-deduped override needs no repair"
    )
    assert not result_override.hard_failures, (
        f"override (deduped) should validate clean, got: {override_msgs}"
    )



def test_rr11_48_scope_and_cfg_blind_dedup():
    """RR11-48 (fails pre-fix): import dedup was scope-blind and
    cfg-blind — the second of a rustfmt #[cfg] pair (the attribute on
    the line ABOVE its use) was 'removed as duplicate', leaving the
    attribute DANGLING on the next item (silently disabling a function
    under the other feature); a use inside a multi-line mod/fn scope
    was deleted against the file's top-level import (E0412/E0433); and
    identical C/C++ includes in EXCLUSIVE #ifdef/#else branches were
    deduped, orphaning the other platform. Only top-level,
    attribute-free imports dedup now (Rust: brace depth 0 + no #[ above
    + masked depth; C: conditional depth 0)."""
    from capybase.file_linker import deduplicate_imports as D
    # VICTIM 1: the cfg pair survives whole — no dangling attribute
    t1 = ('#[cfg(feature = "a")]\nuse crate::spawn;\n'
          '#[cfg(not(feature = "a"))]\nuse crate::spawn;\npub fn start() {}\n')
    out1, n1 = D(t1, "rust")
    assert n1 == 0 and out1 == t1
    # VICTIM 2: mod-scoped uses are not duplicates of the top-level one
    t2 = ('use crate::Error;\nmod client {\n    use crate::Error;\n}\n'
          'mod server {\n    use crate::Error;\n}\n')
    out2, n2 = D(t2, "rust")
    assert n2 == 0 and out2.count("use crate::Error") == 3
    # VICTIM 3: exclusive-branch cpp includes survive; top-level dups go
    t3 = ("#ifdef _WIN32\n#include <win_io.h>\n#else\n#include <win_io.h>\n"
          "#endif\n#include <stdio.h>\n#include <stdio.h>\n")
    out3, n3 = D(t3, "c")
    assert n3 == 1
    assert out3.count("win_io.h") == 2 and out3.count("stdio.h") == 1
    # CONTROL: genuine top-level rust duplicates still dedup
    out4, n4 = D("use std::io;\nuse std::fmt;\nuse std::io;\n", "rust")
    assert n4 == 1 and out4 == "use std::io;\nuse std::fmt;\n"


def test_rr14_03_single_leaf_rebuild_keeps_trailing_comment():
    """RR14-03 (fails pre-fix): the single-leaf branch of
    _rebuild_import_line hardcoded `;{ending}` — any trailing inline
    comment on the kept import (`use x::Y; // note`) was silently
    DELETED during import deduplication, while the group form already
    preserved its trailing text. `trailing` (semicolon + comment)
    rides along on both the plain and alias shapes."""
    from capybase.file_linker import _rebuild_import_line
    from types import SimpleNamespace as NS
    leaf = NS(path=["tokio", "sync", "Mutex"], alias=None, kind="name")
    assert _rebuild_import_line(
        "use tokio::sync::Mutex; // thread-safe sync\n", [leaf]) == \
        "use tokio::sync::Mutex; // thread-safe sync\n"
    leaf_a = NS(path=["tokio", "sync", "Mutex"], alias="M", kind="name")
    assert _rebuild_import_line(
        "use tokio::sync::Mutex as M; // keep\n", [leaf_a]) == \
        "use tokio::sync::Mutex as M; // keep\n"
    # controls: no comment — byte-identical to today
    assert _rebuild_import_line("use tokio::sync::Mutex;\n", [leaf]) == \
        "use tokio::sync::Mutex;\n"
    assert _rebuild_import_line("use tokio::sync::Mutex as M;\n",
                                [leaf_a]) == "use tokio::sync::Mutex as M;\n"


def test_rr14_04_include_dedup_tolerates_trailing_comments():
    """RR14-04 (fails pre-fix): the include matcher anchored \\s*$ —
    a directive with a trailing comment (`#include <vector> // x`)
    never matched, never entered `seen`, and its later plain
    duplicate SURVIVED (redefinition failures). The dedup key is now
    the directive ALONE (header extracted), which also unifies the
    whitespace spellings `#  include` and `#include` (a second live
    victim: the old re.sub key kept them distinct)."""
    from capybase.file_linker import _deduplicate_cpp_includes as D
    # victim: commented first copy
    out, n = D('#include <vector> // STL vector\n#include <vector>\n')
    assert n == 1 and out.count("#include <vector>") == 1
    # victim 2: whitespace spelling + the commented second copy
    assert D('#  include <vector>\n#include <vector>\n')[1] == 1
    assert D('#include <vector>\n#include <vector> // dup\n')[1] == 1
    assert D('#include <a.h> // x\n#include <a.h> // y\n')[1] == 1
    # controls: plain duplicates, quoted form, distinct headers
    assert D('#include <vector>\n#include <vector>\n')[1] == 1
    assert D('#include "x.h" // cfg\n#include "x.h"\n')[1] == 1
    assert D('#include <a.h>\n#include <b.h>\n')[1] == 0
    # control: RR11-48's conditional-branch law survives (both kept)
    t = ('#ifdef _WIN32\n#include <win_io.h> // w\n#else\n'
         '#include <win_io.h>\n#endif\n#include <stdio.h>\n'
         '#include <stdio.h>\n')
    out2, n2 = D(t)
    assert n2 == 1 and out2.count("win_io.h") == 2
    # control: include text inside a CODE comment never matches
    assert D('int x = 1; // #include <y.h>\nint y = 2;\n')[1] == 0


def test_rr20_46_balance_gate_speaks_the_files_language():
    """RR20-46 DISPOSITIONED LATENT (calibrated by live probe: the
    masked whole-file path is UNREACHABLE through this caller today —
    every edit shape it produces (whole balanced use lines, balanced
    partial-line leaf merges) passes edit_preserves_balance BY
    CONSTRUCTION, so the language flag cannot change any outcome;
    probed: plain dups, partial merges, group single-line dups, alias
    dups all identical with rust vs None). The one-word language pass
    is kept as CORRECT HYGIENE: the gate must speak the file's
    language the day a new edit shape reaches the masked check.
    This pin freezes the observable contract: brace-carrying Rust
    comments never roll back a dedup."""
    from capybase.file_linker import deduplicate_imports

    text = ("use std::sync::Arc;\n"
            "use std::sync::Arc;\n"
            "fn main() {\n"
            "    // Note: closure shape |x| { x + 1 }\n"
            "    /// Config table (see {default_config})\n"
            "    let _a = Arc::new(1);\n"
            "}\n")
    result, count = deduplicate_imports(text, "rust")
    assert count == 1
    assert result.count("use std::sync::Arc;") == 1
    assert "{default_config}" in result


def test_rr21_38_mixed_depth_and_self_groups_rebuild():
    """RR21-38 (fails pre-fix): the group rebuild demanded every
    fresh leaf share ONE parent (len(path[:-1]) == 1) — a
    mixed-depth group (use std::{io, sync::Arc}: prefixes
    {('std',), ('std','sync')}) declined, and a self-only remainder
    (path[:-1] == () filtered out of the set) declined too — the
    dedup edit was skipped and duplicate imports stayed. The ROOT
    prefix comes from the introducer now; members render as their
    path RELATIVE to it (sync::Arc keeps its depth), self rides
    bare, and any leaf not under the root declines rather than
    lying."""
    from capybase.file_linker import _rebuild_import_line
    from types import SimpleNamespace as NS
    # mixed depth: io at depth 2, sync::Arc at depth 3
    fresh = [
        NS(path=["std", "io"], alias=None, kind="name"),
        NS(path=["std", "sync", "Arc"], alias=None, kind="name"),
    ]
    assert _rebuild_import_line(
        "use std::{fs, io, sync::Arc};\n", fresh) == \
        "use std::{io, sync::Arc};\n"
    # self-only remainder
    fresh2 = [NS(path=["std"], alias=None, kind="self")]
    assert _rebuild_import_line("use std::{self, fs};\n", fresh2) == \
        "use std::{self};\n"
    # same-depth group unchanged (the old working shape)
    fresh3 = [
        NS(path=["std", "io"], alias=None, kind="name"),
        NS(path=["std", "fs"], alias=None, kind="name"),
    ]
    assert _rebuild_import_line("use std::{io, fs};\n", fresh3) == \
        "use std::{io, fs};\n"
    # rename + deep glob members keep their relative depth
    fresh4 = [
        NS(path=["std", "sync", "Arc"], alias="A", kind="rename"),
        NS(path=["std", "collections", "hash_map"], alias=None,
           kind="glob"),
    ]
    assert _rebuild_import_line(
        "use std::{sync::Arc as A, collections::hash_map::*};\n",
        fresh4) == \
        "use std::{sync::Arc as A, collections::hash_map::*};\n"
    # a leaf NOT under the root declines (never a lying rebuild)
    fresh5 = [NS(path=["tokio", "sync"], alias=None, kind="name")]
    assert _rebuild_import_line("use std::{io};\n", fresh5) is None


def test_rr24_37_dedup_key_is_the_full_declaration_not_the_binding():
    """RR24-37 (fails pre-fix): dedup keyed on _leaf_identity — a
    COLLISION detector (binding-name only, path-blind by design) —
    silently deleted distinct imports sharing a binding name
    (crate::bar::Item after crate::foo::Item); the separate
    path-only leg had the inverse disease, dropping `use a::X as
    Y;` after `use a::X;` (same path, DISTINCT binding). A
    duplicate is same path AND same binding AND same vis."""
    from capybase.file_linker import deduplicate_imports

    # victim 1: distinct paths, same short binding — both live
    r, c = deduplicate_imports(
        "use crate::foo::Item;\nuse crate::bar::Item;\n", "rust")
    assert c == 0
    assert "crate::foo::Item" in r and "crate::bar::Item" in r

    # victim 2: same path, aliased binding — both live
    r2, c2 = deduplicate_imports(
        "use a::X;\nuse a::X as Y;\n", "rust")
    assert c2 == 0
    assert "use a::X as Y;" in r2

    # true duplicates still collapse
    r3, c3 = deduplicate_imports(
        "use std::io::Result;\nuse std::io::Result;\n", "rust")
    assert c3 == 1 and r3 == "use std::io::Result;\n"

    # glob duplicates still collapse
    r4, c4 = deduplicate_imports(
        "use a::*;\nuse a::*;\n", "rust")
    assert c4 == 1 and r4 == "use a::*;\n"

    # visibility stays part of the identity
    r5, c5 = deduplicate_imports(
        "use std::io::Result;\npub use std::io::Result;\n", "rust")
    assert c5 == 0 and "pub use" in r5

    # group partial: the duplicate leaf dies, the fresh one lives
    r6, c6 = deduplicate_imports(
        "use std::io::{Result, Write};\nuse std::io::Result;\n", "rust")
    assert c6 == 1
    assert "Write" in r6 and r6.count("Result") == 1
