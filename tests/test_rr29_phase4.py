"""REVIEW-REPORT-17 / Round 29 Phase 4 — the validator baseline law
(RF-690): the duplicate-definition C fallback and the unreachable-code
check suppress pre-existing patterns, and build-gate attribution tells
same-stem siblings apart by directory."""

from types import SimpleNamespace as NS


def _engine(tmp_path):
    from capybase.verification import VerificationEngine
    from capybase.config import ValidationConfig
    return VerificationEngine.default(ValidationConfig())


def test_rr29_11_degraded_parser_baseline_suppresses_preexisting():
    """RR29-11 (fails pre-fix): the C raw-line fallback (activated
    exactly when the parser degrades) had a baseline path that used
    ONLY the parser — degraded parser -> baseline_keys empty -> every
    pre-existing raw-line duplicate flagged as merge-introduced. With
    an #ifdef-guarded duplicate struct in the baseline and a degraded
    parser, an unrelated merge edit hard-failed."""
    from capybase.verification import _c_rawline_dupes
    # the helper sees the ifdef-guarded twins as ONE legitimate shape
    guarded = (
        "#ifdef USE_OLD\n"
        "struct buf_t { int a; };\n"
        "#else\n"
        "struct buf_t { long b; };\n"
        "#endif\n"
        "int main(void) { return 0; }\n")
    assert _c_rawline_dupes(guarded) is None
    # and a REAL duplicate (no ifdef) still counts
    real = ("struct buf_t { int a; };\n"
            "int f(void) { return 0; }\n"
            "struct buf_t { long b; };\n")
    d = _c_rawline_dupes(real)
    assert d and d[0][1] == "buf_t", d
    # Allman (named aggregate): the brace on the next line counts
    allman = ("struct cfg_s\n"
              "{\n"
              "    int a;\n"
              "};\n"
              "\n"
              "struct cfg_s\n"
              "{\n"
              "    int b;\n"
              "};\n")
    d2 = _c_rawline_dupes(allman)
    assert d2 and d2[0][1] == "cfg_s", d2


def test_rr29_11_baseline_uses_the_fallback_when_parser_degrades(
        tmp_path, monkeypatch):
    """The wiring leg (fails pre-fix): whole scanned by the fallback
    (parser degraded), baseline scanned by the SAME parser (None) ->
    baseline empty -> flagged. Both sides ride the fallback now."""
    from capybase.adapters import structural
    from capybase import verification as V
    eng = _engine(tmp_path)
    whole = ("struct buf_t { int a; };\n"
             "int f(void) { return 0; }\n"
             "struct buf_t { long b; };\n")
    monkeypatch.setattr(
        structural, "duplicate_definitions",
        lambda text, lang: None)
    monkeypatch.setattr(structural, "is_available", lambda lang: True)
    hard = []
    feats: dict = {}
    eng._run_duplicate_definition_check(
        "m.c", "c", whole, hard, feats, original=whole)
    # the whole IS the pristine baseline (no markers): nothing is
    # merge-introduced -> no failures
    assert hard == [], [h.message for h in hard]
    assert feats.get("duplicate_definition_count") == 0


def test_rr29_12_preexisting_dead_code_passes(tmp_path):
    """RR29-12 (fails pre-fix): every unreachable-code finding was a
    hard error with NO baseline comparison — pre-existing dead code
    (return followed by a legacy debug line) hard-failed sim-perfect
    merges. The baseline (marker-blanked original) suppresses
    pre-existing (function, terminator) pairs."""
    eng = _engine(tmp_path)
    dead = (
        "def f():\n"
        "    return 1\n"
        "    print('legacy debug')\n"
        "\n"
        "def g():\n"
        "    return 2\n")
    hard = []
    feats: dict = {}
    eng._run_unreachable_code_check(
        "m.py", "python", dead, hard, feats, original=dead)
    assert hard == [], [h.message for h in hard]
    # a merge-INTRODUCED stacked return still fails (control)
    merged = (
        "def f():\n"
        "    return 1\n"
        "    print('legacy debug')\n"
        "\n"
        "def h():\n"
        "    return 'hi'\n"
        "    return 'howdy'\n")
    hard2 = []
    feats2: dict = {}
    eng._run_unreachable_code_check(
        "m.py", "python", merged, hard2, feats2, original=dead)
    assert len(hard2) == 1 and "h()" in hard2[0].message, \
        [h.message for h in hard2]


def test_rr29_19_same_stem_sibling_attributes_by_directory():
    """RR29-19 (fails pre-fix): the build gate keyed attribution on
    the file STEM — a pre-existing error in tools/net.c while
    resolving src/net.c read as a genuine in-conflict-file error (hard
    failure on infrastructure the merge never touched). The
    directory-aware key classifies it as a sibling; same-dir matches
    stay conflict; bare names fall back to stem-only."""
    from capybase.verification import _cc_attribution
    assert _cc_attribution(
        "tools/net.c:12:3: error: use of undeclared identifier 'x'",
        "src/net.c") == "sibling"
    assert _cc_attribution(
        "src/net.c:12:3: error: use of undeclared identifier 'x'",
        "src/net.c") == "conflict"
    assert _cc_attribution(
        "net.c:12:3: error: use of undeclared identifier 'x'",
        "src/net.c") == "conflict"      # bare name: stem-only fallback
    assert _cc_attribution(
        "tools/other.c:1:1: error: boom", "src/net.c") == "sibling"
    assert _cc_attribution("make: *** [all] Error 2", "src/net.c") is None
