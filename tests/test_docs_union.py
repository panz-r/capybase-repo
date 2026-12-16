"""Docs-union (S27-08): changelog-shaped conflicts resolve to the ordered
union. Oracle policy: 48/51 corpus cases are the union; offline the
mechanism fires 36/36 at sim >= 0.998 (the 15 declines are all
removal-carrying release cuts — correct declines).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from capybase.docs_union import (  # noqa: E402
    propose_docs_union, is_changelog_path,
)


BASE = """What's New
=========

- Fixed the parser crash. (issue 1)
- Sped up the reader. (issue 2)
"""


def _cur():
    return BASE + "- Added the writer option. (issue 3)\n"


def _rep():
    return BASE + "- Added the reader option. (issue 4)\n"


def _oracle():
    return BASE + "- Added the writer option. (issue 3)\n- Added the reader option. (issue 4)\n"


def test_fires_on_changelog_path_and_unions():
    r = propose_docs_union("doc/whats_new/v0.20.rst", BASE, _cur(), _rep())
    assert r.resolved, r.reason
    assert "issue 3" in r.text and "issue 4" in r.text
    # both base entries survive
    assert "issue 1" in r.text and "issue 2" in r.text
    # the union IS the corpus oracle shape (current canonical + appended)
    assert "issue 3)" in r.text.split("issue 2")[1].split("issue 4")[0]


def test_path_gate():
    assert is_changelog_path("docs/whats_new/v1.rst")
    assert is_changelog_path("CHANGELOG.md")
    assert is_changelog_path("src/news.txt")
    assert not is_changelog_path("src/main.rs")
    assert not is_changelog_path("docs/tutorial.rst")  # docs ext, wrong name
    assert not is_changelog_path("src/changelog.py")   # right name, wrong ext


def test_content_gate_random_rst_declines():
    prose = "A Tutorial\n==========\n\nSome prose without entries.\n"
    r = propose_docs_union("doc/whats_new.rst", prose,
                           prose + "More prose A\n", prose + "More prose B\n")
    # headings but no entry-list -> decline (not an append-only log)
    assert not r.resolved


def test_removal_carrying_sides_decline():
    cur = BASE.replace("- Fixed the parser crash. (issue 1)\n", "") \
        + "- Added the writer option. (issue 3)\n"
    r = propose_docs_union("CHANGELOG.md", BASE, cur, _rep())
    assert not r.resolved
    assert "removes existing entries" in r.reason


def test_one_sided_additions_decline():
    r = propose_docs_union("CHANGELOG.md", BASE, BASE, _rep())
    assert not r.resolved
    assert "one-sided" in r.reason


def test_duplicate_entries_skipped():
    both = BASE + "- Added the same entry. (issue 9)\n"
    r = propose_docs_union("CHANGELOG.md", BASE, both, both)
    assert r.resolved
    assert r.text.count("issue 9") == 1


def test_path_gate_extensionless_changelog():
    # libuv style: bare "ChangeLog" / "NEWS" with no extension (S27-30:
    # the gate required .rst/.md/.txt and declined libuv's ChangeLog; the
    # LLM then emptied on it).
    from capybase.docs_union import is_changelog_path
    assert is_changelog_path("ChangeLog")
    assert is_changelog_path("CHANGELOG")
    assert is_changelog_path("NEWS")
    assert is_changelog_path("doc/whats_new/v0.20.rst")
    assert not is_changelog_path("src/main.rs")
    assert not is_changelog_path("changelog_parser.py")  # word + extension


def test_rr11_49_runs_ride_blanks_and_structure():
    """RR11-49 (fails pre-fix): per-line placement dropped every blank
    separator (the last bullet jammed against the next heading —
    invalid RST), skipped structural lines whose normalized text
    matched an existing line (an RST underline, a ### Fixed subheading,
    a closing fence), and misanchored entries into the WRONG section
    when a subheading normalized equal under two sections. Additions
    place as CONTIGUOUS RUNS (blanks and structure ride whole); an
    anchor ambiguous in the replayed file is skipped in the walk and
    transparent in the extension; lines already in the output (the
    shared section heading) ride out of the block."""
    from capybase.docs_union import propose_docs_union
    base = "# Changelog\n\n## [1.0] - old\n- first entry\n"
    cur = ("# Changelog\n\n## [1.1] - new\n- cur adds this\n\n"
           "## [1.0] - old\n- first entry\n")
    rep = ("# Changelog\n\n## [1.1] - new\n- rep adds that\n\n"
           "## [1.0] - old\n- first entry\n")
    out = propose_docs_union("CHANGELOG.md", base, cur, rep).text
    # the replayed entry sits in the SAME section, blank-separated from
    # the next heading (pre-fix: jammed, and per-line)
    assert "- rep adds that" in out
    assert "\n- rep adds that\n\n## [1.0]" in out.replace("\n\n\n", "\n\n")
    assert out.count("## [1.1]") == 1     # one section, not two headings
    # the misanchor victim: the subheading exists under BOTH sections
    base2 = "# Changelog\n\n## [1.0] - old\n### Fixed\n- first fix\n"
    cur2 = ("# Changelog\n\n## [1.1] - new\n### Fixed\n- cur fix\n\n"
            "## [1.0] - old\n### Fixed\n- first fix\n")
    rep2 = ("# Changelog\n\n## [1.1] - new\n### Fixed\n- rep fix\n\n"
            "## [1.0] - old\n### Fixed\n- first fix\n")
    out2 = propose_docs_union("CHANGELOG.md", base2, cur2, rep2).text
    assert out2.index("- cur fix") < out2.index("- rep fix") < \
        out2.index("## [1.0]"), out2   # inside 1.1, before 1.0


def test_rr13_17_blank_separated_additions_ride_once():
    """RR13-17 (fails pre-fix): added_idx skips blank lines, so each
    blank split the additions into separate runs — and BOTH neighbors'
    widening claimed the SAME blank: every separator spliced TWICE
    (A\\n\\n\\nB), and the block-leading blank doubled the separator at
    the join point. Runs absorb their interleaved blanks at build
    time; the leading-blank trim is place-aware (against the splice
    point, not the array end)."""
    from capybase.docs_union import propose_docs_union as P
    base = "# Log\n\n## [1.0]\n- seed\n"
    cur = "# Log\n\n## [1.1]\n- cur entry\n\n## [1.0]\n- seed\n"
    rep = "# Log\n\n## [1.1]\n- add A\n\n- add B\n\n## [1.0]\n- seed\n"
    out = P("CHANGELOG.md", base, cur, rep).text
    assert out == ("# Log\n\n## [1.1]\n- cur entry\n\n- add A\n\n"
                   "- add B\n\n## [1.0]\n- seed\n")
    assert "\n\n\n" not in out


def test_rr14_19_reused_release_entries_ride_the_new_section():
    """RR14-19 (fails pre-fix): two mechanisms dropped a release note
    re-using a phrase from HISTORY — (1) the block filter compared
    against out_norm (the ENTIRE historical changelog in current), so
    an entry matching a years-old line was stripped from the new
    section; (2) deeper: added_idx excludes base-identical lines, so
    the reused entry never entered any run at all. The filter dedups
    against CURRENT'S ADDITIONS only (the both-sides law — the
    blueprint's structural-line clause was REJECTED: it duplicated
    both-sides-added headings, breaking the RR11-49 pin), and a
    base-identical ENTRY line strictly BETWEEN two additions of one
    run rides the run (rep re-used the phrase in its new list)."""
    from capybase.docs_union import propose_docs_union as P
    base = "# Log\n\n## [1.0]\n- Bug fixes and performance improvements.\n"
    cur = ("# Log\n\n## [3.4]\n- New feature.\n\n## [1.0]\n"
           "- Bug fixes and performance improvements.\n")
    rep = ("# Log\n\n## [3.4]\n- New feature.\n"
           "- Bug fixes and performance improvements.\n"
           "- Updated dependencies.\n\n## [1.0]\n"
           "- Bug fixes and performance improvements.\n")
    out = P("CHANGELOG.md", base, cur, rep).text
    new_section = out.split("## [1.0]")[0]
    assert "- Bug fixes and performance improvements." in new_section
    assert "- Updated dependencies." in new_section
    # history keeps its own copy (once in the new section, once in [1.0])
    assert out.count("- Bug fixes and performance improvements.") == 2
    # controls: the both-sides-added heading stays deduplicated
    assert out.count("## [3.4]") == 1


def test_rr16_22_section_boundary_stops_the_extension():
    """RR16-22: the anchor extension stopped only on base-member
    lines — when the NEXT section was new in both sides (not in
    base), the walk sailed through the entire historical section and
    the block appended at the file's bottom: a 2.0.0 '### Bug Fixes'
    addition spliced into 1.0.0's section under '- ancient fix'
    (probe pre-fix). The extension stops at a heading at or above the
    anchor's own level now; subheadings below it remain transparent
    (the RR11-49 furniture law). LEG 1 (the double-claimed blank) was
    ALREADY FIXED by RR13-17 — its pin documents the exact disease."""
    from capybase.docs_union import propose_docs_union as P

    base = "# Changelog\n\n## 2.0.0\n### Bug Fixes\n"
    cur = ("# Changelog\n\n## 2.0.0\n### Bug Fixes\n- cur fix\n\n"
           "## 1.0.0\n### Bug Fixes\n- ancient fix\n")
    rep = ("# Changelog\n\n## 2.0.0\n### Bug Fixes\n- new fix\n\n"
           "## 1.0.0\n### Bug Fixes\n- ancient fix\n")
    out = P("CHANGELOG.md", base, cur, rep).text
    assert out.index("- new fix") < out.index("## 1.0.0")
    assert out.index("- cur fix") < out.index("- new fix")
    # and the historical section is untouched
    assert out.index("- ancient fix") > out.index("## 1.0.0")


def test_rr18_48_section_identity_and_rst_boundaries():
    """RR18-48 (fails pre-fix on both legs). LEG 1: the anchor is
    unique in rep but cur REUSED the phrase in its new release —
    out_norm.index(section) bound the FIRST repeated subheading and
    the 2.0.0 backport spliced into 2.1.0 (probe pre-fix
    verbatim). LEG 2: RST underline headings are invisible to
    _MD_HEADING — the extension walk sailed past every section
    boundary and appended the block at the file's bottom."""
    from capybase.docs_union import propose_docs_union as P

    # LEG 1 — the phrase-reuse misbinding (markdown)
    base = ("# Changelog\n\n## 2.1.0\n### Bug Fixes\n- top fix\n\n"
            "## 2.0.0\n### Bug Fixes\n- shared old entry\n\n"
            "## 1.0.0\n- ancient\n")
    cur = ("# Changelog\n\n## 2.1.0\n### Bug Fixes\n- top fix\n"
           "- shared old entry\n- cur fix\n\n"
           "## 2.0.0\n### Bug Fixes\n- shared old entry\n\n"
           "## 1.0.0\n- ancient\n")
    rep = ("# Changelog\n\n## 2.1.0\n### Bug Fixes\n- top fix\n\n"
           "## 2.0.0\n### Bug Fixes\n- shared old entry\n"
           "- backport fix\n\n## 1.0.0\n- ancient\n")
    out = P("CHANGELOG.md", base, cur, rep).text
    assert out.index("- backport fix") > out.index("## 2.0.0"), out
    assert out.index("- backport fix") < out.index("## 1.0.0")

    # LEG 2 — the RST boundary walk (the report's own victim shape)
    base2 = "Changelog\n=========\n\n2.0.0\n-----\n- shared entry\n"
    cur2 = ("Changelog\n=========\n\n2.0.0\n-----\n- shared entry\n"
            "- cur fix\n\n1.9.0\n-----\n- historical cur\n")
    rep2 = ("Changelog\n=========\n\n2.0.0\n-----\n- shared entry\n"
            "- rep fix\n\n1.9.0\n-----\n- historical cur\n")
    out2 = P("CHANGELOG.rst", base2, cur2, rep2).text
    assert out2.index("- rep fix") < out2.index("1.9.0"), out2
    # the splice never splits an RST heading from its underline
    lines2 = out2.splitlines()
    u = lines2.index("1.9.0")
    assert lines2[u + 1].strip() and set(lines2[u + 1]) <= {"-"}


