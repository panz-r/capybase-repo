"""M7 / EF-B (S29-255): the cross-system FINGERPRINT SERVICE (EF13's
core) — the six scattered implementations centralized, each
DOCUMENTING its equivalence semantics, so the subtle divergence
class (one subsystem hashes paths and another does not, without
anyone deciding) becomes a decision you have to make ON PURPOSE.

THE SEED SET (the registration's six, consolidated — not invented;
every formula here is BYTE-EQUIVALENT to its seed, pinned, so a
call-site migration is a provably safe swap):

1. VALIDATOR COMMAND — causal_validation.command_fingerprint:
   sha256(validator \\0 command)[:16]. Equivalence: same validator
   identity + same exact command string. A whitespace change in the
   command is a DIFFERENT fingerprint (commands are ours, not
   user prose).
2. BASELINE CACHE KEY — causal_validation.baseline_cache_key:
   sha256(tree_oid \\0 validator \\0 command \\0 toolchain \\0 sorted
   env k=v)[full hex]. Equivalence: same target tree + validator +
   command + toolchain + RELEVANT environment. A different
   toolchain or env MUST miss the cache (P24's law — this is the
   composite the freshness law recomputes).
3. CANDIDATE STATE — repair_loop.candidate_fingerprint:
   sha256(sorted "path\\0content" joined \\0)[:16]. Equivalence:
   the same multiset of (path, content) — path-order-insensitive,
   content- and path-sensitive. The novelty guard's unit: the same
   tree twice is not two tries.
4. DIAGNOSTIC IDENTITY — causal_validation.DiagnosticFingerprint:
   the position-free tuple (tool, code, failure_class, symbol,
   NORMALIZED message, NORMALIZED path). Equivalence: two
   diagnostics match iff the tuples match (message and path are
   normalized — roots-stripped; LINE NUMBERS ARE OUT, severity is
   out); matched multisets count multiplicity (the s27-44 doctrine).
5. TOOLCHAIN — the orchestrator's probed version join: the first
   line of each resolvable tool's version output, joined with
   " | " in probe order (cargo/rustc, gcc, python3). Equivalence:
   same observable tool versions. The probing is environment work
   (memoized, best-effort — the service hosts the JOIN + the
   semantics; the probes stay where the environment lives).
6. TREE — git's tree object id itself, unhashed by us: the anchor
   every tree-scoped fingerprint composes with. Equivalence: git's
   own (content + structure). An oid IS its fingerprint.

WHAT IS DELIBERATELY NOT HERE (EF13's remaining types — Region,
Transformation, RepairPlan, ModelInvocation, PolicyInput): their
producers do not exist as fingerprints yet (plan_id is an id, not a
fingerprint service; region/transform fingerprints arrive with the
patch-map and repair adapters EF-D/EF-F). Centralizing a formula
nobody computes would be inventing, not consolidating — each lands
WITH its producer, documented beside these.

THE CONSUMPTION LAW (EF12, on the fabric — see evidence_fabric):
evidence declares WHAT it was computed against; a relevant input
change makes it STALE, never silently reused; stale evidence cannot
establish — only explicit revalidation (a fresh observation) does.
"""

from __future__ import annotations

import hashlib

__all__ = [
    "command_fingerprint", "baseline_cache_key",
    "candidate_fingerprint", "diagnostic_identity",
    "diagnostic_ref_id", "toolchain_join",
]


def diagnostic_ref_id(line_free_key: tuple) -> str:
    """DIAGNOSTIC REF identity (the seventh formula, arrived WITH its
    producer — the causal adapter, EF-E): sha256 of the position-free
    identity tuple joined with \\x00, [:16]. Equivalence: the tuple's
    — same defect at a different line is the SAME ref; this is the
    EntityRef stable_id for diagnostic:<id>, so claims about a
    diagnostic survive line drift between runs."""
    from capybase.carrier import carrier_key
    return hashlib.sha256(
        carrier_key("\x00".join(str(part) for part in line_free_key))
    ).hexdigest()[:16]


def command_fingerprint(validator: str, command: str) -> str:
    """VALIDATOR COMMAND identity (seed 1): sha256(validator \\0
    command)[:16]. Same formula, byte-identical to
    causal_validation.command_fingerprint — the pin proves it."""
    from capybase.carrier import carrier_key
    return hashlib.sha256(
        carrier_key(f"{validator}\x00{command}")).hexdigest()[:16]


def baseline_cache_key(tree_oid: str, validator: str, command: str,
                       toolchain: str | None,
                       env: dict[str, str] | None = None) -> str:
    """BASELINE CACHE identity (seed 2): sha256 over tree_oid,
    validator, command, toolchain, and the SORTED relevant env —
    full hex. Byte-identical to causal_validation.baseline_cache_key
    (P24: a different toolchain or relevant env MUST miss)."""
    # RR19-05: key and value are SEPARATE parts — the old
    # 'f"{k}={v}"' collapsed the boundary ('CFLAGS=-DOPT=1' from
    # both {'CFLAGS': '-DOPT=1'} and {'CFLAGS=-DOPT': '1'}) and
    # differing environments shared a cache key (a false baseline
    # hit, P24's MUST-miss broken). NUL never occurs in a real env
    # name or value (execve semantics), so the \x00 framing is
    # injective here.
    from capybase.carrier import carrier_key
    parts = [tree_oid, validator, command, toolchain or ""]
    for k in sorted((env or {}).items()):
        parts.extend((str(k[0]), str(k[1])))
    return hashlib.sha256(carrier_key("\x00".join(parts))).hexdigest()


def candidate_fingerprint(candidate_texts: dict[str, str]) -> str:
    """CANDIDATE STATE identity (seed 3): length-framed sorted
    (path, content) pairs, sha256[:16]. Path-order-insensitive,
    content-sensitive, and INJECTIVE (RR23-36 framing): the old
    flat path\\0content\\0 join collapsed file boundaries —
    {'a': 'b\\0c\\0d'} hashed identically to {'a': 'b', 'c':
    'd'} and the novelty guard discarded a distinct tree as a
    repeat. Byte-identical to
    repair_loop.candidate_fingerprint."""
    from capybase.carrier import carrier_key
    blob = "\x00".join(
        f"{len(p)}:{p}:{len(candidate_texts[p])}:"
        f"{candidate_texts[p]}"
        for p in sorted(candidate_texts))
    return hashlib.sha256(carrier_key(blob)).hexdigest()[:16]


def diagnostic_identity(diagnostic, roots: tuple[str, ...] = ()) \
        -> tuple:
    """DIAGNOSTIC identity (seed 4): the position-free tuple —
    (tool, code, failure_class, symbol, normalized message,
    normalized path). Delegates to DiagnosticFingerprint.of (the
    class keeps its behavior; the service names it as THE canonical
    diagnostic identity so nobody re-hashes a raw path beside it).
    Equivalence: line numbers and severity are OUT; normalization
    is IN; multiplicity counts (the multiset doctrine)."""
    from capybase.causal_validation import DiagnosticFingerprint
    return DiagnosticFingerprint.of(diagnostic, roots).line_free_key


def toolchain_join(probe_outputs: list[str]) -> str:
    """TOOLCHAIN identity (seed 5): the resolvable tools' first
    version lines joined with " | " in probe order — byte-identical
    to the orchestrator's _toolchain_fingerprint join. The probing
    is the environment's (the orchestrator memoizes it); the JOIN
    is canonical here so two subsystems cannot disagree about
    whether tool order or separator matters. Equivalence: same
    observable tool versions."""
    return " | ".join(part.strip()
                      for part in probe_outputs if part.strip())
