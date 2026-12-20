"""S28-139: ordered splice selection — the model picks and orders existing
blocks; capybase materializes verbatim.

Pure-protocol suite (decomposition, prompt, strict parse, materialization)
plus one end-to-end orchestrator test with a fake client, mirroring the
S28-136 pattern. The gate is SBCR's ambiguity band; protocol violations latch
the unit to normal generation (the factoring pattern).
"""

from __future__ import annotations

import json

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.splice_selection import (
    build_splice_prompt,
    decompose_chunks,
    materialize,
    parse_splice_answer,
)


# ---------------------------------------------------------------------------
# Decomposition
# ---------------------------------------------------------------------------

def test_decompose_numbered_blocks_per_side_in_order():
    ch = decompose_chunks("a1\na2\n\na3\n", "r1\nr2\n")
    assert [c["id"] for c in ch] == ["A1", "A2", "R1"]
    assert ch[0]["lines"] == ["a1", "a2"]
    assert ch[1]["lines"] == ["a3"] and ch[1]["blanks_before"] == 1


def test_decompose_rejects_non_additive_shapes():
    assert decompose_chunks("", "r1\n") is None      # one side empty
    assert decompose_chunks("\n\n", "r1\n") is None  # current blank-only


def test_decompose_rejects_too_fragmented():
    cur = "".join(f"x{i}\n\n" for i in range(10))  # 10 single-line blocks
    assert decompose_chunks(cur, "r1\n", max_chunks=8) is None
    assert decompose_chunks(cur, "r1\n", max_chunks=24) is not None


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

def test_prompt_lists_every_block_and_the_contract():
    ch = decompose_chunks("alpha\nbeta\n", "gamma\n")
    prompt = build_splice_prompt("CURRENT_UPSTREAM", "REPLAYED_COMMIT", ch)
    assert "A1" in prompt and "A2" in prompt and "R1" in prompt
    assert "alpha" in prompt and "gamma" in prompt
    assert '"order"' in prompt and "exactly once" in prompt
    assert "Never write block code" in prompt


def test_prompt_states_the_caps_the_parse_enforces():
    # The prompt's glue caps must be the values the strict parse will
    # enforce: under a lowered config a prompt-legal answer is a
    # protocol failure and latches the unit out of the mechanism. The
    # per-line character cap the parse applies must be stated too — the
    # prompt never mentioned it.
    ch = _chunks()
    prompt = build_splice_prompt("C", "R", ch,
                                 max_glue_insertions=1, max_glue_lines=1)
    assert "at most 1 insertions" in prompt
    assert "at most 1 short literal lines" in prompt
    assert "120 characters" in prompt
    # The parse enforces exactly the lowered values the prompt states:
    # two glue insertions are legal per the default contract and
    # protocol-fail under this one.
    two = ('{"order": ["A1", "A2", "R1"], "glue": ['
           '{"after": "A1", "lines": ["x"]},'
           '{"after": "R1", "lines": ["y"]}]}')
    assert parse_splice_answer(two, ch) is not None
    assert parse_splice_answer(two, ch, max_glue_insertions=1,
                               max_glue_lines=1) is None
    # Default construction keeps the long-standing contract text.
    default = build_splice_prompt("C", "R", ch)
    assert "at most 4 insertions" in default
    assert "at most 3 short literal lines" in default
    assert "120 characters" in default


def test_the_splice_seat_states_the_caps_its_parse_enforces():
    """The ordered-splice seat passes the configuration's glue caps to
    the prompt it sends — the same values its strict parse enforces.
    Built from the defaults instead, a lowered configuration made the
    model's legal-looking answer a protocol failure and latched the
    unit out of the mechanism."""
    from types import SimpleNamespace as NS

    from capybase.orchestrator import Orchestrator
    seen: list[str] = []

    def _reply(prompt, **_kw):
        seen.append(prompt)
        return NS(text="no order here", finish_reason="stop")

    orch = Orchestrator.__new__(Orchestrator)
    orch.step = 1
    orch.journal = NS(store_prompt=lambda *_a: None,
                      store_response=lambda *_a: None,
                      emit=lambda *_a, **_k: None)
    orch.resolution_engine = NS(raw_complete=_reply)
    orch.config = NS(future=NS(
        splice_fitness_low=0.0, sbcr_floor=1.0, splice_max_chunks=16,
        splice_max_glue_insertions=1, splice_max_glue_lines=1))
    unit = NS(current=NS(text="a1\na2\n\na3\n"),
              replayed=NS(text="r1\nr2\n"),
              structural_metadata={"_sbcr_fitness": 0.5},
              unit_id="u", path="f.py")
    assert orch._try_ordered_splice(unit) is None   # the reply is no order
    assert len(seen) == 1
    assert "at most 1 insertions" in seen[0]
    assert "at most 1 short literal lines" in seen[0]


