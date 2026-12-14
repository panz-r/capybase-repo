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
