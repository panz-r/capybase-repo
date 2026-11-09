"""M8 / RP7 (S29-313b, M8-F): series lineage — the per-series
cross-commit correspondence store (the P73 pattern), the
spans-still-bracket-their-entities verification, promotion vs
stale-exclusion, and the last-wins view over append-only history.
"""

from __future__ import annotations

from capybase.series_lineage import (
    EntityRegion,
    SeriesLineage,
    SeriesLineageStore,
    latest_lineages,
    verify_lineage,
    verify_series_lineage,
)

ORIG_TEXTS = {
    "net.py": ("import core\n"
               "\n"
               "def send(x):\n"
               "    return x\n"),
}
CUR_TEXTS = {
    "net.py": ("import core\n"
               "\n"
               "def send_v2(x, opts):\n"
               "    return x\n"),
}


def _entry(series_id="stack-1", last_verified_tree="tree0",
           original=None, current=None, evidence=("mapper matched "
                                                  "the postimage",)):
    return SeriesLineage(
        series_id=series_id,
        original=original or EntityRegion(
            "send", "net.py", (3, 4)),
        current=current or EntityRegion(
            "send_v2", "net.py", (3, 4)),
        evidence=evidence, last_verified_tree=last_verified_tree)


def test_round_trip_and_the_tolerance_bar(tmp_path):
    store = SeriesLineageStore(tmp_path / "stack-1" / "lineage.jsonl")
    e = _entry()
    store.append(e)
    store.append(e)          # the append-only history may repeat
    # a corrupt line and a junk record skip, never fail
    p = tmp_path / "stack-1" / "lineage.jsonl"
    p.write_text(p.read_text() + "{not json\n"
                 '{"series_id": "x"}\n'
                 + ' {"series_id": "", "original": {"entity": "a",'
                   ' "path": "a.py", "span": [1, 1]}, "current":'
                   ' {"entity": "a", "path": "a.py", "span":'
                   ' [1, 1]}}\n', encoding="utf-8")
    loaded = store.load()
    assert len(loaded) == 2
    r = loaded[0]
    assert r.series_id == "stack-1"
    assert r.original == EntityRegion("send", "net.py", (3, 4))
    assert r.current.entity == "send_v2"
    assert r.last_verified_tree == "tree0"
    assert r.evidence == e.evidence


def test_span_shape_tolerance():
    # malformed spans and missing paths are junk, not lineage
    bad = {"series_id": "s",
           "original": {"entity": "a", "path": "a.py",
                        "span": [2, 1]},     # end < start
           "current": {"entity": "a", "path": "a.py",
                       "span": [1, 1]}}
    assert SeriesLineage.from_dict(bad) is None
    bad2 = {"series_id": "s",
            "original": {"entity": "a", "span": [1, 1]},  # no path
            "current": {"entity": "a", "path": "a.py",
                        "span": [1, 1]}}
    assert SeriesLineage.from_dict(bad2) is None


def test_verify_clean_on_a_true_correspondence():
    assert verify_lineage(_entry(), original_texts=ORIG_TEXTS,
                          current_texts=CUR_TEXTS) == []


def test_verify_catches_the_drift_classes():
    # (a) the entity moved: the current span now brackets a
    # different function
    moved = _entry(current=EntityRegion("send_v2", "net.py", (1, 1)))
    reasons = verify_lineage(moved, original_texts=ORIG_TEXTS,
                             current_texts=CUR_TEXTS)
    assert any("no longer brackets" in r and "current" in r
               for r in reasons)
    # (b) the file shrank under the span
    shrunk = _entry(original=EntityRegion("send", "net.py", (3, 99)))
    reasons = verify_lineage(shrunk, original_texts=ORIG_TEXTS,
                             current_texts=CUR_TEXTS)
    assert any("no longer fits" in r for r in reasons)
    # (c) the path is gone from the texts entirely
    gone = _entry(current=EntityRegion("send_v2", "gone.py", (1, 1)))
    reasons = verify_lineage(gone, original_texts=ORIG_TEXTS,
                             current_texts=CUR_TEXTS)
    assert any("absent from the current texts" in r
               for r in reasons)