# ---------------------------------------------------------------------------
# Strict parse
# ---------------------------------------------------------------------------

def _chunks():
    return decompose_chunks("a1\na2\n\na3\n", "r1\nr2\n")


def test_parse_accepts_order_with_preamble():
    ch = _chunks()
    text = 'Reason: replays first.\n{"order": ["R1", "A1", "A2"]}'
    order, glue = parse_splice_answer(text, ch)
    assert order == ["R1", "A1", "A2"] and glue == []


def test_parse_rejects_unknown_missing_or_duplicate_ids():
    ch = _chunks()
    bad = [
        '{"order": ["A1", "A2"]}',                      # missing R1
        '{"order": ["A1", "A2", "R1", "R9"]}',          # unknown id
        '{"order": ["A1", "A1", "R1", "A2"]}',          # duplicate
        '{"order": []}',
        '{"order": "A1"}',
        'not json at all',
        '',
    ]
    for text in bad:
        assert parse_splice_answer(text, ch) is None, text


def test_parse_glue_valid_anchored_and_capped():
    ch = _chunks()
    order, glue = parse_splice_answer(
        '{"order": ["A1", "A2", "R1"], "glue": ['
        '{"after": "start", "lines": ["# header"]},'
        '{"after": "A1", "lines": ["x = 1", "y = 2"]},'
        '{"after": "end", "lines": ["# tail"]}]}', ch)
    assert order == ["A1", "A2", "R1"]
    assert [g["after"] for g in glue] == ["start", "A1", "end"]
    # Too many insertions
    many = ",".join(f'{{"after": "A1", "lines": ["l"]}}' for _ in range(5))
    assert parse_splice_answer(
        f'{{"order": ["A1", "A2", "R1"], "glue": [{many}]}}', ch) is None
    # Oversized glue (4 lines > cap 3)
    assert parse_splice_answer(
        '{"order": ["A1", "A2", "R1"], "glue": ['
        '{"after": "A1", "lines": ["1", "2", "3", "4"]}]}', ch) is None
    # Bad anchor
    assert parse_splice_answer(
        '{"order": ["A1", "A2", "R1"], "glue": ['
        '{"after": "A9", "lines": ["x"]}]}', ch) is None


# ---------------------------------------------------------------------------
# Materialization
# ---------------------------------------------------------------------------

def test_materialize_preserves_same_side_blank_separators():
    ch = _chunks()
    out = materialize(ch, *parse_splice_answer(
        '{"order": ["R1", "A1", "A2"]}', ch))
    assert out == "r1\nr2\na1\na2\n\na3"  # the a2|a3 blank restored


def test_materialize_cross_side_joins_butt_directly():
    ch = _chunks()
    out = materialize(ch, *parse_splice_answer(
        '{"order": ["A1", "R1", "A2"]}', ch))
    assert out == "a1\na2\nr1\nr2\na3"


def test_materialize_reordered_nonadjacent_gets_no_separator():
    ch = _chunks()
    out = materialize(ch, *parse_splice_answer(
        '{"order": ["A2", "A1", "R1"]}', ch))
    assert out == "a3\na1\na2\nr1\nr2"


def test_materialize_glue_lands_at_anchor():
    """RR-F-21: glue anchored "after A2" lands AFTER A2's content
    (a3) — the natural same-side blank (a2|a3) still restores, then
    the glue. (The old expectation 'a1\\na2\\n# glue\\n\\na3\\nr1\\nr2'
    pinned the pre-RR-F-21 order — the glue fired before its anchor
    block.)"""
    ch = _chunks()
    out = materialize(ch, *parse_splice_answer(
        '{"order": ["A1", "A2", "R1"], '
        '"glue": [{"after": "A2", "lines": ["# glue"]}]}', ch))
    assert out == "a1\na2\n\na3\n# glue\nr1\nr2"


