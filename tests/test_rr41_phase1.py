"""Round 41 batch 1 pins (REVIEW-REPORT-29 §2.01/2.02/2.08 + §8.1):
RR41-01 the WRAPPER span mint, RR41-02 the masked gate + applier,
RR41-08 the one-grid law, RR41-12 the jury's definition resolver.
Each pin is RED at HEAD a1f31f05 (stash-verified) and green after.
"""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.families import (
    CALL_RENAME,
    WRAPPER,
    apply_family,
    apply_pattern,
    family_gate,
    mine_families,
    pattern_from_family,
)
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    language_for,
)


def _edit(id_, file, before, after, span=(1, 1)):
    return CandidateEdit(id=id_, file=file, span=span, before=before,
                         after=after, provenance="resolver")


def _graph(texts, targets, edits, diags):
    return build_repair_graph(candidate_texts=texts,
                              target_texts=targets, edits=edits,
                              new_diagnostics=diags)


# ---------------------------------------------------------------------------
# RR41-01 — the WRAPPER argument-slot mint consumes the SPAN
# ---------------------------------------------------------------------------

def test_rr41_01_wrapper_mints_from_the_span_not_token_proximity():
    """The argument-wrapped mint replaced the argument token's FIRST
    textual occurrence anywhere in the wrapped call — a wrap callee
    whose name contains the token (`exp` ⊃ `p`) spliced `$a1` into the
    callee's own name (`foo(ex$a1(p))`), and the deterministic rung
    shipped name-corrupted code that passes py_compile. The guard two
    lines up had already located the slot as a MATCH SPAN; the mint
    consumes the span now (RF-843's span-minting law)."""
    texts = {
        "lib.py": "def foo(p):\n    return p\n\ndef exp(p):\n"
                  "    return p + 1\n",
        "diag.py": "return foo(42)\n",
    }
    edit = _edit("e1", "lib.py", "foo(p)", "foo(exp(p))")
    fams, _ = mine_families([edit])
    wrappers = [f for f in fams if f.kind == WRAPPER]
    assert wrappers, fams
    fam = wrappers[0]
    g = _graph(texts, {}, [edit], [])
    proven, ev = family_gate(fam, g, texts,
                             language_for_path=language_for)
    assert proven, ev
    pat = pattern_from_family(fam)
    assert pat is not None
    assert pat.old == "foo($a1)" and pat.new == "foo(exp($a1))", \
        (pat.old, pat.new)
    new_text, changed, _pairs, _why = apply_pattern(
        texts["diag.py"], pat, "python")
    assert new_text == "return foo(exp(42))\n", new_text
    assert changed == (1,)


# ---------------------------------------------------------------------------
# RR41-02 — the corroborator and the appliers speak MASKED text
# ---------------------------------------------------------------------------

def test_rr41_02_docstring_mention_never_proves_a_family():
    """The migrated-call-site corroborator scanned RAW lines — a
    docstring mention of the new shape proved a rename family whose
    rename cores passed (a name collision plus one prose mention), and
    the ledger recorded prose as a code use. The scan runs on the
    MASKED text and the evidence names WHAT was seen (RF-846's ledger
    honesty)."""
    texts = {
        "lib.py": "def load_data(url):\n    return url\n",
        # the ONLY evidence is a docstring mention of the new shape
        "docsish.py": 'def helper():\n    """call load_data(url) '
                      'first"""\n    return 1\n',
    }
    edit = _edit("e1", "lib.py", "fetch_data(url)", "load_data(url)")
    fams, _ = mine_families([edit])
    fams = [f for f in fams if f.kind == CALL_RENAME]
    assert fams, "control: the family mines"
    fam = fams[0]
    g = _graph(texts, {}, [edit], [])
    proven, ev = family_gate(fam, g, texts,
                             language_for_path=language_for)
    assert not proven, ev
    assert any("no independent corroborator" in e for e in ev)
    # the honest ledger names the signal kind when it DOES fire
    texts2 = {
        "lib.py": "def load_data(url):\n    return url\n",
        "caller.py": "x = load_data(url)\ny = 2\n",
    }
    g2 = _graph(texts2, {}, [edit], [])
    proven2, ev2 = family_gate(fams[0], g2, texts2,
                               language_for_path=language_for)
    assert proven2, ev2
    assert any("code use at caller.py:1" in e for e in ev2), ev2