def test_rr20_45_rst_subheadings_are_transparent():
    """RR20-45 (fails pre-fix: ANY RST heading broke the walk — with
    the anchor above the subheadings, the replayed side's new
    SUBSECTION spliced before the current side's new subsection
    instead of after it; the RR11-49 transparency law never spoke
    RST): with an RST-underlined anchor, the adornment hierarchy
    decides — DEEPER headings walk through, at-or-above breaks."""
    from capybase.docs_union import propose_docs_union as P

    head = "Changelog\n=========\n\n2.0.0\n-----\n* shared entry\n"
    base = head
    cur = head + "Added\n~~~~\n* cur add\n"
    rep = head + "Fixed\n~~~~\n* rep fix\n"
    out = P("CHANGELOG.rst", base, cur, rep).text
    # both new SUBSECTIONS ride, and rep's lands AFTER cur's
    # (pre-fix: the walk broke at cur's Added heading and rep's
    # Fixed subsection spliced BEFORE it)
    assert out.index("Added") < out.index("Fixed"), out
    assert out.index("* rep fix") > out.index("* cur add"), out
    # a SIBLING section (new '-----' release) still stops the walk
    base2 = head + "1.9.0\n-----\n* historical\n"
    cur2 = head + "Added\n~~~~\n* cur add\n\n1.9.0\n-----\n* historical\n"
    rep2 = head + "Fixed\n~~~~\n* rep fix\n\n1.9.0\n-----\n* historical\n"
    out2 = P("CHANGELOG.rst", base2, cur2, rep2).text
    assert out2.index("* rep fix") < out2.index("1.9.0"), out2


