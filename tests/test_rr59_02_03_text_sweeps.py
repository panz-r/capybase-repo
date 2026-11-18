"""RR59-02 + RR59-03 — the graduation's two text sweeps (Phase B).

RR59-02: the graduation swept config defaults, eval arming, banners,
and run scripts — but the in-code docstrings/comments that NAMED the
flag-gating contract kept telling the pre-graduation story ("default
OFF") against config defaults that are True. Four seats swept (the
report's three + the asymmetry docstring, stale since daf8be05's
enable — found by this wave's own verification pass). The three
remaining "default OFF" texts in orchestrator are HONEST (they name
flags that are still False: enable_defer_model_resolve,
enable_floor_relaxed_band; and one dead-pilot history note).

RR59-03: the fossil family — October-era flag retirements that left
the literal AND/OR the stale comment. The report's roster (six
seats) was built by probes that missed the mid-condition spellings;
this campaign's complete grep found SEVENTEEN+ seats (the seven
deterministic-rung conjunctions treeabsent/rename/exptok/indblock/
parenclose/mismatchclose/tripquote, the rust/toml primitive
cluster, the retry injection, the lockfile takeover, micro-CEGIS's
`enabled = bool(True)`, the decl-mode constant, the journal payload
phantom "enabled" key, the ship-gate literal under its pilot
comment, the gate-pass `and True`, the terminal beam's `elif True:`)
— all swept: literals deleted, stale comments rewritten to the
standing behavior.

THE PIN LAW: these findings' domain is the SOURCE TEXT (a docstring
that contradicts config; a literal that documents a dead gate) — so
the pins assert the text against the config it must agree with
(RF-977's carve-out: text findings pin text, behavior findings pin
through real producers). The behavior of every swept seat is
unchanged BY CONSTRUCTION (dropped literals were tautologies; the
lone `elif True:` arm was the chain's last).
"""
import re
from pathlib import Path

from capybase.config import FeaturesConfig, FutureConfig

_SRC = Path(__file__).resolve().parents[1] / \
    "src" / "capybase" / "orchestrator.py"
_TEXT = _SRC.read_text(encoding="utf-8")


def test_rr59_02_graduated_seats_tell_the_truth():
    """Every graduated mechanism's docstring names the standing
    default (ON since the graduation, env =0 the kill switch); the
    config table agrees; the stale 'default OFF' story is gone from
    every seat whose flag graduated."""
    assert FeaturesConfig().takeover_union_bar is True
    assert FeaturesConfig().churn_evidence_flip is True
    assert FeaturesConfig().hatch_side_share_bar is True
    assert FutureConfig().enable_true_side_asymmetry_takeover is True
    for helper in ("_takeover_union_bar_flag", "_churn_evidence_flip"):
        m = re.search(
            r'def ' + helper + r'.*?"""(.*?)"""', _TEXT, re.S)
        assert m, helper
        assert "default ON since the" in m.group(1), helper
        assert "default OFF" not in m.group(1), helper
    # the hatch bar + the asymmetry docstring: truthful, not pre-story
    assert "hatch_side_share_bar" in _TEXT
    assert "default ON; env =0 the kill switch" in _TEXT
    assert "Acting since daf8be05" in _TEXT
    # the honest survivors name flags that are STILL False
    assert FutureConfig().enable_defer_model_resolve is False
    assert FutureConfig().enable_floor_relaxed_band is False


def test_rr59_03_the_fossil_family_is_gone():
    """No retired-gate literal survives anywhere in the orchestrator:
    no `and True` conjunction term, no `elif True:` fallthrough, no
    `bool(True)` mode constant, no `_ship_gate_enabled` stand-in.
    The family's complete grep is the pin (the report's roster of six
    grew to seventeen-plus under the full sweep — this pin keeps it
    at zero)."""
    assert not re.search(r"\band True\b", _TEXT)
    assert not re.search(r"\belif True\b", _TEXT)
    assert "bool(True)" not in _TEXT
    assert "_ship_gate_enabled" not in _TEXT
    assert "_decl_mode" not in _TEXT
    # the rust/toml primitive cluster reads as plain language gates
    assert 'if lang == "rust" and True:' not in _TEXT
    assert 'if lang == "toml" and True:' not in _TEXT


def test_rr59_03_the_journal_reports_no_phantom_flag():
    """The class_member_split candidate event carries no phantom
    'enabled' key — the mechanism's existence IS the enablement; an
    always-true flag field in the journal is the fossil family's
    payload spelling."""
    body = _TEXT.split("def _journal_class_member_candidate")[1].split(
        "def _resolution_iteration_cap")[0]
    assert '"class_member_split_candidate"' in body
    assert "{**cand}," in body
    assert '"enabled"' not in body
