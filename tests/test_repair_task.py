"""P36 (S29-235): the LLM repair problem — the prompt contract, the
typed transformation vocabulary, and its guarded application.
"""

from __future__ import annotations

import json

from capybase.causal_validation import Diagnostic
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)
# (RR53-07 — corrected from RR53-14 by RR55-08: REVIEW-REPORT-41
# files this seat under RR53-07, and the landing commit's own
# RR53-07 list carries it; the marker cited the wrong finding)
# a byte-identical duplicate of the block above stood here
from capybase.repair_task import (
    TypedTransform,
    apply_typed_transform,
    build_repair_prompt,
    parse_transform_response,
)

T_MANAGER = (
    "class DatabaseManager:\n"
    "    def HasDefaultDatabase(self):\n"
    "        return 'default'\n"
)
C_MANAGER = (
    "class DatabaseManager:\n"
    "    def GetDefaultDatabase(self):\n"
    "        return 'default'\n"
)
T_CALLER = C_CALLER = (
    "from manager import DatabaseManager\n"
    "\n"
    "def describe(m):\n"
    "    return m.HasDefaultDatabase()\n"
)


def _duckdb():
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    texts = {"manager.py": C_MANAGER, "caller.py": C_CALLER}
    targets = {"manager.py": T_MANAGER, "caller.py": T_CALLER}
    diag = Diagnostic(tool="gcc", message="'DatabaseManager' has no "
                      "member 'HasDefaultDatabase'; did you mean "
                      "'GetDefaultDatabase'?",
                      symbol="HasDefaultDatabase", path="caller.py", line=4)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:HasDefaultDatabase", candidate_texts=texts)
    return cluster, g, diag, texts, targets


def test_prompt_carries_the_r5_sections():
    cluster, _, diag, _, _ = _duckdb()
    p = build_repair_prompt(
        cluster, diag,
        obligation_notes={"PC-1": "preserve the replay-side manager "
                                  "behavior"},
        commit_diff="diff --git a/manager.py b/manager.py\n...")
    for section in (
            "## The replay obligation this repair must preserve",
            "PC-1: preserve the replay-side manager behavior",
            "## What the candidate introduced",
            "before:", "after:",
            "## The NEW diagnostic (proven candidate-caused)",
            "HasDefaultDatabase",
            "## The allowed repair region",
            "why it is here",
            "REPLACE_SYMBOL",
            "DELETE_STALE_CALL",
            "FREEFORM",
            "## The broader commit diff",
            "Propose the minimal repair now",
    ):
        assert section in p, f"missing prompt section: {section}"
    # never a re-merge: the ask says so
    assert "NOT a re-merge" in p


def test_prompt_stays_in_cluster():
    cluster, _, diag, texts, _ = _duckdb()
    p = build_repair_prompt(cluster, diag)
    assert "manager.py" in p and "caller.py" in p
    # an unrelated file's content must not appear (there is none here —
    # assert the allowed region lists exactly the cluster's files)
    allowed = [ln for ln in p.splitlines() if ln.startswith("### ")]
    assert [ln[4:].split(" ")[0] for ln in allowed] == \
        list(cluster.file_paths)


def test_parse_transform_response_valid_and_invalid():
    good = ('```json\n{"kind": "REPLACE_SYMBOL", "file": "caller.py", '
            '"symbol": "HasDefaultDatabase", "replacement": '
            '"GetDefaultDatabase", "rationale": "the rename"}\n```')
    tt = parse_transform_response(good)
    assert tt is not None and tt.kind == "REPLACE_SYMBOL"
    assert tt.symbol == "HasDefaultDatabase"
    assert parse_transform_response(
        '{"kind": "NUKE_EVERYTHING"}') is None      # outside vocabulary
    assert parse_transform_response("not json at all") is None
    assert parse_transform_response("") is None
    assert parse_transform_response('{"kind": "FREEFORM"}') is not None


def test_replace_symbol_applies_with_guard():
    cluster, g, _, texts, _ = _duckdb()
    tt = parse_transform_response(
        '{"kind": "REPLACE_SYMBOL", "file": "caller.py", "symbol": '
        '"HasDefaultDatabase", "replacement": "GetDefaultDatabase"}')
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.file == "caller.py"
    assert "GetDefaultDatabase" in app.new_text
    assert app.mechanism == "typed_REPLACE_SYMBOL"
    assert "model-proposed" in app.evidence[0]


def test_replace_symbol_guard_declines_live_symbols():
    """The S29-243 lesson carried into the typed layer: an unscoped
    rewrite of a name still defined in the candidate declines."""
    c_mgr = ("class A:\n    def meth(self):\n        return 1\n"
             "class M:\n    def GetDefaultDatabase(self):\n"
             "        return 2\n")
    caller = ("from mgr import A, M\n"
              "def f(a, m):\n"
              "    return a.meth() + m.GetDefaultDatabase()\n")
    texts = {"mgr.py": c_mgr, "caller.py": caller}
    edit = CandidateEdit(id="mgr.py:1-1", file="mgr.py", span=(1, 1),
                         before="class A:", after="class A:",
                         provenance="resolver")
    diag = Diagnostic(tool="gcc", message="'A' has no member 'meth2'",
                      symbol="meth2", path="caller.py", line=3)
    g = build_repair_graph(candidate_texts=texts,
                           target_texts=dict(texts), edits=[edit],
                           new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:meth2",
                                     candidate_texts=texts)
    tt = parse_transform_response(
        '{"kind": "REPLACE_SYMBOL", "file": "caller.py", "symbol": '
        '"meth", "replacement": "other"}')
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is None
    assert "still defined" in reason
    # ...but the SCOPED form applies (explicit lines are the model's
    # assertion of exactly which occurrences are stale)
    tt2 = parse_transform_response(
        '{"kind": "REPLACE_SYMBOL", "file": "caller.py", "symbol": '
        '"meth", "replacement": "other", "lines": [3]}')
    app2, r2 = apply_typed_transform(tt2, cluster, g, texts)
    assert app2 is not None, r2
    assert "a.other()" in app2.new_text


