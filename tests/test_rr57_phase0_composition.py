"""REVIEW-REPORT-45 / Round 57 — Phase 0, the composition-gate
campaign (RR57-11/23/24/25/26/27/34), pinned to the report's own
coordinator probes:

- RR57-11: Rules 6/6b (entity_disjoint, refactoring_aware_merge)
  returned compositions WITHOUT the identifier-consistency gate
  their siblings honor — a torn for-loop certified as
  entity_disjoint text the gate itself flags True.
- RR57-23: Rules 4/5 (disjoint_edits, zealous_merge) joined the
  family — the everyday rename-split-across-sides orphan merged
  `int weight = 0; log(w * 2);` with `w` bound nowhere, certified.
- RR57-24: the statement carver's `;` classification was paren-blind
  (a for-header's `i < n;` minted pseudo-entities) and the entity
  path merged STATEMENT blocks (reorders past close(), loop bodies
  dropped). Both halves: the paren guard in the carver + the
  statement-block decline in the entity-merge preparation.
- RR57-25: the identifier gate's call-head escape ignored
  base-binding evidence — a renamed-away local's stale call passed
  as an "external function reference". Builtins keep the escape
  (RR55-05 B6: `id(obj)` beside an id->uid rename is the builtin
  resurfacing).
- RR57-26: the fast-verify whitelist trusted exactly the rules these
  probes show mangling — the four composition rules removed.
- RR57-27: the classifier's trivial band accepted any
  certified-but-unvalidated resolution — trivial now means the
  provably-safe side-selection rules only.
- RR57-34: entity_disjoint on CRLF sides duplicated declarations and
  rewrote every terminator — ONE line law (union_text.file_lines +
  file_eol) across enumeration, comparison, and reassembly."""

from __future__ import annotations

import re
from pathlib import Path

from capybase.adapters import structural
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.structural_resolver import (
    _identifier_inconsistent,
    deterministically_mergeable,
    resolve_structurally,
)


def _unit(base, cur, rep, lang="c", path="a.c"):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language=lang,
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=None,
    )


def test_rr57_11_torn_for_loop_not_certified_by_entity_rules():
    """The report's probe: the mangled composition was returned as
    rule=entity_disjoint with the identifier gate True on its own
    text. Under the fix the gate declines it — no rule certifies."""
    res = resolve_structurally(_unit(
        "for (int i = 0; i < n; i++) {\n    use(i);\n}",
        "for (int k = 0; k < n; k++) {\n    use(i);\n}",
        "for (int i = 0; i < n; i++) {\n    use(i);\n}\naudit();"))
    assert getattr(res, "resolved", True) is False
    assert getattr(res, "rule", None) is None


def test_rr57_23_orphan_composition_not_certified_by_line_rules():
    """Rename on one side, use-edit on the other — the everyday
    orphan shape; disjoint_edits certified `w`-bound-nowhere."""
    res = resolve_structurally(_unit(
        "int w = 0;\nlog(w);",
        "int weight = 0;\nlog(w);",
        "int w = 0;\nlog(w * 2);"))
    assert getattr(res, "resolved", True) is False
    assert getattr(res, "rule", None) is None


def test_rr57_24_the_carver_no_longer_tears_for_headers():
    """The paren guard: a for-header's `;` is mid-expression — no
    pseudo field/function entities from the loop header."""
    ents = structural.enumerate_entities(
        "for (int i = 0; i < m; i++) {\n    sum += arr[i];\n}", "c")
    assert ents == []


def test_rr57_24_the_reorder_mangle_is_dead():
    """The report's reorder/duplication blob (base duplicated
    wholesale plus both sides' blocks appended) is gone; the shape
    now resolves through a later rule whose output is the correct
    ordered merge."""
    res = resolve_structurally(_unit(
        "x = open();x = read();x = close();",
        "x = open();x = seek(0);x = read();x = close();",
        "x = open();x = read();x = close();x = flush();"))
    assert res.rule != "entity_disjoint"
    assert res.text == ("x = open();x = seek(0);x = read();"
                        "x = close();x = flush();")
    assert not _identifier_inconsistent(
        "x = open();x = read();x = close();",
        "x = open();x = seek(0);x = read();x = close();",
        "x = open();x = read();x = close();x = flush();",
        res.text, "c")


def test_rr57_24_divergent_bounds_keep_the_body():
    """The body-drop blob (two conflicting bounds in a torn header,
    `sum += arr[i];` gone) is dead — the loop body survives."""
    res = resolve_structurally(_unit(
        "for (int i = 0; i < n; i++) {\n    sum += arr[i];\n}",
        "for (int i = 0; i < m; i++) {\n    sum += arr[i];\n}",
        "for (int i = 0; i < k; i++) {\n    sum += arr[i];\n}"))
    assert "sum += arr[i];" in res.text
    assert res.text == ("for (int i = 0; i < m; i++) {\n"
                        "    sum += arr[i];\n}")


