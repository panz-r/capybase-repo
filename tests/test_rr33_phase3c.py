"""REVIEW-REPORT-21 Round 33 — Phase 3 group C pins (the union
family): RR33-16 (docs EOL), 17 (import CRLF rematch), 18 (greedy
array body), 19 (EOF fusion), 20 (duplicate containers), 21
(per-section dedup), 22 (transplant EOL), 23 (the cert vocabulary)."""

from __future__ import annotations

from pathlib import Path

from capybase.import_union import propose_import_union
from capybase.list_union import propose_list_union
from capybase.manifest_union import propose_manifest_union

from tests.test_import_union import _ob

REPO = Path(__file__).resolve().parent.parent

_DOCS_BASE = "What's New\n=========\n\n- one. (1)\n- two. (2)\n"


def test_rr33_16_docs_union_preserves_the_files_eol():
    """RR33-16 (fails pre-fix): splitlines in, bare-LF join out — a
    CRLF changelog was rewritten CRLF→LF whole-file (docs has no
    syntax gate; the churn shipped as the merge). Either side
    speaking CRLF sets the convention (RR24-41's family law)."""
    from capybase.docs_union import propose_docs_union
    cur = (_DOCS_BASE + "- cur. (3)\n").replace("\n", "\r\n")
    rep = _DOCS_BASE + "- rep. (4)\n"
    r = propose_docs_union("CHANGELOG.md", _DOCS_BASE, cur, rep)
    assert r.resolved, r.reason
    assert "cur. (3)" in r.text and "rep. (4)" in r.text
    # every line ending is CRLF — no partial rewrite, no LF seeding
    # (pre-fix: the whole file came back LF)
    assert r.text.count("\r\n") == r.text.count("\n")


def test_rr33_17_import_union_finds_destinations_in_crlf_files():
    """RR33-17 (fails pre-fix): destinations parsed from splitlines
    (no \\r) were rematched against keepends lines with only
    rstrip('\\n') — 'use a::b;\\r' != 'use a::b;' and BOTH splice
    legs failed on any CRLF file: the Tier-A primitive returned
    NOT_APPLICABLE on Windows-authored crates."""
    resolved = "mod m;\r\nuse util::A;\r\nfn f() { A::new() }\r\n"
    r = propose_import_union(resolved, [_ob("use util::C;")])
    assert r.status == "APPLIED", r.status
    assert "use util::C;" in r.text.replace("\r\n", "\n")


def test_rr33_18_a_bracket_in_the_comment_is_not_an_array_item():
    """RR33-18 (fails pre-fix): the trailing-comment allowance used a
    GREEDY body — a ']' inside the comment was swallowed and the
    replayed addition spliced INSIDE the comment (valid TOML, cargo
    clean, the addition permanently lost under an APPLIED
    certificate). The body is quoted-aware now, closing at the
    first unquoted ']'."""
    resolved = 'members = ["a"]  # list [see docs]\n'
    r = propose_manifest_union(resolved, [_ob('members = ["b"]')])
    assert r.status == "APPLIED", r.status
    assert "# list [see docs]" in r.text          # the comment intact
    line = next(l for l in r.text.splitlines() if "members" in l)
    assert '"b"' in line.split("#")[0]            # a REAL array item


def test_rr33_19_eof_insertions_never_fuse_onto_the_last_line():
    """RR33-19 (fails pre-fix): the file-level EOF insertion had no
    leading newline — a candidate ending 'fn z() {}' (no trailing
    newline) got 'fn z() {}fn b() {' glued mid-line, certified
    APPLIED by a local_validity that is literally return True. The
    RR16-20 no-fusion guard, ported from the manifest sibling."""
    from capybase.keyed_item_union import propose_keyed_item_union
    resolved = "fn a() {}\nfn z() {}"              # no trailing \n
    other = "fn a() {}\nfn b() {\n    // work\n}\nfn z() {}"
    r = propose_keyed_item_union(resolved, [_ob("fn b() {")],
                                 other_side_text=other)
    assert r.status == "APPLIED", r.status
    assert "fn z() {}\nfn b() {" in r.text         # pre-fix: glued


