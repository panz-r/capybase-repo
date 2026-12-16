"""Pins for the behavioural cards of the r67-cr batch — synthetic
shapes only, no text from any real project."""

from __future__ import annotations


def test_target_examples_ask_for_the_target_side_span():
    """Red pre-fix: the repair prompt's "what the old API was" examples
    sliced the TARGET text at the CANDIDATE-side span. The candidate
    deleted the four imports above the function, so the target's
    definition sits lower in the file: the window showed the imports,
    labelled as the old API of the renamed function."""
    from capybase.evolution import EvolutionRelation
    from capybase.repair_graph import build_repair_graph
    from capybase.repair_task import build_hypotheses

    candidate = ("def parse_ids(items):\n"
                 "    return [int(x) for x in items]\n"
                 "\n"
                 "def other():\n"
                 "    pass\n")
    target = ("import os\n"
              "import sys\n"
              "import re\n"
              "import json\n"
              "\n"
              "def parse_ids(items):\n"
              "    return [int(x) for x in items]\n")
    g = build_repair_graph(candidate_texts={"m.py": candidate},
                           target_texts={"m.py": target}, edits=[])
    rels = [EvolutionRelation(
        old="parse_ids", new="read_ids", kind="RENAME", owner="",
        evidence=("attributed edit renamed 'parse_ids' -> 'read_ids'",),
        applicability=(("m.py", 1),))]
    hyps = build_hypotheses(g, {"m.py": candidate}, {"m.py": target},
                            relations=rels)
    assert hyps["examples"], "the target example must render"
    joined = "\n".join(hyps["examples"])
    assert "def parse_ids(items):" in joined
    assert "import os" not in joined


def test_narrowed_rungs_strip_the_whole_freeform_paragraph():
    """Red pre-fix: the header narrowing removed only the "use FREEFORM
    only when" sentence and left "A FREEFORM rewrite is DECLINED when
    it changes more than 40 lines — narrow it or use a typed kind" — a
    narrowed rung's prompt still advertised a bounded FREEFORM rewrite
    the rung's own kinds filter declines."""
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import (
        CandidateEdit,
        build_repair_graph,
        extract_repair_cluster,
    )
    from capybase.repair_task import build_repair_prompt

    candidate = "def calc(v):\n    return v * 2\n"
    target = "def calc(v):\n    return v * 3\n"
    edit = CandidateEdit(
        id="m.py:2-2", file="m.py", span=(2, 2),
        before="    return v * 2", after="    return v * 3",
        provenance="resolver")
    diag = Diagnostic(tool="gcc", symbol="calc", path="m.py", line=2,
                      message="calc returned the stale factor")
    g = build_repair_graph(candidate_texts={"m.py": candidate},
                           target_texts={"m.py": target},
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:m.py:calc",
                                     candidate_texts={"m.py": candidate})
    narrow = build_repair_prompt(cluster, diag,
                                 allowed_kinds=("REPLACE_SYMBOL",))
    assert "Use FREEFORM only when" not in narrow
    assert "DECLINED when it changes more than" not in narrow
    whole = build_repair_prompt(cluster, diag)
    assert "Use FREEFORM only when" in whole
    assert "DECLINED when it changes more than" in whole


def test_a_narrowed_prompt_names_no_freeform_anywhere():
    """The narrowing strips the FREEFORM paragraph; the JSON contract's
    own field line stayed — ``"code": "<only for FREEFORM: the complete
    repaired file>"`` — so a narrowed rung's prompt still offered the
    model a field only the kind the rung declines would use. The line
    goes with the paragraph."""
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import (
        CandidateEdit,
        build_repair_graph,
        extract_repair_cluster,
    )
    from capybase.repair_task import build_repair_prompt

    candidate = "def calc(v):\n    return v * 2\n"
    target = "def calc(v):\n    return v * 3\n"
    edit = CandidateEdit(
        id="m.py:2-2", file="m.py", span=(2, 2),
        before="    return v * 2", after="    return v * 3",
        provenance="resolver")
    diag = Diagnostic(tool="gcc", symbol="calc", path="m.py", line=2,
                      message="calc returned the stale factor")
    g = build_repair_graph(candidate_texts={"m.py": candidate},
                           target_texts={"m.py": target},
                           edits=[edit], new_diagnostics=[diag])
    cluster = extract_repair_cluster(g, "D0:m.py:calc",
                                     candidate_texts={"m.py": candidate})
    narrow = build_repair_prompt(cluster, diag,
                                 allowed_kinds=("REPLACE_SYMBOL",))
    assert "FREEFORM" not in narrow
    assert '"code"' not in narrow
    # the fields the allowed kinds use stay, and the object still closes
    assert '"replacement": "<identifier>"' in narrow
    assert '"rationale": "<one line>"}' in narrow
    whole = build_repair_prompt(cluster, diag)
    assert ('"code": "<only for FREEFORM: the complete repaired file>"'
            in whole)
