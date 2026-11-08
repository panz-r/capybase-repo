"""Comment classification — the hard-coded comment-kind detector.

Part A2 of the deferred-comment-reconciliation MVP. Takes the spans from
:func:`enumerate_comment_spans` and labels each as:

- ``MACHINE`` — build tags, lint suppressions, compiler directives, attributes.
  These are CODE (they affect compilation/tooling), not prose. Non-deferable.
- ``LEGAL`` — license/copyright headers. Never rewritten automatically.
  Non-deferable.
- ``GENERATED`` — codegen markers ("generated file; do not edit"). Non-deferable.
- ``DOCTEST`` — executable doc examples (Python ``>>>`` , Rust ``///`` with
  fenced code blocks). Non-deferable (they run as tests).
- ``DEFERRED`` — everything else (prose, TODO, invariant, local narration).
  This is the bucket the masker hides and the reconciler processes.

Hard-coded regex (no LLM) per the design's §2 table. The classification runs
BEFORE any model involvement — a comment matching a known directive syntax never
depends on an LLM correctly recognizing its importance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class CommentClass(Enum):
    """The classification of a comment region."""
    MACHINE = "machine"       # build tags, lint suppressions, compiler directives
    LEGAL = "legal"           # license/copyright headers
    GENERATED = "generated"   # codegen markers
    DOCTEST = "doctest"       # executable doc examples
    DEFERRED = "deferred"     # prose, TODO, invariant, local narration


#: Whether a class is non-deferable (preserved verbatim through both passes).
NON_DEFERABLE = frozenset({CommentClass.MACHINE, CommentClass.LEGAL, CommentClass.GENERATED, CommentClass.DOCTEST})


@dataclass(frozen=True)
class ClassifiedComment:
    """One comment region with its classification."""
    start: int               # byte offset (inclusive)
    end: int                 # byte offset (exclusive)
    text: str                # the comment text (text[start:end])
    cls: CommentClass        # the classification
    trust: str = "normal"    # "high" | "normal" — selective-reveal candidacy (J1)


# ---------------------------------------------------------------------------
# MACHINE — build tags, lint suppressions, compiler directives
# ---------------------------------------------------------------------------

#: Rust attributes: ``#[...]`` and ``#![...]`` (inner). These are CODE, not
#: comments — but enumerate_comment_spans doesn't emit them (they're not
#: comment-shaped). However, a ``//noinspection`` in a JetBrains IDE or a
#: ``#pragma`` in C/C++ IS a comment that's machine-significant.
_MACHINE_COMMENT_PATTERNS = [
    # RR19-26: the suppression directives come in BLOCK form too
    # (/* eslint-disable ... */) in JS/TS/C — the span extractor emits
    # block comments as single entries, so the opening accepts both //
    # and /*. A pragma INSIDE a comment (/* #pragma */) stays DEFERRED:
    # a commented-out directive is inert prose.
    re.compile(r"^\s*(?://|/\*)\s*(?:noinspection|eslint-disable|ts-ignore|spelling-disable)", re.IGNORECASE),
    re.compile(r"^\s*#\s*pragma\b", re.IGNORECASE),
    re.compile(r"^\s*//\s*noinspection\b", re.IGNORECASE),
    re.compile(r"^\s*#\s*type:\s*ignore", re.IGNORECASE),  # mypy: # type: ignore
    # RR20-28: the PYTHON suppression family - noqa (flake8/ruff),
    # pylint directives, and black's fmt control ride the same
    # machine tier as mypy/pragma/rustfmt: masking or deferring them
    # strips live suppression and the post-resolution lint run fails
    # on errors the original code suppressed (F401, BLE001...).
    re.compile(r"^\s*#\s*(?:noqa|pylint:\s*[\w=,\- ]+|flake8:\s*noqa)\b",
               re.IGNORECASE),
    re.compile(r"^\s*#\s*fmt:\s*(?:off|on|skip)\b", re.IGNORECASE),
    re.compile(r"^\s*//\s*fmt:\s*(?:off|on)", re.IGNORECASE),  # rustfmt control
    re.compile(r"^\s*//\s*clippy:\s*", re.IGNORECASE),
    # RR23-16: the GO directive family — compiler build constraints
    # (modern //go:build, legacy // +build), code generation
    # (//go:generate), and golangci suppressions (//nolint). The
    # modern go: forms are machine syntax ONLY flush against the
    # slashes ("// go:build" is prose — the Go toolchain itself
    # ignores it), so they carry no \s* and no IGNORECASE; the
    # legacy +build and nolint forms tolerate the space. Deferring
    # these lets comment reconciliation relocate or orphan them —
    # a Go build tag moved below `package` (or separated from it)
    # is ignored by the compiler and the file builds on platforms
    # it must not.
    re.compile(r"^\s*//go:(?:build|generate)\b"),
    re.compile(r"^\s*//\s*\+build\b"),
    re.compile(r"^\s*//\s*nolint\b"),
]


# ---------------------------------------------------------------------------
# LEGAL — license/copyright headers
# ---------------------------------------------------------------------------

_LEGAL_PATTERNS = [
    # RR37-10: \b around the non-word alternatives was a DEAD branch — a
    # word boundary needs a word char on one side, so `©` and `(` could
    # only match INFIX; the canonical `# © 2024 ACME` / `/* (c) 2024 */`
    # headers classified DEFERRED and were rewritten/moved (LEGAL's whole
    # job is never-rewritten).
    re.compile(r"(?:\bcopyright\b|©|\(c\))", re.IGNORECASE),
    re.compile(r"SPDX-License-Identifier:", re.IGNORECASE),
    re.compile(r"\blicensed under\b", re.IGNORECASE),
    re.compile(r"\bApache License\b", re.IGNORECASE),
    re.compile(r"\bMIT License\b", re.IGNORECASE),
    re.compile(r"\bGNU (?:General Public|Lesser) License\b", re.IGNORECASE),
    re.compile(r"\bAll rights reserved\b", re.IGNORECASE),
]


# ---------------------------------------------------------------------------
# GENERATED — codegen markers
# ---------------------------------------------------------------------------

_GENERATED_PATTERNS = [
    re.compile(r"\bdo not edit\b", re.IGNORECASE),
    re.compile(r"\bgenerated\b.*\b(?:by|from|with)\b", re.IGNORECASE),
    re.compile(r"(?:^|\s)@generated\b", re.IGNORECASE),
    re.compile(r"\bcodegen\b", re.IGNORECASE),
    re.compile(r"<auto-generated>", re.IGNORECASE),
]


# ---------------------------------------------------------------------------
# DOCTEST — executable doc examples
# ---------------------------------------------------------------------------

# RR41-17: EXACT-THREE prompt — the old `>>>?` made the third `>`
# optional, so a `>> ` prose line (`# >> append mode keeps the file`,
# a `>> redirect` mention) classified DOCTEST: never masked from the
# model view, never handed to the reconciliation ledger — the stale
# comments the reconciler exists to refresh were exactly the ones it
# never saw (over-preservation, never loss)
_PYTHON_DOCTEST_PATTERN = re.compile(r"^\s*>>>\s", re.MULTILINE)
_RUST_DOCTEST_PATTERN = re.compile(r"```\s*(?:rust|no_run|ignore|should_panic)?\s*\n", re.MULTILINE)


# ---------------------------------------------------------------------------
# High-trust keyword set (Part J1) — invariant vocabulary from design §4.
# A deferred comment containing any of these is a candidate for selective
# reveal as a structured constraint block on the repair prompt (advisory —
# the verifier-model jury is the actual check). Case-insensitive, matched as
# whole words (so "MUST" doesn't false-fire on "mustard").
# ---------------------------------------------------------------------------

HIGH_TRUST_KEYWORDS: frozenset[str] = frozenset({
    # RFC-2119 / specification language
    "must", "shall", "required", "never", "always",
    # Invariant / contract vocabulary
    "invariant", "precondition", "postcondition", "pre-condition",
    "post-condition", "guarantee", "guaranteed",
    # Concurrency / correctness
    "thread-safe", "threadsafe", "atomic", "idempotent", "reentrant",
    "lock-free", "wait-free",
    # Safety / bounds
    "unsafe", "bounds-checked", "null-safe", "overflow-safe",
})


_TRUST_KEYWORD_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in HIGH_TRUST_KEYWORDS) + r")\b",
    re.IGNORECASE,
)


def _classify_trust(comment_text: str, stripped: str, cls: CommentClass) -> str:
    """The trust level of a comment for selective-reveal purposes.

    Returns ``"high"`` or ``"normal"``. High-trust heuristics (deterministic,
    no LLM) per design §4:

    - Invariant keywords (MUST, NEVER, atomic, thread-safe, ...).
    - Non-deferable comments (MACHINE/LEGAL/GENERATED/DOCTEST) are always
      ``"normal"`` — they're preserved verbatim through both passes and don't
      participate in reveal.

    The masker continues to blank ALL deferred comments (including high-trust);
    reveal is a separate path that surfaces high-trust ones as a labeled data
    block on the repair prompt, NOT as unmasked prose.
    """
    if cls != CommentClass.DEFERRED:
        return "normal"
    if _TRUST_KEYWORD_RE.search(comment_text) or _TRUST_KEYWORD_RE.search(stripped):
        return "high"
    return "normal"


_COMMENT_PREFIXES = ("///", "//!", "//", "/*", "*/", "#!", "#=", "#", '"""', "'''", "*")


