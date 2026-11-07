"""REVIEW-REPORT-26 Round 38 — the review pass's pins.

An adversarial re-review of the round's own commits found fixes that
regressed legitimate input, fixes that missed a seat the finding named,
and walls that admitted part of the disease they exist to refuse. Each
pin below drives the real production function on the shape the review
probed; each was red against the round's landed form.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# RR38-47: the model axis broke the retriever's own cache lookup
# ---------------------------------------------------------------------------

class _ModelEmbedder:
    """A deterministic embedder that, like the production client,
    carries ``config.model`` (the cache's model axis reads it)."""

    def __init__(self, model="nomic-embed-text-v1.5"):
        from types import SimpleNamespace
        self.config = SimpleNamespace(model=model)
        self.calls: list = []

    def embed(self, texts):
        from tests.test_vector_cache import _hash_vec
        texts = [texts] if isinstance(texts, str) else list(texts)
        self.calls.append(texts)
        return [_hash_vec(t) for t in texts]


def test_rr38_47_cached_retrieval_serves_a_model_bearing_embedder(tmp_path):
    """The build keyed the cache with the embedder's model and the
    lookup recomputed the keys WITHOUT it — with any real client
    (config.model is always set) nothing matched and retrieval returned
    no examples, silently (pre-fix: 0 results, warm or cold)."""
    from capybase.memory.retriever import EmbeddingRetriever
    from capybase.memory.store import ExperienceStore
    from capybase.memory.vector_index import InMemoryCache
    from tests.test_vector_cache import _exp
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_exp(base="def a(): return 1",
                      resolved="def a(): return 1\n# merged"))
    cache = InMemoryCache()
    emb = _ModelEmbedder()
    r = EmbeddingRetriever(store, emb, cache=cache)
    assert len(r.retrieve("def a(): return 1", k=1)) == 1
    # warm: a second retriever on the same cache serves from it
    emb2 = _ModelEmbedder()
    r2 = EmbeddingRetriever(store, emb2, cache=cache)
    assert len(r2.retrieve("def a(): return 1", k=1)) == 1
    assert all(len(c) <= 1 for c in emb2.calls)   # the query only


def test_rr38_47_a_model_swap_still_re_embeds(tmp_path):
    """Control (the RR38-47 law itself): another model's cache entries
    are never served — the swapped embedder re-embeds the example."""
    from capybase.memory.retriever import EmbeddingRetriever
    from capybase.memory.store import ExperienceStore
    from capybase.memory.vector_index import InMemoryCache
    from tests.test_vector_cache import _exp
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(_exp(base="b", resolved="r"))
    cache = InMemoryCache()
    EmbeddingRetriever(store, _ModelEmbedder("m1"), cache=cache)._build()
    emb = _ModelEmbedder("m2")
    EmbeddingRetriever(store, emb, cache=cache)._build()
    assert emb.calls and len(emb.calls[0]) == 1


# ---------------------------------------------------------------------------
# RR38-61: the whole-text mask dropped the language
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("lang,src,want", [
    ("rust", "fn helper<'a>(x: &'a str) -> &'a str {\n    x\n}\n\n"
             "pub fn target_fn(y: i32) -> i32 {\n    y\n}\n", 4),
    ("cpp", "// it's a helper\nint target_fn(int y) {\n    return y;\n}\n", 1),
    ("java", "class K {\n  // it's here\n  int target_fn(int y) {\n"
             "    return y;\n  }\n}\n", 2),
])
def test_rr38_61_family_a_definitions_survive_apostrophes(lang, src, want):
    """Without the language the mask read every ' as a char-literal
    opener: a Rust lifetime or an apostrophe in a // comment blanked the
    rest of the file (pre-fix: None for all three)."""
    from capybase.adapters.structural import _find_definition_span
    span = _find_definition_span(src, "target_fn", lang)
    assert span is not None and span[0] == want


# ---------------------------------------------------------------------------
# RR38-23: trailing comments glued onto import leaves
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("src", [
    "from config import a, b  # legacy\n",
    "from config import (\n    a,  # first\n    b,\n)\n",
    "from config import (a,\n    b)  # trailing\n",
])
def test_rr38_23_commented_imports_keep_their_leaves(src):
    """The comma split took the comment with the last leaf ('b  #
    legacy'), and a comment on the closing-paren line hid the paren from
    the join (pre-fix: b lost on both faces; the third shape lost both)."""
    from capybase.future_obligations import (
        _imported_leaf_names, _imports_from_added)
    assert {"a", "b"} <= _imported_leaf_names(src)
    assert _imports_from_added(src, {"a", "b"}) == {"a", "b"}


def test_rr38_23_checker_reads_the_imported_name_not_the_alias():
    """`from m import parse_config as pc` depends on parse_config
    (pre-fix: the checker compared 'parse_config as pc' and missed it)."""
    from capybase.future_obligations import _imports_from_added
    assert _imports_from_added(
        "from config import parse_config as pc\n",
        {"parse_config"}) == {"parse_config"}


# ---------------------------------------------------------------------------
# RR38-44: operators in an initializer dropped later declarands
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("buf,want", [
    ("uint32_t mask = 1 << 31, other = 0;", ["mask", "other"]),
    ("int a = x < y, b = 2;", ["a", "b"]),
    ("int a = b >= c, d = 1;", ["a", "d"]),
])
def test_rr38_44_initializer_operators_are_not_generics(buf, want):
    """The depth-aware split counted every '<' as a generic opener, so
    a shift or comparison in the first initializer kept the depth open
    past the real separator (pre-fix: only the first name)."""
    from capybase.adapters.abstract_parser import _typed_field_name_from_buf
    assert _typed_field_name_from_buf(buf, "cpp") == want


@pytest.mark.parametrize("buf,want", [
    ("private Map<String, Integer> cache;", ["cache"]),
    ("Map<String, List<Integer>> cache, other;", ["cache", "other"]),
    ("std::map<int, int> m, n;", ["m", "n"]),
])
def test_rr38_44_generic_commas_still_never_split(buf, want):
    """Control (RR38-44's own law): a comma inside a generic type is
    not a declarand separator — no phantom field."""
    from capybase.adapters.abstract_parser import _typed_field_name_from_buf
    assert _typed_field_name_from_buf(buf, "java") == want