def test_rr41_02_appliers_never_rewrite_string_content():
    """The shape applier's raw sub rewrote the stale shape inside
    string literals (`hint = "call fetch_data(url) first"` became the
    new shape IN THE STRING) under a false-evidence ledger. The match
    runs on the MASKED text and the replacement splices at the masked
    spans; a comment mention is not a site either."""
    fam = mine_families([_edit(
        "e1", "lib.py", "fetch_data(url)", "load_data(url)")])[0][0]
    text = ('hint = "call fetch_data(url) first"\n'
            "# fetch_data(url) in a comment\n"
            "x = fetch_data(url)\n")
    new_text, changed, why = apply_family(text, fam, "python")
    assert new_text is not None, why
    assert 'hint = "call fetch_data(url) first"' in new_text
    assert "# fetch_data(url) in a comment" in new_text
    assert "x = load_data(url)" in new_text
    assert changed == (3,)
    # a text whose ONLY mentions are prose declines honestly
    prose = ('"""fetch_data(url)"""\n# fetch_data(url)\n')
    nt2, _ch2, why2 = apply_family(prose, fam, "python")
    assert nt2 is None and "absent (in code)" in why2, why2
    # the pattern applier carries the same law
    pat = pattern_from_family(fam)
    pt, pch, _pp, pwhy = apply_pattern(text, pat, "python")
    assert pt is not None and 'hint = "call fetch_data(url) first"' in pt
    pt2, _pch2, _pp2, pwhy2 = apply_pattern(prose, pat, "python")
    assert pt2 is None and "matches nothing (in code)" in pwhy2, pwhy2


def test_rr41_02_import_corroborator_reads_code_references():
    """Corroborator (2b) — the import family's structural signal —
    counted a symbol reference inside a string/comment too; the
    reference is a CODE reference now (masked)."""
    texts = {
        "lib.py": "from tools import Tool\n",
        "caller.py": 'MSG = "ToolKit rocks"\n',
        "real.py": "from tools import Tool\n\nx = ToolKit()\n",
    }
    edit = _edit("lib.py:1-1", "lib.py", "from tools import Tool",
                 "from tools import Tool, ToolKit")
    fams, _ = mine_families([edit])
    assert fams[0].kind == "IMPORT_UPDATE"
    g = _graph(texts, {}, [edit], [])
    # caller.py's mention is a string: no corroboration from it — but
    # real.py REFERENCES the symbol in code without the new line
    proven, ev = family_gate(fams[0], g, texts,
                             language_for_path=language_for)
    assert proven, ev
    assert any("code-referenced in real.py" in e for e in ev), ev
    # with real.py's code reference gone, only prose remains: decline
    texts["real.py"] = "from tools import Tool\n\ny = 1\n"
    g2 = _graph(texts, {}, [edit], [])
    proven2, ev2 = family_gate(fams[0], g2, texts,
                               language_for_path=language_for)
    assert not proven2, ev2


# ---------------------------------------------------------------------------
# RR41-08 — one grid for both appliers
# ---------------------------------------------------------------------------

def test_rr41_08_both_appliers_speak_the_splitnewline_grid():
    """apply_family reported changed_lines on the splitlines() grid
    while apply_pattern spoke count("\\n")+1 — a form feed splits the
    former and not the latter (the one-grid law)."""
    fam = mine_families([_edit(
        "e1", "a.py", "old(x)", "new(x)")])[0][0]
    text = "a = 1\nb = 2\x0c\nold(x)\n"
    # physical line of the call: 3 (split("\n") grid); splitlines
    # counts the form feed as a boundary and said 4
    new_text, changed, _why = apply_family(text, fam, "python")
    assert new_text is not None
    assert changed == (3,), changed
    pat = pattern_from_family(fam)
    _pt, pchanged, _pp, _pw = apply_pattern(text, pat, "python")
    assert pchanged == (3,), pchanged


