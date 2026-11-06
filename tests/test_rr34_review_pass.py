"""R34 REVIEW PASS — the round's own fixes re-reviewed.

Three defects the review pass found in the Round-34 landing (all
live-probed before fixing; every pin stash-verified red pre-fix):

* R34RP-1 (backward_feed): RR34-34's masked search ran in the
  DEFAULT mask dialect — it masks ``#`` comments but NOT ``//`` or
  ``/* */``, so comment mentions in c-family files still maintained
  dead constraints (fail-open, the exact hole the finding named).
* R34RP-2 (test_output): RR34-33's lock gate learned only the
  ``test result:`` completion signal — a lock-waited run that then
  failed to COMPILE has no test-result line and was still mislabeled
  transient (the finding's disease at the sibling verdict shape).
* R34RP-3 (verification): RR34-01b moved the reassembly to
  ``split("\\n")`` cells but left ``symbol_injection_point`` on
  ``splitlines()`` — any form-feed/U+2028 above the anchor overshot
  the insert into the code body (a regression the round introduced:
  pre-01b both sides rode splitlines, consistently); plus the missed
  sibling ``inject_local_declaration`` still had 01b's original
  CRLF-destroying splitlines + bare-LF join.
"""

from __future__ import annotations

import pytest


def _cx(symbols):
    from capybase.series_counterexample import SeriesCounterexample
    return SeriesCounterexample(
        originating_commit="abcd1234", failure_family="esc",
        witness="w", implicated_regions=[],
        implicated_symbols=symbols).finalize()


def test_r34rp1_c_family_comment_mentions_do_not_maintain():
    """R34RP-1 (fails pre-fix): the bare branch's mask must cover
    BOTH comment styles — '// calls verify_token' and '/* calls
    verify_token */' in a touched rust file maintained the dead
    constraint under the default dialect (it masks '#' but leaves
    c-family comments live)."""
    from capybase.backward_feed import (
        ADMITTED, ELIMINATED, admission_over_trajectory,
    )
    c = _cx(["verify_token"])
    a = admission_over_trajectory(
        c, {"b.rs"},
        texts={"b.rs": "// calls verify_token\nfn main() {}\n"})
    assert a.decision == ELIMINATED
    a2 = admission_over_trajectory(
        c, {"b.rs"},
        texts={"b.rs": "/* calls verify_token */\nfn q() {}\n"})
    assert a2.decision == ELIMINATED
    # controls: a CODE definition in any touched file admits (RR16-06's
    # fail-closed TEXT law — the fix's calibration, unchanged); the
    # '#' shape the round's own pin covers stays eliminated
    a3 = admission_over_trajectory(
        c, {"b.rs"}, texts={"b.rs": "fn verify_token() {}\n"})
    assert a3.decision == ADMITTED
    a4 = admission_over_trajectory(
        c, {"a.py"},
        texts={"a.py": "# calls verify_token\nx = 1\n"})
    assert a4.decision == ELIMINATED


def test_r34rp2_compile_failure_after_lock_is_not_transient():
    """R34RP-2 (fails pre-fix): a run that waited on the cargo lock,
    then failed to COMPILE prints the lock phrase and ``error[E...]``
    but never ``test result:`` — the round's completion set knew only
    the test-result signal, so the completed compile failure came
    back lock_contention (transient; retries burned, the regression
    never named). A compile error IS a completion signal."""
    from capybase.test_output import parse_cargo
    out = ("Blocking waiting for file lock on build directory\n"
           "error[E0432]: unresolved import `crate::missing`\n"
           "error: could not compile `x` (bin `x`) due to 1 previous "
           "error")
    v = parse_cargo(out, "", returncode=101)
    assert v.kind == "compile_error"
    # controls: lock-only is still transient (the run never
    # completed); the round's own lock+test-result-failed shape
    # still names the failure
    v2 = parse_cargo(
        "Blocking waiting for file lock on build directory", "",
        returncode=124)
    assert v2.kind == "lock_contention"
    v3 = parse_cargo(
        "Blocking waiting for file lock on build directory\n"
        "test result: FAILED. 0 passed; 1 failed;", "",
        returncode=101)
    assert v3.kind == "failed"


def test_r34rp3_injection_anchor_rides_the_cells_axis():
    """R34RP-3a (fails pre-fix): a form feed above the include anchor
    — splitlines counts it as a terminator, the post-RR34-01b cells
    do not — pushed the declaration BELOW the file's code (probed:
    landed after 'int f(void)...', inside the body region). One grid:
    the anchor walks the same lines the reassembly splices."""
    from capybase.verification import inject_symbol_declaration
    buf = "# hdr\x0c\n#include <a.h>\nint f(void) { return 0; }\n"
    r = inject_symbol_declaration(buf, "int q(void);", "c")
    lines = r.split("\n")
    assert lines[1] == "#include <a.h>"
    assert lines[2] == "int q(void);"   # right after the include
    assert lines[3] == "int f(void) { return 0; }"
    # the \x0c rides INSIDE its line (the family axis law)
    assert lines[0] == "# hdr\x0c"
    # second shape: the form feed on its own line above the include
    buf2 = "# hdr\n\x0c\n#include <a.h>\nint f(void) { return 0; }\n"
    r2 = inject_symbol_declaration(buf2, "int q(void);", "c")
    lines2 = r2.split("\n")
    assert lines2[2] == "#include <a.h>"
    assert lines2[3] == "int q(void);"


def test_r34rp3_local_declaration_preserves_crlf():
    """R34RP-3b (fails pre-fix): inject_local_declaration still rode
    splitlines() + a bare-LF join — a pure-CRLF buffer came back
    whole-file LF (RR34-01b's disease at the sibling one function
    below the one the round fixed; the family's most-pinned
    corruption shape)."""
    from capybase.verification import inject_local_declaration
    crlf = "void a(void) {}\r\nvoid b(void) { token_t x; }\r\n"
    r = inject_local_declaration(crlf, "token_t;", "x")
    assert r == ("void a(void) {}\r\n"
                 "token_t;\r\n"
                 "void b(void) { token_t x; }\r\n")
    # LF control: byte-identical to the old behavior on LF buffers
    lf = "void a(void) {}\nvoid b(void) { token_t x; }\n"
    r2 = inject_local_declaration(lf, "token_t;", "x")
    assert r2 == ("void a(void) {}\n"
                  "token_t;\n"
                  "void b(void) { token_t x; }\n")
    # unterminated buffer: no terminator appears from nowhere
    r3 = inject_local_declaration(
        "void b(void) { token_t x; }", "token_t;", "x")
    assert r3 == "token_t;\nvoid b(void) { token_t x; }"
