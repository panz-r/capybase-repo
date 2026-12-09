"""RR58-03 — the truncation band CENTERS ON THE CONFLICT (RR57-66's
WEAK-REPAIR, cured).

The disease: `_band` = ``plines[:_h] + plines[-_t:]`` kept the
window's far EDGES and dropped the conflict-centered middle — the
collapsed marker plus the nearest flanks — inverting the seat's own
"truncate to the lines nearest the conflict" law and docstring
(tier-probed: a 43-line window forced to 6/43 kept consume_pre_0..2 +
consume_post_17..19; the marker and the nearest flanks gone).

The fix: `_conflict_centered_band` anchors on the first
marker-prefixed line (falling back to the window's center — the
window is built symmetric around the conflict) and keeps ``k`` lines
around it, with directional trim notes. Parent-RED: the old slice
shape (edges kept, marker dropped).
"""
from capybase.resolution_engine import _conflict_centered_band


# the report's probe shape: a symmetric window around a collapsed
# conflict, consume_pre_* above and consume_post_* below
WINDOW = (
    [f"consume_pre_{i}();" for i in range(20)]
    + ["<<< CONFLICT (collapsed) >>>"]
    + [f"consume_post_{i}();" for i in range(20)]
)                                   # 41 lines, conflict at index 20


def test_rr58_03_the_band_keeps_the_marker_and_nearest_flanks():
    """6/41: the kept lines center on the conflict — the marker and
    the nearest pre/post lines survive; the far edges do NOT."""
    band = _conflict_centered_band(WINDOW, 6)
    lines = band.split("\n")
    assert "<<< CONFLICT (collapsed) >>>" in lines
    assert "consume_pre_19();" in lines      # the nearest flank above
    assert "consume_post_0();" in lines      # the nearest flank below
    assert "consume_pre_0();" not in lines   # the far edge above — gone
    assert "consume_post_19();" not in lines # the far edge below — gone
    assert "... (context above trimmed)" in lines
    assert "... (context below trimmed)" in lines


def test_rr58_03_no_trimming_when_the_band_fits():
    """k >= len: the window rides whole, no trim notes minted."""
    band = _conflict_centered_band(WINDOW, len(WINDOW))
    assert band == "\n".join(WINDOW)


def test_rr58_03_no_marker_anchors_on_the_center():
    """A window whose marker did not survive anchors on the center —
    still the lines nearest the conflict, never the far edges."""
    plain = [f"line_{i}();" for i in range(40)]   # center = line_19/20
    band = _conflict_centered_band(plain, 4)
    lines = band.split("\n")
    assert "line_19();" in lines or "line_20();" in lines
    assert "line_0();" not in lines and "line_39();" not in lines


# an 8-'=' underline above the real opener: content (an RST/Markdown
# title underline), not a conflict marker — git writes EXACTLY 7
UNDERLINE_WINDOW = (
    [f"consume_pre_{i}();" for i in range(30)]
    + ["========"]
    + [f"between_{i}();" for i in range(5)]
    + ["<<<<<<< HEAD"]
    + [f"consume_post_{i}();" for i in range(4)]
)   # 41 lines; underline at index 30, the real opener at index 36


def test_the_band_anchors_past_an_underline():
    """The band's marker test is the canonical one: an 8-'=' underline
    is content, so the band anchors on the real opener below it. The
    hand-rolled prefix tuple read the underline as the anchor and
    centred the band on it — cutting the conflict out of the window."""
    band = _conflict_centered_band(UNDERLINE_WINDOW, 6)
    lines = band.split("\n")
    assert "<<<<<<< HEAD" in lines
    assert "========" not in lines
