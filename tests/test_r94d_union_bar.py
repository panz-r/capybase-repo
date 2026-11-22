"""TRIAL-R94-d — the union bar rides the wsr landing (php-0199's
class).

THE CLASS: php-0199 shipped a whole-side stage swap (the wsr/
true_side_stage landing, replayed side) at conflict_union_presence
0.5 with an EMPTY reason — while 0154's identical outcome shape on
the F1 takeover path (0.43) was flagged "takeover union bar ... for
review". The bar existed on three landings (portfolio_land_pick, the
f1 takeover, the side-collapse accept arm) and not on the fourth
file-level one-sided landing.
THE FIX: the wsr landing calls _takeover_union_bar_flag with the
side parsed from its candidate id (<path>:true_side_stage:<side>),
before _write_and_stage — the same contract as the F1 takeover site
beside it.
REGISTERED NOT BUILT (the user's call): the bar's BOUNDARY —
`share >= 0.5` returns silently, so 0199's EXACTLY-0.5 take would
still not flag under the widened path; moving the boundary to <=
is a verdict-policy change (boundary takes elsewhere would flip
PASS->ESCALATE).
Also corrected here (the forensics' own retraction): the portfolio
reason string "current_only" was NOT a mislabel — it described the
UNIT-level candidate the portfolio accepted; the step-level wsr
landing (replayed stage swap) superseded it. Two decisions, two
levels, both labeled correctly.
"""

from pathlib import Path

import capybase.orchestrator as orch_mod


ORIGINAL = """keep
<<<<<<< HEAD
alpha1
alpha2
=======
beta1
beta2
beta3
beta4
>>>>>>> feat
tail
"""


class _Feats:
    takeover_union_bar = True


class _Config:
    features = _Feats()


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, *a, **kw):
        self.events.append(a)


class _Orch:
    config = _Config()
    journal = _Journal()
    step = 1


class _Result:
    def __init__(self):
        self.escalated = False
        self.reason = ""


def _side_only_buffer(side_lines):
    return "keep\n" + "\n".join(side_lines) + "\ntail\n"


def test_flag_fires_on_low_union_side_take():
    """0199's shape at the helper contract: a buffer keeping only the
    smaller side's region content (< 0.5 of the union) flags the step
    with the review reason."""
    r = _Result()
    orch_mod._takeover_union_bar_flag(
        _Orch(), "Zend/zend.h", "replayed", ORIGINAL,
        _side_only_buffer(["alpha1", "alpha2"]), r)
    assert r.escalated is True
    assert "takeover union bar" in r.reason
    assert "replayed" in r.reason


def test_flag_silent_at_or_above_the_bar():
    """The boundary law as it stands (registered: the exact-0.5
    question is the user's): >= 0.5 does not flag."""
    r = _Result()
    orch_mod._takeover_union_bar_flag(
        _Orch(), "p", "replayed", ORIGINAL,
        _side_only_buffer(["beta1", "beta2", "beta3", "beta4"]), r)
    assert r.escalated is False and r.reason == ""


def test_wsr_landing_carries_the_bar():
    """The structural pin (RR40-06's source-window precedent): the
    wsr landing's window — from `_str_res is not None` to
    `_write_and_stage` — must contain the union-bar call with the
    side parsed from the candidate id."""
    src = Path(orch_mod.__file__).read_text(errors="replace")
    anchor = src.index("_str_res is not None")
    window = src[anchor:anchor + 1600]
    end = window.index("_write_and_stage")
    landing = window[:end]
    assert "_takeover_union_bar_flag(" in landing
    assert 'rsplit(":", 1)[-1]' in landing


def test_side_extraction_from_candidate_id():
    """The wsr candidate's id is <path>:true_side_stage:<side> — the
    landing's parse yields the side name."""
    cid = "Zend/zend.h:true_side_stage:replayed"
    assert cid.rsplit(":", 1)[-1] == "replayed"
    assert "src/a/b.cpp:true_side_stage:current".rsplit(
        ":", 1)[-1] == "current"
