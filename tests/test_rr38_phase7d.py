"""REVIEW-REPORT-26 Round 38, Phase 7 batch D pins (the intake set:
RR38-87/89/90/92; RR38-93's pin rides tests/test_model_ladder.py's harness)."""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Phase 7 batch D: the intake/intake-adjacent set — RR38-87's counted
# skip, RR38-89's guarded funnel fold, RR38-90's strict boolean, and
# RR38-92's api_key flat alias.
# ---------------------------------------------------------------------------

class TestRR38_87LoadCountsSkips:
    """RR38-87 (the counted-skip leg — RR37-42 landed the split
    axis): ExperienceStore.load's skips tally — sibling readers
    (policy_replay's unreadable, the funnel's errors) COUNT; this
    one returned survivors silently."""

    def _good(self):
        return {
            "provenance": "DETERMINISTIC_PROVEN",
            "problem": {"keys": ["k1"]},
            "plan": {"plan_id": "p1", "origin": "o",
                     "mechanisms": ["m1"], "files": ["f.py"],
                     "rewrites": [["a", "b"]],
                     "evidence_obligations": []},
            "outcome": {"rounds": 1},
        }

    def test_skipped_lines_count(self, tmp_path):
        import json as _json
        from capybase.experience import ExperienceStore
        p = tmp_path / "experience.jsonl"
        p.write_text(
            _json.dumps(self._good()) + "\n"
            + "{not json\n"
            + _json.dumps({"junk": 1}) + "\n",
            encoding="utf-8")
        store = ExperienceStore(p)
        loaded = store.load()
        assert len(loaded) == 1 and \
            loaded[0].plan_id == "p1"
        assert store.unreadable == 2, \
            "the corrupt line and the refused shape must tally"

    def test_clean_store_counts_zero(self, tmp_path):
        """Control: a clean file counts no skips."""
        import json as _json
        from capybase.experience import ExperienceStore
        p = tmp_path / "experience.jsonl"
        p.write_text(_json.dumps(self._good()) + "\n",
                     encoding="utf-8")
        store = ExperienceStore(p)
        assert len(store.load()) == 1
        assert store.unreadable == 0


class TestRR38_89FunnelFoldGuarded:
    """RR38-89: wrong-typed payload values crash the fold the
    header swears is tolerant ("a corrupt line is an error count,
    never a crash") — the row counts an error instead."""

    def _stats(self):
        from capybase.plan_funnel import PlanFunnelStats
        return PlanFunnelStats()

    def test_wrong_typed_obligations_count_error(self, tmp_path):
        import json as _json
        from capybase.plan_funnel import aggregate_session
        jd = tmp_path / "journal.jsonl"
        jd.write_text(_json.dumps({
            "seq": 2, "session_id": "s",
            "event_type": "replay_plan_rescue_declined",
            "payload": {"commit": "c1",
                        "obligations": ["a", "b"]}}) + "\n",
            encoding="utf-8")
        stats = self._stats()
        aggregate_session(tmp_path, stats)   # pre-fix: TypeError
        assert stats.errors == 1
        # counted BEFORE any tally moved: no decline histogrammed, no
        # commit marked seen
        assert stats.declines == {}
        assert not stats.seen_commits

    def test_non_numeric_state_counts_error(self, tmp_path):
        import json as _json
        from capybase.plan_funnel import aggregate_session
        jd = tmp_path / "journal.jsonl"
        jd.write_text(_json.dumps({
            "seq": 2, "session_id": "s",
            "event_type": "replay_plan_shadow",
            "payload": {"commit": "c2",
                        "states": {"residual": "many"}}}) + "\n",
            encoding="utf-8")
        stats = self._stats()
        aggregate_session(tmp_path, stats)   # pre-fix: ValueError
        assert stats.errors == 1

    def test_a_later_honest_event_still_counts(self, tmp_path):
        """The corrupt row strands nothing: the same commit's honest
        shadow, later in the journal, is still counted."""
        import json as _json
        from capybase.plan_funnel import aggregate_session
        rows = [
            {"seq": 2, "session_id": "s",
             "event_type": "replay_plan_shadow",
             "payload": {"commit": "c3",
                         "states": {"residual": "many"}}},
            {"seq": 3, "session_id": "s",
             "event_type": "replay_plan_shadow",
             "payload": {"commit": "c3",
                         "states": {"residual": 2,
                                    "direct_transport": 1}}},
        ]
        (tmp_path / "journal.jsonl").write_text(
            "".join(_json.dumps(r) + "\n" for r in rows),
            encoding="utf-8")
        stats = self._stats()
        aggregate_session(tmp_path, stats)
        assert stats.errors == 1
        assert stats.commits_examined == 1
        assert stats.obligations_extracted == 3
        assert stats.residual == 2 and stats.transported == 1


class TestRR38_90StrictBooleanAgree:
    """RR38-90: the agreement channel takes strict booleans — the
    string "false" is not agreement on the channel the module
    itself declares UNTRUSTED (pre-fix: agree=1, disagree=0). The
    v0 row's whole fact is its agreement, so a garbled one is
    UNREADABLE (named in the report) — never a guess either way."""

    def _report(self, tmp_path, agree_value):
        from tests.test_policy_replay import (
            _session, _v0_row, _base_snap)
        _session(tmp_path / "s1" / "journal.jsonl", "sess-1", [
            _v0_row("st-a", "docs_union", "list_union", agree_value),
        ])
        from capybase.policy_replay import replay_policy
        return replay_policy([tmp_path], snapshot=_base_snap())

    def test_string_false_is_unreadable_not_agreement(self, tmp_path):
        base = self._report(tmp_path / "ctl", False)["unreadable"]
        rep = self._report(tmp_path / "bad", "false")
        assert rep["v0"]["agree"] == 0
        assert rep["v0"]["selection_points"] == 0
        assert rep["unreadable"] == base + 1

    def test_real_booleans_still_count(self, tmp_path):
        """Control: True agrees, False disagrees."""
        assert self._report(tmp_path / "t", True)["v0"]["agree"] == 1
        rep = self._report(tmp_path / "f", False)
        assert rep["v0"]["agree"] == 0 and rep["v0"]["disagree"] == 1


class TestRR38_92ApiKeyFlatAlias:
    """RR38-92: api_key carries the flat top-level alias its
    siblings carry — a mixed-form provider file (nested llm +
    flat api_key) keeps the real key (pre-fix: '' — every live
    run authenticates as the documented default until a 401)."""

    def test_mixed_form_carries_the_key(self, tmp_path):
        import json as _json
        from capybase.provider_config import load_provider_file
        p = tmp_path / "prov.json"
        p.write_text(_json.dumps({
            "llm": {"base_url": "http://x", "model": "m"},
            "api_key": "sk-real",
        }), encoding="utf-8")
        cfg = load_provider_file(p)
        assert cfg.api_key == "sk-real"

    def test_nested_key_still_wins(self, tmp_path):
        """Control: the nested form keeps precedence."""
        import json as _json
        from capybase.provider_config import load_provider_file
        p = tmp_path / "prov.json"
        p.write_text(_json.dumps({
            "llm": {"base_url": "http://x", "model": "m",
                    "api_key": "sk-nested"},
            "api_key": "sk-flat",
        }), encoding="utf-8")
        cfg = load_provider_file(p)
        assert cfg.api_key == "sk-nested"