def test_update_call_and_delete_stale_call():
    cluster, g, _, texts, _ = _duckdb()
    tt = parse_transform_response(
        '{"kind": "UPDATE_CALL", "file": "caller.py", "old_call": '
        '"m.HasDefaultDatabase()", "new_call": '
        '"m.GetDefaultDatabase()"}')
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert "m.GetDefaultDatabase()" in app.new_text

    tt_del = parse_transform_response(
        '{"kind": "DELETE_STALE_CALL", "file": "caller.py", '
        '"old_call": "m.HasDefaultDatabase()", "new_call": ""}')
    app2, _ = apply_typed_transform(tt_del, cluster, g, texts)
    assert app2 is not None
    assert "HasDefaultDatabase" not in app2.new_text

    tt_missing = parse_transform_response(
        '{"kind": "UPDATE_CALL", "file": "caller.py", "old_call": '
        '"nope()", "new_call": "x()"}')
    app3, r3 = apply_typed_transform(tt_missing, cluster, g, texts)
    assert app3 is None and "not found" in r3


def test_rr_n51_multiline_call_changed_lines():
    """RR-N-51: a multi-line old_call matches NO single line, so the
    old per-line containment scan returned an EMPTY changed_lines —
    verify_repair_plan then rejected the whole plan ("declares no
    changed lines") despite the substitution having succeeded. The
    coordinates now come from the character offset (REPLACE_REGION's
    law): the call spanning lines 2-5 declares exactly (2, 3, 4, 5)."""
    import json as _json
    cluster, g, _, texts, _ = _duckdb()
    texts["caller.py"] = (
        "def f():\n"
        "    m.HasDefaultDatabase(\n"
        "        arg1,\n"
        "        arg2,\n"
        "    )\n"
    )
    old = "m.HasDefaultDatabase(\n        arg1,\n        arg2,\n    )"
    new = "m.GetDefaultDatabase(\n        arg1,\n        arg2,\n    )"
    tt = parse_transform_response(_json.dumps(
        {"kind": "UPDATE_CALL", "file": "caller.py",
         "old_call": old, "new_call": new}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.changed_lines == (2, 3, 4, 5)
    assert "m.GetDefaultDatabase(" in app.new_text


def test_rr_n51_multiline_call_every_site_declared():
    """replace() is GLOBAL — when the same multi-line call appears at
    two sites, both sites' spans change in new_text and both must be
    declared (the first-occurrence-only span would under-declare the
    verifier's line budget)."""
    import json as _json
    cluster, g, _, texts, _ = _duckdb()
    texts["caller.py"] = (
        "def f():\n"
        "    m.HasDefaultDatabase(\n        a,\n    )\n"
        "def g():\n"
        "    m.HasDefaultDatabase(\n        a,\n    )\n"
    )
    old = "m.HasDefaultDatabase(\n        a,\n    )"
    tt = parse_transform_response(_json.dumps(
        {"kind": "UPDATE_CALL", "file": "caller.py", "old_call": old,
         "new_call": "m.GetDefaultDatabase(\n        a,\n    )"}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.changed_lines == (2, 3, 4, 6, 7, 8)
    assert app.new_text.count("m.GetDefaultDatabase(") == 2


def test_rr_n51_multiline_delete_stale_call():
    """The deletion shape shares the coordinate law: a multi-line
    stale call's full span is declared (pre-fix: empty tuple, the
    plan rejected despite the removal having succeeded)."""
    import json as _json
    cluster, g, _, texts, _ = _duckdb()
    texts["caller.py"] = (
        "def f():\n"
        "    m.HasDefaultDatabase(\n        a,\n    )\n"
    )
    old = "m.HasDefaultDatabase(\n        a,\n    )"
    tt = parse_transform_response(_json.dumps(
        {"kind": "DELETE_STALE_CALL", "file": "caller.py",
         "old_call": old, "new_call": ""}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.changed_lines == (2, 3, 4)
    assert "HasDefaultDatabase" not in app.new_text


def test_rr_n73_multiline_call_plan_verifies_clean():
    """RR-N-73 witness (dispositioned ALREADY-FIXED by RR-N-51; the
    report quotes the pre-RR-N-51 per-line scan — git show 16f5b2d^
    carries 'if tt.old_call in ln]' verbatim). RR-N-51's pins freeze
    the apply-level coordinate law; this closes the loop at the seat
    where the report's rejection actually fires — verify_plan: a
    multi-line UPDATE_CALL plan must carry NO 'declares no changed
    lines' reason (pre-RR-N-51 the empty tuple died exactly there,
    unconditionally declining every multi-line call repair)."""
    from capybase.cluster_repair import build_repair_plan, verify_plan
    import json as _json
    cluster, g, _, texts, _ = _duckdb()
    texts["caller.py"] = (
        "def f():\n"
        "    m.HasDefaultDatabase(\n        arg1,\n    )\n"
    )
    old = "m.HasDefaultDatabase(\n        arg1,\n    )"
    new = "m.GetDefaultDatabase(\n        arg1,\n    )"
    tt = parse_transform_response(_json.dumps(
        {"kind": "UPDATE_CALL", "file": "caller.py",
         "old_call": old, "new_call": new}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    plan = build_repair_plan(
        [app], origin="probe", scope=("caller.py", "manager.py"),
        expected_effect="the renamed call applied")
    reasons = verify_plan(plan, texts, [], max_changed_lines=12)
    assert not any("declares no changed lines" in r for r in reasons), reasons
    assert reasons == [], reasons


def test_outside_cluster_file_rejected():
    cluster, g, _, texts, _ = _duckdb()
    tt = parse_transform_response(
        '{"kind": "REPLACE_SYMBOL", "file": "outsider.py", "symbol": '
        '"HasDefaultDatabase", "replacement": "GetDefaultDatabase"}')
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is None and "outside the repair cluster" in reason


def test_signature_kinds_decline_honestly():
    cluster, g, _, texts, _ = _duckdb()
    for kind in ("EXTEND_SIGNATURE", "ADD_ARGUMENT",
                 "CHANGE_MEMBER_ACCESS"):
        tt = parse_transform_response(
            '{"kind": "%s", "file": "manager.py"}' % kind)
        app, reason = apply_typed_transform(tt, cluster, g, texts)
        assert app is None
        assert "P35" in reason


def test_freeform_requires_complete_file():
    cluster, g, _, texts, _ = _duckdb()
    tt = parse_transform_response(
        '{"kind": "FREEFORM", "file": "caller.py", "code": ""}')
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is None and "complete repaired file" in reason
    fixed = C_CALLER.replace("HasDefaultDatabase", "GetDefaultDatabase")
    tt2 = parse_transform_response(
        json.dumps({"kind": "FREEFORM", "file": "caller.py",
                    "code": fixed}))
    app2, r2 = apply_typed_transform(tt2, cluster, g, texts)
    assert app2 is not None, r2
    assert "GetDefaultDatabase" in app2.new_text
    assert app2.changed_lines == (4,)


# ---------------------------------------------------------------------------
# P59 (S29-253): FREEFORM demotion — the last rung under a small REAL
# diff budget; the SAME plan verifier still applies downstream.
# ---------------------------------------------------------------------------

def test_p59_freeform_budget_is_a_real_line_diff():
    """The budget measures difflib opcodes, not positional zip: ONE
    insertion near the top of a long file is ONE changed line — the old
    zip comparison counted every line after the insertion point and
    would have misjudged the same repair."""
    cluster, g, _, texts, _ = _duckdb()
    lines = [f"line {i}" for i in range(1, 51)]
    big = dict(texts)
    big["caller.py"] = "\n".join(lines) + "\n"
    inserted = lines[:2] + ["def helper():", "    return 0"] + lines[2:]
    tt = TypedTransform(kind="FREEFORM", file="caller.py",
                        code="\n".join(inserted) + "\n",
                        rationale="add a helper")
    app, reason = apply_typed_transform(tt, cluster, g, big)
    assert app is not None, reason
    assert app.changed_lines == (3, 4)      # the insertion, exactly
    assert "+2/-0" in app.evidence[0]


def test_p59_freeform_over_budget_declines():
    """A whole-file rewrite beyond the budget is an honest DECLINE (the
    reason carries the measured size), never a silent trim."""
    cluster, g, _, texts, _ = _duckdb()
    lines = [f"line {i}" for i in range(1, 51)]
    big = dict(texts)
    big["caller.py"] = "\n".join(lines) + "\n"
    rewritten = [f"LINE {i}" for i in range(1, 51)]
    tt = TypedTransform(kind="FREEFORM", file="caller.py",
                        code="\n".join(rewritten) + "\n",
                        rationale="rewrite everything")
    app, reason = apply_typed_transform(tt, cluster, g, big)
    assert app is None
    assert "budget" in reason and "100 changed lines" in reason


def test_p59_freeform_rides_the_plan_verifier():
    """The SAME plan verifier clause: a FREEFORM application flows into
    build_repair_plan + verify_plan like every other operation — the
    no-op guard rejects a payload equal to the candidate text even
    though the diff budget passed it."""
    from capybase.cluster_repair import build_repair_plan, verify_plan
    cluster, g, _, texts, _ = _duckdb()
    tt = TypedTransform(kind="FREEFORM", file="caller.py",
                        code=texts["caller.py"], rationale="no change")
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason          # diff 0 is within the budget
    plan = build_repair_plan([app], origin="model",
                             scope=tuple(sorted(cluster.file_paths)),
                             expected_effect="eliminate D0")
    assert plan is not None
    reasons = verify_plan(plan, texts, [])
    assert any("no-op" in r for r in reasons)


def test_p59_freeform_pure_deletion_declares_the_seam():
    """The S29-269 review's interaction find: a payload that only
    DELETES lines produces no new-text line numbers from the opcodes —
    the old touched-set left the application with no declared changed
    lines and the plan verifier's presence check rejected an otherwise
    valid repair. The deletion now declares its seam line, and the
    plan verifies clean end to end."""
    from capybase.cluster_repair import build_repair_plan, verify_plan
    cluster, g, _, texts, _ = _duckdb()
    lines = [f"line {i}" for i in range(1, 21)]
    big = dict(texts)
    big["caller.py"] = "\n".join(lines) + "\n"
    tt = TypedTransform(kind="FREEFORM", file="caller.py",
                        code="\n".join(lines[:6]) + "\n",
                        rationale="drop the stale block")
    app, reason = apply_typed_transform(tt, cluster, g, big)
    assert app is not None, reason          # +0/-14, within the budget
    assert app.changed_lines == (6,)        # the seam, declared
    plan = build_repair_plan([app], origin="model",
                             scope=tuple(sorted(cluster.file_paths)),
                             expected_effect="eliminate D0")
    assert plan is not None
    assert verify_plan(plan, big, []) == []



def test_parse_survives_trailing_prose_with_braces():
    """A valid object followed by model prose containing braces must
    parse (the greedy regex used to swallow the prose and fail)."""
    resp = ('{"kind": "REPLACE_SYMBOL", "file": "caller.py", "symbol": '
            '"old", "replacement": "new"}\n'
            'I chose this because the rename is evident {see the diff}.')
    tt = parse_transform_response(resp)
    assert tt is not None and tt.replacement == "new"


def test_prompt_template_json_contract_is_well_formed():
    """The header's example object is the model's parsing contract —
    with placeholders filled it must be VALID JSON (the review found a
    misplaced quote: '"<identifier>, ')."""
    from capybase.repair_task import _PROMPT_HEADER
    # the object block: from the {"kind" line to the lone closing }
    lines = _PROMPT_HEADER.splitlines()
    i0 = next(i for i, ln in enumerate(lines)
              if ln.lstrip().startswith('{"kind"'))
    i1 = next(i for i, ln in enumerate(lines)
              if ln.rstrip().endswith("}"))
    block = [ln.split("//")[0] for ln in lines[i0:i1 + 1]]
    blob = " ".join(block)
    for placeholder, value in (
            ("<REPLACE_SYMBOL | UPDATE_CALL | CHANGE_MEMBER_ACCESS | "
             "EXTEND_SIGNATURE | ADD_ARGUMENT | DELETE_STALE_CALL | "
             "REPLACE_REGION | FREEFORM>", "REPLACE_SYMBOL"),
            ("<one of the allowed files>", "f.py"),
            ("<identifier>", "x"),
            ("<exact call text>", "x()"),
            ("<replacement text>", "x()"),
            ("<only for FREEFORM: the complete repaired file>", "x"),
            ("<one line>", "x"),
    ):
        blob = blob.replace(placeholder, value)
    assert "<" not in blob and ">" not in blob, \
        f"unfilled placeholder remains: {blob}"
    parsed = json.loads(blob)
    assert parsed["kind"] == "REPLACE_SYMBOL"
    assert parsed["lines"] == [3, 7]
    assert '"<identifier>, ' not in _PROMPT_HEADER


# ---------------------------------------------------------------------------
# P56 (S29-253): REPLACE_REGION — the exact-span rung between semantic
# transforms and whole-file FREEFORM.
# ---------------------------------------------------------------------------

def _rr_cluster(texts):
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="x", after="y", provenance="resolver")
    diag = Diagnostic(tool="gcc", message="boom", symbol="x",
                      path="caller.py", line=4)
    g = build_repair_graph(candidate_texts=texts,
                           target_texts=dict(texts), edits=[edit],
                           new_diagnostics=[diag])
    cluster = extract_repair_cluster(
        g, "D0:caller.py:x", candidate_texts=texts)
    return cluster, g


def test_replace_region_exact_span_applies():
    caller = "from manager import DatabaseManager\nprint(m.old_call(1))\n"
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "m.old_call(1)", "new_text": "m.new_call(1)",
        "occurrence": 1, "rationale": "the renamed API"}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.mechanism == "typed_REPLACE_REGION"
    assert "m.new_call(1)" in app.new_text
    assert app.changed_lines == (2,)
    # the rewrites pair rides for the obligation guard
    assert app.rewrites == (("m.old_call(1)", "m.new_call(1)"),)


def test_replace_region_occurrence_indexing():
    caller = "use()\nuse()\n"
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "use()", "new_text": "use_v2()",
        "occurrence": 2}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.new_text == "use()\nuse_v2()\n"     # only the 2nd changed


def test_replace_region_occurrence_beyond_count_declines():
    caller = "use()\n"
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "use()", "new_text": "v2()", "occurrence": 3}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is None and "only 1" in reason


def test_replace_region_missing_preimage_declines():
    caller = "use()\n"
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "NOT PRESENT", "new_text": "v2()"}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is None and "preimage not found" in reason


def _rr_cluster_with_texts(texts):
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import (
        CandidateEdit, build_repair_graph, extract_repair_cluster)
    edit = CandidateEdit(id="manager.py:1-1", file="manager.py",
                         span=(1, 1), before="x", after="y",
                         provenance="resolver")
    diag = Diagnostic(tool="gcc", message="boom", symbol="x",
                      path="caller.py", line=2)
    g = build_repair_graph(candidate_texts=texts,
                           target_texts=dict(texts), edits=[edit],
                           new_diagnostics=[diag])
    return (extract_repair_cluster(g, "D0:caller.py:x",
                                   candidate_texts=texts), g)


def test_replace_region_malformed_occurrence_declines():
    """A garbage occurrence value must decline the whole response —
    it can never silently become 0 (replace-ALL)."""
    assert parse_transform_response(
        '{"kind": "REPLACE_REGION", "file": "f", "old_text": "a", '
        '"new_text": "b", "occurrence": "two"}') is None
    assert parse_transform_response(
        '{"kind": "REPLACE_REGION", "file": "f", "old_text": "a", '
        '"new_text": "b", "occurrence": true}') is None
    assert parse_transform_response(
        '{"kind": "REPLACE_REGION", "file": "f", "old_text": "a", '
        '"new_text": "b", "occurrence": -2}') is None
    assert parse_transform_response(
        '{"kind": "REPLACE_REGION", "file": "f", "old_text": "a", '
        '"new_text": "b", "occurrence": 2}') is not None


# ---------------------------------------------------------------------------
# RR-N-70: replace-all declares the exact union, not first-to-last
# ---------------------------------------------------------------------------

def test_rr_n70_replace_all_declares_exact_union():
    """RR-N-70: occurrence=0 charged every UNTOUCHED intervening line —
    the changed_lines range spanned the FIRST occurrence's line to the
    LAST's (two single-line sites at lines 2 and 10 declared 2..10,
    nine lines for a two-line edit). The declaration is now the exact
    union of every occurrence's span."""
    caller = (
        "from manager import DatabaseManager\n"      # 1
        "use(m.old_call(1))\n"                        # 2
        "def pad():\n"                                # 3
        "    a = 1\n"                                 # 4
        "    b = 2\n"                                 # 5
        "    c = 3\n"                                 # 6
        "    d = 4\n"                                 # 7
        "    e = 5\n"                                 # 8
        "    f = 6\n"                                 # 9
        "use(m.old_call(1))\n"                        # 10
    )
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "m.old_call(1)", "new_text": "m.new_call(1)",
        "occurrence": 0}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.changed_lines == (2, 10)
    assert app.new_text.count("m.new_call(1)") == 2


def test_rr_n70_replace_all_budget_no_longer_rejects():
    """THE harm pin: the inflated span rode into verify_plan's line
    budget — a valid replace-all repair was systematically rejected
    ('change budget exceeded', 9 lines > 4). The exact union passes."""
    from capybase.cluster_repair import build_repair_plan, verify_plan
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import (
        CandidateEdit, build_repair_graph, extract_repair_cluster)
    caller = "use(m.old_call(1))\n" + "    pad = 1\n" * 7 + \
             "use(m.old_call(1))\n"
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    edit = CandidateEdit(id="manager.py:1-1", file="manager.py",
                         span=(1, 1), before="x", after="y",
                         provenance="resolver")
    diag = Diagnostic(tool="gcc", message="boom", symbol="x",
                      path="caller.py", line=1)
    g = build_repair_graph(candidate_texts=texts,
                           target_texts=dict(texts), edits=[edit],
                           new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:caller.py:x",
                                     candidate_texts=texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "m.old_call(1)", "new_text": "m.new_call(1)",
        "occurrence": 0}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    plan = build_repair_plan(
        [app], origin="probe", scope=("caller.py", "manager.py"),
        expected_effect="both call sites renamed")
    assert verify_plan(plan, texts, [edit], max_changed_lines=4) == []


def test_rr_n70_replace_all_multiline_sites_union():
    """Multi-line occurrences at two sites: the union of both spans
    (lines 2-3 and 7-8 declared together, nothing between)."""
    caller = (
        "def f():\n"                                   # 1
        "    m.old_call(\n        a,\n    )\n"         # 2-4
        "def pad():\n"                                 # 5
        "    x = 1\n"                                  # 6
        "    m.old_call(\n        a,\n    )\n"         # 7-9
    )
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    old = "m.old_call(\n        a,\n    )"
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": old,
        "new_text": "m.new_call(\n        a,\n    )",
        "occurrence": 0}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.changed_lines == (2, 3, 4, 7, 8, 9)
    assert app.new_text.count("m.new_call(") == 2


def test_rr_n70_indexed_occurrence_declaration_unchanged():
    """CONTROL (green both sides): the occurrence-indexed path declares
    exactly its own span — the fix touches only the replace-all leg."""
    caller = "use(m.old_call(1))\nuse(m.old_call(1))\n"
    texts = {"manager.py": "x = 1\n", "caller.py": caller}
    cluster, g = _rr_cluster_with_texts(texts)
    tt = parse_transform_response(json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "m.old_call(1)", "new_text": "m.new_call(1)",
        "occurrence": 2}))
    app, reason = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, reason
    assert app.changed_lines == (2,)
    assert app.new_text == "use(m.old_call(1))\nuse(m.new_call(1))\n"


