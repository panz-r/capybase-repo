"""REVIEW-REPORT-26 Round 38, Phase 7 batch E pins.

E1, the audit/report-integrity set: RR38-94 (verify_anchor's
absent-vs-failed read), RR38-95 (the dry-run fold projects from the
canonical journal reader), RR38-96 (the jury re-loop's discharge is
journaled as unverified) and RR38-103 (redundant_support needs every
consuming decision tested, and the untested ones are disclosed).

E2, the union tier (RF-774): RR38-97 (_call_blocks' masked view on the
raw lines' axis), RR38-98 (the multiline derive insert completes the
last item's comma), RR38-99 (apply_use_line's dedup on the masked
text) and RR38-100 (the meta-region scan tracks multiline inner
attributes)."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

from capybase.orchestrator import Orchestrator


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _commit(repo, msg, files):
    for name, text in files.items():
        if text is None:
            _git(repo, "rm", "-q", name)
        else:
            (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", msg)


def _merge_repo(upstream_text):
    """base f.txt 'a'; topic rewrites it to 'T'; upstream rewrites it
    to ``upstream_text`` (None: upstream DELETES it); then a merge."""
    root = Path(tempfile.mkdtemp(prefix="rr38-94-", dir="/tmp"))
    repo = root / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _commit(repo, "base", {"f.txt": "a\n", "keep.txt": "k\n"})
    _git(repo, "checkout", "-q", "-b", "topic")
    _commit(repo, "t1", {"f.txt": "T\n"})
    _git(repo, "checkout", "-q", "main")
    _commit(repo, "u1", {"f.txt": upstream_text})
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t",
                    "-c", "user.name=t", "merge", "-q", "topic",
                    "-m", "m"], capture_output=True)
    _commit(repo, "merge", {"f.txt": "M\n"})
    return root, repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


class TestRR38_94AbsentVersusFailed:
    """verify_anchor read each parent through blob_bytes, which folds a
    FAILED read into b'' — a pruned parent blob then matched an empty
    case side and the anchor read 'verified' with a parent whose
    content was never read (pre-fix: usable True)."""

    def test_pruned_parent_blob_refuses_named(self):
        from capybase.materialization import verify_anchor
        root, repo, merge = _merge_repo("U\n")
        try:
            up = _git(repo, "rev-parse", "HEAD^1").stdout.strip()
            blob = _git(repo, "rev-parse", f"{up}:f.txt").stdout.strip()
            (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
            c = verify_anchor(repo, merge, case_path="f.txt",
                              current_text="", replayed_text="T\n")
            assert c.usable is False
            assert "cannot be read" in c.reason
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_pruned_parent_tree_refuses_named(self):
        """A pruned TREE fails ls-tree as well — read as 'absent' it
        re-armed the same false verification one object up."""
        from capybase.materialization import verify_anchor
        root, repo, merge = _merge_repo("U\n")
        try:
            up = _git(repo, "rev-parse", "HEAD^1").stdout.strip()
            tree = _git(repo, "rev-parse", f"{up}^{{tree}}").stdout.strip()
            (repo / ".git" / "objects" / tree[:2] / tree[2:]).unlink()
            c = verify_anchor(repo, merge, case_path="f.txt",
                              current_text="", replayed_text="T\n")
            assert c.usable is False
            assert "tree cannot be read" in c.reason
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_honest_mismatch_still_refuses(self):
        """Control: the same mismatched case with every blob readable
        refuses on the side assignment, as before."""
        from capybase.materialization import verify_anchor
        root, repo, merge = _merge_repo("U\n")
        try:
            c = verify_anchor(repo, merge, case_path="f.txt",
                              current_text="", replayed_text="T\n")
            assert c.usable is False
            assert "do not match the case texts" in c.reason
        finally:
            shutil.rmtree(root, ignore_errors=True)

    def test_a_deleted_side_still_verifies(self):
        """Control: an ABSENT path is the honest empty side (the
        delete-vs-rewrite class) — it still verifies."""
        from capybase.materialization import verify_anchor
        root, repo, merge = _merge_repo(None)
        try:
            c = verify_anchor(repo, merge, case_path="f.txt",
                              current_text="", replayed_text="T\n")
            assert c.usable is True, c.reason
        finally:
            shutil.rmtree(root, ignore_errors=True)


class TestRR38_95DryRunFoldTolerance:
    def test_non_object_lines_and_null_payloads_skip(self, tmp_path):
        """A valid-JSON non-object line ('42', '[1, 2]') and a null
        payload crashed the fold AFTER the billed rehearsal ran
        (pre-fix: AttributeError); they skip like every other journal
        consumer's, and the real events still fold."""
        from capybase.dryrun import RehearsalReport, _summarize_journal
        rows = [
            {"seq": 1, "event_type": "step_started", "step_index": 0,
             "payload": {}},
            42,
            [1, 2],
            {"seq": 2, "event_type": "conflict_detected",
             "step_index": 0, "payload": None},
            {"seq": 3, "event_type": "candidate_accepted",
             "step_index": 0, "payload": {"provenance": "llm"}},
        ]
        j = tmp_path / "journal.jsonl"
        j.write_text("".join(json.dumps(r) + "\n" for r in rows),
                     encoding="utf-8")
        rep = RehearsalReport()
        _summarize_journal(j, rep)
        assert [(s.step, s.accepted, s.mechanisms)
                for s in rep.steps] == [(0, True, ["llm"])]