# ---------------------------------------------------------------------------
# RR41-12 — the jury's definition resolver
# ---------------------------------------------------------------------------

def test_rr41_12_brace_fallback_anchors_the_body_not_the_declaration():
    """The brace-language definition fallback returned the FIRST line
    matching `name (` — a forward declaration anchored the SIG and the
    CODE window, the wrong region validated clean (the anchor hash IS
    in the buffer), and the quorum reopened on it. The resolver
    refuses body-less anchors (`;`-terminated, control-flow) and
    prefers the match that opens a body; SIG and CODE share it
    (RF-851) so the two scans cannot disagree."""
    from capybase.jury_evidence import _extract_code_blocks, \
        _extract_signature
    code = (
        "#include <stdio.h>\n"
        "int logfoo(const char *s);\n"           # the declaration
        "\n"
        "void caller(void) {\n"
        "    logfoo(\"x\");\n"                   # a call site
        "}\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "\n"
        "int logfoo(const char *s) {\n"          # the definition (L19)
        "    return puts(s);\n"
        "}\n"
    )
    sig = _extract_signature(code, "function:logfoo", "c")
    assert sig == "int logfoo(const char *s) {", sig
    trunc: list[bool] = []
    blocks = _extract_code_blocks(code, "function:logfoo", "c",
                                  truncation_out=trunc)
    assert blocks, "the definition window extracts"
    assert blocks[0][1].startswith("int logfoo"), blocks[0][1][:40]
    # a buffer with NO body-opening match declines (anchor-absent)
    decl_only = "int compute(int a);\nint x = compute(a);\n"
    assert _extract_signature(decl_only, "function:compute", "c") == ""
    assert _extract_code_blocks(decl_only, "function:compute", "c") == []
    # Allman bodies (brace on the next line) still resolve
    allman = ("static int twice(int v)\n{\n    return v * 2;\n}\n")
    assert _extract_signature(
        allman, "function:twice", "c") == "static int twice(int v)"
    # a control-flow anchor is a use, never a definition
    ctrl = ("void run(void) {\n    if (twice(x)) {\n        y();\n"
            "    }\n}\n")
    assert _extract_code_blocks(ctrl, "function:twice", "c") == []
    # def-keyword languages keep the first def-keyword line (RR30-08)
    pycode = "result = fetch(url)\n\ndef fetch(url):\n    return url\n"
    assert _extract_signature(
        pycode, "function:fetch", "python") == "def fetch(url):"


def test_rr41_12_packet_anchors_the_definition_region():
    """Through the real packet builder: the declaration-first buffer
    produces SIG evidence from the DEFINITION and the code blocks
    cover the body — pre-fix the SIG was the declaration text and the
    body was absent from every evidence item."""
    from capybase.comment_claims import Claim
    from capybase.adapters.comment_classifier import CommentClass
    from capybase.comment_reconciler import LedgerEntry
    from capybase.jury_evidence import build_evidence_packet
    code = (
        "#include <stdio.h>\n"
        "int logfoo(const char *s);\n"
        "\n"
        "void caller(void) {\n    logfoo(\"x\");\n}\n"
        "\n" * 13 +
        "int logfoo(const char *s) {\n"
        "    return puts(s);\n"
        "}\n"
    )
    claim = Claim(claim_id="LC1.1", lineage_id="LC1",
                  text="Logs the message", origin="inherited_paraphrase",
                  kind="error_behavior")
    ledger = [LedgerEntry(
        lineage_id="LC1", version="base", text="// logs",
        cls=CommentClass.DEFERRED, start=0, end=7,
        anchor_symbol="function:logfoo")]
    packet = build_evidence_packet(claim, code, ledger, lang="c")
    sigs = [e for e in packet.evidence if e.kind == "signature"]
    assert len(sigs) == 1
    assert sigs[0].text == "int logfoo(const char *s) {", sigs[0].text
    code_evs = [e for e in packet.evidence if e.kind == "code"]
    assert code_evs and any(
        "return puts(s);" in e.text for e in code_evs), \
        [e.text[:40] for e in code_evs]