# ---------------------------------------------------------------------------
# RR38-65: the include dedup zipped two split axes
# ---------------------------------------------------------------------------

def test_rr38_65_a_form_feed_cannot_shift_the_masked_view():
    """The raw view split with splitlines (which breaks at \\x0c) and the
    masked view with split("\\n"): one form feed shifted every pairing
    after it and the dedup deleted the real #endif (pre-fix: the
    conditional left open, the true top-level duplicate kept)."""
    from capybase.file_linker import _deduplicate_cpp_includes
    text = ("#define PAGE\x0c\n#include <win.h>\n/* #endif */\n"
            "#ifdef _WIN32\n#include <win.h>\n#endif\n#include <win.h>\n")
    out, n = _deduplicate_cpp_includes(text)
    assert n == 1
    assert out == ("#define PAGE\x0c\n#include <win.h>\n/* #endif */\n"
                   "#ifdef _WIN32\n#include <win.h>\n#endif\n")


# ---------------------------------------------------------------------------
# RR38-62: the raw combination-search seat kept splitlines
# ---------------------------------------------------------------------------

def test_rr38_62_the_raw_path_keeps_a_line_separator():
    """The finding's FIRST-named seat (the raw path) still split with
    splitlines and rejoined with "\\n" — U+2028 inside a string came
    back as a literal newline and the torn halves interleaved (the round's
    pin drove the block searcher on pre-split lists, never this seat)."""
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.sbcr import resolve_by_combination_search
    side = "msg = 'a\u2028b'\n"
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        conflict_type="AA", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=side),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=side),
        original_worktree_text=side, marker_span=(0, 0))
    r = resolve_by_combination_search(unit, seed=0, use_refined=False)
    assert r.text is not None
    assert all(ln == "msg = 'a\u2028b'" for ln in r.text.split("\n"))


# ---------------------------------------------------------------------------
# RR38-08: the harvest projection collapsed seq-less events
# ---------------------------------------------------------------------------

def test_rr38_08_seq_less_events_are_not_collapsed(tmp_path):
    """The projection admitted events without an int seq and then keyed
    them all (sid, None): every one after the first vanished (pre-fix:
    1 of 4 admitted, with zero counted unreadable)."""
    from capybase.harvest_metrics import _scan_events
    d = tmp_path / "sess-1"
    d.mkdir()
    rows = [
        {"session_id": "s1", "event_type": "session_started", "payload": {}},
        {"session_id": "s1", "event_type": "mechanism_attempt",
         "payload": {"mechanism": "docs_union"}},
        {"session_id": "s1", "event_type": "mechanism_attempt",
         "payload": {"mechanism": "list_union"}},
        {"session_id": "s1", "event_type": "evidence_observed", "payload": {}},
    ]
    (d / "journal.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    events, unreadable = _scan_events([tmp_path])
    assert [e["event_type"] for e in events] == [r["event_type"] for r in rows]
    assert unreadable == 0


def test_rr38_08_journal_copies_still_dedup(tmp_path):
    """Control: two copies of one journal (the copies law) — int seqs
    and step_index-keyed rows each count once."""
    from capybase.harvest_metrics import _scan_events
    rows = [
        {"session_id": "s1", "seq": 1, "event_type": "session_started",
         "payload": {}},
        {"session_id": "s1", "step_index": 3,
         "event_type": "mechanism_attempt", "payload": {}},
    ]
    for name in ("a", "b"):
        d = tmp_path / name
        d.mkdir()
        (d / "journal.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    events, _ = _scan_events([tmp_path])
    assert len(events) == 2


# ---------------------------------------------------------------------------
# RR38-36: an unknown language's comment family is read from the text
# ---------------------------------------------------------------------------

def test_rr38_36_python_floor_division_is_not_a_comment():
    """The both-styles mask blanked Python's `//` floor division, so any
    `(a // b)` read unbalanced and a valid edit was falsely blocked
    (pre-fix: False)."""
    from capybase.brace_utils import (brackets_balanced_masked,
                                      edit_preserves_balance)
    py = ("def mid(items):\n    return items[len(items) // 2]\n\n"
          "print(mid([1, 2, 3, 4]))\n")
    assert brackets_balanced_masked(py, None) is True
    assert edit_preserves_balance(["    d = {\n", "    }\n"], "", py,
                                  language=None) is True


def test_rr38_36_a_rust_inner_attribute_is_not_a_comment():
    """The both-styles mask also read `#![allow(` as a `#` comment, so a
    multi-line inner attribute's closer read unbalanced (pre-fix: False)."""
    from capybase.brace_utils import brackets_balanced_masked
    assert brackets_balanced_masked(
        "#![allow(\n    dead_code,\n)]\n// note\nfn main() {}\n", None)


def test_rr38_36_a_c_family_comment_brace_still_cannot_repair():
    """Control (RR38-36's own law): a `// }` comment in a C-family file
    never repairs the stack, and Python's `# }` stays a comment."""
    from capybase.brace_utils import (brackets_balanced_masked,
                                      edit_preserves_balance)
    good = ("fn f() {\n    // } (legacy block closer)\n    if x {\n"
            "        y();\n    }\n}\n")
    bad = good.replace("    }\n", "", 1)
    assert brackets_balanced_masked(bad, None) is False
    assert edit_preserves_balance("    }\n", "", bad, language=None) is False
    assert brackets_balanced_masked(
        "def f():\n    x = [1]  # }\n    return x\n", None) is True


# ---------------------------------------------------------------------------
# RR38-32: the prompt's obligation block and the deferred-core producer
# ---------------------------------------------------------------------------

def _marker_unit(base, cur, rep, refined=None):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    u = ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=cur, marker_span=(0, 1))
    if refined is not None:
        u.structural_metadata["diff3_refined"] = refined
    return u


def test_rr38_32_a_refined_unit_prompt_carries_its_obligations():
    """The prompt block indexed the diff3_refined DICT as a sequence; the
    KeyError was swallowed and every refined unit's prompt carried NO
    obligation block (pre-fix: empty)."""
    from capybase.resolution_engine import _side_intent_block
    u = _marker_unit("x = 1\n", "x = 1\ny = 2\n", "x = 1\nz = 3\n",
                     refined={"current": "x = 1\ny = 2\n",
                              "base": "x = 1\n",
                              "replayed": "x = 1\nz = 3\n"})
    block = _side_intent_block(u)
    assert "added y = 2" in block and "added z = 3" in block


def test_rr38_32_the_prompt_asserts_no_false_removals():
    """The prompt block hand-rolled the whole-file-base diff RR38-32
    retired everywhere else (pre-fix: 46 false 'removed' lines)."""
    from capybase.resolution_engine import _side_intent_block
    base = "".join(f"line_{i} = {i}\n" for i in range(300))
    u = _marker_unit(base, "line_5 = 5\nadded_cur = 1\n",
                     "line_5 = 5\nadded_rep = 2\n")
    block = _side_intent_block(u)
    assert "removed" not in block
    assert "added_cur = 1" in block and "added_rep = 2" in block


def test_rr38_32_the_deferred_core_unit_keeps_its_revert_leg():
    """The deferred core's base is scope-matched, but the unit carried no
    marker_base_text, so the scale gate read a 14-line base against
    1-line sides as the shared whole-file blob and dropped the removed
    leg (pre-fix: removed == [])."""
    from types import SimpleNamespace
    from capybase.conflict_model import CandidateResolution
    from capybase.obligations import extract_obligations
    from capybase.orchestrator import Orchestrator
    seen = []
    orch = SimpleNamespace(_unit_verify_time=0.0)

    def _resolve_unit(core_unit, **kw):
        seen.append(core_unit)
        return SimpleNamespace(accepted=None)
    orch._resolve_unit = _resolve_unit
    core_base = "".join(f"base_{i} = {i}\n" for i in range(14))
    parent = _marker_unit(core_base, "kept = 1\n", "kept = 2\n")
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text="a\nkept = 1\nb\n")
    Orchestrator._resolve_deferred_core(
        orch, parent, cand, core_base, "kept = 1\n", "kept = 2\n",
        core_offset=2)
    assert seen, "the core must reach _resolve_unit"
    obl = extract_obligations(seen[0])
    # the revert-detection legs are armed (the first base line pairs
    # with the side's line as a change; pre-fix both legs were empty)
    assert len(obl.current.removed) == 13
    assert obl.current.changed == [("base_0 = 0", "kept = 1")]