def test_rr33_20_duplicate_containers_decline_not_first_match():
    """RR33-20 (fails pre-fix): both destination hunts bound the
    FIRST bare-name header — a duplicate container name (struct
    Config at top level and inside mod tests) spliced the field
    into the production struct, often still-compiling, certified
    APPLIED. Ambiguity declines; a single match keeps the splice."""
    from capybase.named_field_union import propose_named_field_union
    resolved = ("struct Config {\n    pub a: u8,\n}\n\nmod tests {\n"
                "    struct Config {\n        pub b: u8,\n    }\n}\n")
    other = ("struct Config {\n    pub a: u8,\n}\n\nmod tests {\n"
             "    struct Config {\n        pub b: u8,\n"
             "        pub extra: u16,\n    }\n}\n")
    r = propose_named_field_union(
        resolved, [_ob("        pub extra: u16,")], other_side_text=other)
    assert r.status == "NOT_APPLICABLE"      # pre-fix: APPLIED, wrong struct
    # the single-container control keeps today's splice
    r2 = propose_named_field_union(
        "struct Config {\n    pub a: u8,\n}\n",
        [_ob("    pub extra: u16,")],
        other_side_text="struct Config {\n    pub a: u8,\n"
                        "    pub extra: u16,\n}\n")
    assert r2.status == "APPLIED" and "extra" in r2.text


def test_rr33_21_the_dedup_reads_the_file_per_section():
    """RR33-21 (fails pre-fix): the seen-set dedup was file-global
    while RR22-06's own law reads the file per-section (blank lines
    are structural separators) — a name legitimately under two
    sections had its current-side second occurrence DELETED from
    the merge."""
    base = "Maintainers\n\n- Alice\n\nContributors\n\n- Bob\n"
    cur = "Maintainers\n\n- Alice\n\nContributors\n\n- Bob\n- Alice\n"
    rep = "Maintainers\n\n- Alice\n\nContributors\n\n- Bob\n- Carol\n"
    r = propose_list_union("AUTHORS", base, cur, rep)
    assert r.text.count("- Alice") == 2      # pre-fix: 1 (current's own
    # second occurrence deleted)                    content dropped)
    assert "- Carol" in r.text               # the replayed addition rides


def test_rr33_22_the_transplant_terminates_with_the_files_eol():
    """RR33-22 (fails pre-fix): the transplant fallback hardcoded
    '\\n' terminators — bare LFs seeded into CRLF manifests (mixed
    endings; RR22-18's disease at the sibling). The file's own EOL
    terminates the inserted lines."""
    r = propose_manifest_union(
        'tokio = "1.0"\r\nserde = "1.0"\r\n', [_ob('tracing = "0.1"')],
        other_side_text=(
            'tokio = "1.0"\r\ntracing = "0.1"\r\nserde = "1.0"\r\n'))
    assert r.status == "APPLIED", r.status
    # the inserted line is CRLF-terminated like its neighbors
    assert 'tracing = "0.1"\r\n' in r.text


def test_rr33_23_the_certificate_speaks_the_claim_filters_vocabulary():
    """RR33-23 (fails pre-fix): the applied certificate reported
    leaf PATHS while the orchestrator's claim filter matches
    NORMALIZED OBLIGATION LINES — the vocabularies could never be
    equal for any use line, so applied imports were never removed
    from _remaining (every later closure_declined's n_remaining
    inflated; the residual channel reported closed imports as
    outstanding). The cert's lines are the filter's own join of the
    obligation line."""
    resolved = "mod m;\nuse util::A;\nfn f() { A::new() }\n"
    r = propose_import_union(resolved, [_ob("use util::C;")])
    assert r.status == "APPLIED", r.status
    cert_lines = r.certificate["closed_obligations"]
    # the filter's expression: " ".join(ob.line.split()) ∈ cert set
    assert " ".join("use util::C;".split()) in cert_lines
    assert cert_lines == ["use util::C;"]
    # the leaf paths ride the forensic key (the wire loses nothing)
    assert r.certificate["closed_paths"] == ["util::C"]