class _Rec:
    def __init__(self):
        self.events = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, payload or {}))


class TestRR38_96DischargeMarker:
    """RR38-96, the user-approved leg: after the comment re-loop's
    structural pass succeeds, ONE bounded re-adjudication of the disputed
    lineages over the repaired buffer (the production jury, filtered);
    the discharge marker carries the verdict, and a still-contradicted
    (or failed) re-jury routes the exhaustion block — never a silent
    discharge."""

    def _orch(self):
        from capybase.config import Config
        orch = SimpleNamespace(step=1, journal=_Rec())
        orch.config = Config()
        return orch

    def _drive(self, orch, reloop_result, rejury_outcomes=None,
               rejury_raises=False):
        from capybase.jury_enforce import (
            CommentCounterexample, CommentCounterexampleOutcome)
        outcome = CommentCounterexampleOutcome(
            route="comment_counterexample", claim_id="LC7.1",
            lineage_id="LC7", effective_verdict="contradicted",
            reason="disputed claim",
            counterexample=CommentCounterexample(
                lineage_id="LC7", claim_id="LC7.1",
                disputed_claim="the invariant", verdict_category="CONTRADICTED",
                disposition="remove",
                validation_failure="the precise failure to address"))
        orch._jury_driven_comment_reloop = \
            lambda *a, **k: reloop_result
        calls = []

        def _rejury(path, outcome2, units, language, *texts, **kw):
            calls.append(kw.get("only_lineages"))
            if rejury_raises:
                raise RuntimeError("sink down")
            return list(rejury_outcomes or [])
        # the seat rides _run_jury (the RR30-50 wrapper) since the
        # review round 2 — stub THAT seam
        orch._run_jury = _rejury
        orch._write_jury_review_bundle = \
            lambda path, outcomes, reason_override=None: None
        out = Orchestrator._apply_jury_enforcement(
            orch, "f.py", "CONDEMNED", [], [], "python", "orig",
            [outcome], pre_comment_buffer="FROZEN")
        return out, calls

    def test_a_clean_rejury_verifies_the_discharge(self):
        orch = self._orch()
        plan = SimpleNamespace(actions=[])
        out, calls = self._drive(orch, ("NEW", SimpleNamespace(
            succeeded=True, buffer="NEW", final_plan=plan,
            last_feedback=[])))
        assert out == "NEW"
        assert calls == [{"LC7"}]      # filtered to the disputed lineage
        marks = [p for n, p in orch.journal.events
                 if n == "jury_counterexample_discharged"]
        assert len(marks) == 1
        assert marks[0]["verified"] is True
        assert marks[0]["status"] == "verified_by_rejury"
        # the review round 2: the verified marker is NOT advisory
        assert marks[0]["advisory"] is False
        assert not getattr(orch, "_jury_blocked_paths", set())

    def test_a_still_contradicted_rejury_blocks(self):
        from capybase.jury_enforce import (
            CommentCounterexample, CommentCounterexampleOutcome)
        still = CommentCounterexampleOutcome(
            route="comment_counterexample", claim_id="LC7.1",
            lineage_id="LC7", effective_verdict="contradicted",
            reason="still disputed",
            counterexample=CommentCounterexample(
                lineage_id="LC7", claim_id="LC7.1",
                disputed_claim="the invariant",
                verdict_category="CONTRADICTED", disposition="remove",
                validation_failure="still failing"))
        orch = self._orch()
        out, _ = self._drive(orch, ("NEW", SimpleNamespace(
            succeeded=True, buffer="NEW",
            final_plan=SimpleNamespace(actions=[]),
            last_feedback=[])), rejury_outcomes=[still])
        assert out is None
        assert "f.py" in orch._jury_blocked_paths
        marks = [p for n, p in orch.journal.events
                 if n == "jury_counterexample_discharged"]
        assert marks[0]["verified"] is False
        assert marks[0]["status"] == "rejury_still_contradicted"
        names = [n for n, _ in orch.journal.events]
        assert "jury_enforce_blocked" in names

    def test_a_failed_rejury_never_verifies(self):
        """The re-adjudication itself raising is NOT a verified
        discharge — the fail-closed doctrine (blocks, rejury_failed)."""
        orch = self._orch()
        out, _ = self._drive(orch, ("NEW", SimpleNamespace(
            succeeded=True, buffer="NEW",
            final_plan=SimpleNamespace(actions=[]),
            last_feedback=[])), rejury_raises=True)
        assert out is None
        assert "f.py" in orch._jury_blocked_paths
        marks = [p for n, p in orch.journal.events
                 if n == "jury_counterexample_discharged"]
        assert marks[0]["status"] == "rejury_failed"
        assert marks[0]["verified"] is False

    def test_exhaustion_is_not_a_discharge(self):
        """Control: a re-loop that never passes journals its exhaustion,
        never a discharge, and no re-jury runs."""
        orch = self._orch()
        out, calls = self._drive(orch, (None, None))
        assert out is None
        assert calls == []            # no re-jury without a repair
        names = [n for n, _ in orch.journal.events]
        assert "jury_counterexample_discharged" not in names
        assert "jury_enforce_blocked" in names

    def test_a_failed_rejury_bundle_names_the_failure_no_claims_lead(self):
        """(fails pre-fix): when the re-adjudication raised, the block
        leg still wrote the bundle with a reason ending in '; claims: '
        joined over the empty still-contradicted list — the reviewer
        opened a blocking bundle and found no claim and no reason beyond
        the exception's class name. The failure is the reason; the
        '; claims: ' lead is only for outcomes actually listing claims
        (the exhaustion route fixed the same misleading-empty artifact)."""
        from capybase.jury_enforce import (
            CommentCounterexample, CommentCounterexampleOutcome)
        outcome = CommentCounterexampleOutcome(
            route="comment_counterexample", claim_id="LC7.1",
            lineage_id="LC7", effective_verdict="contradicted",
            reason="disputed claim",
            counterexample=CommentCounterexample(
                lineage_id="LC7", claim_id="LC7.1",
                disputed_claim="the invariant", verdict_category="CONTRADICTED",
                disposition="remove",
                validation_failure="the precise failure to address"))
        orch = self._orch()
        orch._jury_driven_comment_reloop = lambda *a, **k: (
            "NEW", SimpleNamespace(
                succeeded=True, buffer="NEW",
                final_plan=SimpleNamespace(actions=[]),
                last_feedback=[]))

        def _rejury(*a, **k):
            raise RuntimeError("sink down")
        orch._run_jury = _rejury
        captured = {}
        orch._write_jury_review_bundle = (
            lambda path, outcomes, reason_override=None:
            captured.update(reason=reason_override))
        out = Orchestrator._apply_jury_enforcement(
            orch, "f.py", "CONDEMNED", [], [], "python", "orig",
            [outcome], pre_comment_buffer="FROZEN")
        assert out is None
        assert "f.py" in orch._jury_blocked_paths
        assert captured["reason"] == (
            "jury objection survived the comment repair "
            "(re-adjudication raised RuntimeError)")