def test_verify_word_boundary_bracketing():
    # the current span brackets 'sender_note' — NOT a 'send'
    # bracket (S29-273): a substring matcher would pass it
    texts = {"net.py": "def sender_note(x):\n    return x\n"}
    e = _entry(original=EntityRegion("send", "net.py", (1, 2)),
               current=EntityRegion("send", "net.py", (1, 2)))
    reasons = verify_lineage(e, original_texts=texts,
                             current_texts=texts)
    assert any("no longer brackets" in r for r in reasons)


def test_region_only_entry_checks_fit_alone():
    # entity "" anchors span correspondence with no entity claim
    e = _entry(original=EntityRegion("", "net.py", (1, 2)),
               current=EntityRegion("", "net.py", (1, 2)))
    assert verify_lineage(e, original_texts=ORIG_TEXTS,
                          current_texts=CUR_TEXTS) == []
    # but the fit check still applies
    e_bad = _entry(original=EntityRegion("", "net.py", (1, 99)),
                   current=EntityRegion("", "net.py", (1, 2)))
    assert any("no longer fits" in r
               for r in verify_lineage(
                   e_bad, original_texts=ORIG_TEXTS,
                   current_texts=CUR_TEXTS))


def test_promotion_against_a_new_tree():
    # written at replay time against tree0; the next commit in the
    # series produces tree1 — the spans still match tree1's texts,
    # so the entry is VERIFIED and PROMOTED (a fresh copy; the
    # input untouched)
    e = _entry(last_verified_tree="tree0")
    verified, stale = verify_series_lineage(
        [e], tree="tree1", original_texts=ORIG_TEXTS,
        current_texts=CUR_TEXTS)
    assert not stale
    assert len(verified) == 1
    assert verified[0].last_verified_tree == "tree1"
    assert e.last_verified_tree == "tree0"     # never mutated


def test_stale_is_excluded_never_trusted():
    drifted = _entry(current=EntityRegion("send_v2", "net.py",
                                          (1, 1)))
    verified, stale = verify_series_lineage(
        [drifted], tree="tree1", original_texts=ORIG_TEXTS,
        current_texts=CUR_TEXTS)
    assert not verified
    assert len(stale) == 1
    entry, reason = stale[0]
    assert entry is drifted
    assert "no longer brackets" in reason


def test_belt_rechecks_even_a_claiming_entry():
    # the entry CLAIMS last_verified_tree=tree1 but the spans do
    # not bracket anything — a corrupted or forged record is stale
    # regardless of its claim
    forged = _entry(last_verified_tree="tree1",
                    current=EntityRegion("send_v2", "net.py",
                                         (1, 1)))
    verified, stale = verify_series_lineage(
        [forged], tree="tree1", original_texts=ORIG_TEXTS,
        current_texts=CUR_TEXTS)
    assert not verified
    assert len(stale) == 1


def test_latest_lineages_last_wins_per_original_key():
    first = _entry(current=EntityRegion("send_v2", "net.py",
                                        (3, 4)))
    second = _entry(current=EntityRegion("send_v3", "net.py",
                                         (3, 4)),
                    last_verified_tree="tree2")
    other = _entry(original=EntityRegion("recv", "net.py", (9, 9)),
                   current=EntityRegion("recv2", "net.py", (9, 9)))
    view = latest_lineages([first, second, other])
    # one entry per original-side key; the NEWEST current region
    # supersedes
    assert len(view) == 2
    by_entity = {e.original.entity: e for e in view}
    assert by_entity["send"].current.entity == "send_v3"
    assert by_entity["send"].last_verified_tree == "tree2"
    assert by_entity["recv"].current.entity == "recv2"


def test_raw_history_is_deduped_before_verification():
    # the review's probe, pinned: the documented flow persists
    # promotions by appending, so the raw history carries the
    # superseded pre-promotion state of the same entity —
    # verification dedupes by key FIRST (last occurrence wins):
    # one verified entry, no duplicate correspondences, and the
    # superseded state is neither verified nor reported stale
    pre = _entry(last_verified_tree="tree0")
    promoted = _entry(last_verified_tree="tree1")
    verified, stale = verify_series_lineage(
        [pre, promoted], tree="tree2", original_texts=ORIG_TEXTS,
        current_texts=CUR_TEXTS)
    assert len(verified) == 1
    assert verified[0].last_verified_tree == "tree2"
    assert not stale