def test_rr8_39_misplaced_declaration_masked_and_word_bounded():
    """RR8-39 (fails pre-fix): the misplaced-declaration hunt counted
    braces through a hand-rolled comment walk — multi-line comment
    braces (when */ was absent), single-line '/* { */' braces, and
    string-literal braces ALL created phantom depth, and symbol
    matching was raw substring ('foo' matched 'foobar('). The caller
    DELETES the returned line, so phantom depth above a VALID
    file-scope declaration amputated it from the merged file. Depth
    reads the masked text now; matching is word-bounded; the genuine
    misplaced declaration is still found."""
    from capybase.verification import find_misplaced_declaration as f
    err = "error: invalid storage class for function 'target'"
    # VICTIM 1: single-line block comment with a brace — no flag
    assert f("/* configuration { legacy */\n"
             "int ok(void);\nvoid target(void);\n", err) is None
    # VICTIM 2: substring match — 'foo' must not match 'foobar('
    assert f("void wrap(void) {\n    int foobar(void);\n}\n",
             "error: invalid storage class for function 'foo'") is None
    # multi-line comment braces and string-literal braces never count
    assert f("/* multi\n   { open\n*/\nvoid target(void);\n", err) is None
    # CONTROL: the genuine misplaced declaration (and a string brace
    # inside the same body does not derail it)
    assert f("void wrap(void) {\n    int target(void);\n}\n", err) == (
        1, "int target(void);")
    assert f('void w(void) {\n    const char *p = "{";\n'
             "    int target(void);\n}\n", err) == (2, "int target(void);")