def _strip_comment_prefix(comment_text: str) -> str:
    """Strip a leading comment marker (``//``, ``#``, ``/*``, ``///``, etc.).

    Returns the comment body (lstripped). The prefix list covers every comment
    style across the supported languages: ``//`` and ``/* */`` for Family A,
    ``#`` for Python/Ruby, ``///`` and ``//!`` for Rust doc comments, the
    triple-quote forms for Python docstrings, and ``*`` for block-comment
    continuation lines. Shared by classify_comment and classify_comment_trust
    so the two cannot drift.
    """
    stripped = comment_text.lstrip()
    for prefix in _COMMENT_PREFIXES:
        if stripped.startswith(prefix):
            return stripped[len(prefix):].lstrip()
    return stripped


def classify_comment(comment_text: str, lang: str | None = None) -> CommentClass:
    """Classify a single comment's text into a :class:`CommentClass`.

    Pure regex — no LLM. Hard-coded language-specific patterns per the design's
    §2 table. The first matching class wins (order: MACHINE → LEGAL → GENERATED
    → DOCTEST → DEFERRED fallback).
    """
    # Strip leading comment markers for cleaner pattern matching.
    stripped = _strip_comment_prefix(comment_text)

    # MACHINE — directives/suppressions (check first: a #pragma that mentions
    # "copyright" is still MACHINE, not LEGAL).
    for pat in _MACHINE_COMMENT_PATTERNS:
        if pat.search(comment_text):
            return CommentClass.MACHINE

    # LEGAL — license/copyright.
    for pat in _LEGAL_PATTERNS:
        if pat.search(stripped):
            return CommentClass.LEGAL

    # GENERATED — codegen markers.
    for pat in _GENERATED_PATTERNS:
        if pat.search(stripped):
            return CommentClass.GENERATED

    # DOCTEST — executable doc examples.
    if lang in ("python", "py"):
        if _PYTHON_DOCTEST_PATTERN.search(stripped) or _PYTHON_DOCTEST_PATTERN.search(comment_text):
            return CommentClass.DOCTEST
    elif lang in ("rust", "rs"):
        # Rust doc comment (///, //!, /**, or /*! — the block doc forms
        # carry doctests too) with a fenced code block.
        stripped_lead = comment_text.strip()
        if (stripped_lead.startswith("///")
                or stripped_lead.startswith("//!")
                or stripped_lead.startswith("/**")
                or stripped_lead.startswith("/*!")):
            if _RUST_DOCTEST_PATTERN.search(comment_text):
                return CommentClass.DOCTEST

    # DEFERRED — everything else.
    return CommentClass.DEFERRED