class TestRR38_103UntestedConsumers:
    """redundant_support counted a producer's consumption over
    decisions never counterfactually re-derived (an unknown policy:
    result None on both sides, so 'no flip') — a deprecation signal
    resting on an undisclosed untested subset (pre-fix:
    repair/model_ladder redundant over 2 consuming decisions, 1 of
    them untested)."""

    def _mixed_journal(self, tmp_path):
        from tests.test_evidence_attribution import _journal
        src = _journal(tmp_path)
        lines = []
        for ln in src.read_text(encoding="utf-8").splitlines():
            d = json.loads(ln)
            if d.get("event_type") == "decision_made" and \
                    "context" in d["payload"].get(
                        "policy_name", "").lower():
                d["payload"]["policy_name"] = "hybrid_v3"
            lines.append(json.dumps(d))
        p = tmp_path / "mixed.jsonl"
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def test_untested_consumers_withhold_and_disclose(self, tmp_path):
        from capybase.evidence_attribution import (attribute,
                                                   render_attribution)
        r = attribute(self._mixed_journal(tmp_path))
        assert r["baseline_agreed"] is True      # one decision evaluable
        assert r["untested_decisions"] == 1
        ml = next(e for e in r["producers"]
                  if e["producer"] == "repair/model_ladder")
        assert ml["decisions_untested"] == 1
        assert ml["redundant_support"] is False
        text = render_attribution(r)
        assert "never counterfactually re-derived" in text
        assert "untested: 1" in text

    def test_fully_tested_redundancy_still_reads(self, tmp_path):
        """Control: with every decision re-derivable the EF7
        measurement stands — the proposal is redundant, nothing
        untested."""
        from tests.test_evidence_attribution import _journal
        from capybase.evidence_attribution import attribute
        r = attribute(_journal(tmp_path))
        assert r["untested_decisions"] == 0
        ml = next(e for e in r["producers"]
                  if e["producer"] == "repair/model_ladder")
        assert ml["decisions_untested"] == 0
        assert ml["redundant_support"] is True