def test_rr8_40_tmpfile_normalization_all_extensions_and_dirs():
    """RR8-40 (fails pre-fix): the temp-path stripper hardcoded /tmp/
    and C-family extensions — TMPDIR-redirected paths (/var/tmp under
    the gate discipline's own redirection) matched MID-PATH (the
    unanchored regex ate the /tmp/ suffix, leaving '/var<file>:'), and
    .rs/.py/.go paths never stripped at all. Any path-like token ending
    in a code extension strips uniformly; real repo paths strip too
    (both sides of every equality comparison normalize identically)."""
    from capybase.verification import (
        _first_error_line as f, _last_error_line as l)
    for c in ("/tmp/tmpA.c:3:1: error: X",
              "/var/tmp/tmpB.c:3:1: error: X",
              "/tmp/tmpC.rs:4:5: error[E0425]: not found",
              "/tmp/tmpD.py:2:8: error: invalid syntax",
              "/var/folders/9q/tmpE.tsx:1:1: error: Y"):
        # RR46-17: the full-equality form — the old `or startswith` arm
        # subsumed this (a normalization mangling the coordinates after
        # <file>: still passed)
        assert f(c) == "<file>:" + c.split(":", 1)[1], f"{c} -> {f(c)!r}"
    # cross-directory and cross-extension equality (the excusing law)
    assert f("/tmp/a.c:3:1: error: X") == f("/var/tmp/b.c:3:1: error: X")
    assert l("/tmp/a.rs:4:5: error: X") == l("/var/tmp/b.rs:4:5: error: X")


