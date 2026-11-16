"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 8: THE BYTE-FIDELITY
CAMPAIGN, tail (RR57-35/49/90).

- RR57-35: text_value_resolution substitutes the differing span
  IN PLACE — unchanged lines ship byte-verbatim (their \\r, tabs,
  alignment runs preserved; the old re-wrap rebuilt every line from
  split() tokens: CRLF flipped and whitespace collapsed on unchanged
  lines too).
- RR57-49: docs_union re-attaches the trailing terminator on EITHER
  side's ending — the RR22-06 law ported to the sibling (current
  == "" with replayed carrying a newline shipped the changelog with
  its terminator silently dropped).
- RR57-90: the causal-repair loop reads bytes + surrogateescape (no
  universal-newline stripping, no U+FFFD) and ships the re-encode —
  a successful CRLF repair no longer rewrites the whole file to LF.
"""

from __future__ import annotations


def test_rr57_35_in_place_span_substitution():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.structural_resolver import _try_text_value_resolution

    def _unit(b, c, r):
        s = lambda label, t: ConflictSide(label=label, text=t)
        return ConflictUnit(
            session_id="s", step_index=1, path="N.md", unit_id="N.md:1:0",
            language="markdown", base=s("BASE", b),
            current=s("CURRENT_UPSTREAM_SIDE", c),
            replayed=s("REPLAYED_COMMIT_SIDE", r),
            original_worktree_text="", marker_span=(0, 1),
            structural_metadata={}, refined_sides=None)

    base = "released 2024-01-01  on  time\r\n"
    cur = "released 2024-01-02  on  time\r\n"
    rep = "released 2024-01-03  on  time\r\n"
    out = _try_text_value_resolution(_unit(base, cur, rep))
    # byte-identical-but-for-the-token: CRLF kept, the double spaces
    # kept, ONLY the date token replaced
    assert out == "released 2024-01-03  on  time\r\n"


def test_rr57_49_docs_union_either_side_terminator():
    from capybase.docs_union import propose_docs_union
    base = "# Changelog\n- v1\n"
    cur = "# Changelog\n- v1\n- cur entry"     # NO trailing NL
    rep = "# Changelog\n- v1\n- rep entry\n"  # carries one
    res = propose_docs_union("CHANGELOG.md", base, cur, rep)
    assert res.text is not None, res.reason
    assert res.text.endswith("\n")  # EITHER side's ending wins


def test_rr57_90_the_causal_read_site():
    """The source grain (the loop's read + ship): bytes +
    surrogateescape, no read_text newline translation."""
    from pathlib import Path
    src = Path("src/capybase/orchestrator.py").read_text()
    i = src.index("cand_texts[pth] = (self.git.repo / pth).read_bytes(")
    region = src[i:i + 400]
    assert 'decode("utf-8", "surrogateescape")' in region
    j = src.index('a.new_text.encode(', i)
    assert "surrogateescape" in src[j:j + 120]
