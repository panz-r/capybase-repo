"""Round 43 REVIEW-REPORT-31 pins — phase 3 (P0c: RR43-42/43/RF-901,
RR43-44/RF-902 — the seed-routing batch). Each pin is RED at HEAD
(commit after P0b) stash-verified and green after."""

from __future__ import annotations


# ---------------------------------------------------------------------------
# RR43-42 (RF-901) — the mixed proximal ride carries only proximal texts
# ---------------------------------------------------------------------------

def test_rr43_42_mixed_ride_strips_the_sibling_text():
    """The ownership guard was SITE-level for splits but FAILURE-level
    for rides: a consolidated failure packing a proximal site
    (src/a.rs:14:5) and a sibling-owned deep site (src/b.rs:50:5 under
    other_ranges=[(40,60)]) rode the seed WHOLE — the model received
    feedback referencing content its composed buffer never contained
    (the duckdb-0002 mis-seed shape the S30-195 routing exists to
    prevent). The ride now synthesizes a proximal-only sub-failure,
    exactly as the split branch strips its out-of-region riders."""
    from capybase.cross_unit import _repair_seed_subset

    class _F:
        message = "2 new error(s): a; b"
        detail = {"new_errors": [
            "src/a.rs:14:5: error: 'result' was not declared",
            "src/b.rs:50:5: error: use of undeclared identifier 'zz'",
        ]}

    seed, st = _repair_seed_subset(
        [_F()], (19, 19), other_ranges=[(40, 60)])
    assert st == {"split": 0, "dropped": 0, "proximal": 1}
    assert len(seed) == 1
    nes = seed[0].detail.get("new_errors")
    assert nes == ["src/a.rs:14:5: error: 'result' was not declared"], (
        "the sibling-owned site's text must not ride the seed")
    assert "undeclared identifier 'zz'" not in seed[0].message
    assert "proximal error(s)" in seed[0].message


def test_rr43_42_all_proximal_ride_stays_whole():
    """The control: a failure whose EVERY site is proximal (0099's own
    shape) rides WHOLE — no synthesis, the object verbatim."""
    from capybase.cross_unit import _repair_seed_subset

    class _F:
        message = "x.cpp:22:17: error: 'result' was not declared"
        detail = {"line": 22}

    seed, st = _repair_seed_subset([_F()], (19, 19))
    assert st == {"split": 0, "dropped": 0, "proximal": 1}
    assert len(seed) == 1
    assert seed[0].message == _F.message  # the object itself, unsynthesized


def test_rr43_42_far_foreign_site_alone_drops_the_ride():
    """A failure with one proximal site and one FAR site (out of
    tolerance, owned by nobody) still rides proximal-only — the far
    text is not this unit's to show the model either."""
    from capybase.cross_unit import _repair_seed_subset

    class _F:
        message = "2 new error(s): a; b"
        detail = {"new_errors": [
            "src/a.rs:16:1: error: expected ';'",
            "src/z.rs:900:1: error: something entirely elsewhere",
        ]}

    seed, st = _repair_seed_subset([_F()], (19, 19))
    assert st["proximal"] == 1
    nes = seed[0].detail["new_errors"]
    assert nes == ["src/a.rs:16:1: error: expected ';'"]
    assert "elsewhere" not in seed[0].message


# ---------------------------------------------------------------------------
# RR43-43 (RF-901) — the pure-proximal shape journals nothing
# ---------------------------------------------------------------------------

def test_rr43_43_pure_proximal_drive_emits_the_subset_journal():
    """The emit gate `split or dropped` skipped the fix's OWN target
    class — 0099's pure-proximal stats ({split: 0, dropped: 0,
    proximal: 1}) journaled nothing, against the subset's charter
    ("journaled as proximal so downstream censuses can split exact
    from tolerant"). The gate now includes proximal."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._whole_file_repair)
    i = src.index('"repair_seed_subset"')
    gate = src[:i]
    j = gate.rindex("if (")
    cond = gate[j:i]
    assert '_seed_stats["proximal"]' in cond, (
        "the pure-proximal shape must trip the journal gate")
    # and the emitted payload still carries the stats wholesale
    assert "**_seed_stats" in src[i:i + 400]


# ---------------------------------------------------------------------------
# RR43-44 (RF-902) — the entry-truth flag fires with zero model calls
# ---------------------------------------------------------------------------

def test_rr43_44_enter_decline_leaves_the_coherence_slot_available():
    """The flag set on ENTERING the model leg — before the
    repair_seed_declined and repair_draw_declined returns, both of
    which bill ZERO model calls. Both budget readers consumed the lie:
    the coherence reopen's `getattr(self, "_phase2_model_used",
    False) or ...` suppressed its round-2 model slot, and the tiered
    loop's break ended the repair one round early — escalation on a
    file the model never saw. The flag now sets only past BOTH decline
    gates (source order = execution order: both are straight-line
    returns above the seat)."""
    import inspect
    from capybase.orchestrator import Orchestrator
    src = inspect.getsource(Orchestrator._whole_file_repair)
    entry = src.index("self._wf_model_resolved.add(path)")
    decline1 = src.index('"repair_seed_declined"')
    decline2 = src.index('"repair_draw_declined"')
    seat = src.index("self._phase2_model_used = True")
    assert entry < decline1 < decline2 < seat, (
        "the flag must set only past both decline gates")
    # the enter-decline window (entry -> first decline gate) sets
    # nothing: a zero-call decline leaves the mirror False, so the
    # coherence reopen's round-2 slot stays available
    assert "self._phase2_model_used = True" not in src[entry:decline1]
    # ...and neither does the seed-decline window between the gates
    assert "self._phase2_model_used = True" not in src[decline1:decline2]
