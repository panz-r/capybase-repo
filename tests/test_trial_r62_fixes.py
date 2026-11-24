"""TRIAL-R62 IC-ASYM-NO-LLM — the composition gap the trial's deep
pass named (guzzle-history-0047, UNVERIFIED @ markers-standing): the
source portfolio's >5x side-asymmetry guard defers rewrite-asymmetric
units to the LLM BY DESIGN (the nlohmann-0020 Frankenstein lesson),
and the oversized site proved the deferred door CLOSED (essential
8467t > the whole 8192t window). The untried evidence in the dead
end: the FILE-ERA VOTE — 0047's own journal voted current at 257:0
(the replayed side entirely era-dead), and the corpus oracle IS
current byte-for-byte. THE SEAT (_try_asym_era_take, third in the
oversized site's rescue chain after decomposed-resolve and
delete-rewrite): when the shape is the guard's own decline class AND
the file-era vote is DECISIVE (_era_vote_decisive — the same law
whole_file_sides obeys), ONE candidate is re-offered — the era-voted
side VERBATIM, no concats (the Frankenstein shapes stay forbidden) —
through the shared rescue machinery (verify + strictness gate it;
the whole-file gate remains the authority)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from tests.conftest import git

# guzzle-history-0047's unit shape, re-created as new synthetic PHP: the
# current side is ONE non-blank line — 80 bytes, the flight's exact
# count; the replayed side is generated at 441 non-blank lines (the
# flight's count; ratio 441). The take IS the 80-byte side.
CUR_0047 = (
    "    public function testRejectsStaleCookiesWhenTheJarWasClearedMid"
    "Flight(): void")
assert len(CUR_0047.encode()) == 80  # the flight's exact byte count

REP_0047 = (
    "    public function testOldEraCookieHandling(): void\n"
    "    {\n"
    + "".join(f"        $this->oldEraHelper{i}();\n" for i in range(437))
    + "        $this->oldEraTail();\n"
    + "    }\n")
_REP_NB = sum(1 for l in REP_0047.split("\n") if l.strip())
assert _REP_NB == 441  # the flight's exact non-blank count

PATH = "tests/Handler/CurlMultiHandlerTest.php"

# THE FLIGHT'S ERA VOTE, verbatim from its journal's era_file_vote.
ERA_0047 = {"vote": "current", "cur_hits": 257, "rep_hits": 0,
            "cur_churn": 2809, "rep_churn": 523}


def _unit(cur=CUR_0047, rep=REP_0047):
    return SimpleNamespace(
        path=PATH, language="php", unit_id=f"{PATH}:1:0",
        original_worktree_text="x\n",
        current=SimpleNamespace(text=cur),
        replayed=SimpleNamespace(text=rep),
        base=SimpleNamespace(text="base\n"))


class _Bomb:
    """The seat is DETERMINISTIC — any engine call is a bug."""

    def __getattr__(self, name):
        raise AssertionError(f"asym_era_take must not touch the "
                             f"engine (called .{name})")


class _Ver:
    def verify(self, unit, cand):
        return SimpleNamespace(passed=True, warnings=[],
                               hard_failures=[])


def _orch():
    import tempfile
    repo = Path(tempfile.mkdtemp(prefix="aet-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.journal.store_validations = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None)
    orch.resolution_engine = _Bomb()
    orch.verification = _Ver()
    return orch


def _events(orch, et):
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == et]


def test_the_flights_take_is_the_era_voted_side_verbatim():
    """0047's own shape, in the synthetic stand-in: an 80-byte current
    line vs 441 replayed lines, era vote current 257:0 — the seat
    offers CURRENT VERBATIM (in the flight that side was the corpus
    oracle, byte-for-byte), zero engine calls, the window numbers on
    the offer event."""
    orch = _orch()
    orch._step_file_era = {PATH: dict(ERA_0047)}
    cand = orch._try_asym_era_take(_unit(), None, 8467, 4096)
    assert cand is not None
    assert cand.resolved_text == CUR_0047  # the era-voted side, verbatim
    assert cand.provenance == "deterministic_source_current_only"
    assert cand.model_name == "asym_era_take"
    offers = _events(orch, "asym_era_take_offered")
    assert offers and offers[0]["vote"] == "current"
    assert offers[0]["cur_hits"] == 257 and offers[0]["rep_hits"] == 0
    assert offers[0]["essential_tokens"] == 8467
    assert offers[0]["available_tokens"] == 4096


def test_the_mirrored_take():
    """The evidence decides the side, not the sizes: a decisive
    REPLAYED vote takes the replayed side verbatim."""
    orch = _orch()
    orch._step_file_era = {PATH: {"vote": "replayed", "cur_hits": 0,
                                  "rep_hits": 9, "cur_churn": 12.0,
                                  "rep_churn": 900.0}}
    cand = orch._try_asym_era_take(_unit(), None, 8467, 4096)
    assert cand is not None and cand.resolved_text == REP_0047
    assert cand.provenance == "deterministic_source_replayed_only"


def test_the_nlohmann_law_stands_evidence_gate():
    """Without a DECISIVE vote the verbatim take stays forbidden —
    the asymmetry guard's law holds (the LLM was the right
    adjudicator and it is merely unavailable)."""
    orch = _orch()
    orch._step_file_era = {PATH: {"vote": "current", "cur_hits": 3,
                                  "rep_hits": 2, "cur_churn": 10.0,
                                  "rep_churn": 10.0}}
    assert orch._try_asym_era_take(_unit(), None) is None
    declines = _events(orch, "asym_era_take_declined")
    assert declines and declines[0]["reason"] == "era_vote_not_decisive"


def test_no_era_vote_declines_named():
    orch = _orch()
    orch._step_file_era = {}
    assert orch._try_asym_era_take(_unit(), None) is None
    declines = _events(orch, "asym_era_take_declined")
    assert declines and declines[0]["reason"] == "no_era_vote"


def test_not_the_asymmetry_class_is_the_portfolios_territory():
    """Symmetric units never see the seat — the portfolio already
    offered its candidates there; the composition gap is the
    asymmetry class alone."""
    orch = _orch()
    orch._step_file_era = {PATH: dict(ERA_0047)}
    symmetric = _unit(cur=CUR_0047 + "\n",
                      rep="    public function peer(): void\n")
    assert orch._try_asym_era_take(symmetric, None) is None
    declines = _events(orch, "asym_era_take_declined")
    assert declines and declines[0]["reason"] == "not_asymmetry_class"


def test_the_metadata_arm_routes_into_the_evidence_gate():
    """The guard's OTHER decline arm (entity-split parent asymmetry,
    set as metadata) reaches the same evidence gate — no vote, no
    take."""
    orch = _orch()
    orch._step_file_era = {}
    u = _unit(cur="int a() { return 1; }\n", rep="int b() { return 2; }\n")
    u.structural_metadata = {"parent_has_asymmetry": True}
    assert orch._try_asym_era_take(u, None) is None
    declines = _events(orch, "asym_era_take_declined")
    assert declines and declines[0]["reason"] == "no_era_vote"


def test_the_wiring_the_rescue_chain_and_the_accept():
    """The seat rides the oversized site's rescue chain — THIRD, after
    delete-rewrite — through the shared _accept_rescue_candidate
    machinery (verify + strictness + the records)."""
    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    chain = re.search(
        r'(?s)_try_delete_rewrite_adjudication\(.*?'
        r'_try_asym_era_take\(', src)
    assert chain, "the asym-era seat must sit after delete-rewrite " \
                  "in the oversized rescue chain"
    assert re.search(
        r'_accept_rescue_candidate\(\s*\n?\s*unit,\s*\n?\s*'
        r'self\._try_asym_era_take\(', src), \
        "the seat engages through the shared rescue machinery"
    # the functional accept: the candidate lands through the same
    # verify-gated path as its chain siblings
    orch = _orch()
    orch._step_file_era = {PATH: dict(ERA_0047)}
    cand = orch._try_asym_era_take(_unit(), None, 8467, 4096)
    out = orch._accept_rescue_candidate(
        _unit(), cand, "asym_era_take",
        "oversized: era-voted side take (asym composition)")
    assert out is not None and out.accepted is cand
    accepted = _events(orch, "candidate_accepted")
    assert accepted and accepted[0]["via"] == "asym_era_take"
