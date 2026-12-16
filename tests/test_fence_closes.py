"""The fence closer law has one home beside the opener.

``fence_opens`` owns the opener grammar (CommonMark §4.5's backtick and
tilde runs), but the closer was spelled three ways that disagree on the
same reply: a bare same-char prefix test in ``_extract_fenced`` (a
shorter run, or a run carrying an info string, closed the block), the
run-length test inline in ``_iter_fenced_blocks``, and a per-line parity
count in the streaming early-stop guard. A reply that opens a four-tick
fence, holds a superseded draft, and carries a three-tick interior line
reads closed under the prefix law and still-open under the run-length
law — the stream could stop on the draft the interior line precedes
(the RR25-25 truncation). Two further seats spelled the OPENER test
themselves and saw backticks only: the few-shot truncation closer and
the envelope binding (a tilde-fenced reply bound no pair).
"""

from types import SimpleNamespace as NS

import capybase.adapters.parsers as parsers
from capybase.adapters.llm_openai import _try_parse_complete
from capybase.orchestrator import _envelope_merge_fence
from capybase.resolution_engine import _truncate_lines

BT3 = "```"
BT4 = "````"


def _corner_reply():
    """A complete draft fence pair, then a four-tick fence holding a
    complete-looking dict and a three-tick interior line, then the reply
    is cut: under the run-length law the four-tick fence is still open."""
    return (
        f"{BT3}json\n"
        '{"v": 1}\n'
        f"{BT3}\n"
        f"{BT4}json\n"
        '{"v": 2}\n'
        f"{BT3}\n"
    )


def test_fence_closes_is_the_run_length_law():
    """Same char, run at least the opener's, no info string after it."""
    assert parsers.fence_closes(BT3, BT3) is True
    assert parsers.fence_closes(BT3, BT3 + "   ") is True   # trailing spaces
    assert parsers.fence_closes(BT4, BT3) is False          # shorter run
    assert parsers.fence_closes(BT3, BT4) is True           # longer run
    assert parsers.fence_closes(BT3, BT3 + "js") is False   # info string
    assert parsers.fence_closes("~~~", BT3) is False        # char mismatch
    assert parsers.fence_closes("~~~", "~~~") is True


def test_extract_fenced_does_not_close_a_four_tick_fence_on_a_three_tick_line():
    """The prefix test returned the four-tick fence's cut fragment as a
    COMPLETE block; under the run-length law the last complete block is
    the draft pair's."""
    assert parsers._extract_fenced(_corner_reply()) == '{"v": 1}'


def test_extract_fenced_single_line_four_tick_pair_keeps_its_body():
    """The single-line pair arm sliced the opener by the three-character
    token fence_opens returns and searched the closer with the same
    token, so on a four-tick pair everything rode one tick into the
    body: the fourth tick and the language tag stayed in the content
    (the tag-strip cannot match a leading backtick) and the interior
    three-tick run — the thing a four-tick fence exists to carry —
    closed the body early."""
    # interior three-tick run survives; the opener's own tag does not
    assert parsers._extract_fenced(
        '````json {"a": "x```y"} ````') == '{"a": "x```y"} '
    # a plain four-tick pair: body whole, tag gone
    assert parsers._extract_fenced('````json {"a": 1} ````') == '{"a": 1} '
    # the three-tick control is unchanged
    assert parsers._extract_fenced('```json {"a": 1} ```') == '{"a": 1} '


def test_iter_fenced_blocks_marks_the_four_tick_block_unterminated():
    """Guard for the shared-helper join: the reader that already
    implemented the run-length law keeps its verdicts (the interior
    three-tick line stays in the unterminated body, as content)."""
    got = list(parsers._iter_fenced_blocks(_corner_reply()))
    assert got[0] == ("json", '{"v": 1}', True)
    assert got[1] == ("json", '{"v": 2}\n```\n', False)


def test_streaming_guard_keeps_reading_past_a_superseded_draft():
    """The parity count read the three-tick interior line as the closer of
    the four-tick fence (even count overall) and the guard let the stream
    terminate on the cut fragment; under the run-length law the fence is
    still open and the guard vetoes the early stop."""
    assert _try_parse_complete(_corner_reply()) == ({}, [])


def test_envelope_binding_sees_a_tilde_fence():
    """The envelope's fence-line list was backtick-only: a tilde-fenced
    reply bound no pair and the caller declined."""
    unit = NS(current=NS(text="alpha\nshared\n"),
              replayed=NS(text="beta\nshared\n"))
    raw = "~~~json\nalpha\nbeta\n~~~\n"
    assert _envelope_merge_fence(raw, unit) == "alpha\nbeta"