def test_rr23_30_a_title_anchor_binds_its_own_underline():
    """RR23-30 (fails pre-fix): the anchor is ONE normalized line,
    so the 'is the anchor itself an underline' loop can never fire
    for a TITLE anchor — and the fallback backwards scan binds the
    PRECEDING section's underline (the wrong level). A title anchor
    DEEPER than the section above it then spilled its block past
    sibling sections at its own level (probe pre-fix: the replayed
    entries landed AFTER the following sibling section, divorced
    from their section — the at-or-above stop never fired because
    the mis-bound level was shallower). The anchor's own underline
    sits at out[i2+1]: binding it gives the true level, and the
    walk starts PAST it (the anchor's adornment is furniture, not a
    boundary). The plain-text-anchor backwards scan (the ENCLOSING
    section law, RR20-45) is unchanged."""
    base = ("Overview\n========\nintro.\n\n"
            "Alpha\n-----\n\n"
            "Beta\n-----\n")
    cur = ("Overview\n========\nintro.\n\n"
           "Alpha\n-----\n* b (cur)\n\n"
           "Cur Sibling\n-----\n* n\n\n"
           "Beta\n-----\n")
    rep = ("Overview\n========\nintro.\n\n"
           "Alpha\n-----\n* c (rep)\n\n"
           "Rep Sibling\n-----\n* r\n\n"
           "Beta\n-----\n")
    res = propose_docs_union("CHANGELOG.rst", base, cur, rep)
    assert res.text is not None, res.reason
    # the replayed entry lands INSIDE Alpha's section — after cur's
    # entry, BEFORE the following sibling (pre-fix: after it)
    c = res.text.find("* c (rep)")
    s = res.text.find("Cur Sibling")
    a = res.text.find("Alpha")
    assert a < c < s                    # pre-fix: c > s (the spill)
    # the anchor's own underline stayed GLUED to its title (the
    # walk never splices between a title and its adornment)
    assert "Alpha\n-----\n" in res.text
    # the enclosing-section fallback is unchanged: a PLAIN-TEXT
    # anchor (no underline below it) still binds the section above
    base2 = ("Overview\n========\nintro.\n\nend\n")
    cur2 = ("Overview\n========\nintro.\nplain anchor line\n* b\n\nend\n")
    rep2 = ("Overview\n========\nintro.\nplain anchor line\n* c\n\nend\n")
    res2 = propose_docs_union("CHANGELOG.rst", base2, cur2, rep2)
    assert res2.text is not None, res2.reason
    assert res2.text.find("* c") < res2.text.find("end")