def test_rr9_41_balance_sanity_never_crashes_and_masks():
    """RR9-41 DISPOSITION (expression TRUE, flow UNREACHABLE) + control:
    the old sanity block computed depth as sum() over a single INTEGER
    — verbatim-verified TypeError — but the block is DEAD CODE: every
    path satisfying its entry condition (current != text AND balanced)
    early-returns at the loop top first (imb is None → return), so the
    crash could never fire in production. The block is hardened in
    place (linear running depth over MASKED lines, the quadratic
    first-occurrence byte-index gone) against the day someone makes it
    reachable. This pin is the COMPLETION control: keyword lines in
    the repaired body pass, file-scope keywords revert, string braces
    never count — passing on both sides by design."""
    from capybase.verification import _try_balance_braces_iterated as f
    # VICTIM: keyword line INSIDE the body — pre-fix this raised
    # TypeError (sum over an int); post-fix the repair completes
    out = f("int main() {\nif (x) y();\n", "c")
    assert out == "int main() {\nif (x) y();\n}\n"
    # CONTROL: a keyword at FILE SCOPE in the repaired result reverts
    out2 = f("int main() {\n}\nreturn 0;\n", "c")
    assert out2 is None or "return 0" not in (out2 or "")
    # a brace inside a string literal never counts toward depth
    out3 = f('void w(void) {\n    const char *p = "{";\n', "c")
    # RR46-17: the DISCRIMINATING witness — the literal's brace never
    # counts toward depth, so exactly ONE closer is appended (if string
    # masking regressed, depth reads 2 and two closers appear)
    assert out3 is not None and out3.count("{") == 2
    assert out3.count("}") == 1, out3