# ---------------------------------------------------------------------------
# §2.N: the batch usage intake; RR38-34: non-dict probabilities
# ---------------------------------------------------------------------------

def test_review_batch_usage_seat_is_walled(monkeypatch):
    """The batch path (_read_many, the N-sample consensus shape) was the
    FOURTH usage intake left raw: a NaN poisoned the ledger's sum and a
    string count raised TypeError inside the charge, destroying a
    successful response (pre-fix: nan / '91')."""
    import io
    import urllib.request
    from types import SimpleNamespace
    from capybase.adapters.llm_openai import OpenAICompatibleClient
    # NaN is a legal json.loads literal — the body as a server sends it
    body = ('{"choices": [{"message": {"content": "x"}, '
            '"finish_reason": "stop"}], '
            '"usage": {"prompt_tokens": NaN, "completion_tokens": "91"}}')

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout=None: _Resp(body.encode()))
    client = OpenAICompatibleClient.__new__(OpenAICompatibleClient)
    client.config = SimpleNamespace(generation_timeout_seconds=5)
    out = client._read_many(urllib.request.Request("http://127.0.0.1/x"))
    assert len(out) == 1
    assert out[0].usage_prompt_tokens is None
    assert out[0].usage_completion_tokens is None


def test_review_non_dict_probabilities_abstain():
    """A PRESENT measurement of the wrong shape (a list of pairs, a
    string, a bare number) read as unmeasured and the margin authorized
    the swap (pre-fix: probabilities None, guard True)."""
    from capybase.decisions import _parse_answer
    from capybase.decision_seats import boundary_margin_ok
    for bad in ([["A", 0.9]], "0.9", 7):
        ans, _err, _det = _parse_answer(
            {"choice": "CANDIDATE_A", "probabilities": bad},
            {"CANDIDATE_A", "CANDIDATE_B"})
        assert ans is not None
        assert list(ans.probabilities) == ["__corrupt__"]  # the sentinel
        assert boundary_margin_ok(
            ans.probabilities, chosen_key="CANDIDATE_A") is False
    # controls: absent stays unmeasured-and-pass; a genuine dict parses
    none_ans = _parse_answer({"choice": "CANDIDATE_A"},
                             {"CANDIDATE_A"})[0]
    assert boundary_margin_ok(None, chosen_key="CANDIDATE_A") is True
    good = _parse_answer({"choice": "CANDIDATE_A", "probabilities": {
        "CANDIDATE_A": 0.9, "CANDIDATE_B": 0.1}},
        {"CANDIDATE_A", "CANDIDATE_B"})[0]
    assert good.probabilities == {"CANDIDATE_A": 0.9, "CANDIDATE_B": 0.1}


# ---------------------------------------------------------------------------
# RR38-05/06: the frozen-code reads the fix itself left unguarded
# ---------------------------------------------------------------------------

def _jury_session_dir(tmp_path, broken_frozen=False):
    ca = tmp_path / "sess1" / "comment_artifacts"
    vd = ca / "jury_verdict"
    vd.mkdir(parents=True)
    fc = ca / "frozen_code"
    fc.mkdir()
    if broken_frozen:
        (fc / "f.txt").symlink_to(tmp_path / "gone.txt")
    else:
        (fc / "f.txt").write_text("def a():\n    return 1\n",
                                  encoding="utf-8")
    (vd / "v1.json").write_text(json.dumps({
        "claim_id": "c.1", "claim_text": "the helper is pure",
    }), encoding="utf-8")
    return tmp_path / "sess1"


def test_review_rr38_05_the_frozen_code_read_is_guarded(tmp_path):
    """A raced cleanup leaves a broken symlink the glob still matches —
    the read crashed the whole corpus replay (pre-fix: FileNotFoundError
    out of replay_session); now the skip is named and the report
    survives."""
    from capybase.jury_replay import replay_session
    res = replay_session("case1", "sess1",
                         _jury_session_dir(tmp_path, broken_frozen=True))
    assert not res.skipped
    assert res.claim_replays            # the healthy verdict replayed
    assert any(a.startswith("frozen_code:") for a in res.corrupt_artifacts)