def test_new_rst_section_keeps_its_heading_and_underline():
    """(fails pre-fix): a replayed side's NEW section heading and its
    underline split apart. The underline of a new section is usually
    base-identical (underlines are runs of one character the base
    file already carries), and the run builder absorbs a line between
    two additions only when it is blank or a base-identical ENTRY
    line — so the underline split the heading from its entries. The
    heading's own run held no entry line and was skipped; the
    entries' run took the nearest preceding base line for an anchor
    and was spliced THERE: the proposal lost the new section entirely
    and filed its entry under the old one (or under the file's title,
    where changelogs run newest first). An RST underline rides the
    run when the line directly above it is a heading the replayed
    side added; other base-identical structural lines keep splitting
    a run (a heading both sides reused would be carried twice)."""
    from capybase.docs_union import propose_docs_union as P
    base = "Changelog\n=========\n\n2.2.0\n-----\n- base entry\n"
    cur = "Changelog\n=========\n\n2.2.0\n-----\n- base entry\n- cur entry\n"
    # newest first: the new section rides ABOVE the old one
    rep_top = ("Changelog\n=========\n\n2.3.0\n-----\n- new entry\n\n"
               "2.2.0\n-----\n- base entry\n")
    out = P("CHANGELOG.rst", base, cur, rep_top).text
    assert "2.3.0" in out, out
    assert "- new entry" in out, out
    # the entry stands UNDER its section: heading, underline, entry,
    # then the old section
    assert out.index("2.3.0") < out.index("- new entry") < \
        out.index("2.2.0"), out
    # the heading keeps its own underline (its underline is
    # base-identical to the old section's — the same run of '-')
    lines = out.splitlines()
    u = lines.index("2.3.0")
    assert lines[u + 1].strip() and set(lines[u + 1]) <= {"-"}, out
    # oldest last: the new section appended BELOW the old one
    rep_bot = ("Changelog\n=========\n\n2.2.0\n-----\n- base entry\n\n"
               "2.3.0\n-----\n- new entry\n")
    out2 = P("CHANGELOG.rst", base, cur, rep_bot).text
    assert "2.3.0" in out2, out2
    assert out2.index("2.2.0") < out2.index("2.3.0") < \
        out2.index("- new entry"), out2
    lines2 = out2.splitlines()
    u2 = lines2.index("2.3.0")
    assert lines2[u2 + 1].strip() and set(lines2[u2 + 1]) <= {"-"}, out2