# ---------------------------------------------------------------------------
# E2: the union tier (RF-774)
# ---------------------------------------------------------------------------

class TestRR38_97CallBlocksAxis:
    """The masked view was re-split on its own axis: blanking an
    in-string separator dropped a line break the raw view kept, and
    every later index shifted (pre-fix: blocks erased, or an
    IndexError out of the miner)."""

    @staticmethod
    def _blocks(text):
        from capybase.sibling_evidence import _call_blocks
        return _call_blocks(text.splitlines(keepends=True))

    def test_in_string_separator_keeps_the_blocks(self):
        assert self._blocks(
            'x = "s\u2028t"\nfoo(\n  1)\nbar(\n  2)\n') == \
            [(2, 3), (4, 5)]

    def test_a_short_masked_view_no_longer_crashes(self):
        assert self._blocks(
            "s = 'a\x0cb'  # c\u2029d\nf(\n 1)\n") == [(3, 4)]

    def test_plain_text_unchanged(self):
        """Control: no exotic separator, the same blocks as ever."""
        assert self._blocks("foo(\n  1)\nbar(\n  2)\n") == \
            [(0, 1), (2, 3)]

    def test_the_family_is_mined_past_the_separator(self):
        """End to end: three multi-line sites below a string carrying
        U+2028 still mine as one family."""
        from capybase.sibling_evidence import \
            mine_multiline_call_families
        head = 'MSG = "line\u2028break"\n\n'
        before = after = head
        for n, arg in zip("def", "pqr"):
            before += (f"def m{n}():\n    old_call([\n        {arg},\n"
                       "    ])\n    return 2\n\n")
            after += (f"def m{n}():\n    new_call([\n        {arg},\n"
                      "    ], cfg)\n    return 2\n\n")
        fams = mine_multiline_call_families("s.py", before, after,
                                            min_repeats=3)
        assert [(f.key(), len(f.sites)) for f in fams] == \
            [(("old_call", "new_call", "append:cfg"), 3)]


class TestRR38_98DeriveBlockComma:
    """Inserted trait lines are comma-terminated, but the block's own
    last item need not be (pre-fix: `Clone` then `Serialize,` — an
    invalid meta list certified APPLIED)."""

    def _union(self, cand):
        from capybase.attribute_meta_union import \
            propose_attribute_meta_union
        from capybase.change_accounting import BranchObligation
        return propose_attribute_meta_union(cand, [BranchObligation(
            line="#[derive(Serialize)]",
            status="MISSING", side="replayed", operation="added",
            exclusive=False)])

    def test_bare_last_item_gains_its_comma(self):
        r = self._union("#[derive(\n    Debug,\n    Clone\n)]\nstruct S;\n")
        assert r.text == ("#[derive(\n    Debug,\n    Clone,\n"
                          "    Serialize,\n)]\nstruct S;\n")

    def test_the_comma_lands_before_a_trailing_comment(self):
        r = self._union(
            "#[derive(\n    Debug,\n    Clone // cheap\n)]\nstruct S;\n")
        assert "    Clone, // cheap\n    Serialize,\n" in r.text

    def test_crlf_endings_survive(self):
        r = self._union(
            "#[derive(\r\n    Debug,\r\n    Clone\r\n)]\r\nstruct S;\r\n")
        assert r.text == ("#[derive(\r\n    Debug,\r\n    Clone,\r\n"
                          "    Serialize,\r\n)]\r\nstruct S;\r\n")

    def test_a_rustfmt_block_gains_no_second_comma(self):
        """Control: the trailing comma rustfmt writes is left alone."""
        r = self._union(
            "#[derive(\n    Debug,\n    Clone,\n)]\nstruct S;\n")
        assert r.text == ("#[derive(\n    Debug,\n    Clone,\n"
                          "    Serialize,\n)]\nstruct S;\n")