def classify_comment_trust(
    comment_text: str, lang: str | None = None,
) -> tuple[CommentClass, str]:
    """Classify a comment AND assess its trust level for selective reveal.

    Returns ``(cls, trust)`` where ``trust`` is ``"high"`` or ``"normal"``.
    High-trust deferred comments (those containing invariant keywords per the
    design's §4 vocabulary) are candidates for selective reveal as a structured
    constraint block on the repair prompt. The masker still blanks them; reveal
    is a separate advisory path.

    Non-deferable comments (MACHINE/LEGAL/GENERATED/DOCTEST) are always
    ``"normal"`` — they're preserved verbatim and don't participate in reveal.
    """
    cls = classify_comment(comment_text, lang)
    stripped = _strip_comment_prefix(comment_text)
    trust = _classify_trust(comment_text, stripped, cls)
    return cls, trust


def classify_spans(
    spans: list[tuple[int, int, str]],
    text: str,
    lang: str | None = None,
) -> list[ClassifiedComment]:
    """Classify a list of comment spans (from :func:`enumerate_comment_spans`).

    Each span ``(start, end, comment_text)`` is classified independently. Returns
    a list of :class:`ClassifiedComment` in source order, with the ``trust``
    field populated for selective-reveal candidacy (J1).
    """
    out: list[ClassifiedComment] = []
    for start, end, comment_text in spans:
        cls, trust = classify_comment_trust(comment_text, lang)
        out.append(ClassifiedComment(
            start=start, end=end, text=comment_text, cls=cls, trust=trust,
        ))
    return out


__all__ = [
    "CommentClass",
    "ClassifiedComment",
    "NON_DEFERABLE",
    "HIGH_TRUST_KEYWORDS",
    "classify_comment",
    "classify_comment_trust",
    "classify_spans",
]