def test_truncated_tilde_fence_counts_as_open():
    """The few-shot truncation closer counted backtick openers only: a
    truncated ~~~ fence was never seen as open. The count uses
    fence_opens (the fence grammar's one home), and the closer is the
    token the last opener answered — a backtick run does not close a
    tilde fence."""
    text = "~~~json\n" + "".join(f"line {i}\n" for i in range(5))
    out = _truncate_lines(text, max_lines=5)
    assert out.endswith("~~~\n...")
    # a truncated backtick fence still closes with a backtick run
    ticks = "```python\n" + "".join(f"line {i}\n" for i in range(5))
    out_ticks = _truncate_lines(ticks, max_lines=5)
    assert out_ticks.endswith("```\n...")
    # an already-closed tilde pair is untouched (even count)
    balanced = "text\n~~~js\nx\n~~~\nmore\nmore2\nmore3\n"
    out2 = _truncate_lines(balanced, max_lines=5)
    assert sum(1 for ln in out2.splitlines()
               if parsers.fence_opens(ln)) == 2


def test_truncation_closes_a_wide_fence_with_its_own_run():
    """An opener of four ticks is closed by a run of four or more — the
    tree's own fence_closes refuses three against four. The truncator
    appended the three-tick token fence_opens answers, whatever the
    opener's run, and the rest of the prompt stood inside the fence the
    appended line claimed to close."""
    for fence in ("````", "~~~~"):
        head = f"{fence}rust\n" + "".join(f"fn {c}() {{}}\n" for c in "abcde")
        out = _truncate_lines(head, max_lines=5)
        assert out.endswith(fence + "\n..."), out
        assert parsers.fence_closes(fence, out.split("\n")[-2])
        # the tree's own reader finds the block closed
        blocks = [(lang, closed) for lang, _body, closed
                  in parsers._iter_fenced_blocks(out)]
        assert blocks == [("rust", True)], blocks
    # the three-tick opener still closes with three
    plain = "```rust\nfn a() {}\nfn b() {}\nfn c() {}\nfn d() {}\nfn e() {}"
    assert _truncate_lines(plain, max_lines=5).endswith("```\n...")


def test_truncation_closes_the_fence_still_open_not_an_inner_run():
    """The fence still open at the cut is found by pairing — a line
    closes the open fence when fence_closes says so — not by counting
    fence lines. A three-tick run inside a four-tick fence is content:
    counted, it read as the fence's closer and a later one as a new
    opener, and the line appended was an inner run that closes nothing."""
    head = "````md\n```\ninner\n```\nouter\nlast"
    out = _truncate_lines(head, max_lines=5)
    assert out.endswith("````\n...")
    blocks = [(lang, closed) for lang, _body, closed
              in parsers._iter_fenced_blocks(out)]
    assert blocks == [("md", True)], blocks
    # an inner run carrying an info string is content as well
    info = "````md\n```js\ninner\nouter\nlast"
    assert _truncate_lines(info, max_lines=4).endswith("````\n...")


def test_the_run_a_line_opens_with_is_read_where_it_is_spelled():
    """Four fence readers spelled the run a line opens with as a
    subtraction over lstrip — the closer, the two block walkers and the
    streaming guard — beside fence_run, which exists to answer it. They
    read fence_run now, and the arithmetic stands there alone."""
    import inspect
    import re as _re

    import capybase.adapters.llm_openai as openai_adapter

    arithmetic = _re.compile(r"lstrip\((?:fence_char|tok\[0\]|_tok\[0\])\)")
    for module in (parsers, openai_adapter):
        spelled = [ln.strip() for ln in inspect.getsource(module).split("\n")
                   if arithmetic.search(ln)]
        assert spelled == [], spelled
    assert "lstrip(" in inspect.getsource(parsers.fence_run)   # the one place
    for fn in (parsers.fence_closes, parsers._extract_fenced,
               parsers._iter_fenced_blocks, openai_adapter._try_parse_complete):
        assert "fence_run(" in inspect.getsource(fn), fn.__name__


def test_the_closer_reads_a_candidates_run_by_the_openers_law():
    """The closer's reading of its candidate line is fence_run's — the
    run a line opens with — and it stays the closer it was: a line of
    the other fence char closes nothing whatever its run, a run too
    short to be a fence closes nothing, and a longer run of the opener's
    own char closes."""
    assert parsers.fence_closes(BT3, "~~~~~") is False
    assert parsers.fence_closes("~~~", BT4) is False
    assert parsers.fence_closes(BT3, "``") is False
    assert parsers.fence_closes(BT3, "`x`") is False
    assert parsers.fence_closes(BT4, BT3) is False
    assert parsers.fence_closes(BT4, BT4 + "`") is True
    assert parsers.fence_closes("~~~", "~~~ json") is False
    # the walkers, on a four-tick fence around a three-tick run
    doc = "intro\n````python\n```\ninner\n```\n````\nafter\n"
    blocks = [(lang, closed) for lang, _b, closed
              in parsers._iter_fenced_blocks(doc)]
    assert blocks == [("python", True)], blocks
    assert parsers._extract_fenced("````json\n```\n````") == "```"
    # the guard: the three-tick line is content — the reply is still
    # being written, and nothing is parsed
    assert _try_parse_complete('{"resolved_text": "x"}\n````\n```\n') == ({}, [])
