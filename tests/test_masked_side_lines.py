"""A side line the prompt showed comment-masked is the line the model copies.

The code-resolution prompt blanks DEFERRED comments in the sides for
fourteen languages, and the pass that reconciles them runs for four. In
the other ten a model that copies a side line copies the blank:
``x = 1;  /* why */`` comes back as ``x = 1;`` and a run of spaces, and the
comment has left the merge (libuv-history-0011: two of upstream's own
lines; jsonc-history-0002: an ``#endif`` that named its condition). The
answer's line is now compared with the sides' lines as the prompt showed
them: a line equal to a side line's masked form is that side line. The
fixtures are synthetic code of the same shape.
"""
from __future__ import annotations

import json
from types import SimpleNamespace as NS

from capybase.adapters.string_lexer import mask_deferable_comments
from capybase.conflict_model import ConflictSide, ConflictUnit

PATH = "src/unix/mach.h"
# two insertions at one slot: upstream a typedef and a struct, the
# replayed commit a small enum
CUR = ("/* clocks */\n"
       "typedef enum {\n"
       "  TICK_PRECISE = 0,  /* the finest clock there is */\n"
       "  TICK_FAST = 1      /* the cheapest clock there is */\n"
       "} tick_clock_t;\n"
       "\n"
       "struct waiter_queue {\n"
       "  unsigned int size;\n"
       "  unsigned int offset;\n"
       "  int fds[1];\n"
       "};\n")
REP = "\nenum {\n  LOOP_HALT_ON_SIGNAL = 1\n};\n"
PRECISE, FAST = CUR.split("\n")[2], CUR.split("\n")[3]


def _shown(text: str, language: str = "c") -> str:
    """A side as the prompt shows it: its deferred comments blanked."""
    return mask_deferable_comments(text, language)[0]


def _lines(text: str, *indices: int) -> str:
    return "".join(line + "\n" for line in (text.split("\n")[i] for i in indices))


def _with_clock_comments(shown_cur: str) -> str:
    """The shown current side with its two clock lines back as they are;
    the comment line the prompt blanked (``/* clocks */``) stays blank."""
    lines = shown_cur.split("\n")
    lines[2], lines[3] = PRECISE, FAST
    return "\n".join(lines)


def _unit(cur: str = CUR, rep: str = REP, language: str = "c") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=PATH, language=language,
        conflict_type="UU", unit_id=f"{PATH}:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", structural_metadata={},
    )


# ---------------------------------------------------------------------------
# the mask's inverse
# ---------------------------------------------------------------------------


def test_a_copied_masked_line_is_given_the_side_line():
    from capybase.resolution_engine import _restore_masked_side_lines

    shown = _lines(_shown(CUR), 2, 3)
    assert shown != _lines(CUR, 2, 3)          # the comments are gone
    got = _restore_masked_side_lines(shown, (CUR, REP, ""), "c")
    assert got == (_lines(CUR, 2, 3), 2)
    assert "the finest clock there is" in got[0]
    assert "the cheapest clock there is" in got[0]


def test_the_answers_own_indentation_is_kept():
    from capybase.resolution_engine import _restore_masked_side_lines

    shown = _shown(CUR).split("\n")[2]
    assert shown != PRECISE and shown.startswith("  TICK_PRECISE = 0,")
    got = _restore_masked_side_lines("    " + shown.lstrip() + "\n", (CUR, REP, ""), "c")
    assert got == ("    " + PRECISE.lstrip() + "\n", 1)


def test_a_comment_inside_a_line_is_restored_too():
    from capybase.resolution_engine import _restore_masked_side_lines

    side = "int a;  /* the first */  int b; /* the second */ int c;\n"
    got = _restore_masked_side_lines(_shown(side), (side, "", ""), "c")
    assert got == (side, 1)


def test_the_hash_family_too():
    from capybase.resolution_engine import _restore_masked_side_lines

    side = "    return 'hi'  # the short greeting\n"
    got = _restore_masked_side_lines(_shown(side, "python"), (side, "", ""), "python")
    assert got == (side, 1)