def test_rr13_05_member_injection_anchors():
    """RR13-05 (fails pre-fix on both legs). LEG 1: the struct search
    matched `struct Foo` MID-LINE — a function signature taking
    `struct Foo *f` bound the FUNCTION as the struct (its own `{`
    defeated the forward-decl walk) and the member injected into the
    function body. The introducer now anchors at line start (typedef
    tolerated, pointer/reference reference excluded). LEG 2: the
    declaration search required `member(` — FIELD declarations
    (int timeout;) were invisible. A declaration SHAPE (type tokens
    before the member, then `(` or `;`) matches both methods and
    fields; call statements stay excluded."""
    from capybase.verification import _try_inject_missing_member as F
    whole = ("void init(struct Foo *f) {\n    work(f);\n}\n"
             "struct Foo {\n    int y;\n};\n")
    out = F(whole, "'struct Foo' has no member named 'bar'", ["void bar();"])
    assert out is not None
    assert out == ("void init(struct Foo *f) {\n    work(f);\n}\n"
                   "struct Foo {\n    int y;\n    void bar();\n};\n")
    # LEG 2: fields inject
    out2 = F("struct Foo {\n    int y;\n};\n",
             "'struct Foo' has no member named 'timeout'", ["int timeout;"])
    assert out2 == "struct Foo {\n    int y;\n    int timeout;\n};\n"
    # CONTROLS: methods unchanged; calls still excluded
    out3 = F("struct Foo {\n    int y;\n};\n",
             "'struct Foo' has no member named 'GetTokenizer'",
             ["void GetTokenizer();"])
    assert out3 == "struct Foo {\n    int y;\n    void GetTokenizer();\n};\n"
    assert F("struct Foo {\n    int y;\n};\n",
             "'struct Foo' has no member named 'GetTokenizer'",
             ["return c.GetTokenizer();"]) is None


def test_rr13_06_stray_collection_respects_nesting():
    """RR13-06 (fails pre-fix): the stray-#endif collection scanned
    flat — with a stray before a nested #ifdef..#endif block and one
    after, the block's OWN closer was eaten as the second stray (the
    trailing stray kept, everything after the block trapped inside
    the #if). The scan is nesting-aware: an opener opened after the
    divergence owns its closer; only UNMATCHED closers count toward
    the deficit."""
    from capybase.verification import _try_balance_preprocessor_once as B
    text = ("#endif\nint a = 1;\n#ifdef FOO\nint b = 2;\n#endif\n"
            "int c = 3;\n#endif\n")
    assert B(text, []) == ("int a = 1;\n#ifdef FOO\nint b = 2;\n"
                           "#endif\nint c = 3;\n")
    # CONTROL: consecutive strays at the top still collapse
    assert B("#endif\n#endif\nint a;\n#ifdef F\nint b;\n#endif\n", []) == (
        "int a;\n#ifdef F\nint b;\n#endif\n")


def test_rr13_07_calls_are_not_prototypes():
    """RR13-07 (fails pre-fix): find_symbol_declaration_lines matched
    any ;-terminated `symbol(` line — bare calls (foo(a, b);) and
    return-call statements returned as the symbol's 'declaration', and
    the injector either aborted (the call already in the file) or
    spliced the CALL at file scope. A prototype now needs type/storage
    tokens before the symbol (the RR13-05 shape family); statement
    keywords never qualify."""
    from capybase.verification import find_symbol_declaration_lines as F
    body = "int main(void) {\n    foo(a, b);\n    return foo(x);\n}\n"
    assert F("foo", "c", body, "", "") == []
    assert F("foo", "c", body, "extern int foo(int x);\n", "") == [
        "extern int foo(int x);"]
    assert F("foo", "c", body, "std::string foo(int);\n", "") == [
        "std::string foo(int);"]