_USE = "use std::collections::HashMap;"


class TestRR38_99MaskedUseDedup:
    """A commented-out or quoted copy of the use line suppressed the
    genuine insert (pre-fix: None)."""

    def test_a_commented_copy_does_not_suppress(self):
        from capybase.member_lookup import apply_use_line
        out = apply_use_line(f"// {_USE}\nfn main() {{}}\n", _USE)
        assert out == f"// {_USE}\n{_USE}\nfn main() {{}}\n"

    def test_a_quoted_copy_does_not_suppress(self):
        from capybase.member_lookup import apply_use_line
        whole = f'fn main() {{ let s = "{_USE}"; }}\n'
        assert apply_use_line(whole, _USE) == f"{_USE}\n{whole}"

    def test_a_real_pub_use_still_dedups(self):
        """Control: a code occurrence survives the mask verbatim."""
        from capybase.member_lookup import apply_use_line
        assert apply_use_line(f"pub {_USE}\nfn main() {{}}\n",
                              _USE) is None


class TestRR38_100MultilineInnerAttribute:
    """The meta-region scan put the insert on the line after a
    multiline inner attribute's OPENER (pre-fix: inside `#![allow(`
    ... `)]`, and inside a doc string carrying a newline)."""

    def test_insert_lands_after_the_closer(self):
        from capybase.member_lookup import apply_use_line
        whole = "#![allow(\n    dead_code,\n)]\n\nfn main() {}\n"
        assert apply_use_line(whole, _USE) == (
            "#![allow(\n    dead_code,\n)]\n\n" + _USE
            + "\nfn main() {}\n")

    def test_a_bracket_inside_the_attribute_string_does_not_count(self):
        from capybase.member_lookup import apply_use_line
        whole = '#![doc = "a]\nb"]\nfn main() {}\n'
        assert apply_use_line(whole, _USE) == (
            '#![doc = "a]\nb"]\n' + _USE + "\nfn main() {}\n")

    def test_an_unterminated_attribute_declines(self):
        from capybase.member_lookup import apply_use_line
        assert apply_use_line("#![allow(\n    dead_code,\n",
                              _USE) is None

    def test_a_one_line_attribute_unchanged(self):
        """Control: the single-line inner attribute keeps today's seat."""
        from capybase.member_lookup import apply_use_line
        assert apply_use_line(
            "#![allow(dead_code)]\n\nfn main() {}\n", _USE) == (
            "#![allow(dead_code)]\n\n" + _USE + "\nfn main() {}\n")


class TestRR38_22NestedContainerScope:
    """The candidate-side collision scan bound the FIRST container head
    above the close (no depth, no mask): a nested `mod` hijacked the
    scope — the destination's direct child went unchecked (a duplicate
    inserted certified APPLIED) and the nested module's own interior
    was over-flagged (valid resolves declined)."""

    _OTHER = ("mod foo {\n"
              "    fn helper() {\n"
              "        1\n"
              "    }\n"
              "}\n")

    def _union(self, cand):
        from capybase.change_accounting import BranchObligation
        from capybase.keyed_item_union import propose_keyed_item_union
        return propose_keyed_item_union(
            cand, [BranchObligation(
                line="    fn helper() {",
                status="MISSING", side="replayed",
                operation="added", exclusive=False)],
            other_side_text=self._OTHER)

    def test_a_direct_child_collides_despite_the_nested_mod(self):
        r = self._union(
            "mod foo {\n"
            "    fn helper() {}\n"
            "    mod bar {\n"
            "        fn other() {}\n"
            "    }\n"
            "}\n")
        assert r.status != "APPLIED"
        assert r.text.count("fn helper") == 1

    def test_a_nested_module_is_a_different_path(self):
        """`fn helper` only inside `mod bar` — the old scan flagged the
        inner interior and declined a valid resolve."""
        r = self._union(
            "mod foo {\n"
            "    fn keep() {}\n"
            "    mod bar {\n"
            "        fn helper() {}\n"
            "    }\n"
            "}\n")
        assert r.status == "APPLIED"
        assert r.text.count("fn helper") == 2   # bar's own + the new one

    def test_the_flat_container_still_inserts(self):
        """Control: no helper anywhere in the destination."""
        r = self._union("mod foo {\n    fn keep() {}\n}\n")
        assert r.status == "APPLIED"
        assert r.text.count("fn helper") == 1
