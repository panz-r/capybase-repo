"""One fingerprint, one spelling: the FR1b trace seat, the enforce
context and the replay's recomputation must derive the executable-token
fingerprint from ONE function — two spellings of one hash in the same
flight record is a drift waiting for a corpus."""

from __future__ import annotations

import inspect
import json


def test_all_three_fingerprint_seats_derive_from_one_function(
        monkeypatch, tmp_path):
    """(fails pre-fix): comment_reconciler hashed the executable tokens
    with an inline surrogatepass sha256; jury_pipeline and jury_replay
    hashed carrier_key(...) of the same tokens — three spellings of one
    fingerprint that no reader could reconcile. The join: one
    frozen_fingerprint(text, lang) the three call. The spy proves the
    trace seat and the replay recomputation derive from it; source
    inspection proves the pipeline's enforce-context seat does."""
    import capybase.comment_reconciler as cr
    from capybase.jury_replay import _compute_fingerprint

    calls: list[str] = []
    real = cr.frozen_fingerprint

    def _spy(text, lang):
        calls.append(text)
        return real(text, lang)

    monkeypatch.setattr(cr, "frozen_fingerprint", _spy)

    # the FR1b trace seat: the success path journals the fingerprint
    from capybase.adapters.comment_classifier import CommentClass
    ent = cr.LedgerEntry(
        lineage_id="LC1", version="resolved",
        text="# plain narration note",
        cls=CommentClass.DEFERRED, start=0, end=24)
    plan = {"actions": [{"lineage_id": "LC1", "operation": "update",
                         "text": "x"}]}
    buffer = "def f():\n    pass  # plain narration note\n"
    outcome = cr.run_comment_cegis(
        buffer=buffer, frontier=[ent], base="b", current="c",
        replayed="r", lang="python",
        propose=lambda prompt: json.dumps(plan), budget=1)
    entries = [t for t in outcome.trace if t["kind"] == "fingerprint"]
    assert entries, "the trace seat never fingerprinted the buffer"
    assert calls, "the trace seat does not derive from frozen_fingerprint"

    # the replay recomputation seat: the same text, the same hash
    code_file = tmp_path / "code.txt"
    code_file.write_text(buffer, encoding="utf-8")
    assert _compute_fingerprint(code_file, "python") == (
        json.loads(entries[0]["content"])["fingerprint"])
    assert len(calls) >= 2

    # the pipeline's enforce-context seat derives from the same function
    from capybase.jury_pipeline import JuryPipelineMixin
    src = inspect.getsource(JuryPipelineMixin._run_jury_inner)
    assert "frozen_fingerprint(" in src
    assert "carrier_key" not in src