def test_rr13_09_injections_anchor_through_the_one_law():
    """RR13-09 (fails pre-fix on all three legs): naive line-0
    fallbacks — Rust symbol injection anchored BEFORE #![no_std]
    (E0753) or inside a mod-tests-only file's module; C include
    restoration/rows prepended at index 0, outside the #ifndef guard
    region. All three sites delegate to families' import_insert_at
    (the RR12-55-hardened anchor: top-level depth, multiline
    continuation, the leading META region for import-less files)."""
    from capybase.verification import (
        symbol_injection_point as S, _try_restore_side_includes as R)
    from capybase.member_lookup import apply_include_rows as A
    assert S("#![no_std]\n#![allow(dead_code)]\nfn main() {}\n", "rust") == 2
    assert S("fn prod() {}\n#[cfg(test)]\nmod tests {\n    use super::*;\n}\n",
             "rust") == 0      # top level, NOT inside mod tests
    assert S("use a::b;\nuse c::d;\nfn f() {}\n", "rust") == 2
    guard = "#ifndef GUARD_H\n#define GUARD_H\nint f(void);\n#endif\n"
    assert R(guard, ["#include <stdio.h>\n"]) == (
        "#ifndef GUARD_H\n#define GUARD_H\n#include <stdio.h>\n"
        "int f(void);\n#endif\n")
    assert A(guard, ["stdio.h"]) == (
        "#ifndef GUARD_H\n#define GUARD_H\n#include \"stdio.h\"\n"
        "int f(void);\n#endif\n")


def test_rf06_verification_unicode_quote_diagnostics():
    """RF-06 (fails pre-fix): verification.py's C diagnostic shapes
    were the last ASCII-quote-only parsers (evolution.py and
    causal_validation.py were Unicode-classed by RR13-10/19) — under
    a standard UTF-8 locale gcc emits U+2018/U+2019, and the
    struct-member, passing-argument, and type-defaults shapes went
    UNPARSED (parse_missing_symbols [] — the deterministic repair
    beam blind to the exact diagnostics it targets); the member
    regex ALSO existed as two inline duplicates at the
    receiver-adaptation and cross-TU-injection remedies (drift-prone
    since M12-7) — now ONE module constant (_CC_NO_MEMBER_RE, the C
    twin of RUST_NOT_FOUND_SYM's one-source law), both quote eras."""
    from capybase.verification import (
        parse_missing_symbols, _CC_NO_MEMBER_RE,
        _try_inject_missing_member)
    U, R = "\u2018", "\u2019"
    # victims: the three Unicode-blind parse shapes (all [] pre-fix)
    assert parse_missing_symbols(
        f"src/config.c:88:13: error: {U}struct config{R} has no member "
        f"named {U}interactive{R}", "c") == ["interactive"]
    assert parse_missing_symbols(
        f"src/help.c:12:5: error: passing argument 2 of {U}output_help{R} "
        f"from incompatible pointer type", "c") == ["output_help"]
    assert parse_missing_symbols(
        f"src/x.c:3:1: error: type defaults to {U}int{R} in declaration "
        f"of {U}flags{R}", "c") == ["flags"]
    # victim: the shared member regex, both eras, ::-qualified owner
    assert _CC_NO_MEMBER_RE.search(
        f"{U}struct duckdb::ParserCache{R} has no member named "
        f"{U}GetTokenizer{R}").groups() == \
        ("duckdb::ParserCache", "GetTokenizer")
    assert _CC_NO_MEMBER_RE.search(
        "'class TokenizerBehavior' has no member named 'keyword_helper'"
    ).groups() == ("TokenizerBehavior", "keyword_helper")
    # victim: the cross-TU injection declined a Unicode diagnostic
    whole = ("struct ParserCache {\n    int a;\n};\nint main() {\n"
             "    ParserCache c; c.GetTokenizer();\n}\n")
    side = ("struct ParserCache {\n    int a;\n"
            "    void GetTokenizer();\n};\n")
    out = _try_inject_missing_member(
        whole, f"src/x.c:5:27: error: {U}struct ParserCache{R} has no "
        f"member named {U}GetTokenizer{R}", [side])
    assert out and "void GetTokenizer();" in out
    # controls: the ASCII era is byte-identical on every shape
    assert parse_missing_symbols(
        "src/config.c:88:13: error: 'struct config' has no member named "
        "'interactive'", "c") == ["interactive"]
    assert parse_missing_symbols(
        "src/help.c:12:5: error: passing argument 2 of 'output_help' "
        "from incompatible pointer type", "c") == ["output_help"]
    assert parse_missing_symbols(
        "src/x.c:3:1: error: type defaults to 'int' in declaration of "
        "'flags'", "c") == ["flags"]


