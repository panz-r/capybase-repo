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

    def test_an_absent_file_resets_the_previous_tally(self, tmp_path):
        """The tally is the LAST load's: once the file is gone, a load
        that reads nothing must not keep reporting the skips of the
        load before it."""
        import json as _json
        from capybase.experience import ExperienceStore
        p = tmp_path / "experience.jsonl"
        p.write_text(_json.dumps(self._good()) + "\n" + "{not json\n",
                     encoding="utf-8")
        store = ExperienceStore(p)
        assert len(store.load()) == 1 and store.unreadable == 1
        p.unlink()
        assert store.load() == []
        assert store.unreadable == 0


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
