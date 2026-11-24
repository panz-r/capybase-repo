"""S28-197 — the local-declaration injection mode (pilot-gated).

The tokenizer family's fixed points (0126/0128/0130 + parser_cache/rule):
the pristine sides carry the missing local's declaring line verbatim
(replayed:376 — a `Type name(arg, arg);` constructor line), the
model's splice dropped it, and the rung's line_replace mode whack-a-moles
34/34 (each use-site swap renames the missing symbol). The mode inserts
the side's declaring line before the symbol's first use; the whole-file
compile gate owns the verdict. (RR51-13: the pilot flag died in
S30-139's flag-law purge — the rung is always-on; the legs below
inject the config via SimpleNamespace as historical shape only.)

Every C++ fixture here is synthetic: an invented telemetry codebase
stands in for the corpus files, keeping only the structural shape each
test pins. Case ids and the "tokenizer family" name the corpus reads.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import Orchestrator
from capybase.verification import inject_local_declaration


class _RecJournal:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, event, payload, **_kw):
        self.events.append((event, payload))


def _unit():
    return ConflictUnit(
        session_id="s", step_index=0, path="src/p.cpp", language="cpp",
        conflict_type="UU", unit_id="src/p.cpp:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="int main(){\n}\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="int main(){\n  codec.DecodeFrames();\n}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="int main(){\n  SampleCodec codec(frame_opts, checksum_table);\n  codec.DecodeFrames();\n}\n"),
        original_worktree_text="", marker_span=(0, 0),
    )


# ---------------------------------------------------------------------------
# the local-placement helper
# ---------------------------------------------------------------------------

def test_inserts_before_first_use():
    buf = "int main(){\n  codec.DecodeFrames();\n}\n"
    decl = "SampleCodec codec(frame_opts, checksum_table);"
    out = inject_local_declaration(buf, decl, "codec")
    lines = out.splitlines()
    assert lines[1].strip() == decl
    assert lines[2].strip().startswith("codec.DecodeFrames")


def test_already_present_dedupes():
    decl = "SampleCodec codec(frame_opts, checksum_table);"
    buf = f"int main(){{\n  {decl}\n  codec.DecodeFrames();\n}}\n"
    assert inject_local_declaration(buf, decl, "codec") is None


def test_no_use_site_returns_none():
    assert inject_local_declaration(
        "int main(){\n}\n",
        "SampleCodec codec(frame_opts, checksum_table);", "codec") is None


def test_malformed_decl_returns_none():
    assert inject_local_declaration(
        "int main(){\n  codec.x();\n}\n", "", "codec") is None
    assert inject_local_declaration(
        "int main(){\n  codec.x();\n}\n", "a\nb", "codec") is None


# ---------------------------------------------------------------------------
# the rung's flag-gated mode
# ---------------------------------------------------------------------------

def _orch(*, flag: bool, sides):
    orch = Orchestrator.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    orch.config = SimpleNamespace(future=SimpleNamespace(
        enable_declaration_restoration=flag))
    orch._micro_stage_sides = lambda path: (sides, "")
    return orch


SIDES = {
    "current": "int main(){\n  sink.GetCodec().DecodeFrames(frame_opts);\n}\n",
    "replayed": ("int main(){\n"
                 "  SampleCodec codec(frame_opts, checksum_table);\n"
                 "  codec.DecodeFrames();\n}\n"),
}


def _failures(msg="src/p.cpp:2:3: error: 'codec' was not declared in this scope"):
    return [SimpleNamespace(message=msg)]


def _accepted():
    cand = SimpleNamespace(
        resolved_text="int main(){\n  codec.DecodeFrames();\n}\n",
        candidate_id="src/p.cpp:1:0:llm")
    return [(_unit(), cand)]


def test_declaration_mode_fires_under_flag(monkeypatch):
    import capybase.orchestrator as orch_mod
    orch = _orch(flag=True, sides=SIDES)
    monkeypatch.setattr(
        orch_mod, "_resolved_buffer",
        lambda original, accepted: "int main(){\n  codec.DecodeFrames();\n}\n")
    out = orch._try_symbol_injection_repair(
        "src/p.cpp", "orig", _accepted(), _failures(), 0)
    assert out is not None
    repaired = out[0][1].resolved_text
    assert "SampleCodec codec(frame_opts, checksum_table);" in repaired
    assert (repaired.index("SampleCodec codec(")
            < repaired.index("codec.DecodeFrames"))
    kinds = [p.get("kind") for e, p in orch.journal.events
             if e == "symbol_inject_applied"]
    assert kinds == ["declaration_local"]



def test_not_declared_class_skips_line_replace_under_flag(monkeypatch):
    """Under the flag a not-declared failure never takes the use-site
    swap — the whack-a-mole mode (S28-197's core correction). RR51-09
    (§5.1): the lone negative leg was fully subsumed (the :392 test
    asserts it AND more on the identical fixture) and a dead flag-path
    (nothing fires, kinds == []) passed it — the positive leg is its
    own teeth now."""
    import capybase.orchestrator as orch_mod
    orch = _orch(flag=True, sides=SIDES)
    monkeypatch.setattr(
        orch_mod, "_resolved_buffer",
        lambda original, accepted: "int main(){\n  codec.DecodeFrames();\n}\n")
    orch._try_symbol_injection_repair(
        "src/p.cpp", "orig", _accepted(), _failures(), 0)
    kinds = [p.get("kind") for e, p in orch.journal.events
             if e == "symbol_inject_applied"]
    assert "line_replace" not in kinds
    assert kinds == ["declaration_local"], kinds


# ---------------------------------------------------------------------------
# S28-197 v2: the hoist variant
# ---------------------------------------------------------------------------

def test_hoist_moves_decl_above_use():
    from capybase.verification import hoist_local_declaration
    buf = ("int main(){\n"
           "  codec.DecodeFrames();\n"
           "  SampleCodec codec(frame_opts);\n"
           "}\n")
    out = hoist_local_declaration(buf, "codec")
    lines = out.splitlines()
    decl_i = next(i for i, l in enumerate(lines) if "SampleCodec codec" in l)
    use_i = next(i for i, l in enumerate(lines) if "DecodeFrames" in l)
    assert decl_i < use_i
    assert len(lines) == 4  # a move: line count unchanged


def test_hoist_declines_when_ordered_or_absent():
    from capybase.verification import hoist_local_declaration
    ordered = ("int main(){\n"
               "  SampleCodec codec(frame_opts);\n"
               "  codec.DecodeFrames();\n}\n")
    assert hoist_local_declaration(ordered, "codec") is None
    assert hoist_local_declaration("int main(){\n}\n", "codec") is None


# ---------------------------------------------------------------------------
# S28-197 v3: the block transplant
# ---------------------------------------------------------------------------

def test_block_insert_moves_the_whole_block():
    from capybase.verification import inject_local_block
    buf = "int main(){\n  cursor.Advance();\n}\n"
    block = ["auto frames = read_frames();",
             "FrameCursor cursor(frames, channels);"]
    out = inject_local_block(buf, block, "cursor")
    lines = out.splitlines()
    assert lines[1].strip() == "auto frames = read_frames();"
    assert lines[2].strip() == "FrameCursor cursor(frames, channels);"
    assert lines[3].strip() == "cursor.Advance();"


def test_block_already_present_dedupes():
    from capybase.verification import inject_local_block
    block = ["auto frames = read_frames();",
             "FrameCursor cursor(frames, channels);"]
    buf = "int main(){\n" + "\n".join(block) + "\n  cursor.Advance();\n}\n"
    assert inject_local_block(buf, block, "cursor") is None


def test_expand_block_collects_referenced_locals():
    from capybase.verification import expand_declaration_block
    side = ("int main(){\n"
            "  auto frames = ReadAll();\n"
            "  auto channels = arena.Make();\n"
            "  FrameCursor cursor(frames, channels);\n"
            "  cursor.Advance();\n"
            "}\n")
    block = expand_declaration_block(side, "FrameCursor cursor(frames, channels);", "cursor")
    assert any("auto frames" in ln for ln in block)
    assert any("auto channels" in ln for ln in block)
    assert len(block) <= 5


def test_expand_block_bounded_and_terminates():
    from capybase.verification import expand_declaration_block
    side = "\n".join(f"auto v{i} = f(v{i-1});" for i in range(20))
    side += "\nFrameCursor cursor(v19);\n"
    block = expand_declaration_block(side, "FrameCursor cursor(v19);", "cursor")
    assert len(block) <= 5  # bounded despite the chain


def test_expand_window_reaches_the_member_block():
    """The 0127 pilot read: the referenced locals sit as the enclosing
    scope's member block 8-11 lines ABOVE the use — the ±5 window
    missed them (block_lines=1). The ±12 window reaches them."""
    from capybase.verification import expand_declaration_block
    lines = ["struct C {"]
    lines += [f"  int filler{i};" for i in range(8)]
    lines += [
        "  ChannelList channels;",
        "  ScratchArena scratch_pool;",
        "  size_t frame_budget = 0;",
        "  FrameWalker frame_walker(frames);",
        "  FrameCursor cursor(frame_walker, channels, scratch_pool, frame_budget);",
    ]
    side = "\n".join(lines)
    block = expand_declaration_block(
        side, "FrameCursor cursor(frame_walker, channels, scratch_pool, frame_budget);", "cursor")
    assert any("channels;" in ln for ln in block)
    assert any("scratch_pool;" in ln for ln in block)
    assert any("frame_budget" in ln for ln in block)
    assert len(block) <= 5


def test_hoist_declines_cross_function():
    """The pilot2 0126 read: `auto& sink` in an EARLIER function must
    neither hoist (it would break the donor) nor read as 'ordered'."""
    from capybase.verification import hoist_local_declaration
    buf = ("int a(){\n"
           "  auto &sink = OpenSink();\n"
           "  return sink.x;\n"
           "}\n"
           "\n"
           "int b(){\n"
           "  sink.DecodeFrames();\n"
           "  return 0;\n"
           "}\n")
    # the use is AFTER the decl in file order but in another function:
    # the hoist declines (not 'ordered' — the use's scope needs its own)
    assert hoist_local_declaration(buf, "sink") is None


def test_hoist_fires_same_function_only():
    from capybase.verification import hoist_local_declaration
    buf = ("int b(){\n"
           "  sink.DecodeFrames();\n"
           "  auto &sink = OpenSink();\n"
           "  return sink.x;\n"
           "}\n")
    out = hoist_local_declaration(buf, "sink")
    assert out is not None
    assert out.splitlines()[1].strip() == "auto &sink = OpenSink();"


def test_same_function_boundary_detection():
    from capybase.verification import _same_function
    lines = ["int a(){", "  int x;", "}", "", "int b(){", "  int y;", "}"]
    assert _same_function(lines, 1, 1) is True
    assert _same_function(lines, 1, 5) is False  # crossed the boundary


# ---------------------------------------------------------------------------
# S28-197 v3.4: the pilot4 reads — the suffix false positive, the
# namespace-blind scope test, failing-use anchoring, the artifact split
# ---------------------------------------------------------------------------

def test_decl_shape_rejects_suffix_collisions():
    """pilot4 0126: `staging_sink = new_unique<SinkStore>();` matched
    as a declaration of `sink` (the type token absorbed the
    `staging_` prefix), giving the guard a false _existing."""
    from capybase.verification import _declaration_line_idx
    lines = ["\tstaging_sink = new_unique<SinkStore>();",
             "\tSinkStore sink;",
             "\tauto &sink = OpenSink();"]
    assert _declaration_line_idx(lines, "sink") == 1
    assert _declaration_line_idx(lines[:1], "sink") is None


def test_same_function_namespace_aware():
    """pilot4 0126: the whole file sits inside `namespace duckdb {}` —
    depth never returns to 0, so the s27 depth-0 test called ANY two
    lines same-function (line 34 vs 375) and the guard skipped."""
    from capybase.verification import _same_function
    ns = ["namespace uplink {",
          "void a() {",
          "  auto &sink = OpenSink();",
          "}",
          "void b() {",
          "  sink.GetCodec();",
          "}",
          "}"]
    assert _same_function(ns, 2, 5) is False   # different functions
    assert _same_function(ns, 4, 5) is True    # same function
    assert _same_function(ns, 0, 5) is True    # namespace scope: visible


def test_same_function_block_visibility():
    """The enclosing-depth drop IS C++ visibility: a local declared in an
    if-block is out of scope once the block closes."""
    from capybase.verification import _same_function
    src = ["void f() {",
           "  if (x) {",
           "    SampleCodec c(a, b);",
           "  }",
           "  c.use();",
           "}"]
    assert _same_function(src, 2, 4) is False  # block closed in between
    assert _same_function(src, 1, 4) is True   # function-level: visible


def test_hint_anchors_at_the_failing_use():
    """pilot4 0126: first-use anchoring put the insert in the DONOR
    function (its own `sink` reference at line 43); the failing use
    sat at 375. The hint pins the insert to the failing scope."""
    buf = ("void donor() {\n"
           "  auto &sink = OpenSink();\n"
           "  sink.Drain();\n"
           "}\n"
           "void failing() {\n"
           "  sink.GetCodec();\n"
           "}\n")
    out = inject_local_declaration(
        buf, "SinkStore sink;", "sink", use_idx_hint=5)
    lines = out.splitlines()
    assert lines[5].strip() == "SinkStore sink;"
    assert lines[6].strip().startswith("sink.GetCodec")


def test_hint_ignored_when_line_lacks_the_symbol():
    buf = "int main() {\n  codec.x();\n}\n"
    out = inject_local_declaration(
        buf, "SampleCodec c(a);", "codec", use_idx_hint=0)
    assert out is not None
    assert out.splitlines()[1].startswith("SampleCodec")


def test_block_insert_hint_anchors_at_the_failing_use():
    from capybase.verification import inject_local_block
    buf = ("void donor() {\n"
           "  auto &sink = OpenSink();\n"
           "}\n"
           "void failing() {\n"
           "  sink.x();\n"
           "}\n")
    out = inject_local_block(
        buf, ["SinkStore sink;", "Helper helper;"], "sink",
        use_idx_hint=4)
    lines = out.splitlines()
    assert lines[4].startswith("SinkStore sink;")
    assert lines[5].strip() == "Helper helper;"


ARTIFACT_SIDES = {
    "current": "int other() {\n  phantom2.Symbol();\n}\n",
    "replayed": "int other2() {\n  int x = 4;\n}\n",
}


def test_artifact_use_line_falls_to_line_replace(monkeypatch):
    """v3.4 split: a failing use line that exists in NO side is a splice
    artifact — the declaration family declines (no declaration can fix
    an invented use site) and line_replace owns the round."""
    import capybase.orchestrator as orch_mod
    orch = _orch(flag=True, sides=ARTIFACT_SIDES)
    buf = "int main(){\n  phantom.Symbol();\n}\n"
    monkeypatch.setattr(orch_mod, "_resolved_buffer",
                        lambda original, accepted: buf)
    orch._try_symbol_injection_repair(
        "src/p.cpp", "orig", _accepted(),
        _failures("src/p.cpp:2:3: error: 'phantom' was not declared in this scope"),
        0)
    kinds = [p.get("kind") for e, p in orch.journal.events
             if e == "symbol_inject_applied"]
    assert "declaration_local" not in kinds
    assert "declaration_hoist" not in kinds
    assert "line_replace" in kinds


def test_verbatim_use_keeps_the_declaration_class(monkeypatch):
    """The complementary half of the split: a failing use line that IS
    verbatim in a side (the 0127 family) keeps v3.3 semantics —
    declaration insert, no line_replace."""
    import capybase.orchestrator as orch_mod
    orch = _orch(flag=True, sides=SIDES)
    monkeypatch.setattr(
        orch_mod, "_resolved_buffer",
        lambda original, accepted: "int main(){\n  codec.DecodeFrames();\n}\n")
    orch._try_symbol_injection_repair(
        "src/p.cpp", "orig", _accepted(), _failures(), 0)
    kinds = [p.get("kind") for e, p in orch.journal.events
             if e == "symbol_inject_applied"]
    assert "declaration_local" in kinds
    assert "line_replace" not in kinds


# ---------------------------------------------------------------------------
# S28-197 v3.5: the pilot4 completion reads — the anchor dropped from the
# block, the donor-function presence blocking the transplant
# ---------------------------------------------------------------------------

SIDE_0127 = """
void donor(FrameBatch &frames) {
}
ChannelPlan Build(StationCatalog &station) {
	bool retry_later = false;
	FrameBatch frames;
	ChannelList channels;
	ScratchArena scratch_pool;
	size_t frame_budget = 0;
	FrameCursor cursor(frames, channels, scratch_pool, frame_budget);
	PaddingStack padding_gaps;
	UplinkFrameLayout layout(payload, cursor);
	codec.DecodeFrames();
}
"""

BUFFER_0127 = """void OnFrameClosed(const SampleCodec &c, FrameCursor cursor, string text) {
}
ChannelPlan Build(StationCatalog &station) {
	bool retry_later = false;
	FrameBatch frames;
	ChannelList channels;
	ScratchArena scratch_pool;
	PaddingStack padding_gaps;
	string trimmed_payload;
	int attempt_count = 0;
	UplinkFrameLayout layout(trimmed_payload, cursor);
	codec.DecodeFrames();
}
"""


def test_expand_keeps_the_anchor_and_stays_contiguous():
    """pilot4 0127: the v3.1 walk rebuilt the block by side membership,
    and the stripped anchor never matched its own tab-prefixed side
    line — the shipped 'block' was 4 generic locals with NO symbol
    declaration. A same-text local in a donor function (line 3 here)
    must also stay OUT (contiguity)."""
    from capybase.verification import expand_declaration_block
    decl = ("FrameCursor cursor(frames, channels, scratch_pool, "
            "frame_budget);")
    block = expand_declaration_block(SIDE_0127, decl, "cursor")
    # side order: referenced locals first, the anchor LAST (its ctor
    # arguments need the locals declared first) — raw, tab-prefixed.
    assert block[-1].strip() == decl
    assert block[-1].startswith("\t")
    assert any("frame_budget = 0" in b for b in block)
    assert len(block) == 5                     # contiguous 199..203 shape
    assert all("donor" not in b for b in block)


def test_transplant_not_blocked_by_donor_generic_local():
    """pilot4 0127: the v3 presence guard keyed on block_lines[0] — the
    first GENERIC local, which the buffer's donor function already had
    — so the whole transplant returned None and the rung fell through
    to derived prototypes. v3.5 keys on the anchor, scope-aware."""
    from capybase.verification import expand_declaration_block, inject_local_block
    decl = ("FrameCursor cursor(frames, channels, scratch_pool, "
            "frame_budget);")
    block = expand_declaration_block(SIDE_0127, decl, "cursor")
    out = inject_local_block(
        BUFFER_0127, block, "cursor", use_idx_hint=10)
    assert out is not None
    nl = out.splitlines()
    # the 5-line block sits before the failing use (0-based 10):
    # four locals then the anchor, then the use line
    assert nl[14].strip() == decl
    assert nl[15].strip().startswith("UplinkFrameLayout")
    # the donor copies remain; the transplant added the missing pair
    assert sum(1 for ln in nl if "FrameBatch frames;" in ln) == 2
    assert sum(1 for ln in nl if ln.strip().startswith("FrameCursor cursor(")) == 1


def test_transplant_blocked_by_same_scope_anchor():
    """The complementary pin: when the use's OWN scope already declares
    the symbol, the transplant must still decline (no duplicates)."""
    from capybase.verification import expand_declaration_block, inject_local_block
    decl = ("FrameCursor cursor(frames, channels, scratch_pool, "
            "frame_budget);")
    block = expand_declaration_block(SIDE_0127, decl, "cursor")
    buf = BUFFER_0127.replace(
        "\tPaddingStack padding_gaps;",
        "\tPaddingStack padding_gaps;\n\t" + decl)
    assert inject_local_block(buf, block, "cursor", use_idx_hint=11) is None


def test_single_line_dedup_scope_aware():
    """inject_local_declaration's dedup had the same buffer-global
    flaw: an identical line in a DONOR function returned None (the
    insert never happened). Only a same-scope copy declines now."""
    buf = ("void donor() {\n"
           "  SinkStore sink;\n"
           "  sink.warm();\n"
           "}\n"
           "void failing() {\n"
           "  sink.GetCodec();\n"
           "}\n")
    out = inject_local_declaration(buf, "SinkStore sink;", "sink",
                                   use_idx_hint=5)
    assert out is not None
    assert out.splitlines()[5].strip() == "SinkStore sink;"
    same_scope = ("void failing() {\n"
                  "  SinkStore sink;\n"
                  "  sink.GetCodec();\n"
                  "}\n")
    assert inject_local_declaration(
        same_scope, "SinkStore sink;", "sink", use_idx_hint=2) is None


def test_rr9_42_donor_declaration_does_not_capture_the_hoist():
    """RR9-42 (fails pre-fix): the hoist's declaration lookup was
    file-wide first-match — a DONOR function's declaration of a common
    name (cache/state/tokens) bound the lookup, and the donor's own
    earlier use then aborted the hoist ('already ordered') before the
    TARGET function's out-of-order pair was ever examined. The lookup
    is scoped to the failing use's function (use_idx_hint), and the
    same-function check precedes the order check."""
    from capybase.verification import hoist_local_declaration as h
    buf = ("void donor(void) {\n    int cache = 1;\n    use(cache);\n}\n"
           "void target(void) {\n    work(cache);\n    int cache = 2;\n}\n")
    # VICTIM: the donor's decl no longer captures — the target's own
    # decl hoists above ITS use; the donor block is untouched
    out = h(buf, "cache", use_idx_hint=5)
    assert out is not None
    assert out == ("void donor(void) {\n    int cache = 1;\n    use(cache);\n}\n"
                   "void target(void) {\n    int cache = 2;\n    work(cache);\n}\n")
    # CONTROL: the no-hint default keeps today's behavior (the
    # file-wide lookup sees the donor first and declines)
    assert h(buf, "cache") is None


def test_rr13_08_keyword_exclusion_and_directional_visibility():
    """RR13-08 (fails pre-fix on both legs). LEG 1: _DECL_SHAPE_TEMPLATE
    accepted any identifier as the "type" — `return sym;` matched as a
    declaration of sym and the hoist moved the RETURN above the use,
    terminating the function early. Statement keywords never head a
    declaration now. LEG 2: _same_function's base keyed on the
    EARLIER line — when the hoist passed decl-after-use (the
    out-of-order shape) the base came from the use's nested block and
    a function-scope declaration read as out of scope. The base is
    the DECLARATION's enclosing depth (the contract was always
    directional: a-decl visible at b-use); the block-visibility law
    (a block-local dies with its block) is preserved."""
    from capybase.verification import hoist_local_declaration as H
    # LEG 1: `return x;` is not a declaration — no hoist
    assert H("int target(void) {\n    use(x);\n    return x;\n}\n",
             "x") is None
    # LEG 2: a function-scope decl below an if-block use hoists
    buf = ("void f(void) {\n    if (c) {\n        use(sym);\n    }\n"
           "    int sym = 1;\n}\n")
    out = H(buf, "sym", use_idx_hint=2)
    assert out is not None and out.index("int sym") < out.index("use(sym)")
    # the block-visibility law stands (pinned above, re-frozen here)
    from capybase.verification import _same_function
    src = ["void f() {", "  if (x) {", "    SampleCodec c(a, b);",
           "  }", "  c.use();", "}"]
    assert _same_function(src, 2, 4) is False
    assert _same_function(src, 1, 4) is True
