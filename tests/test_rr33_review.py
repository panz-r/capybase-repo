"""Round-33 REVIEW PASS pins (the audit of the nine RR33 commits):
R33RP-1 (RR33-21's skipped second half — current_entries still the
file-global set), R33RP-2 (import_union's applied edits are
LF-terminated on CRLF files + the insert leg's EOF fusion), R33RP-3
(the keyed_item/manifest EOF separators hardcode LF). R33RP-4 (the
stale 'none' mechanism docstrings) is doc-only, no pin (RR33-36's
precedent)."""

from __future__ import annotations

from capybase.import_union import propose_import_union
from capybase.list_union import propose_list_union
from capybase.manifest_union import propose_manifest_union

from tests.test_import_union import _ob


def test_r33rp_1_current_entries_counts_per_section():
    """R33RP-1 (fails pre-fix): RR33-21's own finding text named the
    journal's current_entries=len(cur_set) undercount as the second
    half — the dedup scope was fixed, the count was not. A name
    legitimately under two sections is CARRIED twice by the merge
    (RR33-21) while the journal said once."""
    base = "Maintainers\n\n- Alice\n\nContributors\n\n- Bob\n"
    cur = "Maintainers\n\n- Alice\n\nContributors\n\n- Alice\n"
    rep = "Maintainers\n\n- Alice\n\nContributors\n\n- Alice\n- Carol\n"
    r = propose_list_union("AUTHORS", base, cur, rep)
    assert r.text.count("- Alice") == 2      # RR33-21's own law
    # the journal count names what the merge carries from current
    # (pre-fix: 3 — the file-global distinct set)
    assert r.current_entries == 4
    # control (green both sides): a WITHIN-section duplicate still
    # dedups in the merge and counts once
    cur2 = "Maintainers\n\n- Alice\n- Alice\n"
    rep2 = "Maintainers\n\n- Alice\n- Alice\n- Carol\n"
    r2 = propose_list_union("AUTHORS", base, cur2, rep2)
    assert r2.text.count("- Alice") == 1
    assert r2.current_entries == 2


def test_r33rp_2_applied_imports_ride_the_files_own_eol():
    """R33RP-2 (fails pre-fix): RR33-17 made the primitive APPLY on
    CRLF files — and the applied edit itself then seeded a bare-LF
    line: the merge leg's replacement ending and the insert leg's
    line_text hardcoded "\\n" (the RR33-22 family law at the emit
    sites). The insert leg also fused onto an unterminated EOF
    destination ("use a;use c;") — RR16-20's class, unguarded here."""
    resolved = "mod m;\r\nuse util::{A};\r\nfn f() { A::new() }\r\n"
    r = propose_import_union(resolved, [_ob("use util::{C};")])
    assert r.status == "APPLIED", r.status
    # the rewritten group line keeps the file's CRLF (pre-fix: ";\n")
    line = next(l for l in r.text.split("\r\n") if "use util::{" in l)
    assert "C" in line and line.rstrip().endswith(";")
    assert "};\r\n" in r.text or "}; \r\n" in r.text
    # the insert leg: the inserted line is CRLF-terminated like its
    # neighbors (pre-fix: terminated by a bare "\n")
    resolved2 = "mod m;\r\nuse util::A;\r\nfn f() { A::new() }\r\n"
    r2 = propose_import_union(resolved2, [_ob("use util::C;")])
    assert r2.status == "APPLIED", r2.status
    assert "use util::C;\r\n" in r2.text
    # the EOF fusion shape: a destination without its terminator
    # gains one FIRST (pre-fix: "use util::A;use util::C;\n" glued)
    r3 = propose_import_union("mod m;\nuse util::A;", [_ob("use util::C;")])
    assert r3.status == "APPLIED", r3.status
    assert ";\nuse util::C;" in r3.text
    assert "A;use util::C;" not in r3.text


def test_an_unterminated_file_stays_unterminated_after_the_insert():
    """The codec's insert leg re-derives the text of the helper it calls
    and discards the helper's own. On a destination that is the file's
    last line without a terminator, the leg added the file's ending
    twice, before the new line and after it: the second one ended the
    file. Both legs now give the same bytes, LF and CRLF."""
    for eol in ("\n", "\r\n"):
        r = propose_import_union(f"mod m;{eol}use util::A;",
                                 [_ob("use util::C;")])
        assert r.status == "APPLIED", r.status
        assert r.text == f"mod m;{eol}use util::A;{eol}use util::C;"


def test_r33rp_3_eof_separators_ride_the_files_own_eol():
    """R33RP-3 (fails pre-fix): the RR33-19/RR33-22 guards prepend a
    hardcoded "\\n" — inside a CRLF file whose final line lacks its
    terminator, the anchor line gains a bare LF (mixed endings; the
    very RR33-22 law those fixes state, unfinished at the leading
    separator)."""
    from capybase.keyed_item_union import propose_keyed_item_union
    resolved = "fn a() {}\r\nfn z() {}"        # CRLF, unterminated EOF
    other = "fn a() {}\r\nfn b() {\r\n    // work\r\n}\r\nfn z() {}"
    r = propose_keyed_item_union(
        resolved, [_ob("fn b() {")], other_side_text=other)
    assert r.status == "APPLIED", r.status
    assert "fn z() {}\r\nfn b() {" in r.text   # pre-fix: "}\nfn b() {"
    # the manifest transplant's gained terminator is the file's own
    # eol too (pre-fix: 'serde = "1.0"\ntracing…' — bare LF anchor).
    # The anchor is the missing item's PRECEDING other-side line —
    # serde — which is the candidate's unterminated last line here.
    r2 = propose_manifest_union(
        'tokio = "1.0"\r\nserde = "1.0"',
        [_ob('tracing = "0.1"')],
        other_side_text='tokio = "1.0"\r\nserde = "1.0"\r\n'
                        'tracing = "0.1"\r\n')
    assert r2.status == "APPLIED", r2.status
    assert 'serde = "1.0"\r\ntracing = "0.1"\r\n' in r2.text