def test_rr16_58_occurrence_indexing_is_non_overlapping():
    """RR16-58: the occurrence walk advanced by pos+1 (OVERLAPPING
    finds) while the occurrence BUDGET (text.count) and the
    replace-all walk both count NON-overlapping (len(old_text) —
    str.replace's own semantics, the RR-N-51 law): occurrence 2 of
    'aa' in 'aaaa' spliced at index 1 — INSIDE the first occurrence
    ('aXXa' for the model's second delimiter; probe pre-fix), and
    4-space-indentation preimages matched 1 space into the first
    block. The walk now advances by len(old_text), harmonized with
    count() and replace-all."""
    import json
    from capybase.repair_task import apply_typed_transform, \
        parse_transform_response

    cluster, g, _, texts, _ = _duckdb()

    def run(old, new, occ, text):
        t = dict(texts)
        t["caller.py"] = text
        tt = parse_transform_response(json.dumps({
            "kind": "REPLACE_REGION", "file": "caller.py",
            "old_text": old, "new_text": new, "occurrence": occ}))
        app, reason = apply_typed_transform(tt, cluster, g, t)
        return app.new_text if app else f"DECLINED: {reason}"

    # the report's verification shape: second occurrence at index 2
    assert run("aa", "XX", 2, "aaaa\n") == "aaXX\n"   # pre-fix: aXXa
    # self-overlapping delimiter blocks: the SECOND block, not the
    # tail of the first
    assert run("--", "==", 2, "----\n----\n") == "--==\n----\n"
    # first occurrence and replace-all unchanged
    assert run("aa", "XX", 1, "aaaa\n") == "XXaa\n"
    assert run("aa", "XX", 0, "aaaa\n") == "XXXX\n"
    # the budget check still declines (2 non-overlapping exist, not 3)
    assert run("aa", "XX", 3, "aaaa\n").startswith("DECLINED")


def test_rr17_57_tied_identifiers_break_deterministically():
    """RR17-57 (fails pre-fix): the identifier walk sorted tokens by
    LENGTH only — stable over set iteration order, which is
    hash-seed dependent for strings, so equal-length tokens
    (value/items, config/result) picked a DIFFERENT identifier per
    process: different fill-in options, different prompts, and a
    recorded repair the replay design could not reproduce. Ties now
    break alphabetically (-len, tok) — one identifier in every
    process."""
    from capybase.repair_task import (TypedTransform,
                                      replace_region_fillins)
    # new_text whose two longest tokens TIE at 6 chars: 'config'
    # (alphabetically first) must win in every process
    tt = TypedTransform(
        kind="REPLACE_REGION", file="a.py", symbol="",
        replacement="", old_call="", new_call="config result",
        lines=(), code="", rationale="", new_text="config result")
    texts = {"a.py": "config = load()\nresult = compute()\n"}
    opts = replace_region_fillins(tt, texts)
    lines_used = {ln for _p, _ln, ln in opts}
    # BOTH identifier-sharing lines may ride; the LAW is the choice:
    # the alphabetically-first tie ('config') anchors the options
    assert any("config = load()" in ln for ln in lines_used)
    # and the ordering is a pure function of the tokens themselves
    # RR46-17: the own-lambda tautology replaced — the ORDER law is
    # asserted on the production OUTPUT (the options list is ordered:
    # the tie-anchor's line rides FIRST), not on a hand-copied key
    ordered_lines = [ln for _p, _ln, ln in opts]
    assert "config = load()" in ordered_lines[0], ordered_lines


def test_rr24_22_call_rewrites_respect_line_scoping():
    """RR24-22 (fails pre-fix): UPDATE_CALL/DELETE_STALE_CALL ran a
    file-wide text.replace — tt.lines was completely ignored, so a
    common call shape (the report's client.ping() at lines 2 and 5)
    with lines=(5,) rewrote BOTH sites, corrupting the unrelated
    function — exactly what the module's own law ('an existence
    guard on what gets erased, or explicit line scoping', S29-243)
    forbids. The scoping is occurrence-wise (an occurrence rewrites
    when its span touches a scoped line — the blueprint's per-line
    ln.replace() would silently no-op a MULTI-LINE old_call, the
    RR-N-51 shape, while claiming success); no scoped occurrence is
    an honest decline, never a silent no-op."""
    from capybase.repair_task import (TypedTransform,
                                      apply_typed_transform)
    cluster, g, diag, texts, _ = _duckdb()
    text = ("def f1():\n"
            "    client.ping()\n"
            "\n"
            "def f2():\n"
            "    client.ping()\n")
    texts = {"caller.py": text}   # a cluster file, two call sites
    # the victim: only line 5's call rewrites
    tt = TypedTransform(kind="UPDATE_CALL", file="caller.py",
                        old_call="client.ping()",
                        new_call="client.ping_v2()", lines=(5,))
    app, err = apply_typed_transform(tt, cluster, g, texts)
    assert app is not None, err
    assert app.new_text == ("def f1():\n"
                            "    client.ping()\n"
                            "\n"
                            "def f2():\n"
                            "    client.ping_v2()\n")   # pre: both
    assert app.changed_lines == (5,)
    # the unscoped shape keeps the global law (both sites, both
    # declared — RR-N-51)
    tt2 = TypedTransform(kind="UPDATE_CALL", file="caller.py",
                         old_call="client.ping()",
                         new_call="client.ping_v2()")
    app2, _ = apply_typed_transform(tt2, cluster, g, texts)
    assert app2.new_text.count("ping_v2") == 2
    assert app2.changed_lines == (2, 5)
    # scoping that matches no occurrence declines honestly
    tt3 = TypedTransform(kind="UPDATE_CALL", file="caller.py",
                         old_call="client.ping()",
                         new_call="x()", lines=(9,))
    app3, err3 = apply_typed_transform(tt3, cluster, g, texts)
    assert app3 is None and "no occurrence" in err3
    # a multi-line old_call under scoping still rewrites (the
    # blueprint's per-line shape would have no-opped it)
    ml = ("def g1():\n    a(\n        1)\n\n"
          "def g2():\n    a(\n        1)\n")
    tt4 = TypedTransform(kind="UPDATE_CALL", file="caller.py",
                         old_call="a(\n        1)", new_call="b(1)",
                         lines=(6,))
    app4, err4 = apply_typed_transform(
        tt4, cluster, g, {"caller.py": ml})
    assert app4 is not None, err4
    assert "def g2():\n    b(1)" in app4.new_text
    assert "def g1():\n    a(" in app4.new_text   # untouched