def test_materialize_start_and_end_glue_bracket_the_order():
    """The synthetic anchors: "start" glue precedes everything, "end"
    glue follows everything, and a mid-order anchor sits after its
    block (RR-F-21)."""
    ch = _chunks()
    out = materialize(ch, *parse_splice_answer(
        '{"order": ["A1", "A2", "R1"], "glue": ['
        '{"after": "start", "lines": ["# head"]},'
        '{"after": "A1", "lines": ["# mid"]},'
        '{"after": "end", "lines": ["# tail"]}]}', ch))
    assert out == ("# head\na1\na2\n# mid\n\na3\nr1\nr2\n# tail")


def test_materialize_multiple_glue_on_one_anchor_keep_order():
    """Two glue entries anchored to the SAME block land after its
    content in the answer's order."""
    ch = _chunks()
    out = materialize(ch, *parse_splice_answer(
        '{"order": ["A1", "A2", "R1"], "glue": ['
        '{"after": "A1", "lines": ["g1"]},'
        '{"after": "A1", "lines": ["g2"]}]}', ch))
    assert out == "a1\na2\ng1\ng2\n\na3\nr1\nr2"


def test_materialize_verbatim_round_trip_in_side_order():
    """Ordering A1,A2,R1 with no glue restores the sides' own concatenation —
    the bytes are the sides', never the model's."""
    ch = _chunks()
    out = materialize(ch, ["A1", "A2", "R1"], [])
    assert out == "a1\na2\n\na3\nr1\nr2"


# ---------------------------------------------------------------------------
# End-to-end through the orchestrator stage
# ---------------------------------------------------------------------------

def _unit(fitness: float | None) -> ConflictUnit:
    u = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def f():\n    return 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="a = 1\n\nb = 2\n"),   # A1, A2
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="c = 3\n"),            # R1
        original_worktree_text="def f():\n    return 1\n",
        marker_span=(0, 1),
    )
    if fitness is not None:
        u.structural_metadata["_sbcr_fitness"] = fitness
    return u


def _config(repo, client):
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1
    cfg.model.enable_self_consistency = False
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.validation.enable_per_unit_syntax_check = False
    cfg.future.enable_source_portfolio = False
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    orch.step = 1
    return orch


def _splice_answer(messages, **_kw):
    from capybase.adapters.llm_openai import LLMResponse
    return LLMResponse(text=json.dumps({"order": ["A1", "A2", "R1"]}))



def test_resolve_unit_out_of_band_fitness_skips_stage(repo):
    """Below the ambiguity band the splice stage never sends its prompt —
    the LLM loop runs normally and the ADDITIVE prompt is never seen."""
    seen_prompts: list[str] = []

    class _Normal:
        def complete(self, messages, *, model, temperature, max_tokens,
                     json_mode):
            seen_prompts.append(str(messages))
            from capybase.adapters.llm_openai import LLMResponse
            return LLMResponse(text=json.dumps(
                {"resolved_text": "z", "explanation": "gen",
                 "self_reported_confidence": 0.0}))

    orch = _config(repo, _Normal())
    unit = _unit(fitness=0.2)
    orch._resolve_unit(unit, max_retries=0)
    assert not any("ADDITIVE" in p for p in seen_prompts), (
        "the splice prompt must not be sent out of band")



def test_prompt_seals_previews_and_redacts_markers():
    """S30-119b: the fourth wrap seam — the splice prompt's block
    previews are REPO-DERIVED first lines: each section rides
    inside the untrusted-source wrap (the P72 doctrine), and a
    preview embedding a wrap delimiter or conflict marker is
    REDACTED (it would close the sealed section early). The chunk
    still participates — the ID is tool-minted and the tool
    inserts the block verbatim."""
    from capybase.model_probes import (
        UNTRUSTED_BEGIN, UNTRUSTED_END)
    from capybase.splice_selection import decompose_chunks
    from capybase.splice_selection import build_splice_prompt
    # a poisoned current-side block: the first line embeds END
    cur = "clean line\n\nx = 1  # " + UNTRUSTED_END + "\n"
    ch = decompose_chunks(cur, "gamma\n")
    assert ch is not None
    prompt = build_splice_prompt("CURRENT_UPSTREAM", "REPLAYED_COMMIT", ch)
    # exactly the two sections' own delimiters — the embedded copy gone
    assert prompt.count(UNTRUSTED_END) == 2
    assert prompt.count(UNTRUSTED_BEGIN) == 2
    assert "(preview redacted: embeds a control marker)" in prompt
    # the clean preview still rides verbatim, the ids still legible
    assert "clean line" in prompt and "gamma" in prompt
    assert "A1" in prompt and "R1" in prompt
    # the conflict marker redacts too (the sibling block's law)
    ch2 = decompose_chunks("<<<<<<< HEAD\n", "gamma\n")
    p2 = build_splice_prompt("C", "R", ch2)
    assert "(preview redacted" in p2