def test_rr57_24_real_container_merges_survive():
    """The statement-block decline must not starve the real entity
    merges — both sides adding distinct methods to a class stays
    byte-perfect, C and python."""
    res = resolve_structurally(_unit(
        "class A {\n    int one() { return 1; }\n}",
        "class A {\n    int one() { return 1; }\n    int two() { return 2; }\n}",
        "class A {\n    int one() { return 1; }\n    int three() { return 3; }\n}"))
    assert res.rule == "entity_disjoint"
    assert res.text == ("class A {\n    int one() { return 1; }\n"
                        "    int two() { return 2; }\n"
                        "    int three() { return 3; }\n}")
    py = resolve_structurally(_unit(
        "class B:\n    def one(self):\n        return 1\n",
        "class B:\n    def one(self):\n        return 1\n    def two(self):\n        return 2\n",
        "class B:\n    def one(self):\n        return 1\n    def three(self):\n        return 3\n",
        lang="python", path="b.py"))
    assert py.rule == "entity_disjoint"
    assert "def two" in py.text and "def three" in py.text


def test_rr57_25_stale_local_call_is_an_orphan():
    """Base-binding evidence: a renamed-away LOCAL function's stale
    call head is an orphan (the old escape certified it)."""
    assert _identifier_inconsistent(
        "def send(w):\n    return w\nout = send(1)\n",
        "def transmit(w):\n    return w\nout = transmit(1)\n",
        "def send(w):\n    return w\nout = send(1)\nx = send(2)\n",
        "def transmit(w):\n    return w\nout = transmit(1)\nx = send(2)\n",
        "python")


def test_rr57_25_builtin_escape_survives():
    """RR55-05 B6 stands: once the shadowing local renames away,
    `id(obj)` is the builtin again — never an orphan."""
    assert not _identifier_inconsistent(
        "id = get()\nuse(id)\n",
        "uid = get()\nuse(uid)\n",
        "id = get()\nuse(id)\ndump(id(obj))\n",
        "uid = get()\ndump(id(obj))\n",
        "python")


def test_rr57_26_whitelist_no_longer_trusts_the_composition_rules():
    """The four falsified rules are off the fast-verify whitelist
    (the frozenset is a method-local literal — the source is the
    pin's surface, the RR54-01 wiring idiom)."""
    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    block = re.search(
        r"_STRUCTURE_PRESERVING_RULES = frozenset\(\{(.*?)\}\)",
        src, re.DOTALL).group(1)
    for rule in ("disjoint_edits", "zealous_merge", "entity_disjoint",
                 "refactoring_aware_merge"):
        assert f'"{rule}"' not in block, rule
    for safe in ("delete_side", "identical_sides", "one_sided_change"):
        assert f'"{safe}"' in block, safe


def test_rr57_27_trivial_means_provably_safe():
    """A resolution by a composition rule is NOT deterministically
    mergeable (the trivial band never escalates); the side-selection
    rules are."""
    entity_merge = _unit(
        "class A {\n    int one() { return 1; }\n}",
        "class A {\n    int one() { return 1; }\n    int two() { return 2; }\n}",
        "class A {\n    int one() { return 1; }\n    int three() { return 3; }\n}")
    assert resolve_structurally(entity_merge).rule == "entity_disjoint"
    assert deterministically_mergeable(entity_merge) is False
    assert deterministically_mergeable(
        _unit("int a = 1;", "int a = 2;", "int a = 1;")) is True


def test_rr57_34_crlf_entities_one_line_law():
    """The report's CRLF probe: no duplicated identities, no stray
    `\\r` cells, the file's convention preserved end to end; the LF
    twin is byte-stable."""
    crlf = resolve_structurally(_unit(
        "int a;\r\nint b;\r\n",
        "int a2;\r\nint b;\r\nint cur1;\r\n",
        "int a;\r\nint b2;\r\nint rep1;\r\n"))
    assert crlf.rule == "entity_disjoint"
    assert crlf.text == ("int a;\r\nint b;\r\nint a2;\r\nint cur1;\r\n"
                         "int b2;\r\nint rep1;")
    lf = resolve_structurally(_unit(
        "int a;\nint b;\n",
        "int a2;\nint b;\nint cur1;\n",
        "int a;\nint b2;\nint rep1;\n"))
    assert lf.text == crlf.text.replace("\r\n", "\n")