def test_a_line_the_mask_leaves_alone_is_no_key():
    """Natural whitespace — an aligned continuation, a line the mask has no
    comment to blank — is the side's own text already."""
    from capybase.resolution_engine import _restore_masked_side_lines

    side = ('  ERR(20, EMFILE, "too many open files")      \\\n'
            '  ERR(21, EMSGSIZE, "message too long")       \\\n')
    assert _restore_masked_side_lines(side, (side, "", ""), "c") is None
    bare = "int a = 1;\nint b = 2;\n"
    assert _restore_masked_side_lines(bare, (bare, "", ""), "c") is None


def test_two_side_lines_with_one_masked_body_restore_nothing():
    """The two sides changed the same line's comment: the prompt showed one
    blank for both, and which comment the model saw lost is not derivable."""
    from capybase.resolution_engine import _restore_masked_side_lines

    cur, rep = "  MODE = 1,  /* fast */\n", "  MODE = 1,  /* slow */\n"
    assert _shown(cur) == _shown(rep)
    assert _restore_masked_side_lines(_shown(cur), (cur, rep, ""), "c") is None
    # the same line on both sides is one line
    same = "  MODE = 1,  /* fast */\n"
    assert _restore_masked_side_lines(_shown(same), (same, same, ""), "c") == (same, 1)


def test_a_masked_form_that_is_another_real_line_is_no_key():
    """One side line's blank is another side line as it really is (a line
    with that trailing run of its own): which of them the model copied is
    not derivable, and the real line needs nothing."""
    from capybase.resolution_engine import _restore_masked_side_lines

    cur = "int a = 1;  /* why */\n"
    real = _shown(cur)                  # the same code, that run its own
    assert real != cur and real.strip() == "int a = 1;"
    assert _restore_masked_side_lines(real, (cur, "", real), "c") is None
    assert _restore_masked_side_lines(real, (cur, "", ""), "c") == (cur, 1)


def test_the_side_the_answer_did_not_copy_holds_the_key_too():
    """The model may copy any of the three sides; each is a source."""
    from capybase.resolution_engine import _restore_masked_side_lines

    base = "int old = 0;  /* kept for the record */\n"
    got = _restore_masked_side_lines(_shown(base), (CUR, REP, base), "c")
    assert got == (base, 1)
    got = _restore_masked_side_lines(_shown(CUR), (CUR, REP, base), "c")
    assert got == (_with_clock_comments(_shown(CUR)), 2)


def test_a_blank_line_never_becomes_a_comment_line():
    """A comment line the prompt blanked to an empty line is no key: a
    blank line is what every answer has, indented or not."""
    from capybase.resolution_engine import _restore_masked_side_lines

    side = "    /* a note of its own */\nint a = 1;\n"
    blanked = _shown(side).split("\n")[0]
    assert blanked and not blanked.strip()
    assert _restore_masked_side_lines(blanked + "\nint a = 1;\n", (side, "", ""), "c") is None


def test_a_line_that_begins_with_a_comment_needs_the_whole_masked_line():
    """There the blank comes before the code and reads as indentation: the
    bare code could be any line. Only the masked line as a whole is an
    identity."""
    from capybase.resolution_engine import _restore_masked_side_lines

    side = "    /* flag */ int a = 1;\n"
    shown = _shown(side)
    assert shown.endswith("int a = 1;\n") and shown != side
    assert _restore_masked_side_lines("int a = 1;\n", (side, "", ""), "c") is None
    assert _restore_masked_side_lines(shown, (side, "", ""), "c") == (side, 1)


def test_a_carriage_return_ends_the_line_the_way_the_answer_does():
    from capybase.resolution_engine import _restore_masked_side_lines

    side = "int a = 1;  /* why */\r\nint b = 2;\r\n"
    shown = _shown(side).split("\n")[0]
    assert shown.endswith("\r") and shown != side.split("\n")[0]
    lf, crlf = shown[:-1] + "\n", shown + "\n"
    assert _restore_masked_side_lines(lf, (side, "", ""), "c") == ("int a = 1;  /* why */\n", 1)
    assert _restore_masked_side_lines(crlf, (side, "", ""), "c") == ("int a = 1;  /* why */\r\n", 1)


def test_a_restored_answer_is_left_as_it_is():
    from capybase.resolution_engine import _restore_masked_side_lines

    shown = _shown(CUR)
    restored, n = _restore_masked_side_lines(shown, (CUR, REP, ""), "c")
    assert (restored, n) == (_with_clock_comments(shown), 2)
    assert _restore_masked_side_lines(restored, (CUR, REP, ""), "c") is None


