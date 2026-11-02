"""M7 / EF-B (S29-255): the fingerprint service + the freshness law.

Two pin families: (1) BYTE-EQUIVALENCE — every canonical formula
reproduces its seed implementation exactly, so the eventual call-site
migration is a provably safe swap; (2) the EQUIVALENCE SEMANTICS —
what each fingerprint does and does not collapse. Plus EF12's law on
the fabric: stale evidence never reaches authority, revalidation is
explicit, and the unknowns stay distinct.
"""

from __future__ import annotations

from capybase.causal_validation import (
    Diagnostic,
    baseline_cache_key as seed_baseline_key,
    command_fingerprint as seed_command_fp,
)
from capybase.evidence_fabric import (
    CLASS_MODEL_PROPOSAL,
    CLASS_PROOF,
    FRESH,
    POLARITY_CONTRADICT,
    POLARITY_SUPPORT,
    STALE,
    UNVERIFIED,
    ClaimState,
    EntityRef,
    EvidenceRecord,
    Fabric,
    freshness,
    record_scope_fingerprints,
)
from capybase.fingerprints import (
    baseline_cache_key,
    candidate_fingerprint,
    command_fingerprint,
    diagnostic_identity,
    toolchain_join,
)
from capybase.repair_loop import (
    candidate_fingerprint as seed_candidate_fp,
)


# --- byte-equivalence against the seeds --------------------------------

def test_command_fingerprint_is_byte_equivalent():
    for validator, command in (("gcc", "gcc -c a.c"),
                               ("pytest", "pytest -x tests/"),
                               ("cargo", "cargo check")):
        assert command_fingerprint(validator, command) == \
            seed_command_fp(validator, command)
    # semantics: the command string is exact — a whitespace change
    # is a DIFFERENT fingerprint
    assert command_fingerprint("gcc", "gcc -c a.c") != \
        command_fingerprint("gcc", "gcc -c  a.c")


def test_baseline_cache_key_is_byte_equivalent():
    args = ("tree:abc", "pytest", "pytest -x tests/",
            "python 3.11.2 | gcc 12.3.0",
            {"PATH": "/usr/bin", "LANG": "C"})
    assert baseline_cache_key(*args) == seed_baseline_key(*args)
    # semantics: toolchain and relevant env are IN — a change MUST
    # miss the cache (P24's law)
    assert baseline_cache_key(*args) != \
        baseline_cache_key(args[0], args[1], args[2],
                           "python 3.12.0 | gcc 12.3.0", args[4])
    assert baseline_cache_key(*args) != \
        baseline_cache_key(args[0], args[1], args[2], args[3],
                           {"PATH": "/usr/bin", "LANG": "en_US"})
    # env is SORTED — key order cannot matter
    assert baseline_cache_key(args[0], args[1], args[2], args[3],
                              {"LANG": "C", "PATH": "/usr/bin"}) == \
        baseline_cache_key(*args)


def test_candidate_fingerprint_is_byte_equivalent():
    texts = {"b.py": "x = 1\n", "a.py": "y = 2\n",
             "sub/c.py": "z = 3\n"}
    assert candidate_fingerprint(texts) == seed_candidate_fp(texts)
    # semantics: path-order-insensitive, content-sensitive
    same_order = dict(reversed(list(texts.items())))
    assert candidate_fingerprint(same_order) == \
        candidate_fingerprint(texts)
    changed = dict(texts, **{"a.py": "y = 3\n"})
    assert candidate_fingerprint(changed) != \
        candidate_fingerprint(texts)


def test_diagnostic_identity_is_the_canonical_tuple():
    d = Diagnostic(tool="gcc", message="unused variable 'x'",
                   symbol="x", path="src/a.c", line=12)
    ident = diagnostic_identity(d)
    # semantics: position OUT, normalization IN — the same defect at
    # a different line is the SAME identity
    d2 = Diagnostic(tool="gcc", message="unused variable 'x'",
                    symbol="x", path="src/a.c", line=40)
    assert diagnostic_identity(d2) == ident
    d3 = Diagnostic(tool="gcc", message="unused variable 'y'",
                    symbol="y", path="src/a.c", line=12)
    assert diagnostic_identity(d3) != ident


def test_toolchain_join_is_the_seed_separator():
    # the orchestrator's _toolchain_fingerprint joins with " | " —
    # byte-compatible, in probe order, blanks dropped
    assert toolchain_join(["cargo 1.74.0 (amd64)",
                           "  gcc 12.3.0  ", ""]) == \
        "cargo 1.74.0 (amd64) | gcc 12.3.0"
    assert toolchain_join(["a", "b"]) != toolchain_join(["b", "a"])


