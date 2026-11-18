"""RR58-22's fixable seats — the forensic artifact's carrier law and
the surrogatepass hash law the two tautologically-pinned seats rely
on (reverting either hashed seat passed the gate; these pins hold
the law at its observable seats).

journal.py's store_gate_buffer: a surrogate-carrying buffer raised
UnicodeEncodeError at the forensic hash — the gate-buffer artifact
lost on exactly the crash it exists to capture. The hash rides
R66-IC1's surrogatepass (injective on text); the artifact write
rides write_artifact's surrogateescape bytes path (exact
round-trip). The verification/orchestrator hash seats share the
same law: a carrier hashes deterministically and NEVER collides
with its mojibake twin.
"""
import hashlib
from types import SimpleNamespace as NS

from capybase.journal import Journal


def _journal(tmp_path):
    j = Journal.__new__(Journal)
    j.paths = NS(snapshots=tmp_path)
    return j


def test_rr58_22_gate_buffer_survives_a_carrier(tmp_path):
    """A surrogate-carrying buffer stores: the hash computes (no
    UnicodeEncodeError), the artifact lands, and the bytes
    round-trip exactly through the surrogateescape domain."""
    j = _journal(tmp_path)
    carrier = b"caf\xe9 (\xff) tail\n".decode("utf-8", "surrogateescape")
    key, art = j.store_gate_buffer("p.c", 0, carrier)
    assert len(key) == 16
    assert art.exists()
    assert art.read_bytes().decode(
        "utf-8", "surrogateescape") == carrier


def test_rr58_22_surrogatepass_hash_law_deterministic_and_injective():
    """The hash law both tautological seats rely on: a carrier hashes
    deterministically, never raises, and is DISTINCT from its
    U+FFFD-mojibake twin (injective on text — cache identity exact)."""
    carrier = b"x=\xff;\n".decode("utf-8", "surrogateescape")
    mojibake = b"x=\xff;\n".decode("utf-8", "replace")
    h1 = hashlib.sha256(
        carrier.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    h2 = hashlib.sha256(
        carrier.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    h3 = hashlib.sha256(
        mojibake.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    assert h1 == h2          # deterministic
    assert h1 != h3          # never the mojibake twin