# ---------------------------------------------------------------------------
# the parse seat: every model answer passes through _candidate_from_response
# ---------------------------------------------------------------------------


def _eng():
    from capybase.resolution_engine import ResolutionEngine
    eng = ResolutionEngine.__new__(ResolutionEngine)
    eng.config = NS(model="m")
    return eng


def _resp(resolved_text: str) -> NS:
    return NS(text=json.dumps({"resolved_text": resolved_text}), finish_reason="stop",
              raw={}, mean_token_entropy=None)


def _cand(unit, answer: str):
    return _eng()._candidate_from_response(unit, "v1", _resp(answer))


def test_the_answer_leaves_the_parse_seat_with_the_side_lines():
    """The model's union of the two insertions, copied from the prompt."""
    answer = _shown(CUR) + _shown(REP)
    cand = _cand(_unit(), answer)
    assert cand.resolved_text == _with_clock_comments(_shown(CUR)) + _shown(REP)
    assert cand._masked_side_lines_restored == 2
    assert "the finest clock there is" in cand.resolved_text


def test_the_restoration_follows_the_mask():
    """Where the prompt is not masked, no line of the answer is rewritten."""
    from capybase.resolution_engine import set_mask_deferred_comments

    answer = _shown(CUR) + _shown(REP)      # what a masked prompt would show
    set_mask_deferred_comments(False)
    try:
        cand = _cand(_unit(), answer)
    finally:
        set_mask_deferred_comments(True)
    assert cand.resolved_text == answer
    assert not getattr(cand, "_masked_side_lines_restored", 0)


def test_a_language_the_prompt_does_not_mask_and_a_stand_in_are_untouched():
    # cobol: outside _MASKING_LANGUAGES, so its prompt is never masked
    cand = _cand(_unit(language="cobol"), _shown(CUR) + _shown(REP))
    assert not getattr(cand, "_masked_side_lines_restored", 0)
    # a stand-in unit carries only the fields its test names
    bare = NS(unit_id="u1", structural_metadata={})
    cand = _cand(bare, _shown(CUR) + _shown(REP))
    assert cand.resolved_text == _shown(CUR) + _shown(REP)


def test_an_answer_with_nothing_copied_is_byte_identical():
    weave = "typedef enum {\n  TICK_PRECISE = 0,\n  TICK_FAST = 1\n} tick_clock_t;\n"
    cand = _cand(_unit(), weave)
    assert cand.resolved_text == weave
    assert not getattr(cand, "_masked_side_lines_restored", 0)


# ---------------------------------------------------------------------------
# the record: the count rides candidate_generated
# ---------------------------------------------------------------------------


def _commented_repo(repo) -> dict:
    """conflicted_repo's shape, upstream's line carrying a comment."""
    from tests.conftest import git

    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    base = "def greet():\n    return 'hello'\n"
    upstream = "def greet():\n    return 'hi'  # the short greeting\n"
    replayed = "def greet():\n    return 'howdy'\n"
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text(replayed)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "replayed change")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text(upstream)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "upstream change")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a rebase conflict"
    return {"repo": repo, "upstream": upstream}


def test_the_count_rides_the_candidate_event(tmp_path):
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine

    repo = _commented_repo(tmp_path / "r")["repo"]
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1
    cfg.model.enable_self_consistency = False
    cfg.tests.required = False
    cfg.validation.enable_per_unit_syntax_check = False
    cfg.future.enable_source_portfolio = False
    upstream_line = _shown("    return 'hi'  # the short greeting\n", "python")
    payload = json.dumps({"resolved_text": upstream_line})
    engine = ResolutionEngine(
        cfg.model, client=_Cycling([payload]))
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=engine,
                        out=lambda *_a, **_k: None)
    result = orch.run()
    assert not result.escalated, result.reason
    events = [json.loads(line)["payload"]
              for line in orch.paths.journal.read_text(encoding="utf-8").splitlines()
              if line.strip() and json.loads(line)["event_type"] == "candidate_generated"]
    assert events and events[0].get("masked_side_lines_restored") == 1, events
    assert "# the short greeting" in (repo / "app.py").read_text()


class _Cycling:
    """One canned reply, repeated (the orchestrator may ask again)."""

    def __init__(self, responses: list[str]):
        self.responses = list(responses)

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        from capybase.adapters.llm_openai import LLMResponse
        return LLMResponse(text=self.responses[0])
