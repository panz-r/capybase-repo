"""Tests for the deterministic Cargo.toml manifest-union editor.

Covers feature-list unions, workspace-member unions, and line transplants
for TOML manifest conflicts. Version bumps are NOT unioned (exclusive choices).
"""

from __future__ import annotations

import pytest

from capybase.change_accounting import BranchObligation, classify_channel
from capybase.manifest_union import propose_manifest_union
from capybase.import_union import (
    STATUS_APPLIED, STATUS_NOT_APPLICABLE, STATUS_BLOCKED,
)


def _ob(line: str, *, exclusive: bool = False) -> BranchObligation:
    return BranchObligation(
        line=line,
        status="MISSING", side="replayed",
        operation="added", exclusive=exclusive,
    )


class TestProposeManifestUnion:
    """The manifest editor's feature/array union + transplant."""

    def test_feature_list_union(self):
        """Two sides add different features to the same dependency."""
        resolved = 'tokio = { version = "1.0", features = ["rt"] }\n'
        missing = [_ob('tokio = { version = "1.0", features = ["macros"] }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert '"macros"' in r.text
        assert '"rt"' in r.text  # existing feature preserved

    def test_workspace_members_union(self):
        """Two sides append to the same ``members = [...]`` array."""
        resolved = 'members = ["crate-a", "crate-b"]\n'
        missing = [_ob('members = ["crate-c"]')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert '"crate-a"' in r.text
        assert '"crate-b"' in r.text
        assert '"crate-c"' in r.text

    def test_idempotent_reapply(self):
        """Re-running on the edited text is a no-op."""
        resolved = 'tokio = { version = "1.0", features = ["rt"] }\n'
        missing = [_ob('tokio = { version = "1.0", features = ["macros"] }')]
        r1 = propose_manifest_union(resolved, missing)
        assert r1.status == STATUS_APPLIED
        r2 = propose_manifest_union(r1.text, missing)
        assert r2.status == STATUS_NOT_APPLICABLE
        assert r2.text == r1.text  # unchanged

    def test_feature_already_present(self):
        """When the feature is already in the candidate, NOT_APPLICABLE."""
        resolved = 'tokio = { version = "1.0", features = ["rt", "macros"] }\n'
        missing = [_ob('tokio = { version = "1.0", features = ["macros"] }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE
        assert r.text == resolved

    def test_version_bump_not_unioned(self):
        """Version bumps are exclusive choices — NOT unioned."""
        resolved = 'tokio = { version = "1.52.2" }\n'
        missing = [_ob('tokio = { version = "1.51.3" }', exclusive=True)]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_multiple_features_union(self):
        """Multiple new features are appended in one pass."""
        resolved = 'tokio = { version = "1.0", features = ["rt"] }\n'
        missing = [_ob('tokio = { version = "1.0", features = ["macros", "net", "io-util"] }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        for feat in ('"rt"', '"macros"', '"net"', '"io-util"'):
            assert feat in r.text

    def test_simple_array_union(self):
        """A plain TOML array assignment (not inline table)."""
        resolved = 'keywords = ["rust", "async"]\n'
        missing = [_ob('keywords = ["runtime"]')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert '"rust"' in r.text
        assert '"runtime"' in r.text

    def test_line_transplant(self):
        """When the missing line is a new key (not an array union), transplant
        it at its correct position via anchors."""
        resolved = 'tokio = "1.0"\nserde = "1.0"\n'
        other_side = 'tokio = "1.0"\ntracing = "0.1"\nserde = "1.0"\n'
        missing = [_ob('tracing = "0.1"')]
        r = propose_manifest_union(resolved, missing, other_side_text=other_side)
        assert r.status == STATUS_APPLIED
        assert 'tracing = "0.1"' in r.text
        # Inserted after the anchor (tokio), before serde.
        assert r.text.index("tokio") < r.text.index("tracing") < r.text.index("serde")

    def test_no_obligations(self):
        r = propose_manifest_union("members = []\n", [])
        assert r.status == STATUS_NOT_APPLICABLE

    def test_none_obligations(self):
        r = propose_manifest_union("members = []\n", None)
        assert r.status == STATUS_NOT_APPLICABLE

    def test_certificate_shape(self):
        resolved = 'tokio = { version = "1.0", features = ["rt"] }\n'
        missing = [_ob('tokio = { version = "1.0", features = ["macros"] }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        cert = r.certificate
        assert cert["primitive"] == "toml.manifest_union/v1"
        assert cert["risk_tier"] == "A"
        assert cert["preconditions"]["bracket_balanced"] is True
        assert len(cert["before_hash"]) == 16
        assert len(cert["after_hash"]) == 16

    # ------------------------------------------------------------------
    # RR-N-45: the whole-line quoted-string extraction injected versions
    # and paths into features arrays (the flagship fixtures above carried
    # the corruption all along — "1.0" rode into every unioned array).
    # ------------------------------------------------------------------

    def test_rr_n45_version_never_injected_into_features(self):
        """THE report shape: a versioned dependency obligation must union
        ONLY its features — the old extraction took every quoted string,
        so `version = "1.38.0"` became a feature name and cargo rejected
        the manifest."""
        resolved = 'tokio = { version = "1.38.0", features = ["rt"] }\n'
        missing = [_ob('tokio = { version = "1.38.0", features = ["macros"] }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert 'features = ["macros", "rt"]' in r.text, r.text
        # The version appears EXACTLY once — as the version field, never
        # inside the features array.
        assert r.text.count('"1.38.0"') == 1, r.text

    def test_rr_n45_path_never_injected_into_features(self):
        """A path dependency's relative path is not a feature name."""
        resolved = 'foo = { path = "../foo", features = ["b"] }\n'
        missing = [_ob('foo = { path = "../foo", features = ["a"] }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert 'features = ["a", "b"]' in r.text, r.text
        assert r.text.count('"../foo"') == 1, r.text

    def test_rr_n45_version_only_item_declines(self):
        """An obligation with NO additive array (version-only) is not a
        union shape: no edit fires (the transplant fallback owns
        whole-line additions; without context, honestly unresolved)."""
        resolved = 'tokio = { version = "1.38.0" }\nserde = "1.0"\n'
        missing = [_ob('tracing = { version = "0.1" }')]
        r = propose_manifest_union(resolved, missing)
        assert r.status != STATUS_APPLIED
        assert r.text == resolved

    def test_rr_n45_superstring_line_splices_the_right_array(self):
        """The old text.index(line) found the first SUBSTRING occurrence:
        with `crate-b = ["y"]` above `b = ["y"]`, the edit for key `b`
        spliced crate-b's array. Running offsets splice the right line."""
        resolved = 'crate-b = ["y"]\nb = ["y"]\n'
        missing = [_ob('b = ["z"]')]
        r = propose_manifest_union(resolved, missing)
        assert r.status == STATUS_APPLIED
        assert 'crate-b = ["y"]' in r.text, r.text   # untouched
        assert 'b = ["y", "z"]' in r.text, r.text    # the RIGHT array


def test_rr14_09_substring_crate_never_takes_the_features():
    """RR14-09 (fails pre-fix): the features search had no line anchor
    or word boundary — an obligation for `tokio` matched FIRST inside
    `custom_tokio = { ... features = [...] }` (any crate whose name
    ENDS with the key), splicing tokio's features into the WRONG
    dependency (probe pre-fix: custom_tokio gained "macros", tokio
    kept ["rt"]). Both search sites are (?m)^\\s*-anchored now."""
    from capybase.manifest_union import propose_manifest_union
    from types import SimpleNamespace as NS

    def ob(key, feats):
        return NS(line=f'{key} = {{ features = '
                        f'[{", ".join(repr(f) for f in feats)}] }}',
                  operation="added", status="MISSING", exclusive=False)

    text = ('[dependencies]\n'
            'custom_tokio = { version = "0.2", features = ["compat"] }\n'
            'tokio = { version = "1.38", features = ["rt"] }\n')
    out = propose_manifest_union(text, [ob("tokio", ["macros"])])
    res = out.text if hasattr(out, "text") else out
    assert 'custom_tokio = { version = "0.2", features = ["compat"] }' in res
    # each item keeps its OWN quoting (the _merge_raw law): our repr'd
    # 'macros' rides beside the file's "rt"
    assert "tokio = { version = \"1.38\", features = ['macros', \"rt\"] }" in res
    # control: the plain shape still merges
    out2 = propose_manifest_union(
        '[dependencies]\ntokio = { version = "1", features = ["rt"] }\n',
        [ob("tokio", ["macros"])])
    assert "'macros'" in (out2.text if hasattr(out2, "text") else out2)


def test_rr15_20_commas_inside_quotes_not_split():
    """RR15-20 (fails pre-fix): _parse_toml_array_items tracked only
    bracket depth — a comma INSIDE a quoted item ("foo,bar") split
    the item in two ('"foo' + 'bar"'), corrupting manifest arrays
    (members, features) into invalid Cargo.toml. Quote tracking
    (escape-aware — a backslash inside a quote never toggles state)
    keeps quoted commas as item content."""
    from capybase.manifest_union import _parse_toml_array_items
    assert _parse_toml_array_items('"foo,bar", "baz"') == \
        ['"foo,bar"', '"baz"']
    assert _parse_toml_array_items('"it\\"s,ok", x') == \
        ['"it\\"s,ok"', 'x']
    # controls: plain quoted, bare, and mixed items unchanged
    assert _parse_toml_array_items('"serde", "alloc"') == \
        ['"serde"', '"alloc"']
    assert _parse_toml_array_items("a, b, c") == ["a", "b", "c"]


class TestRR16_20:

    def test_cross_table_splice_is_section_scoped(self):
        """RR16-20 leg 1: the transplant anchor searched the candidate
        from line 0 — an identical line in an EARLIER table hijacked
        the splice (probe pre-fix: a dev-dependencies addition landed
        inside [dependencies]). The last table header above the item in
        the other side scopes the candidate search now."""
        cand = ('[package]\nname = "x"\n\n'
                '[dependencies]\ntokio = "1.0"\n\n'
                '[dev-dependencies]\ntokio = "1.0"\n')
        other = ('[package]\nname = "x"\n\n'
                 '[dependencies]\ntokio = "1.0"\n\n'
                 '[dev-dependencies]\ntokio = "1.0"\ntempfile = "3.0"\n')
        r = propose_manifest_union(cand, [_ob('tempfile = "3.0"')],
                                   other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text.index("tempfile") > r.text.index("[dev-dependencies]")

    def test_unpaired_string_bracket_does_not_block(self):
        """RR16-20 leg 2: local_validity counted raw brackets — a
        description string carrying an unpaired '[' rejected every
        edit. The count runs on MASKED text (strings/comments blanked;
        TOML is #-commented — the lexer's Family B default); the
        structural tables carry the count."""
        cand = ('[package]\nname = "x"\n'
                'description = "Library [alpha"\n\n'
                '[dependencies]\ntokio = "1.0"\n')
        other = cand + 'tempfile = "3.0"\n'
        r = propose_manifest_union(cand, [_ob('tempfile = "3.0"')],
                                   other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert 'Library [alpha' in r.text
        # control: a GENUINE structural imbalance still blocks
        bad = '[dependencies]\ntokio = [ "1.0"\n'
        r2 = propose_manifest_union(bad, [_ob('tempfile = "3.0"')],
                                    other_side_text=bad + 'x = "1"\n')
        assert r2.status != STATUS_APPLIED  # refused (BLOCKED or
        # NOT_APPLICABLE — the engine's decline layer for the shape)

    def test_bare_final_anchor_line_does_not_fuse(self):
        """RR16-20 leg 3: the insert position assumed the anchor line
        ended with a newline — a bare final line fused the item onto it
        ('tokio = "1.0"tempfile'). The newline is inserted with the
        item when the anchor line is bare."""
        cand = '[dependencies]\ntokio = "1.0"'      # no trailing \n
        other = '[dependencies]\ntokio = "1.0"\ntempfile = "3.0"\n'
        r = propose_manifest_union(cand, [_ob('tempfile = "3.0"')],
                                   other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert r.text.endswith('tokio = "1.0"\ntempfile = "3.0"\n')
        assert '"1.0"tempfile' not in r.text


def test_rr18_49_features_splice_scoped_to_the_source_table():
    """RR18-49 (fails pre-fix): the features-array search was
    unscoped over the whole manifest — the same crate in two tables
    ([dependencies] and [dev-dependencies]) made every edit hit the
    FIRST occurrence: probe pre-fix, a dev-side 'macros' addition
    spliced into PRODUCTION tokio (['macros', 'rt', 'test-util'])
    and left [dev-dependencies] untouched — test utilities shipped
    in the production build. The match is now scoped by the table
    the addition came from (derived from the context's own
    occurrence carrying the added values)."""
    resolved = ('[dependencies]\n'
                'tokio = { version = "1.38", features = ["rt"] }\n'
                '\n'
                '[dev-dependencies]\n'
                'tokio = { version = "1.38", features = ["test-util"] }\n')
    other = ('[dependencies]\n'
             'tokio = { version = "1.38", features = ["rt"] }\n'
             '\n'
             '[dev-dependencies]\n'
             'tokio = { version = "1.38", '
             'features = ["test-util", "macros"] }\n')
    missing = [_ob('tokio = { version = "1.38", '
                   'features = ["test-util", "macros"] }')]
    r = propose_manifest_union(resolved, missing,
                               other_side_text=other)
    assert r.status == STATUS_APPLIED
    lines = r.text.splitlines()
    prod = lines[lines.index("[dependencies]") + 1]
    dev = lines[lines.index("[dev-dependencies]") + 1]
    assert '["rt"]' in prod          # production untouched
    assert '"macros"' in dev and '"test-util"' in dev
    # single-table (headerless) manifests keep today's behavior
    r2 = propose_manifest_union(
        'tokio = { version = "1.0", features = ["rt"] }\n',
        [_ob('tokio = { version = "1.0", features = ["macros"] }')])
    assert '"macros"' in r2.text


def test_rr18_49_review_array_form_scoped_to_the_source_table():
    """REVIEW CATCH on RR18-49: the scoping fix covered only the
    features (inline-table) form — the plain ARRAY form had the same
    disease: rustflags under [build] and a target table, and the
    dev addition spliced into [build] (probe pre-catch: production
    rustflags became ["-O0", "-Zx", "-g"])."""
    resolved = ('[build]\nrustflags = ["-g"]\n\n'
                "[target.'cfg(unix)'.dev]\nrustflags = [\"-O0\"]\n")
    other = ('[build]\nrustflags = ["-g"]\n\n'
             "[target.'cfg(unix)'.dev]\n"
             'rustflags = ["-O0", "-Zx"]\n')
    missing = [_ob('rustflags = ["-O0", "-Zx"]')]
    r = propose_manifest_union(resolved, missing,
                               other_side_text=other)
    assert r.status == STATUS_APPLIED
    lines = r.text.splitlines()
    b = lines[lines.index("[build]") + 1]
    d = lines[lines.index("[target.'cfg(unix)'.dev]") + 1]
    assert '"-g"' in b and "-Zx" not in b     # production untouched
    assert '"-O0"' in d and '"-Zx"' in d


def test_rr20_22_quoted_toml_keys_union():
    """RR20-22 (fails pre-fix: _item_key returned '' on any quoted key
    and the deterministic union declined, escalating a trivial feature
    splice): TOML legally quotes keys ('serde_json' = ...); the key
    extraction unquotes and BOTH lookup regexes tolerate the quotes in
    the matched text."""
    from capybase.manifest_union import _manifest_codec

    codec = _manifest_codec()
    base = (
        '[dependencies]\n'
        '"serde_json" = { version = "1.0", features = ["preserve_order"] }\n'
    )
    # the replayed side's addition: the same quoted crate gains a feature
    addition = '"serde_json" = { version = "1.0", features = ["preserve_order", "arbitrary_precision"] }\n'
    out = codec.try_edit(base, addition, context=base)
    assert out is not None
    # the wrapped codec returns the edit triple (off, end, replacement)
    assert "arbitrary_precision" in out[2]
    # single-quoted keys and the bare array form too
    base2 = "[dependencies]\n'tokio-x' = [\"rt\"]\n"
    add2 = "'tokio-x' = [\"rt\", \"macros\"]\n"
    out2 = codec.try_edit(base2, add2, context=base2)
    assert out2 is not None and "macros" in out2[2]
    # unquoted shapes unchanged (control)
    base3 = "[dependencies]\nplain = [\"rt\"]\n"
    out3 = codec.try_edit(base3, "plain = [\"rt\", \"macros\"]\n",
                          context=base3)
    assert out3 is not None and "macros" in out3[2]


def test_rr21_16_anchor_scope_ends_at_the_next_table_header():
    """RR21-16 (fails pre-fix): RR16-20's section-scoped anchor set
    header_seen at the target table but NEVER reset it — an anchor
    missing from [dependencies] yet present in a LATER table
    ([dev-dependencies]) matched there, and the transplanted item
    leaked across sections (probe pre-fix: log = "0.4" spliced
    inside dev-dependencies — a production dependency installed as
    a dev one). The section now ENDS at the next table header: no
    anchor in scope -> decline, position honestly unknown."""
    from capybase.manifest_union import _manifest_codec
    codec = _manifest_codec()
    other = ('[dependencies]\n'
             'serde = "1.0"\n'
             'log = "0.4"\n'
             '\n'
             '[dev-dependencies]\n'
             'serde = "1.0"\n'
             'tempfile = "3"\n')
    cand = ('[dependencies]\n'
            '# serde was removed in this branch\n'
            'tracing = "0.1"\n'
            '\n'
            '[dev-dependencies]\n'
            'serde = "1.0"\n'
            'tempfile = "3"\n')
    assert codec.try_edit(cand, 'log = "0.4"', other) is None
    # control: the anchor inside the TARGET section still splices there
    cand2 = ('[dependencies]\n'
             'serde = "1.0"\n'
             'tracing = "0.1"\n'
             '\n'
             '[dev-dependencies]\n'
             'tempfile = "3"\n')
    edit = codec.try_edit(cand2, 'log = "0.4"', other)
    assert edit is not None
    start = edit[0]
    out = cand2[:start] + edit[2] + cand2[edit[1]:]
    assert out.index('log = "0.4"') < out.index('[dev-dependencies]')
    # control: headerless content (target_header None) anchors anywhere
    assert codec.try_edit(
        'tracing = "0.1"\nserde = "1.0"\n', 'log = "0.4"',
        'serde = "1.0"\nlog = "0.4"\n') is not None


def test_a_commented_table_header_still_scopes_the_transplant():
    """The other side's table header carries a trailing comment
    (``[profile.release] # perf tuning``). The transplant's header walk
    was a hand test that refused the commented line, so the scope stayed
    at the table before it — here none at all: an identical anchor line
    under [dependencies] took the insertion, and the item shipped under a
    table the context never placed it in. The walk reads headers through
    the obligation producer's own test now: the scope is the commented
    table, the candidate lacks it, and the transplant declines."""
    from capybase.manifest_union import _manifest_codec
    codec = _manifest_codec()
    commented = ('[profile.release] # perf tuning\n'
                 'lto = true\n'
                 'opt-level = 3\n')
    cand = '[dependencies]\nlto = true\n'
    assert codec.try_edit(cand, 'opt-level = 3', commented) is None
    # the same context without the comment always declined
    plain = commented.replace(' # perf tuning', '')
    assert codec.try_edit(cand, 'opt-level = 3', plain) is None
    # the candidate carries the table (under its own comment): spliced there
    cand2 = ('[dependencies]\nlto = true\n\n'
             '[profile.release] # tuned\nlto = true\n')
    edit = codec.try_edit(cand2, 'opt-level = 3', commented)
    assert edit is not None
    start = edit[0]
    out = cand2[:start] + edit[2] + cand2[edit[1]:]
    assert out.index('opt-level = 3') > out.index('[profile.release] # tuned')
    assert out.index('opt-level = 3') > out.index('lto = true\n', out.index('[profile.release]'))


def test_rr22_09_quoted_feature_keys_read_as_present():
    """RR22-09 (fails pre-fix): TOML dependency keys may be quoted
    ("tokio-util" = { features = [...] }) — the array branch of
    _scoped_array_match took quotes but the features branch never did,
    so an all-features-present dependency read as absent and the
    idempotent update re-edited the file (formatting churn, duplicate
    risk). The RR14-09 line-anchor law is untouched."""
    from capybase.manifest_union import _manifest_codec
    c = _manifest_codec()
    text = ('[dependencies]\n'
            '"tokio-util" = { version = "1.0", features = ["rt"] }\n')
    item = 'tokio-util = { features = ["rt"] }'
    assert c.already_present(text, item) is True
    # single quotes are legal TOML too
    text_sq = text.replace('"tokio-util"', "'tokio-util'")
    assert c.already_present(text_sq, item) is True
    # controls (green both sides): the bare key, the RR14-09 suffix
    # trap (custom-tokio is NOT tokio-util), and a genuinely missing
    # feature stay honest
    assert c.already_present(
        text.replace('"tokio-util"', 'tokio-util'), item) is True
    assert c.already_present(
        '[dependencies]\ncustom-tokio = { features = ["rt"] }\n',
        item) is False
    assert c.already_present(
        text, 'tokio-util = { features = ["rt", "net"] }') is False


def test_rr24_25_inline_comments_survive_the_array_codec():
    """RR24-25 (fails pre-fix): the array regexes anchored with a
    strict \\s*$ — TOML permits a trailing comment after the array
    ('members = ["core"] # workspace members'), the anchor refused
    the whole line, and heavily-commented manifests were completely
    excluded from deterministic array union (probe pre-fix:
    try_edit None, already_present False — a trivial mechanical
    union escalating to the LLM). The anchor now tolerates the
    comment, and the splice touches ONLY the array (the comment
    rides verbatim)."""
    from capybase.manifest_union import _manifest_codec
    codec = _manifest_codec()
    text = 'members = ["core"] # workspace members\n'
    r = codec.try_edit(text, 'members = ["extra"]\n', "")
    assert r is not None                      # pre-fix: None
    lo, hi, repl = r
    out = text[:lo] + repl + text[hi:]
    assert out == 'members = ["core", "extra"] # workspace members\n'
    # the idempotence leg: the union present, comment and all
    assert codec.already_present(
        'members = ["core", "extra"] # note\n',
        'members = ["extra"]\n') is True      # pre-fix: False
    # the comment-free control rides byte-identically
    assert codec.try_edit('members = ["core"]\n',
                          'members = ["extra"]\n', "") == \
        (10, 18, '["core", "extra"]')


def test_rr37_16_version_only_presence_is_key_anchored_not_a_substring():
    """The no-array fallback of already_present was ONE substring test
    over the whole candidate (fails pre-fix): `json = "1.0"` read as
    present inside `serde_json = "1.0"` — a dropped version-only
    dependency certified "already present" behind a longer key that
    ends with its name (the superstring-tail shape the edit leg
    fixed, left at the gate). The engine then found nothing to edit
    and returned the idempotent result. Presence for a bare line is
    the KEY at a line start, under the quoting rules _item_key
    already reads — or the whole line verbatim."""
    from capybase.manifest_union import _manifest_codec
    c = _manifest_codec()
    cand = '[dependencies]\nserde_json = "1.0"\n'
    # THE discriminator: the longer key is not the item's presence
    assert c.already_present(cand, 'json = "1.0"') is False
    # honest positives ride unchanged: the line verbatim ...
    assert c.already_present(
        cand + 'json = "1.0"\n', 'json = "1.0"') is True
    # ... the same key at a different value (the key is present) ...
    assert c.already_present(
        '[dependencies]\njson = "2.0"\n', 'json = "1.0"') is True
    # and the longer key alone is STILL not presence at another value
    assert c.already_present(cand, 'json = "2.0"') is False
    # and a quoted key shape (the RR20-22 quoting rules)
    assert c.already_present(
        '[dependencies]\n"my-crate" = "1.0"\n',
        '"my-crate" = "1.0"') is True


def test_cross_table_scalar_presence_is_table_scoped():
    """(fails pre-fix) presence for a bare line was decided over the
    WHOLE candidate — the line equal anywhere, then the key at any line
    start — while try_edit's transplant scopes to the table the
    addition targets. The same key under two headers is two containers
    (the exclusive arms' law): the gate certified "already present" for
    an addition the candidate held only under the OTHER table, and the
    engine returned the candidate unchanged as idempotent one call
    before its own transplant answered the insertion."""
    from capybase.manifest_union import _manifest_codec
    c = _manifest_codec()
    cand = ('[dependencies]\nserde = "1"\n\n'
            '[dev-dependencies]\ncriterion = "0.3"\n')
    rep = ('[dependencies]\nserde = "1"\n\n[dev-dependencies]\n'
           'criterion = "0.3"\nserde = "2"\n')
    # THE discriminator (key-anchored leg): the key opens a line under
    # the other table
    assert c.already_present(cand, 'serde = "2"', context=rep) is False
    # the line-equality leg: the identical text under the other table
    rep_log = '[dev-dependencies]\nlog = "0.4"\n'
    assert c.already_present(
        '[dependencies]\nlog = "0.4"\n', 'log = "0.4"',
        context=rep_log) is False
    # controls: presence IN the target table stays true ...
    assert c.already_present(
        cand + 'serde = "2"\n', 'serde = "2"', context=rep) is True
    # ... the no-context answer stays whole-file (single-table files) ...
    assert c.already_present(cand, 'serde = "1"') is True
    # ... and the edit the gate now admits is the transplant's, under
    # the table the context names
    lo, hi, repl = c.try_edit(cand, 'serde = "2"', rep)
    out = cand[:lo] + repl + cand[hi:]
    assert out.index('serde = "2"') > out.index('[dev-dependencies]')


def test_toml_additive_lists_produce_non_exclusive_obligation_and_union():
    """Both sides growing a TOML array or inline-table features list must
    produce a non-exclusive MISSING obligation in both the single-branch
    and genuine-merge paths so propose_manifest_union runs and unions them.
    Disjoint replacements remain exclusive."""
    from capybase.change_accounting import (
        _derive_missing_for_genuine_merge,
        derive_missing_obligations,
    )

    base = '[package]\nname = "demo"\nfeatures = ["rt"]\n'
    cur = '[package]\nname = "demo"\nfeatures = ["rt", "macros"]\n'
    rep = '[package]\nname = "demo"\nfeatures = ["rt", "net"]\n'

    # Single-branch path: candidate copies current -> replayed's features line
    # must be MISSING and non-exclusive.
    branch_obs = derive_missing_obligations(base, cur, rep, cur)
    feat_obs = [o for o in branch_obs if "features" in o.line]
    assert len(feat_obs) == 1
    assert feat_obs[0].status == "MISSING"
    assert feat_obs[0].exclusive is False

    # Genuine-merge path: candidate kept current's line -> must emit a MISSING
    # obligation (not drop it as exclusive).
    merge_obs = _derive_missing_for_genuine_merge(base, cur, rep, cur)
    mfeat = [o for o in merge_obs if "features" in o.line]
    assert len(mfeat) == 1 and mfeat[0].status == "MISSING"
    assert mfeat[0].exclusive is False

    # End-to-end: the codec unions the missing item into the candidate.
    res = propose_manifest_union(cur, branch_obs, other_side_text=rep)
    assert res.status == STATUS_APPLIED
    assert '"macros"' in res.text and '"net"' in res.text and '"rt"' in res.text

    # Inline-table features list: same additive treatment.
    base_it = '[dependencies]\ntokio = { version = "1", features = ["rt"] }\n'
    cur_it = '[dependencies]\ntokio = { version = "1", features = ["rt", "macros"] }\n'
    rep_it = '[dependencies]\ntokio = { version = "1", features = ["rt", "net"] }\n'
    it_obs = derive_missing_obligations(base_it, cur_it, rep_it, cur_it)
    it_feat = [o for o in it_obs if "tokio" in o.line]
    assert len(it_feat) == 1 and it_feat[0].exclusive is False
    it_res = propose_manifest_union(cur_it, it_obs, other_side_text=rep_it)
    assert it_res.status == STATUS_APPLIED
    assert '"macros"' in it_res.text and '"net"' in it_res.text

    # Control: disjoint array replacement stays exclusive.
    base_d = 'features = ["old"]\n'
    cur_d = 'features = ["alpha"]\n'
    rep_d = 'features = ["beta"]\n'
    disj_obs = derive_missing_obligations(base_d, cur_d, rep_d, cur_d)
    assert len(disj_obs) == 1 and disj_obs[0].exclusive is True


def test_toml_table_container_scoping_and_missing_target_section_declines():
    """TOML [table] headers are distinct containers: the same key under
    [dependencies] and [dev-dependencies] is not an exclusive choice. And
    when the source table header has no matching key in the candidate,
    manifest_union must decline rather than editing a different table."""
    from capybase.change_accounting import (
        _enclosing_container,
        derive_missing_obligations,
    )
    from capybase.manifest_union import _manifest_codec

    toml_lines = [
        "[dependencies]",
        'serde = { version = "1", features = ["derive"] }',
        "[dev-dependencies]",
        'serde = { version = "1", features = ["rc"] }',
    ]
    assert _enclosing_container(toml_lines, 1) == "[dependencies]"
    assert _enclosing_container(toml_lines, 3) == "[dev-dependencies]"

    base = "[dependencies]\nserde = \"1\"\n"
    cur = '[dependencies]\nserde = { version = "1", features = ["derive"] }\n'
    rep = (
        '[dependencies]\nserde = "1"\n'
        '[dev-dependencies]\nserde = { version = "1", features = ["rc"] }\n'
    )
    obs = derive_missing_obligations(base, cur, rep, cur)
    dev_obs = [o for o in obs if '"rc"' in o.line]
    assert len(dev_obs) == 1 and dev_obs[0].exclusive is False

    # Codec decline: context says the addition lives under [dev-dependencies],
    # candidate only has `serde` under [dependencies] -> must return None,
    # never mutate [dependencies].
    codec = _manifest_codec()
    assert codec.try_edit(
        cur, 'serde = { version = "1", features = ["rc"] }', rep) is None
    # Same for plain array keys across tables:
    cur_arr = '[dependencies]\nmembers = ["a"]\n'
    rep_arr = '[dependencies]\nmembers = ["a"]\n[workspace]\nmembers = ["b"]\n'
    assert codec.try_edit(cur_arr, 'members = ["b"]', rep_arr) is None


def test_array_of_tables_and_commented_headers_name_the_section():
    """(fails pre-fix) the codec read a table header with a bare-name
    regex that answers None for an ARRAY OF TABLES header and for a
    header with a trailing comment — the shapes the producer's header
    test admits — so a key added under either could not name its
    target section: the scoped matchers fell back to the first
    occurrence and spliced the addition into an unrelated table, and
    the decline leg (the source table absent in the candidate) could
    not fire. The codec now reads the producer's header test; only
    the codec's own pairwise comparisons read the name, so the
    bracketed form travels whole."""
    from capybase.manifest_union import _manifest_codec
    codec = _manifest_codec()
    cand = '[dependencies]\nmembers = ["a"]\n'
    # an addition under an array-of-tables header declines when that
    # table is absent from the candidate ...
    rep = ('[dependencies]\nmembers = ["a"]\n'
           '[[bin]]\nname = "x"\nmembers = ["b"]\n')
    assert codec.try_edit(cand, 'members = ["b"]', rep) is None
    # ... and so does one under a header carrying a trailing comment
    rep_c = ('[dependencies]\nmembers = ["a"]\n'
             '[workspace] # note\nmembers = ["b"]\n')
    assert codec.try_edit(cand, 'members = ["b"]', rep_c) is None
    # while a table the candidate DOES hold receives the splice
    cand_bin = '[[bin]]\nmembers = ["a"]\n'
    rep_bin = '[[bin]]\nmembers = ["a"]\nmembers = ["b"]\n'
    r = codec.try_edit(cand_bin, 'members = ["b"]', rep_bin)
    assert r is not None
    out = cand_bin[:r[0]] + r[2] + cand_bin[r[1]:]
    assert out == '[[bin]]\nmembers = ["a", "b"]\n'
    cand_ws = '[workspace] # note\nmembers = ["a"]\n'
    rep_ws = '[workspace] # note\nmembers = ["a", "b"]\n'
    r2 = codec.try_edit(cand_ws, 'members = ["b"]', rep_ws)
    assert r2 is not None
    out2 = cand_ws[:r2[0]] + r2[2] + cand_ws[r2[1]:]
    assert out2 == '[workspace] # note\nmembers = ["a", "b"]\n'


def test_same_text_addition_under_second_table_yields_the_obligation():
    """(fails pre-fix) PRESENT asked whether the normalized line exists
    anywhere in the candidate, so an addition under a SECOND table whose
    text the first table already holds was accounted for with no
    obligation — the copy shipped without the line and nothing reported
    it. Presence is table-scoped: the addition's OWN enclosing TOML
    header (its true position in its side, not the first line equal to
    it) names the container, and only candidate lines under the same
    header answer presence — on both derivation paths."""
    from capybase.change_accounting import (
        _derive_missing_for_genuine_merge,
        derive_missing_obligations,
    )

    base = '[dependencies]\nserde = "1"\n\n[dev-dependencies]\ntempfile = "3"\n'
    rep = ('[dependencies]\nserde = "1"\n\n[dev-dependencies]\n'
           'serde = "1"\ntempfile = "3"\n')
    # Single-branch path: the candidate copies current (= base), the
    # replayed side adds the second copy under [dev-dependencies].
    obs = derive_missing_obligations(base, base, rep, base)
    missing = [o for o in obs if o.status == "MISSING"]
    assert len(missing) == 1
    assert missing[0].line.strip() == 'serde = "1"'

    # Genuine-merge path: the merge kept current's additions and the
    # replayed side MOVED the key under [dev-dependencies] (its only
    # occurrence there), so no candidate line under that header
    # answers presence and no candidate line at the anchor shares its
    # container.
    cur = ('[dependencies]\nserde = "1"\n\n[dev-dependencies]\n'
           'tempfile = "3"\nextra = "7"\n')
    rep_mv = ('[dependencies]\n\n[dev-dependencies]\n'
              'tempfile = "3"\nserde = "1"\n')
    merge = _derive_missing_for_genuine_merge(base, cur, rep_mv, cur)
    mmissing = [o for o in merge if o.status == "MISSING"]
    assert len(mmissing) == 1
    assert mmissing[0].line.strip() == 'serde = "1"'


def test_two_tables_copies_do_not_land_twice_in_the_first_table():
    """A dropped side adds one dependency under ``[dependencies]`` and
    the same text under ``[dev-dependencies]``; the candidate keeps
    neither. The walk mints one obligation per table, which is right:
    each addition is judged in its own table. Both carry the same line,
    and the transplant resolved its anchor and its target table to the
    line's FIRST occurrence for both — so the second copy was inserted
    under ``[dependencies]`` again, a duplicate key no build accepts,
    ``[dev-dependencies]`` never received it, and the certificate said
    APPLIED. A line already standing in the target table is present:
    the transplant declines, and the second table's copy stays an open
    obligation for the model."""
    import tomllib

    from capybase.change_accounting import derive_missing_obligations

    base = ('[dependencies]\nregex = "1"\n\n'
            '[dev-dependencies]\ntempfile = "3"\n')
    side = ('[dependencies]\nregex = "1"\nplumbing = "0.1"\n\n'
            '[dev-dependencies]\ntempfile = "3"\nplumbing = "0.1"\n')
    missing = [o for o in derive_missing_obligations(base, base, side, base)
               if o.status == "MISSING"]
    assert [o.line for o in missing] == ['plumbing = "0.1"', 'plumbing = "0.1"']
    r = propose_manifest_union(base, missing, other_side_text=side)
    assert r.status == STATUS_APPLIED
    assert r.text.count('plumbing = "0.1"') == 1
    tomllib.loads(r.text)                # a duplicate key would raise
    assert 'plumbing = "0.1"' in r.text.split("[dev-dependencies]")[0]
    # the genuine-merge walk's obligations place the same way
    merged = base.replace('regex = "1"\n', 'regex = "1"\n# merged\n')
    missing = [o for o in derive_missing_obligations(base, base, side, merged)
               if o.status == "MISSING"]
    r = propose_manifest_union(merged, missing, other_side_text=side)
    assert r.text.count('plumbing = "0.1"') == 1
    tomllib.loads(r.text)