# --- EF12: the freshness law --------------------------------------------

def _scoped(rid, *, fp="tree:abc=fp1", cls=CLASS_PROOF,
            polarity=POLARITY_SUPPORT):
    ref_text, observed = fp.split("=", 1)
    ref = EntityRef.parse(ref_text)
    return EvidenceRecord(
        id=rid, producer="verify", assertion="verified",
        polarity=polarity, evidence_class=cls,
        subjects=(ref,), scope=(ref,), source_fingerprint=observed)


def test_freshness_tri_state():
    rec = _scoped("e1")
    # FRESH: the declared entry's current fingerprint matches
    assert freshness(rec, {"tree:abc": "fp1"}) == FRESH
    # STALE: it changed
    assert freshness(rec, {"tree:abc": "fp2"}) == STALE
    # UNVERIFIED: the current state does not know the entry
    assert freshness(rec, {}) == UNVERIFIED
    # UNVERIFIED: a record that declares nothing
    bare = EvidenceRecord(
        id="e2", producer="p", assertion="a",
        polarity=POLARITY_SUPPORT, evidence_class=CLASS_PROOF,
        subjects=(EntityRef.parse("tree:abc"),))
    assert freshness(bare, {"tree:abc": "anything"}) == UNVERIFIED
    # STALE wins over UNVERIFIED (an observed change is a stronger
    # fact than an unknown) — deterministic, any dict order
    multi = EvidenceRecord(
        id="e3", producer="p", assertion="a",
        polarity=POLARITY_SUPPORT, evidence_class=CLASS_PROOF,
        subjects=(EntityRef.parse("tree:abc"),),
        scope=(EntityRef.parse("tree:abc"),
               EntityRef.parse("tree:def")),
        raw_details={"scope_fingerprints":
                     {"tree:abc": "fp1", "tree:def": "fp9"}})
    assert freshness(multi, {"tree:abc": "CHANGED"}) == STALE
    assert freshness(multi, {"tree:abc": "fp1"}) == UNVERIFIED
    assert freshness(multi, {"tree:abc": "fp1", "tree:def": "fp9"}) \
        == FRESH


def test_scope_fingerprints_declared_both_ways():
    # the map form
    rec = _scoped("e1")
    assert record_scope_fingerprints(rec) == {"tree:abc": "fp1"}
    # the single-entry + source_fingerprint composite form
    ref = EntityRef.parse("tree:zzz")
    comp = EvidenceRecord(
        id="e2", producer="baseline", assertion="cached",
        polarity=POLARITY_SUPPORT, evidence_class=CLASS_PROOF,
        subjects=(ref,), scope=(ref,),
        source_fingerprint="baseline-key-1")
    assert record_scope_fingerprints(comp) == \
        {"tree:zzz": "baseline-key-1"}
    # TWO entries + one composite fingerprint: ambiguous — nothing
    # declared (the honest decline; the producer must use the map)
    two = EvidenceRecord(
        id="e3", producer="p", assertion="a",
        polarity=POLARITY_SUPPORT, evidence_class=CLASS_PROOF,
        subjects=(ref,), scope=(ref, EntityRef.parse("tree:yyy")),
        source_fingerprint="k")
    assert record_scope_fingerprints(two) == {}


