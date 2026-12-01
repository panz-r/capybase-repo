"""Round 43 REVIEW-REPORT-31 pins — phase 8 (P4: RR43-03/04/05/06/38 —
RF-889 + riders). Each pin is RED at HEAD (commit after P3)
stash-verified and green after."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# RR43-03 — the C-build bridge is an allowlist
# ---------------------------------------------------------------------------

def test_rr43_03_rustc_declines_the_bridge():
    """IC2's blocklist enumerated the non-C runners it had seen and
    TRUSTED everything else — `rustc main.rs` bridged as the
    whole-tree C/C++ oracle (the meaningless-charge shape IC2 fixed,
    one runner family over; `sh -c 'make'` rides the shell arm). The
    program must now be a KNOWN C-family build driver."""
    from capybase.orchestrator import _is_c_build_command
    for cmd in ("make -j4", "cc -c x.c", "gcc main.c",
                "clang++ -std=c++20 t.cpp", "ninja", "cmake --build .",
                "sh -c 'make'", "env CC=gcc make"):
        assert _is_c_build_command(cmd), cmd
    for cmd in ("rustc main.rs", "tsc app.ts", "cargo build",
                "go test ./...", "python3 -m py_compile x.pyx",
                "node run.js", "true", ""):
        assert not _is_c_build_command(cmd), cmd


def test_validator_stability_defaults_nondeterministic_except_pure_builds():
    """Only known compile/build commands (with no test/check target) read as
    deterministic; test runners, build-driver test targets, and unknown
    commands default to potentially_nondeterministic."""
    from capybase.orchestrator import Orchestrator

    orch = Orchestrator.__new__(Orchestrator)
    for cmd in (
        "make -j1",
        "cmake --build build",
        "ninja -C out",
        "gcc -c foo.c",
        "clang++ -std=c++20 a.cpp",
        "cargo check",
        "cargo build --tests",
        "go build ./...",
        "rustc main.rs",
        "tsc --noEmit",
    ):
        assert orch._validator_stability(cmd) == "deterministic", cmd

    for cmd in (
        "pytest -q",
        "make test",
        "make check",
        "ninja test",
        "meson test",
        "cargo test",
        "cargo nextest run",
        "phpunit",
        "jest",
        "tox",
        "./run-tests.sh",
        "sh -c 'make && make test'",
        "",
    ):
        assert (
            orch._validator_stability(cmd) == "potentially_nondeterministic"
        ), cmd


# ---------------------------------------------------------------------------
# RR43-04 — the restore identity keys on the head language's
# overloading law
# ---------------------------------------------------------------------------

def test_rr43_04_ts_overload_drive_restores():
    """Same (keyword, name) identity between a dropped side declaration
    and a candidate line blocked the restore in EVERY language — the
    rationale ("Rust has no overloading") holds only where it holds:
    TypeScript overloads and interface declaration merging are LEGAL,
    so `function handle(req: Request)` beside `function
    handle(s: string)` is a variant the merge may have legitimately
    dropped, and the restore is not a duplication. Rust (the leg's
    origin) and unknown languages keep the block."""
    from capybase.deterministic_rungs import _restore_would_duplicate
    dropped = "function handle(req: Request): void {"
    cand = ["function handle(s: string): void {"]
    # the overloading heads: the identity leg does not block
    for lang in ("typescript", "ts", "javascript", "java", "csharp"):
        assert not _restore_would_duplicate(
            dropped, cand, lang), lang
    # Rust — the sea-orm-0027 origin — and the unknown default keep it
    assert _restore_would_duplicate(
        "fn try_get(&self) -> Result<Self, DbErr>;", 
        ["fn try_get(&self) -> Result<Self, TryGetError>;"],
        "rust")
    assert _restore_would_duplicate(dropped, cand, None)
    # the exact-signature (punctuation-family) leg blocks everywhere
    assert _restore_would_duplicate(
        "function handle(req: Request): void {",
        ["function handle(req: Request): void {"], "typescript")


# ---------------------------------------------------------------------------
# RR43-05 — the pre-fallback snapshot survives the surrogate class
# ---------------------------------------------------------------------------

def test_rr43_05_surrogate_buffer_still_snapshots():
    """House text carries lone surrogates for non-UTF-8 bytes — the
    strict encode raised inside the best-effort except and the event
    carried superseded_buffer="" precisely for the hostile-text class
    the evidence channel exists to name. The hash is
    content-addressing, not round-tripping: encode errors="replace"."""
    from capybase import orchestrator as orch

    class _J:
        stored = {}

        def store_snapshot(self, name, buf):
            _J.stored[name] = buf
            return name

    hostile = "int f() {\n    return '\udcc3';\n}\n"
    name = orch._stash_prefallback_snapshot(_J(), "a/b.c", hostile, [])
    assert name, "the surrogate buffer must still snapshot"
    assert name.startswith("pre-side-fallback-")
    # RR43-review: the artifact carries BYTES (surrogateescape
    # round-trips the original — write_artifact strict-encodes str, so
    # a str payload would die at the write for exactly this class)
    payload = _J.stored[name]
    assert isinstance(payload, bytes)
    assert payload.decode("utf-8", "surrogateescape") == hostile


# ---------------------------------------------------------------------------
# RR43-06 — gcc's caret context lines no longer break the note block
# ---------------------------------------------------------------------------

def test_rr43_06_three_candidate_drive_delivers_two():
    """gcc-with-carets renders each `note: candidate:` followed by the
    source-context line (`   40 |     void visit(F&& f) { f(); }`) —
    the context line failed the anchor and BROKE the block, so only
    the FIRST candidate rode out of three. The context lines are
    skipped; at most two candidates ride (the commit's own bound)."""
    from capybase.verification import _cc_own_file_verdict
    stderr = "\n".join((
        "In file included from t.cpp:2:",
        "/inc/x.h:40:5: error: no matching function for call to "
        "'visit(int&)'",
        "   40 |     void visit(F&& f) { f(); }",
        "      |          ^~~~~",
        "/inc/x.h:22:7: note: candidate: 'template<class F> "
        "void visit(F&)'",
        "   22 | void visit(F& f) { f(); }",
        "      |       ^~~~~",
        "/inc/x.h:28:7: note: candidate: 'void visit(int)'",
        "   28 | void visit(int v) { use(v); }",
        "      |       ^~~~~",
        "/inc/x.h:34:7: note: candidate: 'void visit(char*)'",
        "   34 | void visit(char* s) { use(s); }",
        "      |       ^~~~~",
    ))
    # the error line is OUR file (t.cpp's replacement in /tmp)
    r = _cc_own_file_verdict(1, stderr.replace("/inc/x.h:40:5", 
                                                "/tmp/xyz.cpp:40:5"))
    assert r is not None and r[0] is True
    msg = r[1]
    assert "candidates:" in msg
    assert "template<class F> void visit(F&)" in msg
    assert "void visit(int)" in msg
    # at most two ride (the third candidate is cut by the bound)
    assert "void visit(char*)" not in msg


# ---------------------------------------------------------------------------
# RR43-38 — the dedup's token filter never disarms
# ---------------------------------------------------------------------------

def test_rr43_38_short_named_symbol_declines_the_dedup():
    """A symbol whose every underscore-token is shorter than 4 chars
    ('tm', 'Foo', 'std::tm') yielded an EMPTY token list and
    `if tokens and not any(...)` silently turned the boilerplate
    filter OFF — any byte-identical balanced 3-line block was deleted
    from wherever it sat, accepted or declined purely on symbol-name
    LENGTH. The empty list now declines the rung (S30-247's
    no-parseable-name law, extended to the too-short name); the
    long-name control still fires on a real echo."""
    from capybase.deterministic_rungs import _try_identical_block_dedup
    import tests.test_block_dedup_s28 as fam

    # the short-name drive: decline, never the blind deletion
    det, diag = _try_identical_block_dedup(
        fam._fail("t.cc:1:1: error: redefinition of 'tm'"),
        "orig", fam._accepted())
    assert det is None and diag == "no_named_symbol"
    # the re-authored family pin carries the same law (RF-887: the
    # inverted test's name and body now agree)
    src = (REPO / "tests" / "test_block_dedup_s28.py").read_text()
    assert "test_short_named_symbol_declines_the_dedup" in src
    assert "test_adjacent_overlap_not_deduped" not in src