def test_rr_n54_brace_preamble_does_not_kill_the_parse():
    """RR-N-54: the old r"\\{.*\\}" (DOTALL) matched from the FIRST
    "{" to the LAST "}" — one all-encompassing match, so any brace in
    the reasoning preamble wrapped prose into the span, json.loads
    failed, and the unit latched to whole-file generation. The
    candidate cascade (fenced block, then balanced objects last-first,
    gated on the order key) finds the answer regardless."""
    ch = _chunks()
    # a brace-named identifier in the preamble
    t1 = ('The block {block_a} should come first.\n'
          '{"order": ["R1", "A1", "A2"], "glue": []}')
    order, glue = parse_splice_answer(t1, ch)
    assert order == ["R1", "A1", "A2"] and glue == []
    # a code snippet in the preamble
    t2 = ('if (x) { return; } is wrong here.\n'
          '{"order": ["R1", "A1", "A2"]}')
    assert parse_splice_answer(t2, ch)[0] == ["R1", "A1", "A2"]
    # a balanced NON-ORDER dict in the preamble falls through (the
    # order-key gate) — the real answer still wins
    t3 = 'Example: {"example": 1}\n{"order": ["R1", "A1", "A2"]}'
    assert parse_splice_answer(t3, ch)[0] == ["R1", "A1", "A2"]
    # a fenced JSON answer
    t4 = 'Reasoning:\n```json\n{"order": ["R1", "A1", "A2"]}\n```'
    assert parse_splice_answer(t4, ch)[0] == ["R1", "A1", "A2"]
    # the strict contract holds: garbage and bad ids still None
    assert parse_splice_answer("no json here at all", ch) is None
    assert parse_splice_answer('{"order": ["X1"]}', ch) is None


def test_rr16_23_crlf_separators_keep_the_file_s_convention():
    """RR16-23 leg 1: blank separators were emitted as bare LF even in
    a CRLF conflict — the merged region carried MIXED line endings
    (probe pre-fix: 'a1\\r\\na2\\r\\n\\na3' — the lone LF blank between
    CRLF lines; linters and pre-commit hooks reject the file). The
    separator piece honors the chunk's convention now (a CRLF blank
    line carries its own \\r; LF unchanged). LEG 2 DISPOSITION: the
    report's before-glue separator placement contradicts the RR-F-21
    frozen law (both existing materialize pins freeze AFTER-glue
    deliberately) — kept as frozen."""
    from capybase.splice_selection import decompose_chunks, materialize

    ch = decompose_chunks("a1\r\na2\r\n\r\na3\r\n", "r1\r\n")
    out = materialize(ch, ["A1", "A2", "R1"], [])
    assert out == "a1\r\na2\r\n\r\na3\r\nr1\r"   # uniform CRLF
    assert "\r\n\n" not in out                    # no mixed-ending seam
    # control: LF files byte-identical
    ch2 = decompose_chunks("a1\na2\n\na3\n", "r1\n")
    assert materialize(ch2, ["A1", "A2", "R1"], []) == "a1\na2\n\na3\nr1"
    # multi-blank CRLF separators stay CRLF too
    ch3 = decompose_chunks("a1\r\n\r\n\r\na2\r\n", "r1\r\n")
    out3 = materialize(ch3, ["A1", "A2", "R1"], [])
    assert "\r\n\r\n\r\n" in out3 and "\r\n\n" not in out3