def test_replayed_underline_survives_current_s_own_added_section():
    """(fails pre-fix): current added a section underlined '-----' for
    itself, so the replayed section's own '-----' normalized into what
    the block filter dedups against and dropped on current's account —
    the replayed heading shipped with no adornment while current's
    underline stood over its own section in the same text. An
    underline is a run of one punctuation character every section of
    the same level shares and cannot stand for a section, so it is
    never dropped on current's account; the heading dedups as before
    (one section, not two)."""
    from capybase.docs_union import propose_docs_union as P
    # base is a title alone; each side adds a whole new section
    base = "Changelog\n=========\n"
    cur = "Changelog\n=========\n\n2.2.10\n-----\n- cur new entry\n"
    rep = "Changelog\n=========\n\n2.3.0\n-----\n- rep new entry\n"
    res = P("CHANGELOG.rst", base, cur, rep)
    assert res.text is not None, res.reason
    lines = res.text.splitlines()
    u = lines.index("2.3.0")
    assert lines[u + 1].strip() and set(lines[u + 1]) <= {"-"}, res.text
    # the same shape over a base that carries older '-----' sections,
    # both sides adding a section underlined '------'
    base2 = "Changelog\n=========\n\n2.2.0\n-----\n- base entry\n"
    cur2 = ("Changelog\n=========\n\n2.2.0\n-----\n- base entry\n\n"
            "2.2.10\n------\n- cur new entry\n")
    rep2 = ("Changelog\n=========\n\n2.2.0\n-----\n- base entry\n\n"
            "2.3.0\n------\n- rep new entry\n")
    res2 = P("CHANGELOG.rst", base2, cur2, rep2)
    assert res2.text is not None, res2.reason
    lines2 = res2.text.splitlines()
    u2 = lines2.index("2.3.0")
    assert lines2[u2 + 1].strip() and set(lines2[u2 + 1]) <= {"-"}, res2.text


