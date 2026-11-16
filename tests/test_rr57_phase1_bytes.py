"""REVIEW-REPORT-45 / Round 57 — Phase 1, wave 7: THE BYTE-FIDELITY
CAMPAIGN, first half (RR57-03/29/30/31).

- RR57-03: the line-loss repair speaks the CELLS law —
  surrogateescape (round-trippable; latin-1 bytes never become U+FFFD
  written to the worktree) + split("\\n") cells (each cell keeps its
  own \\r; \\x0c/\\u2028 stay in-line); the phantom trailing cell
  carries the terminator. A CRLF buffer takes a byte-identical-but-
  for-the-insert repair, not a whole-buffer EOL flip.
- RR57-29: _true_stage_sides decodes surrogateescape with NO
  CRLF->LF normalize — the F1 churn-fallback takeover ships this
  text whole-file.
- RR57-30: the deletion-respect prune rebuilds from cells (guarded
  by the cells/lines count alignment; exotic separators fall back
  honestly).
- RR57-31: the roster — union_hunk_base keepends; the
  ResurrectedBlock text keeps its terminators; the dead None
  contract doc-fixed.
"""

from __future__ import annotations


def test_rr57_03_crlf_repair_is_byte_identical_but_for_the_insert():
    from capybase.whole_file_sides import _repair_lost_both_sides_lines
    side = b"def f():\r\n    keep = 1\r\n    return 1\r\n"
    buf = b"def f():\r\n    return 1\r\n"
    out, recs = _repair_lost_both_sides_lines(side, side, buf)
    assert out == b"def f():\r\n    keep = 1\r\n    return 1\r\n"
    assert len(recs) == 1
    # the LF twin
    out2, _ = _repair_lost_both_sides_lines(
        side.replace(b"\r\n", b"\n"), side.replace(b"\r\n", b"\n"),
        buf.replace(b"\r\n", b"\n"))
    assert out2 == b"def f():\n    keep = 1\n    return 1\n"
    # a latin-1 byte round-trips (no U+FFFD written)
    latin = b"note = 'caf\xe9'\n"
    out3, _ = _repair_lost_both_sides_lines(latin, latin, latin)
    assert b"\xe9" in out3 and b"\xef\xbf\xbd" not in out3


def test_rr57_29_stage_sides_keep_their_bytes():
    """surrogateescape + no CRLF normalize at the stage-blob read (the
    source grain — the F1 takeover ships this text whole-file)."""
    from pathlib import Path
    src = Path("src/capybase/whole_file_sides.py").read_text()
    i = src.index("def _true_stage_sides")
    region = src[i:i + 2500]
    assert 'errors="surrogateescape"' in region
    assert '.replace("\\r\\n", "\\n")' not in region


def test_rr57_31_union_hunk_base_keeps_terminators():
    from capybase.counterfactual import union_hunk_base
    base = "a = 1\r\nb = 2\r\nc = 3\r\n"
    cur = "a = 1\r\nb = 2\r\nNEW = 9\r\nc = 3\r\n"
    rep = "a = 1\r\nb = 2\r\nc = 3\r\n"
    got = union_hunk_base(base, cur, rep, None)
    assert "\r\n" in got  # the recovered hunk base keeps CRLF anchors


def test_rr57_31_resurrected_block_keeps_terminators():
    from capybase.merge_intent import detect_resurrection
    dead = "\r\n".join(f"dead_{i} = {i}" for i in range(6)) + "\r\n"
    base = "keep_a\r\n" + dead + "keep_b\r\n"
    ours = "keep_a\r\nkeep_b\r\n"          # ours deleted the block
    result = base                           # the merge resurrected it
    blocks = detect_resurrection(base, ours, result)
    assert blocks
    assert blocks[0].text.endswith("\r\n")
