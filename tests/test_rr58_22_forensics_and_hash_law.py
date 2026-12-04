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


def test_an_artifact_takes_a_lone_surrogate_outside_the_carrier_class(tmp_path):
    """A broken \\ud83d escape in a model reply comes back from json as a
    lone surrogate that no file byte stands behind. The hash seats took
    it; the write encoded surrogateescape, which has a byte only for the
    carrier class, and raised: the artifact was lost on the very failure
    it exists to record. It is written now, as valid UTF-8, with the
    surrogate in its visible escape."""
    j = _journal(tmp_path)
    j.paths = NS(snapshots=tmp_path / "snapshots",
                 comment_artifacts=tmp_path / "comment_artifacts",
                 prompts=tmp_path / "prompts")
    key, art = j.store_comment_artifact("frozen_code", "bad \ud83d text")
    assert len(key) == 16
    assert art.read_bytes() == b"bad \\ud83d text"
    prompt = j.store_prompt("unit", 0, "reply \ud83d here")
    assert prompt.read_bytes() == b"reply \\ud83d here"


def test_an_artifact_keeps_the_carrier_bytes_round_trip(tmp_path):
    """The escape is the exception's fallback only: a carrier, a byte of
    a real file, is still written as that byte."""
    j = _journal(tmp_path)
    carrier = b"caf\xe9 tail\n".decode("utf-8", "surrogateescape")
    art = j.write_artifact(tmp_path, "c.txt", carrier)
    assert art.read_bytes() == b"caf\xe9 tail\n"