def test_stale_evidence_never_reaches_authority():
    """EF12's law: the established claim REVERTS when the world it
    was proven against changes; the stale record stays attached and
    visible; revalidation is EXPLICIT (a fresh observation), never
    silence."""
    fab = Fabric()
    c = fab.declare("TRANSPORTABLE", EntityRef.parse("region:R17"),
                    EntityRef.parse("region:R82"))
    fab.observe(_scoped("e1"), claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED
    same = {"tree:abc": "fp1"}
    assert fab.claim_state(c, current=same) == ClaimState.ESTABLISHED
    # the world moved: the proof is stale -> the claim reverts
    moved = {"tree:abc": "fp2"}
    assert fab.claim_state(c, current=moved) == ClaimState.UNKNOWN
    assert [r.id for r in fab.stale_records(moved)] == ["e1"]
    # the stale record is still ATTACHED (context, visible) — the
    # law removed authority, not existence
    assert len(fab.evidence_for(c)) == 1
    # ...and revalidation is a fresh observation, explicitly
    fab.observe(_scoped("e4", fp="tree:abc=fp2"), claims=[c])
    assert fab.claim_state(c, current=moved) == \
        ClaimState.ESTABLISHED
    # no world state supplied -> no freshness law (the pre-EF-B
    # behavior for callers with nothing to check against)
    assert fab.claim_state(c) == ClaimState.ESTABLISHED


def test_unverified_never_establishes_under_the_law():
    """A proof with NO declared scope cannot reach authority when a
    current world state is supplied — absence of a check is never
    silently a pass; with no world state supplied it still can (the
    producer's scope discipline is opt-in per call)."""
    fab = Fabric()
    c = fab.declare("APPLICABLE", EntityRef.parse("repair_plan:P9"),
                    EntityRef.parse("candidate:tree:abc"))
    unscoped = EvidenceRecord(
        id="e1", producer="verify", assertion="verified",
        polarity=POLARITY_SUPPORT, evidence_class=CLASS_PROOF,
        subjects=(EntityRef.parse("repair_plan:P9"),))
    fab.observe(unscoped, claims=[c])
    assert fab.claim_state(c) == ClaimState.ESTABLISHED
    assert fab.claim_state(c, current={"tree:abc": "fp1"}) == \
        ClaimState.UNKNOWN


def test_stale_contradiction_cannot_refute():
    """The law is symmetric: a stale PROOF-contradiction must not
    refute an established claim either (stale evidence is context,
    whichever side it was on)."""
    fab = Fabric()
    c = fab.declare("MAPS_TO", EntityRef.parse("region:R1"),
                    EntityRef.parse("region:R2"))
    fresh_proof = _scoped("e1", fp="tree:def=fp9")
    stale_contra = _scoped("e2", polarity=POLARITY_CONTRADICT)
    fab.observe(fresh_proof, claims=[c])
    fab.observe(stale_contra, claims=[c])
    moved = {"tree:abc": "fp2", "tree:def": "fp9"}
    assert freshness(stale_contra, moved) == STALE
    assert freshness(fresh_proof, moved) == FRESH
    # without the law: proof vs proof -> CONTESTED
    assert fab.claim_state(c) == ClaimState.CONTESTED
    # with the world state: only the FRESH proof counts
    assert fab.claim_state(c, current=moved) == ClaimState.ESTABLISHED


def test_model_proposals_stay_context_under_the_law():
    fab = Fabric()
    c = fab.declare("EVOLVED_TO", EntityRef.parse("symbol:foo"),
                    EntityRef.parse("symbol:bar"))
    model = EvidenceRecord(
        id="m1", producer="model", assertion="reads like a migration",
        polarity=POLARITY_SUPPORT,
        evidence_class=CLASS_MODEL_PROPOSAL,
        subjects=(EntityRef.parse("symbol:foo"),))
    fab.observe(model, claims=[c])
    assert fab.claim_state(
        c, current={"tree:abc": "fp1"}) == ClaimState.UNKNOWN


def test_toolchain_join_matches_the_seed_method(monkeypatch):
    """The REAL cross-implementation pin for seed 5 (the review
    promoted the hand-written expectation): drive the orchestrator's
    actual _toolchain_fingerprint with faked probes — including a
    whitespace-padded stdout, so the strip semantics are exercised —
    and require byte-equality with the canonical join."""
    import subprocess
    from types import SimpleNamespace

    from capybase.orchestrator import Orchestrator

    fake = {
        ("cargo", "rustc", "--version"):
            "cargo 1.74.0 (asd 1234)\nrelease 1.74",
        ("gcc", "-dumpfullversion"): "  12.3.0  \n",
        ("python3", "--version"): "Python 3.11.2\n",
    }
    real_run = subprocess.run

    def _fake_run(cmd, **_kw):
        out = fake.get(tuple(cmd))
        if out is None:
            return SimpleNamespace(returncode=1, stdout="", stderr="")
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    seed_fp = Orchestrator._toolchain_fingerprint(SimpleNamespace())
    first_lines = [fake[tuple(p)].strip().splitlines()[0]
                   for p in (("cargo", "rustc", "--version"),
                             ("gcc", "-dumpfullversion"),
                             ("python3", "--version"))]
    assert seed_fp == toolchain_join(first_lines)
    assert seed_fp == ("cargo 1.74.0 (asd 1234) | 12.3.0 "
                       "| Python 3.11.2")
    # a failed probe contributes NOTHING (the seed skips, the
    # canonical drops blanks — equivalence preserved)
    monkeypatch.setattr(subprocess, "run",
                        lambda cmd, **_kw: SimpleNamespace(
                            returncode=1, stdout="", stderr=""))
    stub = SimpleNamespace()
    assert Orchestrator._toolchain_fingerprint(stub) == ""
    assert toolchain_join([]) == ""


def test_the_composite_form_errs_conservative():
    """A single-scope record whose source_fingerprint was set by an
    uninformed producer habit: the inferred check can only STALE or
    UNVERIFY (authority withheld — the safe direction); it can never
    grant FRESHNESS the record did not declare, because FRESH
    requires the current value to EQUAL the declared one."""
    ref = EntityRef.parse("tree:abc")
    sloppy = EvidenceRecord(
        id="e1", producer="p", assertion="a",
        polarity=POLARITY_SUPPORT, evidence_class=CLASS_PROOF,
        subjects=(ref,), scope=(ref,),
        source_fingerprint="a-toolchain-fp-not-a-tree-fp")
    # the honest current tree fingerprint differs -> STALE (authority
    # withheld, visibly)
    assert freshness(sloppy, {"tree:abc": "real-tree-fp"}) == STALE
    # the current state does not know the entry -> UNVERIFIED
    assert freshness(sloppy, {}) == UNVERIFIED
    fab = Fabric()
    c = fab.declare("MAPS_TO", EntityRef.parse("region:R1"),
                    EntityRef.parse("region:R2"))
    fab.observe(sloppy, claims=[c])
    assert fab.claim_state(c, current={"tree:abc": "real-tree-fp"}) \
        == ClaimState.UNKNOWN


def test_rr19_05_env_boundary_shift_never_shares_a_cache_key():
    """RR19-05 (fails pre-fix): the env rode as 'k=v' parts — a
    shifted boundary collided ({'CFLAGS': '-DOPT=1'} and
    {'CFLAGS=-DOPT': '1'} both appended 'CFLAGS=-DOPT=1') and
    differing environments shared a baseline cache key (probe
    pre-fix: equal digests), P24's 'a different relevant env MUST
    miss' broken. Key and value are separate NUL-framed parts now."""
    from capybase.causal_validation import (
        baseline_cache_key as cv_key,
    )
    from capybase.fingerprints import baseline_cache_key as fp_key
    a = fp_key("t", "v", "c", None, {"CFLAGS": "-DOPT=1"})
    b = fp_key("t", "v", "c", None, {"CFLAGS=-DOPT": "1"})
    assert a != b
    # different env still misses; identical env still hits
    assert fp_key("t", "v", "c", None, {"A": "1"}) != \
        fp_key("t", "v", "c", None, {"A": "2"})
    assert fp_key("t", "v", "c", None, {"A": "1"}) == \
        fp_key("t", "v", "c", None, {"A": "1"})
    # values containing '=' and NUL-adjacent shapes stay distinct
    assert fp_key("t", "v", "c", None, {"O": "--x=1"}) != \
        fp_key("t", "v", "c", None, {"O": "--x=2"})
    # the two implementations stay byte-identical (P24's pin law)
    assert cv_key("t", "v", "c", "tc", {"K": "V"}) == \
        fp_key("t", "v", "c", "tc", {"K": "V"})


def test_rr23_36_the_framing_is_injective():
    """RR23-36 (fails pre-fix): candidate_fingerprint joined
    path\\0content pairs with the SAME \\0 it used between files —
    file boundaries collapsed and DISTINCT trees collided (probe
    pre-fix, the report's exact pair: {'a': 'b\\x00c\\x00d'} and
    {'a': 'b', 'c': 'd'} both hashed cf92326f85f50aa8 in BOTH
    implementations), so the repair loop's novelty guard discarded
    a distinct candidate as a repeat. The framing is now
    length-prefixed (len(path):path:len(content):content) —
    self-delimiting, injective under colons, digits, embedded
    NULs, and empty strings. The two implementations stay
    byte-identical (the parity pin above)."""
    # the victim: the report's exact collision
    assert candidate_fingerprint({"a": "b\x00c\x00d"}) != \
        candidate_fingerprint({"a": "b", "c": "d"})
    # framing edges: colons/digits in paths and contents, embedded
    # NULs, empty strings — every pair distinct
    states = [
        {"1:2": "3"}, {"1": "2:3"}, {"1": "23"},
        {"a": "", "c": "d"}, {"a": "\x00c"},
        {"a": "", "b": ""}, {"a": "\x00b", "": ""},
        {"a": "b"}, {"a": "b\x00"},
    ]
    fps = [candidate_fingerprint(s) for s in states]
    assert len(set(fps)) == len(fps)
    # the semantics survive: order-insensitive, content-sensitive
    t = {"b.py": "x = 1\n", "a.py": "y = 2\n"}
    assert candidate_fingerprint(t) == candidate_fingerprint(
        dict(reversed(list(t.items()))))
    assert candidate_fingerprint(t) != candidate_fingerprint(
        dict(t, **{"a.py": "y = 3\n"}))