def test_empty_tree_identity_stalenesses_everything():
    # promotion to a meaningless identity is worse than no
    # verification — an empty tree excludes every entry with the
    # honest reason
    e = _entry(last_verified_tree="tree1")
    verified, stale = verify_series_lineage(
        [e], tree="", original_texts=ORIG_TEXTS,
        current_texts=CUR_TEXTS)
    assert not verified
    assert len(stale) == 1
    assert "empty tree identity" in stale[0][1]


def test_end_to_end_series(tmp_path):
    # the registered story: replay-time write -> next commit's tree
    # -> promotion -> drift -> stale -> recompute (the caller's)
    store = SeriesLineageStore(
        tmp_path / "stack-1" / "lineage.jsonl")
    store.append(_entry(last_verified_tree="tree0"))
    # commit 2 lands: same correspondence holds in its tree
    verified, stale = verify_series_lineage(
        store.load(), tree="tree1", original_texts=ORIG_TEXTS,
        current_texts=CUR_TEXTS)
    assert len(verified) == 1 and not stale
    store.append(verified[0])      # persist the promotion
    # commit 3 refactors the file: the entity is gone — stale,
    # excluded, and the latest view still exposes the record for
    # the recompute's diffing
    drifted_texts = {"net.py": "import core\n"}
    verified2, stale2 = verify_series_lineage(
        latest_lineages(store.load()), tree="tree2",
        original_texts=ORIG_TEXTS, current_texts=drifted_texts)
    assert not verified2
    assert len(stale2) == 1


def test_rr14_33_operator_entities_bracket():
    """RR14-33 (fails pre-fix): the entity pattern's trailing \\b
    demanded a WORD character after the entity — impossible for
    punctuation-terminated C++ operators (operator+ followed by
    whitespace/parens), so every operator lineage verified as stale
    and cross-commit lineage tracking lost them. Lookaround
    boundaries keep the word discipline (S29-273: send never matches
    sender_note) without demanding word characters after punctuation."""
    from capybase.series_lineage import _brackets_entity
    lines = ["bool operator+(const Point& other);",
             "T operator[](size_t idx);",
             "int plain_fn(int);",
             "void sender_note();"]
    assert _brackets_entity(lines, (1, 1), "operator+")
    assert _brackets_entity(lines, (2, 2), "operator[]")
    assert _brackets_entity(lines, (3, 3), "plain_fn")
    assert not _brackets_entity(lines, (4, 4), "send")


def test_rr16_43_phantom_trailing_line_no_longer_fits_any_span():
    """RR16-43: _lines was (text or "").split("\\n") — a newline-
    terminated 10-line text counted ELEVEN lines, so the stale
    out-of-bounds span (11, 11) FIT and its lineage entry certified
    verified (promoted, consumed by later replays); an empty text
    counted one PHANTOM line, fitting span (1, 1). RR14-23's
    disease (upstream_check), second site. splitlines() counts real
    lines; empty is NO lines — a missing file fits nothing."""
    from capybase.series_lineage import (
        EntityRegion, SeriesLineage, verify_lineage,
    )

    def mk(orig, cur):
        return SeriesLineage(series_id="s", original=orig, current=cur)

    text = "\n".join(f"line{i}" for i in range(1, 11)) + "\n"
    texts = {"foo.py": text}
    # the victim: (11, 11) on a 10-line file — pre-fix it fit
    entry = mk(EntityRegion("", "foo.py", (1, 1)),
               EntityRegion("", "foo.py", (11, 11)))
    reasons = verify_lineage(entry, original_texts=texts,
                             current_texts=texts)
    assert any("no longer fits" in r and "(10 lines)" in r
               for r in reasons)
    # the empty-file leg: one phantom line fitted (1, 1) pre-fix
    empty = {"foo.py": ""}
    entry2 = mk(EntityRegion("", "foo.py", (1, 1)),
                EntityRegion("", "foo.py", (1, 1)))
    assert any("no longer fits" in r
               for r in verify_lineage(entry2, original_texts=empty,
                                       current_texts=empty))
    # the control: a real span of a real line still verifies clean
    entry3 = mk(EntityRegion("", "foo.py", (2, 3)),
                EntityRegion("", "foo.py", (9, 10)))
    assert verify_lineage(entry3, original_texts=texts,
                          current_texts=texts) == []


