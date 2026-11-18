"""RR60-03 — journal.py's RR58-22 residue: the artifact WRITE was
cured (str data encodes surrogateescape, because the RR57-29
carriers reach the forensic artifacts), but two sibling READERS/
hashest stayed strict:

1. `_store_round_artifact`'s dedupe reads (S28-184 — the second
   store to a (unit, attempt) slot must compare against the first):
   the first store WROTE a carrier through the cured path, so the
   bytes on disk are invalid as UTF-8; the second store's
   `read_text(encoding="utf-8")` raised UnicodeDecodeError — a
   ValueError, NOT the OSError the guard names — so the `.rN`
   degrade never ran and the raise escaped store_prompt/
   store_response into the unguarded resolve loop (a routine
   write-failure retry on any carrier-bearing unit raised through
   the whole path).

2. `store_comment_artifact`'s content-address hash strict-encoded
   BEFORE the cured write: a carrier-bearing frozen_code /
   candidate_before/after artifact raised UnicodeEncodeError inside
   the advisory guard — the flight-recorder artifact silently lost
   on exactly the crash it exists to capture.

Both pins run the REAL producers (RF-977): the real Journal on a
real SessionPaths tree, the real store_prompt round-dedupe, the
real store_comment_artifact.
"""
from pathlib import Path

from capybase.journal import Journal
from capybase.session import SessionPaths

CARRIER = 'resolve the unit:\nchar *s = "caf\udcff";\n(END)\n'


def _journal(tmp_path: Path) -> Journal:
    return Journal(SessionPaths("rr60-03", tmp_path))


def test_rr60_03_carrier_round_dedupes_and_lands_rn(tmp_path):
    """THE REPORT'S PIN: a unit whose prompt carries a lone
    surrogate — the FIRST store lands (the cured write), the SECOND
    store with the SAME text dedupes to the base file, and a THIRD
    store with DIFFERENT text lands in `.r1` — no raise anywhere
    (the parent's strict read raised UnicodeDecodeError out of
    store_prompt on the second store)."""
    j = _journal(tmp_path)
    first = j.store_prompt("u:1:0", 0, CARRIER)
    assert first.exists()
    assert first.read_bytes() == CARRIER.encode(
        "utf-8", "surrogateescape")       # the cured write's domain
    # identical text — dedupe returns the SAME path
    again = j.store_prompt("u:1:0", 0, CARRIER)
    assert again == first
    # different text — the `.rN` sibling, by S28-184's own contract
    other = j.store_prompt("u:1:0", 0, CARRIER + "// round 2\n")
    assert other != first
    assert other.name.endswith(".r1.txt")
    assert other.read_bytes() == (
        CARRIER + "// round 2\n").encode("utf-8", "surrogateescape")


def test_rr60_03_carrier_comment_artifact_addresses_and_writes(tmp_path):
    """THE REPORT'S SECOND PIN: a frozen_code artifact carrying a
    lone surrogate — the content hash computes (surrogatepass, the
    R66-IC1 injective law store_gate_buffer carries one method
    over), the artifact lands on disk, and the key is STABLE for
    identical content (content-addressed dedupe holds for the
    carrier class too). The parent's strict seat raised
    UnicodeEncodeError inside the advisory guard and the artifact
    silently never landed."""
    j = _journal(tmp_path)
    frozen = "int kept(void) {\n    char *s = \"na\udcffe\";\n}\n"
    key1, path1 = j.store_comment_artifact("frozen_code", frozen)
    assert path1.exists()
    assert path1.read_bytes() == frozen.encode(
        "utf-8", "surrogateescape")
    key2, path2 = j.store_comment_artifact("frozen_code", frozen)
    assert key2 == key1                     # stable identity
    assert path2 == path1                   # content-addressed dedupe
    # a DIFFERENT carrier text addresses differently (injective)
    key3, _p3 = j.store_comment_artifact("frozen_code", frozen + "\n")
    assert key3 != key1