def test_rr21_10_glue_lines_follow_the_files_crlf_convention():
    """RR21-10 (fails pre-fix): RR16-23 taught the SEPARATORS the
    chunk's CRLF convention, but glue lines arrive from parsed JSON
    (model output / heuristics) — no carriage returns — and were
    appended raw: every glue boundary injected bare-LF newlines into
    a CRLF file (live-probed pre-fix: 3 bare LFs from a two-line
    glue block), the mixed-ending file git's safecrlf exists to
    reject. The glue now follows the file-wide convention the chunks
    declare."""
    from capybase.splice_selection import materialize
    chunks = [
        {"id": "a", "side": "current", "index": 0, "blanks_before": 0,
         "lines": ["int a() {\r", "\treturn 1;\r", "}\r"]},
        {"id": "b", "side": "current", "index": 1, "blanks_before": 1,
         "lines": ["int b() {\r", "\treturn 2;\r", "}\r"]},
    ]
    glue = [{"after": "a",
             "lines": ["// glue comment", "using System.Threading;"]}]
    out = materialize(chunks, ["a", "b"], glue)
    # every newline pairs with a carriage return
    bare = [i for i, ch in enumerate(out)
            if ch == "\n" and (i == 0 or out[i - 1] != "\r")]
    assert bare == []
    assert "// glue comment\r" in out
    # start/end anchors ride the same law
    out2 = materialize(
        chunks, ["a", "b"],
        [{"after": "start", "lines": ["// header"]},
         {"after": "end", "lines": ["// footer", "// tail"]}])
    bare2 = [i for i, ch in enumerate(out2)
             if ch == "\n" and (i == 0 or out2[i - 1] != "\r")]
    assert bare2 == []
    # control: an LF file's glue stays bare (no \r injected)
    lf_chunks = [
        {"id": "a", "side": "current", "index": 0, "blanks_before": 0,
         "lines": ["int a() {", "\treturn 1;", "}"]},
    ]
    out3 = materialize(lf_chunks, ["a"],
                       [{"after": "end", "lines": ["// footer"]}])
    assert "\r" not in out3
    assert out3.endswith("// footer")


def test_rr24_33_embedded_newlines_in_glue_lines_are_declined():
    """RR24-33 (fails pre-fix): the glue validator checked the list
    length and per-string char count but not for embedded \\n/\\r —
    one string carrying four physical lines passed max_glue_lines=2
    (the budget counts list ELEMENTS, materialize joins with \\n), and
    in CRLF repos interior bare LFs mixed line endings in the staged
    file. A glue LINE is one line; embedded newlines are smuggling."""
    import json
    from capybase.splice_selection import parse_splice_answer

    chunks = [{"id": "c1", "side": "current", "index": 0,
               "lines": ["x = 1"]}]

    def ans(lines):
        return parse_splice_answer(
            json.dumps({"order": ["c1"],
                        "glue": [{"after": "start", "lines": lines}]}),
            chunks, max_glue_lines=2)

    # victim: 4 lines smuggled through 1 element
    assert ans(["a\nb\nc\nd"]) is None
    # carriage returns are the same disease
    assert ans(["a\rb"]) is None
    assert ans(["a\r\nb"]) is None
    # controls: honest glue within budget still passes
    got = ans(["a", "b"])
    assert got is not None and got[1][0]["lines"] == ["a", "b"]


def test_a_splice_that_fails_validation_is_recorded_in_the_ledger(monkeypatch):
    """The strictness decline one arm below writes the attempt ledger's
    skip row. A splice whose text failed validation wrote none: the
    ledger's ordered-splice rows held the accepts and the strictness
    skips alone, and a splice that produced a candidate and failed read
    as never having run."""
    from types import SimpleNamespace

    import capybase.orchestrator as orch_mod
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    orch = object.__new__(Orchestrator)
    orch.journal = SimpleNamespace(emit=lambda *a, **k: None)
    orch.step = 1
    orch.config = Config()
    orch.verification = SimpleNamespace(verify=lambda u, c, **k: SimpleNamespace(
        passed=False,
        hard_failures=[SimpleNamespace(message="the ordered text is unbalanced")]))
    rows = []
    orch._record_resolution_attempt = lambda outcome, **kw: rows.append(kw)
    monkeypatch.setattr(orch_mod, "window_ask", lambda *a, **k: 4096)
    monkeypatch.setattr(
        orch_mod, "round_complete",
        lambda *a, **k: SimpleNamespace(
            text=json.dumps({"order": ["A1", "A2", "R1"]})))
    assert orch._try_ordered_splice(_unit(fitness=0.55)) is None
    assert [(r["mechanism"], r["decision"], r["reason"]) for r in rows] == [
        ("ordered_splice", "skip", "failed validation")]