def test_rr20_78_inverted_span_declines_instead_of_promoting():
    """RR20-78 (fails pre-fix): the fit check tested both boundaries
    but never ORDER — an inverted span (start > end, e.g. (20, 10) on
    a 100-line file) satisfied span[1] <= len and span[0] >= 1, and a
    region-only entry (entity "" — no bracket claim to falsify) was
    PROMOTED with last_verified_tree set while every downstream
    slice lines[span[0]-1:span[1]] came back silently EMPTY
    (live-probed pre-fix). from_dict already rejects the shape at
    load; the judge now distrusts its in-memory inputs the same way."""
    from capybase.series_lineage import (
        EntityRegion, SeriesLineage, verify_series_lineage)
    texts = {"a.py": "\n".join(f"line{i}" for i in range(1, 101))}
    entry = SeriesLineage(
        series_id="s1",
        original=EntityRegion(entity="", path="a.py", span=(20, 10)),
        current=EntityRegion(entity="", path="a.py", span=(45, 12)))
    verified, stale = verify_series_lineage(
        [entry], tree="T2", original_texts=texts, current_texts=texts)
    assert verified == []
    assert len(stale) == 1
    # both sides' drift reasons, joined per the stale-report contract
    assert "original: span (20, 10) no longer fits" in stale[0][1]
    assert "current: span (45, 12) no longer fits" in stale[0][1]
    # controls: the degenerate-but-ordered spans still verify — a
    # single line (5, 5) and a legal multi-line span
    ok = SeriesLineage(
        series_id="s2",
        original=EntityRegion(entity="", path="a.py", span=(5, 5)),
        current=EntityRegion(entity="", path="a.py", span=(10, 20)))
    verified2, _ = verify_series_lineage(
        [ok], tree="T2", original_texts=texts, current_texts=texts)
    assert len(verified2) == 1
    assert verified2[0].last_verified_tree == "T2"


def test_rr21_17_operator_tails_do_not_match_compound_operators():
    """RR21-17 (fails pre-fix): _brackets_entity's (?!\\w) tail
    rejects only WORD characters — an operator-tailed entity
    ('operator+') verified against the COMPOUNDS ('operator+=' /
    'operator++': '=' and '+' are not \\w), so a deleted or drifted
    operator's span passed as intact while its compound sibling
    stayed (probed pre-fix: operator+ True in a compound-only span).
    The operator-tailed tail now also refuses the
    operator-continuation characters — the same law plan_adapt's
    rewrite tail applies."""
    from capybase.series_lineage import _brackets_entity
    lines = [
        "Vector operator+(const Vector& a, const Vector& b);",
        "Vector& operator+=(const Vector& rhs);",
        "Vector& operator++(int);",
        "bool operator<(const Vector&) const;",
        "bool operator<=(const Vector&) const;",
        "T operator~();",
    ]
    # the compounds alone never verify the shorter operator
    assert _brackets_entity(lines, (2, 3), "operator+") is False
    assert _brackets_entity(lines, (5, 5), "operator<") is False
    # the operator's own declaration still verifies
    assert _brackets_entity(lines, (1, 1), "operator+") is True
    assert _brackets_entity(lines, (4, 4), "operator<") is True
    # a tiltailed operator followed by '(' still verifies
    assert _brackets_entity(lines, (6, 6), "operator~") is True
    # the RR14-33 word-prefix discipline is untouched
    assert _brackets_entity(
        ["int sender_note;"], (1, 1), "send") is False
    assert _brackets_entity(
        ["int sender_note;"], (1, 1), "sender_note") is True


