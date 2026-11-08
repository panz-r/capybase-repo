"""RR39 Extension IV pins (REVIEW-REPORT-27 §17, RR39-87..92).

Every victim was live-probed through the real production entries
before the fix (probe transcript in the session); all pins were
stash-verified RED pre-fix with the controls green both sides.
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from capybase.change_accounting import BranchObligation, classify_channel


def _ob(line: str) -> BranchObligation:
    return BranchObligation(line=line, channel=classify_channel(line),
                            status="MISSING", side="replayed",
                            operation="added", exclusive=False)


# ---------------------------------------------------------------------------
# RR39-87: upstream_check._lines kept CRLF carriage returns while the
# postimage arrives ending-stripped from the patch parser — the L2/L3
# block equality could never hold on a CRLF repository.
# ---------------------------------------------------------------------------

class TestRR39_87UpstreamCrlf:

    def test_exact_postimage_on_a_crlf_target(self):
        """L2: a CRLF target satisfies a verbatim (ending-free)
        postimage at EXACT_POSTIMAGE (pre-fix: declined — every line
        of the hay carried a trailing "\\r")."""
        from capybase.upstream_check import (
            _lines, check_obligation_upstream, UpstreamEvidenceLevel)
        crlf = "mod x;\r\n\r\nfn cfg() -> u32 {\r\n    7\r\n}\r\n"
        assert _lines(crlf)[:3] == ["mod x;", "", "fn cfg() -> u32 {"]
        ob = NS(obligation_id="o1", path="a.rs", operation="REPLACE",
                preimage=(), postimage=("fn cfg() -> u32 {", "    7", "}"),
                state=None, target_span=None)
        v = check_obligation_upstream(ob, target_texts={"a.rs": crlf})
        assert v.satisfied is True
        assert v.level is UpstreamEvidenceLevel.EXACT_POSTIMAGE
        # controls: the LF target and the missing file keep their laws
        lf = "mod x;\n\nfn cfg() -> u32 {\n    7\n}\n"
        assert check_obligation_upstream(
            ob, target_texts={"a.rs": lf}).satisfied is True
        assert _lines(None) == []          # RR14-23 stands

    def test_mapped_transformation_on_a_crlf_target(self):
        """L3: the adapted-block match under an old->new rewrite on a
        CRLF target (pre-fix: declined on the same "\\r" mismatch)."""
        from capybase.upstream_check import check_obligation_upstream, \
            UpstreamEvidenceLevel
        crlf = "mod x;\r\n\r\nfn new_fn() -> u32 {\r\n    7\r\n}\r\n"
        ob = NS(obligation_id="o1", path="a.rs", operation="REPLACE",
                preimage=(), postimage=("fn old_fn() -> u32 {", "    7", "}"),
                state=None, target_span=None)
        t = NS(old_symbol="old_fn", new_symbol="new_fn")
        v = check_obligation_upstream(ob, target_texts={"a.rs": crlf},
                                      transformations=(t,))
        assert v.satisfied is True
        assert v.level is UpstreamEvidenceLevel.MAPPED_TRANSFORMATION


# ---------------------------------------------------------------------------
# RR39-88: adapters/parsers._extract_fenced was blind to single-line
# inline fences (```json {...}```) — returned None or gathered the
# interstitial prose as the payload. Already fixed with RR39-80's leg
# (Extension III); these pins guard the parser seat directly, not via
# the streaming reader.
# ---------------------------------------------------------------------------

class TestRR39_88SingleLineFenceExtraction:

    def test_extract_fenced_single_line_pair(self):
        from capybase.adapters.parsers import _extract_fenced
        assert _extract_fenced('```json {"status": "ok"}```') == \
            '{"status": "ok"}'
        # bare (no language tag) single-line pair
        assert _extract_fenced('```{"a": 1}```') == '{"a": 1}'

    def test_parse_resolution_json_single_line_fence(self):
        from capybase.adapters.parsers import parse_resolution_json
        got, warns = parse_resolution_json(
            'sure ```json {"resolved_text": "ok"}``` done')
        assert got == {"resolved_text": "ok"}
        assert not any("fence" in w for w in warns)

    def test_multiline_fence_still_extracts(self):
        from capybase.adapters.parsers import _extract_fenced
        assert _extract_fenced(
            '```json\n{"a": 1}\n```') == '{"a": 1}'


# ---------------------------------------------------------------------------
# RR39-89: lineage_progress_key carried the ROUND-DIFFERENTIAL
# repair_scope_growth at slot 4, ahead of severity — a stalled repair
# that merely touched fewer files read as strict lexicographic
# progress and evaded the stall detector. The scope metric now rides
# as the TAIL as a monotone cumulative footprint.
# ---------------------------------------------------------------------------

class TestRR39_89ScopeTailOrder:

    def test_stalled_round_with_smaller_footprint_stalls(self):
        """The finding's exact shape: identical diagnostics, the
        footprint merely touched fewer files THIS round (pre-fix:
        (1,0,0,0,0,2) < (1,0,0,0,2,2) -> CONTINUE)."""
        from capybase.repair_loop import lineage_progress_key, LoopState
        prev = lineage_progress_key(persistent_roots=1,
                                    unrelated_new_roots=0,
                                    severity_weight=2, cumulative_scope=2)
        stalled = lineage_progress_key(persistent_roots=1,
                                       unrelated_new_roots=0,
                                       severity_weight=2,
                                       cumulative_scope=3)
        assert not stalled < prev
        st = LoopState()
        st.record("fp1", prev)
        assert st.post_repair_verdict(stalled, prev) == "stall"

    def test_genuine_root_elimination_still_continues(self):
        """The tail never masks real progress: the persistent root
        dropped, the cumulative footprint grew — CONTINUE."""
        from capybase.repair_loop import lineage_progress_key, LoopState
        prev = lineage_progress_key(persistent_roots=1,
                                    unrelated_new_roots=0,
                                    severity_weight=2, cumulative_scope=2)
        better = lineage_progress_key(persistent_roots=0,
                                      unrelated_new_roots=0,
                                      severity_weight=0,
                                      cumulative_scope=5)
        st = LoopState()
        st.record("fp1", prev)
        assert st.post_repair_verdict(better, prev) == "continue"

    def test_the_vector_order_is_severity_then_cumulative(self):
        from capybase.repair_loop import lineage_progress_key
        k = lineage_progress_key(persistent_roots=1, unrelated_new_roots=2,
                                 unsatisfied_obligations=3,
                                 unresolved_residuals=4,
                                 severity_weight=5, cumulative_scope=7)
        assert k == (1, 2, 3, 4, 5, 7)

    def test_delta_progress_key_feeds_the_cumulative_tail(self):
        from capybase.repair_loop import RootLineage, delta_progress_key
        lin = RootLineage(original=(("a.py", "foo"),))
        d = NS(root_new_diagnostics=[
            NS(path="a.py", symbol="foo", severity="error")])
        k = delta_progress_key(d, lineage=lin, cumulative_scope=3)
        assert k == (1, 0, 0, 0, 2, 3)


# ---------------------------------------------------------------------------
# RR39-90: named_field_union's backward header walk masked each line
# in isolation — a multi-line block comment's interior closer counted
# as CODE, the brace depth went positive, and the walk aborted.
# ---------------------------------------------------------------------------

class TestRR39_90NamedFieldMultiLineComment:

    def test_multiline_block_comment_between_field_and_header(self):
        """A `/* ... } ... */` spanning lines above the field no
        longer aborts the walk (pre-fix: NOT_APPLICABLE)."""
        from capybase.named_field_union import propose_named_field_union
        from capybase.import_union import STATUS_APPLIED
        resolved = "struct Client {\n    url: String,\n}\n"
        other = ("struct Client {\n"
                 "    url: String,\n"
                 "    /*\n"
                 "     * legacy retry knob:\n"
                 "     * } <- closer only\n"
                 "     */\n"
                 "    retries: u32,\n"
                 "}\n")
        r = propose_named_field_union(
            resolved, [_ob("    retries: u32,")], other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "retries: u32," in r.text

    def test_single_line_block_comment_control_stands(self):
        """RR18-42's own law: the braces inside a SINGLE-LINE block
        comment never counted (the per-line mask saw its opener)."""
        from capybase.named_field_union import propose_named_field_union
        from capybase.import_union import STATUS_APPLIED
        resolved = "struct Client {\n    url: String,\n}\n"
        other = ("struct Client {\n"
                 "    url: String,\n"
                 "    /* } <- closer only */\n"
                 "    retries: u32,\n"
                 "}\n")
        r = propose_named_field_union(
            resolved, [_ob("    retries: u32,")], other_side_text=other)
        assert r.status == STATUS_APPLIED


# ---------------------------------------------------------------------------
# RR39-91: attribute_meta_union's stack walks recognized line
# comments only — a block comment between the attribute stack and the
# item became the ANCHOR (context side) or broke the walk-up
# (candidate side), and the union declined.
# ---------------------------------------------------------------------------

class TestRR39_91AttributeBlockComment:

    def test_block_comment_in_context_stack(self):
        """The anchor is `pub struct Foo;`, not `/* keep me */`
        (pre-fix: NOT_APPLICABLE — the comment text was hunted in the
        candidate)."""
        from capybase.attribute_meta_union import propose_attribute_meta_union
        from capybase.import_union import STATUS_APPLIED
        resolved = "#[derive(Debug)]\npub struct Foo;\n"
        other = "#[derive(Clone)]\n/* keep me */\npub struct Foo;\n"
        r = propose_attribute_meta_union(
            resolved, [_ob("#[derive(Clone)]")], other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "derive(Debug, Clone)]" in r.text

    def test_block_comment_in_candidate_stack(self):
        """The candidate's walk-up rides the block comment to the
        derive above it (pre-fix: broke AT the comment and orphaned
        the derive — the context carries no comment, so the anchor
        is the declaration and the walk-up is the decider)."""
        from capybase.attribute_meta_union import propose_attribute_meta_union
        from capybase.import_union import STATUS_APPLIED
        resolved = "#[derive(Debug)]\n/* note */\npub struct Foo;\n"
        other = "#[derive(Clone)]\npub struct Foo;\n"
        r = propose_attribute_meta_union(
            resolved, [_ob("#[derive(Clone)]")], other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "derive(Debug, Clone)]" in r.text

    def test_multiline_block_comment_continuation_rides(self):
        """`*`-continuation lines of a multi-line block comment ride
        the context stack (pre-fix: the anchor was the `/*` opener
        line's text — absent from the candidate, the union
        declined)."""
        from capybase.attribute_meta_union import propose_attribute_meta_union
        from capybase.import_union import STATUS_APPLIED
        resolved = "#[derive(Debug)]\npub struct Foo;\n"
        other = ("#[derive(Clone)]\n/*\n"
                 " * docs for Foo\n"
                 " */\npub struct Foo;\n")
        r = propose_attribute_meta_union(
            resolved, [_ob("#[derive(Clone)]")], other_side_text=other)
        assert r.status == STATUS_APPLIED
        assert "derive(Debug, Clone)]" in r.text


# ---------------------------------------------------------------------------
# RR39-92: block_insertion._net_braces masked each line in isolation —
# a multi-line block comment's interior `{` counted as CODE, the
# balanced block read brace-deficient, and the closer absorption
# stole the ENCLOSING scope's `}` into the transplant.
# ---------------------------------------------------------------------------

class TestRR39_92BlockInsertionCommentBrace:

    def test_multiline_comment_brace_does_not_absorb_the_closer(self):
        """A block whose interior comment opens a multi-line `/*`
        carrying `{` stays balanced: no absorption, exactly ONE `}`
        in the splice (pre-fix: the enclosing closer was stolen and
        the insertion failed the imbalance gate — BLOCKED)."""
        from capybase.block_insertion import propose_block_insertion
        from capybase.import_union import STATUS_APPLIED
        resolved = "fn work() {\n    setup();\n}\n"
        other = ("fn work() {\n"
                 "    setup();\n"
                 "    run_core();\n"
                 "    /*\n"
                 "     * template: struct {\n"
                 "     */\n"
                 "    finish();\n"
                 "}\n")
        r = propose_block_insertion(
            resolved, [_ob("    run_core();"), _ob("    finish();")],
            base_text="fn work() {\n    setup();\n}\n",
            other_side_text=other, language="rust")
        assert r.status == STATUS_APPLIED
        # the comment's own `{` rides verbatim; the fn's single
        # closer was not stolen into the transplant
        assert "template: struct {" in r.text
        assert r.text.count("}") == 1
        assert "run_core();" in r.text and "finish();" in r.text

    def test_balanced_block_control_never_absorbs(self):
        """The RR-F-31 law stands: a balanced block's following `}` is
        the ENCLOSING scope's closer and is never absorbed."""
        from capybase.block_insertion import propose_block_insertion
        from capybase.import_union import STATUS_APPLIED
        resolved = "fn work() {\n    setup();\n}\n"
        other = ("fn work() {\n"
                 "    setup();\n"
                 "    run_core();\n"
                 "}\n")
        r = propose_block_insertion(
            resolved, [_ob("    run_core();")],
            base_text="fn work() {\n    setup();\n}\n",
            other_side_text=other, language="rust")
        assert r.status == STATUS_APPLIED
        assert r.text.count("}") == 1
