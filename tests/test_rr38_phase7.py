"""REVIEW-REPORT-26 Round 38, Phase 7 pins (the jury packet-identity
batch RR38-78/79/80 + the attribute anchor RR38-82).

Every pin drives the real production function; the pre-fix behavior
each pin captures was live-probed at HEAD before the fix landed
(see the commit message for the probe outputs).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from capybase.change_accounting import BranchObligation
from capybase.orchestrator import Orchestrator


# ---------------------------------------------------------------------------
# Harness (the test_rr_n13_jury_reloop.py form — real methods bound onto
# minimal instances; only the SEAMS the finding names are stubbed)
# ---------------------------------------------------------------------------

class _Journal:
    def __init__(self) -> None:
        self.events: list = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, payload or {}))


class _Paths:
    session_id = "probe-session"


class _ArtifactJournal(_Journal):
    def __init__(self) -> None:
        super().__init__()
        self.paths = _Paths()

    def store_comment_artifact(self, kind, text, ext="json"):
        return ("key-" + kind, None)


def _frozen_code() -> str:
    return (
        "def foo(x):\n"
        "    # always returns non-negative\n"
        "    return abs(x)\n"
    )


class _CannedEngine:
    """resolution_engine stub: atomize JSON for the atomize prompt,
    a CODE-citing CONTRADICTED verdict for both juror prompts."""

    class config:
        max_tokens = 512

    @staticmethod
    def raw_complete(prompt, max_tokens=None):
        if "atomize" in prompt or "atomized" in prompt:
            return json.dumps({"claims": [{
                "text": "always returns non-negative",
                "kind": "invariant",
                "modality": "assertion",
                "origin": "inherited_exact",
            }]})
        return json.dumps({
            "claim_id": "", "verdict": "CONTRADICTED",
            "evidence_ids": ["CODE:foo:L1-4"],
            "explanation": "abs() clamps negatives",
            "confidence_band": "high",
        })


class _JuryOrch:
    step = 1

    def __init__(self):
        from capybase.config import Config
        self.config = Config()
        self.config.future.enable_jury_code_reopen = True
        self.journal = _ArtifactJournal()
        self.resolution_engine = _CannedEngine()


class TestRR38_78LedgerEntities:
    """RR38-78: the jury's ledger rebuild passes the four entity lists —
    the production evidence packet carries CODE/SIG evidence, the
    code-reopen quorum is reachable, and the router mints the typed
    CodeReopenOutcome (pre-fix: entity-less rebuild → SRC-only packet →
    the CODE citation fails the quorum → human_review)."""

    def _drive(self):
        frozen = _frozen_code()
        action = SimpleNamespace(
            operation="rewrite", lineage_id="LC1",
            text="# always returns non-negative")
        outcome = SimpleNamespace(
            succeeded=True, buffer=frozen,
            final_plan=SimpleNamespace(actions=[action]))
        orch = _JuryOrch()
        outs = Orchestrator._run_jury_inner(
            orch, "f.py", outcome, [SimpleNamespace(unit_id="u1")],
            "python", frozen, frozen, frozen, mode="enforce")
        return orch, outs

    def test_code_citing_contradictions_route_code_reopen(self):
        from capybase.jury_enforce import CodeReopenOutcome
        _orch, outs = self._drive()
        reopens = [o for o in outs if isinstance(o, CodeReopenOutcome)]
        assert reopens, (
            "the CODE-citing CONTRADICTED verdicts with quorum must "
            "route code_reopen; got "
            + ", ".join(type(o).__name__ for o in outs))
        ro = reopens[0]
        assert ro.evidence_quorum_met is True
        # the witness anchor is the entity-bearing ledger's own symbol
        assert ro.anchor_symbol == "function:foo"

    def test_the_packet_carries_code_evidence(self):
        """The CODE item reaches the packet the chair adjudicates over —
        the quorum above is only reachable through it."""
        orch, _outs = self._drive()
        decisions = [p for n, p in orch.journal.events
                     if n == "jury_shadow_decision"]
        assert decisions, "no chair decision was journaled"
        # the chair's recorded route rides the enforce decision event
        enforce = [p for n, p in orch.journal.events
                   if n == "jury_enforce_decision"]
        assert enforce
        assert enforce[0]["evidence_quorum_met"] is True


class TestRR38_79ReopenEscalationLatch:
    """RR38-79: a failed code-reopen's escalation-None latches (leg 2's
    own form) instead of staging the jury-condemned buffer."""

    def _outcome(self):
        from capybase.jury_enforce import CodeReopenOutcome
        return CodeReopenOutcome(
            route="code_reopen", claim_id="LC1.1", lineage_id="LC1",
            effective_verdict="CONTRADICTED", reason="contract violated",
            decision_record={}, evidence_quorum_met=True,
            contract_text="validate never raises",
            anchor_symbol="function:validate")

    def _orch(self, blocks=True):
        orch = SimpleNamespace(
            step=1, journal=_Journal(), bundles=[], blocks=blocks)
        from capybase.config import Config
        orch.config = Config()
        orch.config.future.jury_human_review_blocks = blocks

        def _escalate(*a, **k):
            return None  # the callee's ESCALATION contract (§10)
        orch._resolve_comment_contract_conflicts = _escalate
        orch._write_jury_review_bundle = \
            lambda path, outcomes, reason_override=None: \
            orch.bundles.append(reason_override)
        return orch

    def test_escalated_reopen_blocks_and_latches(self):
        orch = self._orch(blocks=True)
        out = Orchestrator._apply_jury_enforcement(
            orch, "f.py", "CONDEMNED", [], [], "python", "orig",
            [self._outcome()], pre_comment_buffer="FROZEN")
        assert out is None, "the condemned buffer must never stage"
        assert "f.py" in orch._jury_blocked_paths
        assert orch.bundles and orch.bundles[0] and \
            "reopen" in orch.bundles[0].lower()
        names = [n for n, _ in orch.journal.events]
        assert "jury_enforce_blocked" in names

    def test_observe_mode_stays_advisory(self):
        orch = self._orch(blocks=False)
        out = Orchestrator._apply_jury_enforcement(
            orch, "f.py", "KEEP-ME", [], [], "python", "orig",
            [self._outcome()], pre_comment_buffer="FROZEN")
        assert out == "KEEP-ME"
        assert not getattr(orch, "_jury_blocked_paths", set())
        assert not orch.bundles
        names = [n for n, _ in orch.journal.events]
        assert "jury_code_reopen_escalated_advisory" in names


class TestRR38_80UnitAttribution:
    """RR38-80: _unit_for_request attributes the seed failure to the unit
    that DEFINES the anchor symbol — never the first bare-substring
    MENTION (pre-fix: the caller mentioning `validate` at index 0 ate
    the seed failure while the defining unit staged untouched)."""

    def _orch(self):
        orch = SimpleNamespace(step=1, journal=_Journal(),
                               resolved_units=[])
        orch._resolve_unit = \
            lambda unit, seed_failures=None, seed_candidate=None, \
            max_retries=None: (
                orch.resolved_units.append(unit.unit_id),
                SimpleNamespace(accepted=None),
            )[1]
        return orch

    def _request(self):
        return {"lineage_id": "LC1", "trust": "high",
                "anchor_symbol": "function:validate",
                "comment_text": "validate never raises"}

    def test_mention_before_definition_resolves_the_definer(self):
        orch = self._orch()
        u0 = SimpleNamespace(unit_id="u0")
        u1 = SimpleNamespace(unit_id="u1")
        c0 = SimpleNamespace(
            resolved_text="def caller(v):\n    return validate(v)\n")
        c1 = SimpleNamespace(
            resolved_text="def validate(v):\n    return bool(v)\n")
        Orchestrator._resolve_comment_contract_conflicts(
            orch, "f.py", "BUF", [(u0, c0), (u1, c1)], [], "python",
            [self._request()])
        assert orch.resolved_units == ["u1"], (
            "the seed failure must reach the DEFINING unit, not the "
            "first substring mention")

    def test_definition_in_first_unit_resolves_it(self):
        """Control: the definer at index 0 keeps today's outcome — the
        entity match is position-independent, not index-flipped."""
        orch = self._orch()
        u0 = SimpleNamespace(unit_id="u0")
        u1 = SimpleNamespace(unit_id="u1")
        c0 = SimpleNamespace(
            resolved_text="def validate(v):\n    return bool(v)\n")
        c1 = SimpleNamespace(
            resolved_text="def caller(v):\n    return validate(v)\n")
        Orchestrator._resolve_comment_contract_conflicts(
            orch, "f.py", "BUF", [(u0, c0), (u1, c1)], [], "python",
            [self._request()])
        assert orch.resolved_units == ["u0"]


class TestRR38_82AnchorOccurrence:
    """RR38-82: the attribute anchor binds the context walk's OWN
    occurrence of a non-unique declaration, not the candidate's first
    text re-match (pre-fix: twin Config structs unioned mod a while the
    context anchored mod b — and the obligation was certified closed)."""

    _CAND = (
        "mod a {\n"
        "    #[derive(Debug)]\n"
        "    pub struct Config;\n"
        "}\n"
        "mod b {\n"
        "    #[derive(Debug)]\n"
        "    pub struct Config;\n"
        "}\n"
    )
    _CTX = (
        "mod a {\n"
        "    #[derive(Debug)]\n"
        "    pub struct Config;\n"
        "}\n"
        "mod b {\n"
        "    #[derive(Debug, Clone)]\n"
        "    pub struct Config;\n"
        "}\n"
    )

    def _ob(self, line):
        return BranchObligation(
            line=line, status="MISSING",
            side="replayed", operation="added", exclusive=False)

    def test_twin_declarations_union_the_anchored_container(self):
        from capybase.attribute_meta_union import \
            propose_attribute_meta_union
        from capybase.import_union import STATUS_APPLIED
        r = propose_attribute_meta_union(
            self._CAND, [self._ob("#[derive(Debug, Clone)]")],
            other_side_text=self._CTX)
        assert r.status == STATUS_APPLIED
        mod_a = r.text.split("mod b {")[0]
        mod_b = r.text.split("mod b {", 1)[1]
        assert "#[derive(Debug)]" in mod_a, \
            "the innocent twin must stay untouched"
        assert "#[derive(Debug, Clone)]" in mod_b, \
            "the context-anchored container must receive the union"

    def test_distinct_declarations_still_land(self):
        """Control: unique declaration texts keep today's correct
        landing — the occurrence law only disambiguates duplicates."""
        from capybase.attribute_meta_union import \
            propose_attribute_meta_union
        from capybase.import_union import STATUS_APPLIED
        cand = self._CAND.replace(
            "mod a {\n    #[derive(Debug)]\n    pub struct Config;",
            "mod a {\n    #[derive(Debug)]\n    pub struct AConfig;")
        ctx = self._CTX.replace(
            "mod a {\n    #[derive(Debug)]\n    pub struct Config;",
            "mod a {\n    #[derive(Debug)]\n    pub struct AConfig;")
        r = propose_attribute_meta_union(
            cand, [self._ob("#[derive(Debug, Clone)]")],
            other_side_text=ctx)
        assert r.status == STATUS_APPLIED
        assert "#[derive(Debug, Clone)]" in r.text.split("mod b {", 1)[1]


# ---------------------------------------------------------------------------
# Phase 7 batch C: RF-772's shape walls (RR38-77) + RF-775's series/git
# I/O tier (RR38-84/85/101). Repos build under /tmp: the /var/tmp pytest
# basetemp mount refuses names that are not valid UTF-8 (errno 84), which
# the non-UTF-8 path pin needs; valid UTF-8 names are fine on either.
# ---------------------------------------------------------------------------



def _git_run(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _commit(repo, msg):
    _git_run(repo, "add", "-A")
    _git_run(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)


def _tmp_repo(prefix):
    repo = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp")) / "r"
    repo.mkdir()
    _git_run(repo, "init", "-q", "-b", "main")
    return repo


class TestRR38_77FromDictShapeWalls:
    """RR38-77: from_dict refuses scalar-string shapes instead of
    fabricating per-character tuples (pre-fix: `"rewrites":
    ["old_sym"]` loaded as a 7-tuple of characters with the RR35-21
    lockstep satisfied — corruption normalized into the mining
    flywheel's learner)."""

    def _record(self, **over):
        rec = {
            "provenance": "DETERMINISTIC_PROVEN",
            "problem": {"keys": ["cache_evict"], "evidence": ["e1"]},
            "plan": {"plan_id": "p1", "origin": "o",
                     "mechanisms": ["m1"], "files": ["src/x.py"],
                     "rewrites": [["old_sym", "new_sym"]],
                     "evidence_obligations": []},
            "outcome": {"rounds": 1},
        }
        for k, v in over.items():
            section, field = k.split(".")
            rec[section][field] = v
        return rec

    def test_scalar_string_rewrites_refused(self):
        from capybase.experience import RepairExperience
        r = RepairExperience.from_dict(
            self._record(**{"plan.rewrites": ["old_sym"]}))
        assert r is None, "a scalar-string pair is per-character " \
                          "fabrication, not a rewrite"

    def test_scalar_string_keys_refused(self):
        from capybase.experience import RepairExperience
        r = RepairExperience.from_dict(
            self._record(**{"problem.keys": "cache_evict"}))
        assert r is None

    def test_scalar_string_files_refused(self):
        from capybase.experience import RepairExperience
        r = RepairExperience.from_dict(
            self._record(**{"plan.files": "src/x.py"}))
        assert r is None

    def test_list_shaped_record_still_loads(self):
        """Control: the strict form (lists, 2-element pairs) loads
        with the true tuples — green both sides."""
        from capybase.experience import RepairExperience
        r = RepairExperience.from_dict(self._record())
        assert r is not None
        assert r.rewrites == (("old_sym", "new_sym"),)
        assert r.problem_keys == ("cache_evict",)
        assert r.files == ("src/x.py",)


class TestRR38_84QuotepathIdentity:
    """RR38-84: series_plan parses paths through core.quotepath=false
    — the UTF-8 path keeps its identity (pre-fix: the file keyed
    under the quoted octal literal, added_symbols empty, the true
    region NO_KNOWN_DOWNSTREAM with extraction stamped OK)."""

    def test_utf8_path_keeps_identity(self):
        import shutil
        from capybase.series_plan import (build_series_plan,
                                          build_downstream_map)
        import capybase.series_plan as sp
        repo = _tmp_repo("rr38-84-")
        try:
            (repo / "README").write_text("x\n")
            _commit(repo, "seed")
            base = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            (repo / "модуль.py").write_text(
                "def foo(x):\n    return x\n", encoding="utf-8")
            _commit(repo, "add")
            (repo / "модуль.py").write_text(
                "def foo(x):\n    return x + 1\n", encoding="utf-8")
            _commit(repo, "edit")
            head = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            plan = build_series_plan(repo, base, head)
            cf = plan.commits[-1]
            assert cf.files == ["модуль.py"], (
                "the path must key under its TRUE name, not the "
                "quoted octal literal")
            assert cf.extraction == "OK"
            dm = build_downstream_map(plan, 0)
            assert dm.sensitivity(
                sp.file_region("модуль.py")) == "SENSITIVE"
        finally:
            shutil.rmtree(repo.parent, ignore_errors=True)


class TestRR38_85MultilineSiteUnion:
    """RR38-85: the two family miners' site sets are disjoint by
    construction — a key collision must UNION the sites, never drop
    the multi-line side (pre-fix: 3 single-line + 3 multi-line sites
    on one identity kept 3; the dominant real repair material
    vanished from the counted census)."""

    _BEFORE = _AFTER = ""
    for _n, _arg in zip("abc", "xyz"):
        _BEFORE += f"def {_n}():\n    old_call({_arg})\n    return 1\n\n"
        _AFTER += (f"def {_n}():\n    new_call({_arg}, cfg)\n"
                   "    return 1\n\n")
    for _n, _arg in zip("def", "pqr"):
        _BEFORE += (f"def m{_n}():\n    old_call([\n        {_arg},\n"
                    "    ])\n    return 2\n\n")
        _AFTER += (f"def m{_n}():\n    new_call([\n        {_arg},\n"
                   "    ], cfg)\n    return 2\n\n")

    def test_collision_keeps_both_miners_sites(self):
        import shutil
        from capybase.sibling_runtime import mine_commit
        repo = _tmp_repo("rr38-85-")
        try:
            (repo / "s.py").write_text(self._BEFORE)
            _commit(repo, "b")
            (repo / "s.py").write_text(self._AFTER)
            _commit(repo, "a")
            sha = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            m = mine_commit(repo, sha, min_repeats=2)
            fams = [f for p in m.paths for f in (p.families or [])]
            total = sum(len(f.sites) for f in fams)
            assert total == 6, (
                f"3 single-line + 3 multi-line sites must all count; "
                f"census kept {total}")
            keys = {f.key() for f in fams}
            assert keys == {("old_call", "new_call", "append:cfg")}
        finally:
            shutil.rmtree(repo.parent, ignore_errors=True)


class TestRR38_101NoSelfMentionAtRename:
    """RR38-101: the alias-exclusion snapshot reflects the renaming
    commit's OWN rename walk — the renamed file's body no longer
    mints false self-mention rows at that commit (RR33-26's disease
    re-armed for exactly one commit; the rename touches and the
    SENSITIVE verdicts are the honest evidence and stay)."""

    def test_renaming_commit_mints_no_self_mention(self):
        import shutil
        from capybase.series_plan import (build_series_plan,
                                          build_downstream_map)
        import capybase.series_plan as sp
        repo = _tmp_repo("rr38-101-")
        try:
            (repo / "README").write_text("x\n")
            _commit(repo, "c0")
            c0 = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            alpha = "def alpha_fn(v):\n    return v\n"
            (repo / "alpha.py").write_text(alpha)
            _commit(repo, "c1")
            _git_run(repo, "mv", "alpha.py", "beta.py")
            (repo / "beta.py").write_text(
                alpha + "# trailer mentioning alpha_fn\n")
            _commit(repo, "c2")
            head = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            plan = build_series_plan(repo, c0, head)
            dm = build_downstream_map(plan, 0)
            mentions = [
                (region, t.evidence)
                for region, tl in dm.touches.items()
                for t in tl if t.kind == "mention"]
            assert not mentions, (
                f"the renamed file's own body minted self-mention "
                f"rows: {mentions}")
            # the honest evidence stands: the rename touches keep the
            # regions SENSITIVE
            assert dm.sensitivity(
                sp.file_region("alpha.py")) == "SENSITIVE"
            assert dm.sensitivity(
                sp.symbol_region("alpha.py",
                                 "alpha_fn")) == "SENSITIVE"
        finally:
            shutil.rmtree(repo.parent, ignore_errors=True)



# ---------------------------------------------------------------------------
# Corrections to this round's own batch B/C fixes: the shapes the first
# forms got wrong, each probed against the landed form before the repair.
# ---------------------------------------------------------------------------

class TestRR38_80UnitAttributionShapes:
    """The first RR38-80 form matched exact (kind, name) over the FLAT
    entity pass only, so every shape below fell to unit 0 — including
    ones the retired substring match had right."""

    def _drive(self, texts, anchor, lang="python"):
        seen = []
        orch = SimpleNamespace(step=1, journal=_Journal())
        orch._resolve_unit = \
            lambda unit, seed_failures=None, seed_candidate=None, \
            max_retries=None: (seen.append(unit.unit_id),
                               SimpleNamespace(accepted=None))[1]
        accepted = [(SimpleNamespace(unit_id=f"u{i}"),
                     SimpleNamespace(resolved_text=t))
                    for i, t in enumerate(texts)]
        Orchestrator._resolve_comment_contract_conflicts(
            orch, "f.py", "BUF", accepted, [], lang,
            [{"lineage_id": "LC1", "anchor_symbol": anchor,
              "comment_text": "c"}])
        return seen

    def test_indented_member_slice_defines(self):
        assert self._drive(
            ["def other():\n    return 1\n",
             "    def validate(self):\n        return 1\n"],
            "method:validate") == ["u1"]

    def test_method_inside_a_whole_class(self):
        assert self._drive(
            ["def other():\n    return 1\n",
             "class K:\n    def validate(self):\n        return 1\n"],
            "method:validate") == ["u1"]

    def test_rust_impl_method(self):
        assert self._drive(
            ["fn other() {}\n",
             "impl K {\n    fn validate(&self) {}\n}\n"],
            "method:validate", "rust") == ["u1"]

    def test_language_without_a_parser(self):
        assert self._drive(
            ["x\n", "def validate(v): pass\n"],
            "function:validate", "cobol") == ["u1"]

    def test_definer_in_no_unit_prefers_the_caller(self):
        assert self._drive(
            ["def other():\n    return 1\n",
             "def caller(v):\n    return validate(v)\n"],
            "function:validate") == ["u1"]

    def test_substring_is_not_a_mention(self):
        """Control: `validate` inside `revalidate_all` names nothing,
        so the disclosed unit-0 fallback stands."""
        assert self._drive(
            ["def other():\n    return 1\n",
             "def caller(v):\n    return revalidate_all(v)\n"],
            "function:validate") == ["u0"]

    def test_definition_outranks_an_earlier_mention_in_a_slice(self):
        assert self._drive(
            ["def caller(v):\n    return validate(v)\n",
             "    def validate(self):\n        return 1\n"],
            "method:validate") == ["u1"]


class TestRR38_82ScopedOccurrence:
    """The first RR38-82 form matched a bare ordinal, which still
    certified the wrong container when the candidate gained or reordered
    a twin, and declined a surviving one it could have served."""

    def _ob(self, line):
        return BranchObligation(
            line=line, status="MISSING",
            side="replayed", operation="added", exclusive=False)

    def _union(self, cand, ctx):
        from capybase.attribute_meta_union import \
            propose_attribute_meta_union
        return propose_attribute_meta_union(
            cand, [self._ob("#[derive(Debug, Clone)]")],
            other_side_text=ctx)

    @staticmethod
    def _mod(name, derive="Debug"):
        return (f"mod {name} {{\n    #[derive({derive})]\n"
                "    pub struct Config;\n}\n")

    def _derive_in(self, text, mod):
        return text.split(f"mod {mod} {{", 1)[1].split("}", 1)[0]

    def test_candidate_gained_an_earlier_twin(self):
        from capybase.import_union import STATUS_APPLIED
        r = self._union(self._mod("new") + self._mod("b"),
                        self._mod("b", "Debug, Clone"))
        assert r.status == STATUS_APPLIED
        assert "Clone" in self._derive_in(r.text, "b")
        assert "Clone" not in self._derive_in(r.text, "new")

    def test_candidate_reordered_the_twins(self):
        from capybase.import_union import STATUS_APPLIED
        r = self._union(self._mod("b") + self._mod("a"),
                        self._mod("a") + self._mod("b", "Debug, Clone"))
        assert r.status == STATUS_APPLIED
        assert "Clone" in self._derive_in(r.text, "b")
        assert "Clone" not in self._derive_in(r.text, "a")

    def test_surviving_twin_is_still_served(self):
        from capybase.import_union import STATUS_APPLIED
        r = self._union(self._mod("b"),
                        self._mod("a") + self._mod("b", "Debug, Clone"))
        assert r.status == STATUS_APPLIED
        assert "Clone" in self._derive_in(r.text, "b")

    def test_anchored_container_dropped_declines(self):
        """Only mod a survives while the context anchors mod b: nothing
        may be unioned, and no obligation may be certified closed."""
        from capybase.import_union import STATUS_APPLIED
        cand = self._mod("a")
        r = self._union(cand,
                        self._mod("a") + self._mod("b", "Debug, Clone"))
        assert r.status != STATUS_APPLIED
        assert r.text == cand

    def test_flat_twins_decline_without_a_scope(self):
        """Two same-name declarations in ONE scope (cfg twins at the top
        level): the chain cannot order them, so nothing is unioned and
        no obligation is certified closed — even with matching counts
        (a reorder would realign any ordinal onto the wrong twin)."""
        from capybase.import_union import STATUS_APPLIED
        one = "#[cfg(unix)]\n#[derive(Debug)]\npub struct C;\n"
        two = "#[cfg(windows)]\n#[derive(Debug)]\npub struct C;\n"
        cand = one + two
        r = self._union(cand, one + two.replace("Debug", "Debug, Clone"))
        assert r.status != STATUS_APPLIED
        assert r.text == cand

    def test_flat_twins_with_unequal_counts_decline(self):
        from capybase.import_union import STATUS_APPLIED
        one = "#[cfg(unix)]\n#[derive(Debug)]\npub struct C;\n"
        two = "#[cfg(windows)]\n#[derive(Debug)]\npub struct C;\n"
        extra = "#[cfg(wasi)]\n#[derive(Debug)]\npub struct C;\n"
        r = self._union(extra + one + two,
                        one + two.replace("Debug", "Debug, Clone"))
        assert r.status != STATUS_APPLIED

    def test_a_declaration_unique_in_both_views_may_move(self):
        """Control: a unique declaration needs no scope to identify it."""
        from capybase.import_union import STATUS_APPLIED
        r = self._union(self._mod("moved"),
                        "#[derive(Debug, Clone)]\npub struct Config;\n")
        assert r.status == STATUS_APPLIED
        assert "Clone" in self._derive_in(r.text, "moved")


class TestRR38_85IndependentRecount:
    def test_union_recounts_the_ladder_denominator(self):
        """The first form extended `sites` and left `independent` at
        the single-line count, so the support ladder and the census's
        family_independent under-read every unioned family."""
        from capybase.sibling_runtime import mine_commit
        repo = _tmp_repo("rr38-85b-")
        try:
            before = TestRR38_85MultilineSiteUnion._BEFORE
            after = TestRR38_85MultilineSiteUnion._AFTER
            (repo / "s.py").write_text(before)
            _commit(repo, "b")
            (repo / "s.py").write_text(after)
            _commit(repo, "a")
            sha = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            m = mine_commit(repo, sha, min_repeats=2)
            fams = [f for p in m.paths for f in (p.families or [])]
            assert [f.independent for f in fams] == [6]
        finally:
            shutil.rmtree(repo.parent, ignore_errors=True)


class TestRR38_84PathRowAxis:
    """quotepath=false stops git escaping non-ASCII bytes but still
    quotes '"', '\\' and control characters; the -z rows carry every
    path raw. A key that cannot be read back (a non-UTF-8 byte the
    decode replaced) degrades the commit, never reads OK."""

    def _plan_for(self, name: "str | bytes", text=b"def f():\n    return 1\n"):
        from capybase.series_plan import build_series_plan
        repo = _tmp_repo("rr38-84b-")
        try:
            (repo / "README").write_text("x\n")
            _commit(repo, "seed")
            base = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            raw = name if isinstance(name, bytes) else name.encode()
            with open(bytes(repo) + b"/" + raw, "wb") as fh:
                fh.write(text)
            _commit(repo, "add")
            head = _git_run(repo, "rev-parse", "HEAD").stdout.strip()
            return build_series_plan(repo, base, head).commits[-1]
        finally:
            shutil.rmtree(repo.parent, ignore_errors=True)

    def test_line_separator_in_a_path_keeps_its_identity(self):
        cf = self._plan_for("a\u2028b.py")
        assert cf.files == ["a\u2028b.py"]
        assert cf.extraction == "OK"

    def test_a_path_git_would_quote_keeps_its_identity(self):
        """quotepath=false alone still C-quotes '"' and '\\' — the -z
        rows carry raw paths, so these key under their true names."""
        cf = self._plan_for('a"b.py')
        assert cf.files == ['a"b.py']
        assert cf.extraction == "OK"
        cf = self._plan_for("a\\b.py")
        assert cf.files == ["a\\b.py"]
        assert cf.extraction == "OK"

    def test_a_non_utf8_path_degrades(self):
        cf = self._plan_for(b"caf\xe9.py")
        assert cf.extraction == "UNKNOWN"
        assert cf.files == []


class TestThePacketNamesTheFrozenCode:
    """The evidence packet's code fingerprint reaches every juror prompt
    and flight record. Its one production caller passed it empty: the
    value was computed in the enforce branch alone."""

    def test_the_shadow_packet_carries_the_frozen_fingerprint(
            self, monkeypatch):
        import capybase.jury_evidence as je
        from capybase.comment_reconciler import frozen_fingerprint
        frozen = _frozen_code()
        action = SimpleNamespace(
            operation="rewrite", lineage_id="LC1",
            text="# always returns non-negative")
        outcome = SimpleNamespace(
            succeeded=True, buffer=frozen,
            final_plan=SimpleNamespace(actions=[action]))
        orch = _JuryOrch()
        built = []
        real = je.build_evidence_packet
        monkeypatch.setattr(
            je, "build_evidence_packet",
            lambda *a, **k: built.append(real(*a, **k)) or built[-1])
        Orchestrator._run_jury_inner(
            orch, "f.py", outcome, [SimpleNamespace(unit_id="u1")],
            "python", frozen, frozen, frozen, mode="shadow")
        assert built, "no packet was built"
        assert built[0].code_fingerprint, "the fingerprint field is empty"
        assert built[0].code_fingerprint == frozen_fingerprint(frozen, "python")