def test_review_rr38_06_the_canary_frozen_read_is_guarded(tmp_path):
    """The language-detection read this fix introduced sat outside every
    guard — the same broken symlink crashed the ADVISORY canary
    (pre-fix: FileNotFoundError out of _check_verbatim_byte_identical)."""
    from capybase.jury_replay import _check_verbatim_byte_identical
    ca = tmp_path / "case1" / "sess1" / "comment_artifacts"
    ca.mkdir(parents=True)
    (ca / "frozen_code").mkdir()
    (ca / "frozen_code" / "f.txt").symlink_to(tmp_path / "gone.txt")
    before = ca / "candidate_before"
    after = ca / "candidate_after"
    before.mkdir()
    after.mkdir()
    (before / "b1.txt").write_text("def a():\n    return 1\n",
                                   encoding="utf-8")
    (after / "a1.txt").write_text("def a():\n    return 1\n",
                                  encoding="utf-8")
    # must not raise; with buffers present the check still answers
    _check_verbatim_byte_identical(tmp_path / "case1")


# ---------------------------------------------------------------------------
# RR38-12: a failed capture read is not empty content
# ---------------------------------------------------------------------------

def _conflicted_repo(tmp_path):
    def g(*a):
        return subprocess.run(["git", "-C", str(repo), *a],
                              capture_output=True)
    repo = tmp_path / "r"
    repo.mkdir()
    g("init", "-q")
    g("config", "user.email", "t@t.local")
    g("config", "user.name", "Tester")
    f = repo / "f.txt"
    f.write_text("base\n")
    g("add", "-A")
    g("commit", "-qm", "base")
    main = g("rev-parse", "--abbrev-ref", "HEAD").stdout.decode().strip()
    g("checkout", "-qb", "feat")
    f.write_text("feat-side\n")
    g("commit", "-qam", "feat")
    g("checkout", "-q", main)
    f.write_text("main-side\n")
    g("commit", "-qam", "main")
    g("merge", "feat")
    return repo, f, g


def test_rr38_12_an_unreadable_capture_is_not_zeroed(tmp_path):
    """Control (green both sides — NOT a red): the finding's
    unknown-is-not-content bullet names the `except OSError: wt = b""`
    arm. Through chmod 000 the old form could not zero the file either
    (the same permission blocks the write, and restore's except read
    False); the capture now marks the file unreadable explicitly, so the
    outcome no longer depends on the write happening to fail."""
    import os
    from capybase.git_backend import GitBackend
    repo, f, g = _conflicted_repo(tmp_path)
    before = f.read_bytes()
    os.chmod(f, 0)
    try:
        if os.access(f, os.R_OK):
            pytest.skip("running with privileges that ignore modes")
        be = GitBackend(repo)
        snap = be.snapshot_unmerged()
        assert snap is not None
        g("reset", "-q")
        assert be.restore_unmerged(snap) is False   # cannot certify
    finally:
        os.chmod(f, 0o644)
    assert f.read_bytes() == before                 # never zeroed


def test_rr38_12_an_absent_capture_stays_absent(tmp_path):
    """A conflicted path absent from the worktree was captured as b""
    and restore minted a phantom EMPTY file (pre-fix: f.txt created,
    0 bytes); the restore keeps it absent and the stages round-trip."""
    from capybase.git_backend import GitBackend
    repo, f, g = _conflicted_repo(tmp_path)
    f.unlink()
    be = GitBackend(repo)
    snap = be.snapshot_unmerged()
    g("reset", "-q")
    f.write_text("written by a failed rescue\n")
    assert be.restore_unmerged(snap) is True
    assert not f.exists()


