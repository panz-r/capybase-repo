"""Tests for carrier-safe encoding and hashing across pipeline modules."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace as NS

from capybase.carrier import carrier_bytes, carrier_key
from capybase import (
    causal_validation,
    deterministic_model,
    fingerprints,
    mechanism_attempt,
    repair_loop,
)
from capybase.adapters.abstract_parser import unit_body_fingerprint
from capybase.adapters.string_lexer import _line_col_to_byte
from capybase.memory.shape import conflict_shape_hash
from capybase.orchestrator import Orchestrator
from capybase.semantic_assurance import _input_fingerprint

CARRIER_A = 'char *s = "caf\udcff";\n'
CARRIER_B = 'char *s = "caf\udcfe";\n'


def test_carrier_helpers_exact_on_clean_and_injective_on_surrogates():
    clean = "int café = 42;\n"
    assert carrier_bytes(clean) == clean.encode("utf-8")
    assert carrier_key(clean) == clean.encode("utf-8")

    raw = b'char *s = "caf\xff";\n'
    assert carrier_bytes(raw.decode("utf-8", "surrogateescape")) == raw
    assert carrier_key(CARRIER_A) != carrier_key(CARRIER_B)
    # Also accepts non-surrogateescape surrogates (e.g. U+D800)
    assert carrier_key("x\ud800y") != carrier_key("x\ud801y")


def test_fingerprint_and_hash_helpers_accept_lone_surrogates():
    assert fingerprints.diagnostic_ref_id(("cc", "E1", CARRIER_A)) != (
        fingerprints.diagnostic_ref_id(("cc", "E1", CARRIER_B))
    )
    assert fingerprints.command_fingerprint("cc", f"cc {CARRIER_A}") == (
        causal_validation.command_fingerprint("cc", f"cc {CARRIER_A}")
    )
    assert fingerprints.baseline_cache_key("t1", "cc", CARRIER_A, "gcc") == (
        causal_validation.baseline_cache_key("t1", "cc", CARRIER_A, "gcc")
    )
    assert fingerprints.candidate_fingerprint({"a.c": CARRIER_A}) == (
        repair_loop.candidate_fingerprint({"a.c": CARRIER_A})
    )
    assert deterministic_model.text_hash(CARRIER_A) != (
        deterministic_model.text_hash(CARRIER_B)
    )
    assert mechanism_attempt.digest_of_strings([CARRIER_A]) != (
        mechanism_attempt.digest_of_strings([CARRIER_B])
    )
    assert _input_fingerprint(["cc", CARRIER_A], "src") != (
        _input_fingerprint(["cc", CARRIER_B], "src")
    )
    assert conflict_shape_hash(
        base=CARRIER_A, current=CARRIER_B, replayed=CARRIER_A
    )
    assert unit_body_fingerprint(
        f"def f():\n    x = '{CARRIER_A.strip()}'\n", lang="python"
    )
    assert _line_col_to_byte(CARRIER_A, 0, 5) >= 0


def test_gate_pass_cache_lookup_skips_just_failed_carrier_buffer():
    """The lookup hash must encode with surrogateescape to match the stash;
    otherwise a carrier-bearing failed buffer gets _cur_sha=None and is
    re-validated instead of skipped."""
    orch = Orchestrator.__new__(Orchestrator)
    orch.step = 1
    orch.journal = NS(emit=lambda *a, **kw: None)
    orch._gate_pass_cache = {}
    orch._gate_pass_stash("a.c", CARRIER_A)

    # Confirm the stash key matches carrier_bytes
    expected_sha = hashlib.sha1(carrier_bytes(CARRIER_A)).hexdigest()[:16]
    assert orch._gate_pass_cache["a.c"] == [(expected_sha, CARRIER_A)]

    # Looking up with the SAME failed buffer must skip it (never call verify_file)
    verify_calls = []
    orch.verifier = NS(
        verify_file=lambda *a, **kw: (verify_calls.append(1), NS(passed=True))[1]
    )
    unit = NS(unit_id="u:1", path="a.c")
    hit = orch._gate_pass_cache_lookup("a.c", "c", CARRIER_A, [unit], CARRIER_A)
    assert hit is None
    assert verify_calls == []