def test_rr24_26_entry_counts_count_entries():
    """RR24-26 (fails pre-fix): replayed_entries was len(block) —
    the spliced block's PHYSICAL line count, headings/underlines/
    blank separators included — while current_entries counts added
    non-base ENTRY lines (len(cur_adds)): the journal logged 4
    replayed entries for 2 real bullets (probe pre-fix verbatim),
    skewing the audit telemetry's per-branch proportions. Both
    metrics now count entry lines (the entry_norms the block
    placement itself keys on). RR37-19 MOVED-LAW CARRY: the metric's
    own definition applied to the CURRENT side too — the fixture's
    cur-added heading no longer counts (2 -> 1, entry-honest)."""
    base = "# Changelog\n\n## 1.0.0\n- Initial release\n"
    current = ("# Changelog\n\n## 1.1.0\n- Fix bug A\n\n"
               "## 1.0.0\n- Initial release\n")
    replayed = ("# Changelog\n\n## 1.1.0\n- Add feat B\n\n"
                "- Add feat C\n\n## 1.0.0\n- Initial release\n")
    res = propose_docs_union("CHANGELOG.md", base, current, replayed)
    assert res.text is not None
    assert res.current_entries == 1   # the heading is not an entry
    assert res.replayed_entries == 2     # pre-fix: 4
    # the merged text itself rides unchanged (both bullets present)
    assert "- Add feat B" in res.text and "- Add feat C" in res.text
    assert "- Fix bug A" in res.text


def test_an_entry_under_a_section_both_sides_added_lands_under_it():
    """Both sides added the same section, each with an entry of its own.
    The run builder's underline clause admitted an underline only under
    a heading the REPLAYED side alone added, so the shared heading's
    underline split the heading from its entries; the heading's run
    held no entry and was skipped, the entries' run took the base line
    above the section for an anchor, and the replayed entry was filed
    under the PREVIOUS section. The block filter beside it already let
    every underline ride. One heading test serves both seats: the
    underline rides the run, and in the block it rides only with a
    heading that rides — a shared heading drops, its underline with
    it, and its entries anchor on the heading the output carries."""
    from capybase.docs_union import propose_docs_union as P
    base = "Changelog\n=========\n\n2.2.0\n-----\n- base entry\n"
    cur = base + "\n2.3.0\n-----\n- cur new entry\n"
    rep = base + "\n2.3.0\n-----\n- rep new entry\n"
    out = P("CHANGELOG.rst", base, cur, rep).text
    lines = out.splitlines()
    assert lines.count("2.3.0") == 1, out
    assert lines.count("-----") == 2, out          # no underline alone
    h = lines.index("2.3.0")
    assert lines.index("2.2.0") < h, out
    assert h < lines.index("- cur new entry"), out
    assert h < lines.index("- rep new entry"), out
    # the markdown form: the shared heading is a '#' line
    base_m = "# Changelog\n\n## 2.2.0\n- base entry\n"
    cur_m = base_m + "\n## 2.3.0\n- cur new entry\n"
    rep_m = base_m + "\n## 2.3.0\n- rep new entry\n"
    out_m = P("CHANGELOG.md", base_m, cur_m, rep_m).text
    lm = out_m.splitlines()
    assert lm.count("## 2.3.0") == 1, out_m
    hm = lm.index("## 2.3.0")
    assert lm.index("## 2.2.0") < hm, out_m
    assert hm < lm.index("- cur new entry"), out_m
    assert hm < lm.index("- rep new entry"), out_m