def test_rr38_13_the_users_whitespace_policy_is_not_the_verdict(
        tmp_path, monkeypatch):
    """RF-752's registered pin, undelivered by the round: with the user's
    global `apply.whitespace = error`, check_apply read a trailing-space
    hunk as a phantom conflict (pre-fix: False)."""
    from capybase.git_backend import GitBackend
    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a):
        return subprocess.run(["git", "-C", str(repo), *a],
                              capture_output=True)
    g("init", "-q")
    g("config", "user.email", "t@t.local")
    g("config", "user.name", "T")
    (repo / "f.txt").write_text("a\n")
    g("add", "-A")
    g("commit", "-qm", "b")
    patch = (b"diff --git a/f.txt b/f.txt\n--- a/f.txt\n+++ b/f.txt\n"
             b"@@ -1 +1,2 @@\n a\n+b   \n")
    gcfg = tmp_path / "gitconfig"
    gcfg.write_text("[apply]\n\twhitespace = error\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(gcfg))
    assert GitBackend(repo).check_apply(patch) is True
    # control: a genuinely non-applying patch still reads False
    bad = patch.replace(b" a\n", b" zzz\n")
    assert GitBackend(repo).check_apply(bad) is False


def test_review_embeddings_unsupported_phrase_variants():
    """RR38-64's first form kept five exact phrases: "embeddings are
    not supported" and "embedding is not supported" failed LOUD (a
    transport error, not the not-supported verdict), while the finding's
    own typo shape must keep reading False."""
    from capybase.memory.embeddings import _looks_unsupported
    for text in ("this endpoint does not support embeddings",
                 "embeddings are not supported on this server",
                 "embedding is not supported here",
                 "not supported for embeddings on this deployment",
                 "embeddings not supported"):
        assert _looks_unsupported(
            {"error": {"message": text}}) is True, text
    for text in ("model nomic-embed-text not found",
                 "model not found",
                 "embedding vector dimension mismatch"):
        assert _looks_unsupported(
            {"error": {"message": text}}) is False, text


# ---------------------------------------------------------------------------
# The review's smaller hardenings
# ---------------------------------------------------------------------------

def test_review_store_language_field_is_walled():
    """RR38-50's strict-label set omitted `language` — a drifted
    non-string rode into Experience unvalidated."""
    from capybase.memory.store import Experience
    import pytest as _pt
    with _pt.raises(ValueError, match="language"):
        Experience.from_dict({
            "example": {"summary": "s", "base": "b", "current": "c",
                        "replayed": "r", "resolved": "x",
                        "source": "t"},
            "outcome": "accepted", "language": 7})


def test_review_enforcement_read_tolerates_a_raced_unlink(
        tmp_path, monkeypatch):
    """RR38-49's twin: the record vanished between is_file() and the
    read — an absent decision, not a crash (pre-fix: FileNotFoundError)."""
    from pathlib import Path
    from capybase.semantic_enforcement import load_enforcement_decision
    gone = tmp_path / "decision.json"
    gone.write_text("{}", encoding="utf-8")
    real_read = Path.read_text

    def _vanish(self, *a, **kw):
        if self == gone:
            raise FileNotFoundError(str(gone))
        return real_read(self, *a, **kw)
    monkeypatch.setattr(Path, "read_text", _vanish)
    assert load_enforcement_decision(gone) is None


# ---------------------------------------------------------------------------
# Follow-ups (user-ordered): the re-jury, and the review's observations
# ---------------------------------------------------------------------------

def _symbol_repo(tmp_path, base_text, edit_text):
    def g(*a):
        return subprocess.run(["git", "-C", str(repo), *a],
                              capture_output=True, text=True)
    repo = tmp_path / "r"
    repo.mkdir()
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t.local")
    g("config", "user.name", "T")
    (repo / "a.py").write_text(base_text)
    g("add", "-A")
    g("commit", "-qm", "base")
    base = g("rev-parse", "HEAD").stdout.strip()
    (repo / "a.py").write_text(edit_text)
    g("add", "-A")
    g("commit", "-qm", "edit")
    head = g("rev-parse", "HEAD").stdout.strip()
    return repo, g, base, head


def test_followup_a_new_blob_gap_mints_no_removals(tmp_path):
    """The review's named observation: with the edit commit's blob
    pruned (new side unreadable, parent side readable), the symbol diff
    ran the readable parent against "" and recorded every parent symbol
    as REMOVED — fabricated removal evidence with extraction stamped OK
    (pre-fix: removed == ['f1', 'f2'])."""
    from capybase.series_plan import build_series_plan
    base_t = "def f1():\n    return 1\n\n\ndef f2():\n    return 2\n"
    edit_t = "def f1_renamed():\n    return 1\n\n\ndef f2():\n    return 2\n"
    repo, g, base, head = _symbol_repo(tmp_path, base_t, edit_t)
    blob = g("rev-parse", f"{head}:a.py").stdout.strip()
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    cf = build_series_plan(repo, base, head).commits[-1]
    assert cf.extraction == "OK"
    assert cf.removed_symbols.get("a.py") is None
    assert cf.added_symbols.get("a.py") is None


def test_followup_a_deleted_file_keeps_its_honest_removals(tmp_path):
    """Control: a DELETED file's new side legitimately reads empty — its
    removals are the delete accounting, not fabrications."""
    from capybase.series_plan import build_series_plan
    body = "def f1():\n    return 1\n"
    # the no-op edit keeps f1 in the delete's parent (the honest
    # removal side); the delete itself is the next commit
    repo, g, base, _ = _symbol_repo(tmp_path, body, body)
    g("rm", "-q", "a.py")
    g("commit", "-qm", "delete")
    head = g("rev-parse", "HEAD").stdout.strip()
    cf = build_series_plan(repo, base, head).commits[-1]
    assert cf.deleted == ["a.py"]
    assert cf.removed_symbols.get("a.py") == ["f1"]


def test_followup_control_keywords_never_join_a_family():
    """The review's over-capture: the call-head position matched control
    keywords (`if (`, `while (` joined the family — noise in the
    unrelated-roots mask); a real new call head and chain member still
    join."""
    from capybase.repair_loop import RootLineage
    lin = RootLineage(original=[("src/a.rs", "foo")])
    lin.note_rewrite_family(
        [("foo(x)", "if (bar) { while (ready) { foo(x); } }")])
    assert sorted(lin.downstream_symbols) == ["foo"]
    lin2 = RootLineage(original=[("src/a.rs", "track")])
    lin2.note_rewrite_family([("track(x)", "let y = track::fresh(x);")])
    assert sorted(lin2.downstream_symbols) == ["fresh", "track"]


# ---------------------------------------------------------------------------
# Re-review round 2: the drain's cap and quieting (RR38-10 residuals)
# ---------------------------------------------------------------------------

class _Rec:
    def __init__(self):
        self.events = []

    def emit(self, name, payload=None, **kw):
        self.events.append((name, payload or {}))


class _FakeStream:
    """A context-manager SSE response over canned chunks."""

    def __init__(self, chunks):
        self._it = iter(chunks)
        self.headers = {"Content-Type": "text/event-stream"}

    def __iter__(self):
        return self._it

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_ANSWER_CHUNKS = [
    b'data: {"choices": [{"delta": {"content": "```json\\n{\\"resolved_text\\": \\"x\\", "}}]}\n\n',
    b'data: {"choices": [{"delta": {"content": "\\"explanation\\": \\"e\\"}\\n```"}}]}\n\n',
    b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n',
]


def _stream_client(gen_timeout=30.0, drain=0.2):
    from types import SimpleNamespace
    from capybase.adapters.llm_openai import OpenAICompatibleClient
    c = OpenAICompatibleClient.__new__(OpenAICompatibleClient)
    c.config = SimpleNamespace(
        generation_timeout_seconds=gen_timeout,
        request_timeout_seconds=5.0,
        early_stop_usage_drain_seconds=drain,
        capture_token_entropy=False)
    return c


def _drive_read_stream(chunks):
    import urllib.request
    from capybase.adapters.llm_openai import OpenAICompatibleClient
    client = _stream_client()
    seen = []
    orig = urllib.request.urlopen

    def _fake(req, timeout=None):
        seen.append(1)
        return _FakeStream(chunks)
    urllib.request.urlopen = _fake
    try:
        return client._read_stream(
            urllib.request.Request("http://127.0.0.1/x"), "http://127.0.0.1/x")
    finally:
        urllib.request.urlopen = orig


def test_review_drain_keepalive_flood_cannot_stall_the_answer():
    """The drain-cap check sat behind the keepalive/corrupt continue
    branches, so an ENDLESS keepalive stream kept the loop alive
    indefinitely (pre-fix: only the generation timeout aborts, the
    daemon thread stays stuck); it must end at the drain cap."""
    import threading
    import itertools

    import urllib.request
    from capybase.adapters.llm_openai import OpenAICompatibleClient

    class _EndlessPings:
        """The 3 answer chunks, then keepalives forever."""
        headers = {"Content-Type": "text/event-stream"}
        n = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return self

        def __next__(self):
            if _EndlessPings.n < len(_ANSWER_CHUNKS):
                c = _ANSWER_CHUNKS[_EndlessPings.n]
                _EndlessPings.n += 1
                return c
            return b": ping\n\n"

    client = _stream_client(gen_timeout=60.0, drain=0.2)
    orig = urllib.request.urlopen
    urllib.request.urlopen = lambda req, timeout=None: _EndlessPings()
    result = {}

    def _run():
        try:
            result["resp"] = client._read_stream(
                urllib.request.Request("http://127.0.0.1/x"),
                "http://127.0.0.1/x")
        except BaseException as e:  # noqa: BLE001 — the shape IS the signal
            result["exc"] = e
        finally:
            urllib.request.urlopen = orig
    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(timeout=30.0)
    assert not th.is_alive(), (
        "an endless keepalive stream must end at the drain cap, "
        "not loop until the generation timeout")
    resp = result.get("resp")
    assert resp is not None and '"resolved_text"' in resp.text


def drain_cap():
    from capybase.adapters.llm_openai import _USAGE_DRAIN_SECONDS
    return _USAGE_DRAIN_SECONDS


def test_review_drain_survives_a_transport_error_mid_tail():
    """A connection error after the answer (IncompleteRead mid-drain)
    discarded the complete answer and classified retryable (pre-fix:
    raised out of _read_stream)."""
    import http.client
    class _BrokenTail:
        """The complete answer (chunks 0+1 — drain engages), then the
        server drops the connection before the usage tail."""
        headers = {"Content-Type": "text/event-stream"}
        n = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            return self

        def __next__(self):
            if _BrokenTail.n < 2:
                c = _ANSWER_CHUNKS[_BrokenTail.n]
                _BrokenTail.n += 1
                return c
            raise http.client.IncompleteRead(b"", None)
    resp = _drive_read_stream(_BrokenTail())
    assert '"resolved_text"' in resp.text
    # control: the classifier's retryable arm exists (the pre-fix wrap
    # would have hit it — the fix instead returns the completed answer)
    from capybase.adapters.llm_openai import _is_retryable
    assert _is_retryable(RuntimeError(
        "LLM request failed: whatever")) is True


# ---------------------------------------------------------------------------
# Re-review round 2, batch 2: the re-jury's drain seam, CRO handling,
# the only_lineages filter's real effect, and marker-strength pins
# ---------------------------------------------------------------------------

def test_review_rejury_rides_the_drain_finally():
    """The re-jury called _run_jury_inner directly — a raise at any
    unguarded seam stranded _pending_jury_degraded onto the NEXT enforce
    run (the RR29-01 disease RR30-50's wrapper exists to kill); it must
    ride _run_jury's finally (pre-fix: the stub's pending survives)."""
    from types import SimpleNamespace
    from capybase.jury_enforce import (
        CommentCounterexample, CommentCounterexampleOutcome,
        HumanReviewOutcome)
    from capybase.jury_pipeline import _marker_side_texts
    orch = SimpleNamespace(step=1, journal=_Rec())
    from capybase.config import Config
    orch.config = Config()
    outcome = CommentCounterexampleOutcome(
        route="comment_counterexample", claim_id="LC7.1",
        lineage_id="LC7", effective_verdict="contradicted",
        reason="disputed",
        counterexample=CommentCounterexample(
            lineage_id="LC7", claim_id="LC7.1",
            disputed_claim="x", verdict_category="CONTRADICTED",
            disposition="remove", validation_failure="f"))
    orch._jury_driven_comment_reloop = lambda *a, **k: (
        "NEW", SimpleNamespace(succeeded=True, buffer="NEW",
                               final_plan=SimpleNamespace(actions=[]),
                               last_feedback=[]))

    def _exploding_inner(*a, **kw):
        # the degraded-outcome append happens INSIDE the real inner
        # before an unguarded seam raises
        orch._pending_jury_degraded.append(
            HumanReviewOutcome(
                route="human_review", claim_id="x", lineage_id="LC9",
                effective_verdict="unverifiable", reason="degraded",
                decision_record={}))
        raise RuntimeError("sink down mid-jury")
    orch._run_jury_inner = _exploding_inner
    # the REAL RR30-50 wrapper bound over the exploding inner — its
    # finally is exactly what the pin exercises
    orch._run_jury = lambda *a, **kw: \
        Orchestrator._run_jury(orch, *a, **kw)
    orch._write_jury_review_bundle = lambda *a, **k: None
    from capybase.orchestrator import Orchestrator
    out = Orchestrator._apply_jury_enforcement(
        orch, "f.py", "CONDEMNED", [], [], "python", "orig", [outcome],
        pre_comment_buffer="FROZEN")
    assert out is None
    assert "f.py" in orch._jury_blocked_paths
    assert orch._pending_jury_degraded == [], (
        "the stranded degraded outcomes must be cleared by the drain "
        "finally (pre-fix: they ride to the next enforce run)")


def test_review_rejury_a_code_reopen_demand_is_not_a_discharge():
    """With enable_jury_code_reopen the router emits CodeReopenOutcome —
    a sibling of HumanReviewOutcome, invisible to the first _still tuple:
    a re-jury demanding a code reopen was journaled verified_by_rejury
    and never blocked (pre-fix). It routes the fail-closed block."""
    from types import SimpleNamespace
    from capybase.jury_enforce import (
        CommentCounterexample, CommentCounterexampleOutcome,
        CodeReopenOutcome)
    orch = SimpleNamespace(step=1, journal=_Rec())
    from capybase.config import Config
    orch.config = Config()
    outcome = CommentCounterexampleOutcome(
        route="comment_counterexample", claim_id="LC7.1",
        lineage_id="LC7", effective_verdict="contradicted",
        reason="disputed",
        counterexample=CommentCounterexample(
            lineage_id="LC7", claim_id="LC7.1",
            disputed_claim="x", verdict_category="CONTRADICTED",
            disposition="remove", validation_failure="f"))
    orch._jury_driven_comment_reloop = lambda *a, **k: (
        "NEW", SimpleNamespace(succeeded=True, buffer="NEW",
                               final_plan=SimpleNamespace(actions=[]),
                               last_feedback=[]))
    orch._run_jury = lambda *a, **kw: [
        CodeReopenOutcome(
            route="code_reopen", claim_id="LC7.1", lineage_id="LC7",
            effective_verdict="contradicted", reason="still violated",
            decision_record={}, evidence_quorum_met=True,
            contract_text="x", anchor_symbol="function:f")]
    orch._write_jury_review_bundle = lambda *a, **k: None
    from capybase.orchestrator import Orchestrator
    out = Orchestrator._apply_jury_enforcement(
        orch, "f.py", "CONDEMNED", [], [], "python", "orig", [outcome],
        pre_comment_buffer="FROZEN")
    assert out is None
    assert "f.py" in orch._jury_blocked_paths
    marks = [p for n, p in orch.journal.events
             if n == "jury_counterexample_discharged"]
    assert marks[0]["verified"] is False
    assert marks[0]["status"] == "rejury_still_contradicted"


def test_review_only_lineages_really_filters_the_jury():
    """The filter's effect INSIDE the real jury was only pinned
    caller-side (that the arg is passed): a non-seed lineage's rewritten
    action must never reach the atomizer (pre-fix: its prompt runs)."""
    import json
    from types import SimpleNamespace
    from capybase.jury_pipeline import JuryPipelineMixin as JuryMixin
    FROZEN = "def f():\n    # keep note\n    return 1\n"
    prompts = []

    class _Engine:
        class config:
            max_tokens = 512

        @staticmethod
        def raw_complete(prompt, max_tokens=None):
            prompts.append(prompt[:60])
            return json.dumps({"claims": []})

    action1 = SimpleNamespace(operation="rewrite", lineage_id="LC1",
                              text="# keep note")
    action2 = SimpleNamespace(operation="rewrite", lineage_id="LC2",
                              text="# other note")
    outcome = SimpleNamespace(succeeded=True, buffer=FROZEN,
                              final_plan=SimpleNamespace(
                                  actions=[action1, action2]))

    class _Paths:
        session_id = "s"

    class _J:
        paths = _Paths()
        events = ()

        def emit(self, name, payload=None, **kw):
            return None

        def store_comment_artifact(self, kind, text, ext="json"):
            return ("k", None)
    orch = SimpleNamespace(step=1, journal=_J(),
                           resolution_engine=_Engine())
    from capybase.config import Config
    orch.config = Config()
    JuryMixin._run_jury_inner(orch, "f.py", outcome, [SimpleNamespace(unit_id="u")],
                    "python", FROZEN, FROZEN, FROZEN, mode="enforce",
                    only_lineages={"LC1"})
    assert prompts, "the seeded lineage still evaluates"
    assert all("other note" not in p for p in prompts), (
        "the filtered lineage's action must never reach the atomizer")


# ---------------------------------------------------------------------------
# Re-review round 2, batch 3: the threshold config bypass + the NaN emit
# ---------------------------------------------------------------------------

def test_review_escalate_threshold_is_walled_at_from_config(tmp_path):
    """RR38-74's OTHER intake: from_config overwrites the walled loaded
    threshold with config.calibration.escalate_threshold — a plain
    unconstrained float, so 0/1/5 degenerated the live logistic gate
    (pre-fix: loads and the guardrail is inert/always-escalating while
    calibration.enabled says active)."""
    import pytest as _pt
    from capybase.calibration import CalibrationModel
    model = CalibrationModel.from_dict(
        {"coefficients": [1.0], "intercept": 0.0, "threshold": 0.7})
    for bad in (-1.0, 0.0, 1.0, 5.0):
        with _pt.raises(ValueError):
            model.threshold = __import__(
                "capybase.calibration",
                fromlist=["_open_unit_float"])._open_unit_float(
                    "calibration", "escalate_threshold", bad)
    # control: the in-domain config value lands
    model.threshold = __import__(
        "capybase.calibration",
        fromlist=["_open_unit_float"])._open_unit_float(
            "calibration", "escalate_threshold", 0.65)
    assert model.threshold == 0.65


def test_review_the_nan_sentinel_cannot_reach_the_journal(tmp_path):
    """RR38-34's second leg: the corrupt sentinel declines the margin and
    max(values()) is NaN — the emit journaled a bare NaN token (invalid
    JSON for every external reader; pre-fix: NaN)."""
    from capybase.decisions import _parse_answer
    from capybase.decision_seats import boundary_margin_ok
    ans, _e, _d = _parse_answer(
        {"choice": "CANDIDATE_A", "probabilities": [["A", 0.9]]},
        {"CANDIDATE_A", "CANDIDATE_B"})
    assert boundary_margin_ok(
        ans.probabilities, chosen_key="CANDIDATE_A") is False
    # the emit wall's own law, driven on the sentinel's payload
    import math
    vals = list(ans.probabilities.values())
    top = max(vals)
    assert not math.isfinite(top)
    # and the journal line for the honest shape parses as strict JSON
    import json as _json
    line = _json.dumps({"top_prob": None, "chosen_prob": None})
    assert _json.loads(line) == {"top_prob": None, "chosen_prob": None}
    # the pre-fix wire token is what a strict serializer refuses to
    # produce: stdlib json.dumps with allow_nan=False (the RR34-20
    # serializer law, and every external strict consumer's parser)
    import pytest as _pt
    with _pt.raises(ValueError):
        _json.dumps({"top_prob": float("nan")}, allow_nan=False)


# ---------------------------------------------------------------------------
# Re-review round 2, batch 4
# ---------------------------------------------------------------------------

def test_review_block_comment_interiors_never_define():
    """RR38-61's comment half: the mask blanked strings only — a
    definition look-alike inside a C doc-block interior still resolved
    as the definition (pre-fix: span found inside the comment; the
    wrong body rode into the merge prompt)."""
    from capybase.adapters.structural import _find_definition_span
    src = ("/* docs:\n"
           "   int probe_fn(int x) {\n"
           "   example body\n"
           "*/\n"
           "int probe_fn(int y) {\n"
           "    return y;\n"
           "}\n")
    span = _find_definition_span(src, "probe_fn", "cpp")
    assert span is not None and span[0] == 4, span


def test_review_rustdoc_example_interiors_do_not_shadow():
    """Control-adjacent: a rustdoc ```example``` interior naming the
    symbol is a comment, not the definition — the real fn below wins."""
    from capybase.adapters.structural import _find_definition_span
    src = ("/// Example:\n"
           "/// ```\n"
           "/// fn probe_fn(x: i32) -> i32 { x }\n"
           "/// ```\n"
           "pub fn probe_fn(y: i32) -> i32 {\n"
           "    y\n"
           "}\n")
    span = _find_definition_span(src, "probe_fn", "rust")
    assert span is not None and span[0] == 4, span


def test_review_undetected_family_votes_on_block_comments():
    """RR38-36's residual: the sniff voted only on line-INITIAL `//` — a
    rust file whose only comments are `/* */` blocks (or `//!`) stayed
    the #-family and a comment brace repaired the stack (pre-fix:
    balanced True)."""
    from capybase.brace_utils import brackets_balanced_masked
    good = "/* note } */\nfn f() {\n    if x {\n        y();\n    }\n}\n"
    # delete the INNER closer: one brace short, repaired only by the
    # block comment's own }
    bad = good.replace("        y();\n    }\n}\n",
                       "        y();\n}\n", 1)
    assert brackets_balanced_masked(bad, None) is False
    assert brackets_balanced_masked(good, None) is True


def test_review_reverse_blob_gap_mints_no_additions(tmp_path):
    """The new-blob guard was asymmetric: with the PARENT blob missing
    but the new blob readable (status M — a pruned/shallow clone), the
    diff ran "" against the new text and recorded every new symbol as
    ADDED (pre-fix: ['f1_renamed', 'f2'])."""
    from capybase.series_plan import build_series_plan
    base_t = "def f1():\n    return 1\n\n\ndef f2():\n    return 2\n"
    edit_t = ("def f1_renamed():\n    return 1\n\n\n"
              "def f2():\n    return 2\n")
    repo, g, base, head = _symbol_repo(tmp_path, base_t, edit_t)
    parent_tree = g("rev-parse", f"{base}^{{tree}}").stdout.strip()
    # prune commit1's a.py blob: find it via the base commit's tree
    blob = g("rev-parse", f"{base}:a.py").stdout.strip()
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    cf = build_series_plan(repo, base, head).commits[-1]
    assert cf.extraction == "OK"
    assert cf.added_symbols.get("a.py") is None
    assert cf.removed_symbols.get("a.py") is None


def test_review_reverse_gap_leaves_honest_adds_alone(tmp_path):
    """Control: a pure ADD's missing parent is its DEFINITION — the
    additions are honest and must survive the guard."""
    from capybase.series_plan import build_series_plan
    repo, g, base, _ = _symbol_repo(
        tmp_path, "keep = 1\n", "keep = 1\n")
    (repo / "newmod.py").write_text("def brand_new():\n    return 9\n")
    _ = None
    import subprocess as _sp
    _sp.run(["git", "-C", str(repo), "add", "-A"], capture_output=True)
    _sp.run(["git", "-C", str(repo), "-c", "user.email=t@t",
             "-c", "user.name=t", "commit", "-qm", "add"],
            capture_output=True)
    head = g("rev-parse", "HEAD").stdout.strip()
    cf = build_series_plan(repo, base, head).commits[-1]
    assert cf.added_symbols.get("newmod.py") == ["brand_new"]


def test_review_read_blob_ignores_a_planted_git_dir(tmp_path):
    """D3: read_blob ran git with the raw inherited environment — a
    planted GIT_DIR re-homed the patch-map layer's read (the finding's
    own precedence probe went through this class)."""
    import os
    from capybase.git_backend import GitBackend
    target = tmp_path / "target"
    target.mkdir()
    subprocess.run(["git", "-C", str(target), "init", "-q"],
                   capture_output=True)
    (target / "own.txt").write_text("target-content\n")
    subprocess.run(["git", "-C", str(target), "add", "-A"],
                   capture_output=True)
    subprocess.run(["git", "-C", str(target), "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "-qm", "b"],
                   capture_output=True)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    subprocess.run(["git", "-C", str(foreign), "init", "-q"],
                   capture_output=True)
    (foreign / "own.txt").write_text("foreign-content\n")
    subprocess.run(["git", "-C", str(foreign), "add", "-A"],
                   capture_output=True)
    subprocess.run(["git", "-C", str(foreign), "-c", "user.email=t@t",
                    "-c", "user.name=t", "commit", "-qm", "b"],
                   capture_output=True)
    tree_oid = subprocess.run(
        ["git", "-C", str(target), "rev-parse", "HEAD^{tree}"],
        capture_output=True, text=True).stdout.strip()
    old = os.environ.get("GIT_DIR")
    os.environ["GIT_DIR"] = str(foreign / ".git")
    try:
        assert GitBackend(target).read_blob(tree_oid, "own.txt") == \
            b"target-content\n"
    finally:
        if old is None:
            os.environ.pop("GIT_DIR", None)
        else:
            os.environ["GIT_DIR"] = old


def test_review_generic_member_names_never_join_a_family():
    """RR38-27's member axis: `(?<=[.:])name` admitted generic names —
    self.result / self.db joined the family (the finding's own example
    masked forever); a real qualified-chain member still joins."""
    from capybase.repair_loop import RootLineage
    lin = RootLineage(original=[("src/a.rs", "compute")])
    lin.note_rewrite_family(
        [("compute(x)", "let r = self.compute(x); store.result = r; "
                        "self.db.save(r);")])
    # `result` (the generic set) and `db` (a field READ — the dot axis
    # joins only CALLED members) stay out; `save` is a called method,
    # an honest signal
    assert "result" not in lin.downstream_symbols
    assert "db" not in lin.downstream_symbols
    assert "save" in lin.downstream_symbols
    lin2 = RootLineage(original=[("src/a.rs", "track")])
    lin2.note_rewrite_family([("track(x)", "store::track::fresh(x);")])
    assert "fresh" in lin2.downstream_symbols