def test_rr22_16_deviant_lines_skip_and_the_read_never_raises(tmp_path,
                                                               monkeypatch):
    """RR22-16 (fails pre-fix — the WHOLE load crashed): from_dict's
    coercions raise on schema-deviant VALID JSON (int('v1.0') on a
    schema_version string, TypeError on evidence=42), taking the good
    records down with the foreign debug line; and read_text sat
    outside any OSError guard — the exists()-then-read race every
    tolerant reader in this codebase already guards (the RR18-54
    law). One corrupt line skips; the good records survive."""
    import json
    from capybase.series_lineage import (
        EntityRegion, SeriesLineage, SeriesLineageStore,
    )
    lin = SeriesLineage(
        series_id="s1",
        original=EntityRegion(entity="fn a", path="src/x.rs", span=(1, 3)),
        current=EntityRegion(entity="fn a", path="src/x.rs", span=(1, 3)),
    )
    good = lin.to_dict()
    p = tmp_path / "lineage.jsonl"
    p.write_text("\n".join([
        json.dumps(good),
        json.dumps({**good, "schema_version": "v1.0"}),   # ValueError
        json.dumps({**good, "evidence": 42}),             # TypeError
        json.dumps(["not", "a", "dict"]),                 # non-dict
        "not json",                                       # JSONDecodeError
        json.dumps(good),                                 # a second good one
    ]) + "\n")
    out = SeriesLineageStore(p).load()
    assert len(out) == 2 and all(e.series_id == "s1" for e in out)
    # the read race: the file vanishes between exists() and read_text()
    def gone(*a, **k):
        raise FileNotFoundError("swept")
    monkeypatch.setattr("pathlib.Path.read_text", gone)
    assert SeriesLineageStore(p).load() == []


def test_rr27_06_evidence_strings_wrap_and_bracket_operators_verify():
    """RR27-06 (fails pre-fix on all legs): (A) from_dict shredded a
    SINGLE evidence string into per-character tuples ('provenance_
    verified' became 19 letters — probe pre-fix verbatim) and int(0
    or 1) erased schema version 0 (0 is falsy). A string wraps to a
    one-tuple; the version reads when PRESENT, whatever its value.
    (B) _brackets_entity's non-raw _op_chars carried an invalid \\-
    escape, and the set omitted '[]'/'()' — 'operator[]' verified
    against the compound 'operator[]=' ('=' is not \\w and not in
    the set), certifying a deleted operator as intact. The brackets
    join the set; the REFUSAL tail excludes '(' (a parameter list
    legitimately follows every real declaration — refusing it, my
    first cut's shape, broke every positive match; caught by probing
    real declarations before commit)."""
    from capybase.series_lineage import (
        SeriesLineage, _brackets_entity,
    )

    d = {"series_id": "s1",
         "original": {"entity": "f", "path": "a.py", "span": [1, 2]},
         "current": {"entity": "f", "path": "b.py", "span": [1, 2]},
         "evidence": "provenance_verified", "schema_version": 0}
    sl = SeriesLineage.from_dict(d)
    # pre-fix: ('p','r','o',...) and schema 1
    assert sl.evidence == ("provenance_verified",)
    assert sl.schema_version == 0
    # list evidence and an explicit version ride unchanged (controls)
    sl2 = SeriesLineage.from_dict(
        {**d, "evidence": ["a", "b"], "schema_version": 2})
    assert sl2.evidence == ("a", "b") and sl2.schema_version == 2
    # absent version still defaults (control)
    assert SeriesLineage.from_dict(
        {k: v for k, v in d.items()
         if k != "schema_version"}).schema_version == 1

    # Leg B: the compound-refusal table, real declarations positive
    cases = [
        ("void operator[](int i);", "operator[]", True),
        ("void operator[]=(int val);", "operator[]", False),
        ("void operator()(int x);", "operator()", True),
        ("void operator()=(int);", "operator()", False),
        ("void operator+=(int);", "operator+", False),
        ("void operator+(int);", "operator+", True),
        ("void operator[][](int);", "operator[]", False),
    ]
    for text, ent, want in cases:
        got = _brackets_entity([text], (1, 1), ent)
        assert got is want, (text, ent, got)
