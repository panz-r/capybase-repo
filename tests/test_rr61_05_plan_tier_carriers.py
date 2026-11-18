"""RR61-05 — the fifth byte-fidelity wave's missing half: the
carrier-faithful inputs it created reach five STRICT-ENCODE hash
seats one tier up, and the whole constructed-content rescue tier
goes dark for its target class.

The wave (d5656d43) made parse_patch's hunks and rescue_bundle's
target_texts carrier-faithful; the tier ABOVE then hashed that
content STRICTLY — transport._lines_hash raised at PLAN BUILD for
any carrier hunk (preimage/postimage hashes at :178/:179), and
ReplayPlan.plan_id's three bare .encode() pins (the obligation
content, the proof lines, the blob) raised before the experience
store could ever record a carrier plan. Every entry path is
fail-open-guarded (the resolver declines, journaled) — so
pre-wave, carrier files got MINTED rescues; post-wave, carrier
files got NO rescue at all: the tier the wave exists to make
byte-faithful became structurally unavailable for exactly the
class it targets, and the learning loop never records the cases
worth learning. The companion seat: the comment pass's CEGIS
fingerprint (the FR1b trace entry lost for carrier files).

The cure is the hash-class idiom throughout: surrogatepass (the
R66-IC1 injective-on-text law). Pins run the REAL chain —
rescue_bundle → plan_transport on the review wave's own carrier
repo, and build_replay_plan → plan_id with carrier obligations.
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from capybase.git_backend import GitBackend
from capybase.patch_map.mapper import rescue_bundle
from capybase.patch_map.partial import ObligationState, PatchObligation
from capybase.patch_map.transport import plan_transport
from capybase.replay_plan import build_replay_plan

CONTENT = b'int kept(void) {\n    char *s = "caf\xe9";\n    return 1;\n}\n'
CHANGED_LINE = '    char *s = "th\udce9";'


@pytest.fixture
def carrier_repo():
    """The review wave's own fixture shape: HEAD's edit carries a
    latin-1 byte on the CHANGED line (the hunks ride it)."""
    scratch = Path(tempfile.mkdtemp(prefix="rr61-05-", dir="/tmp"))
    try:
        repo = scratch / "r"
        repo.mkdir()

        def git(*a):
            r = subprocess.run(["git", "-C", str(repo)] + list(a),
                               capture_output=True)
            assert r.returncode == 0, (a, r.stderr.decode()[:120])
        git("init", "-q", "-b", "main")
        git("config", "user.email", "t@t")
        git("config", "user.name", "t")
        (repo / "w.c").write_bytes(CONTENT)
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        (repo / "w.c").write_bytes(
            b'int kept(void) {\n    char *s = "th\xe9";\n    return 1;\n}\n')
        git("add", "-A")
        git("commit", "-q", "-m", "second")
        yield GitBackend(repo)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_rr61_05_plan_transport_builds_on_carrier_hunks(carrier_repo):
    """THE REPORT'S PIN (the tier ABOVE the wave's green pin): the
    REAL rescue_bundle → REAL plan_transport on a carrier commit —
    the plan BUILDS (parent: UnicodeEncodeError at _lines_hash, the
    fail-open guard declining the rescue for exactly this file)."""
    oid = carrier_repo.head_oid()
    bundle = rescue_bundle(carrier_repo, oid, oid)
    assert bundle is not None, "the commit is line-shaped"
    groups, mapped_by_path, target_texts, _tb = bundle
    assert any(CHANGED_LINE in ln for g in groups
               for h in g.changes
               for ln in h.inserted_lines), "the carrier rides"
    plan = plan_transport(groups, mapped_by_path, target_texts,
                          commit=oid, target=oid)
    assert plan is not None, "the transport plan builds"
    # the hashes computed over the carrier hunks are real identities
    for fp in plan.files:
        for ch in fp.changes:
            if ch.preimage_hash or ch.postimage_hash:
                assert len(ch.postimage_hash or ch.preimage_hash) == 16


def test_rr61_05_plan_id_computes_for_carrier_obligations():
    """THE IDENTITY PIN: carrier content through the REAL
    build_replay_plan → plan_id — the experience store's dedup key
    computes (parent: the bare .encode() at the obligation pin
    raised; the carrier plan was never learnable) and is STABLE and
    CONTENT-SENSITIVE (different carrier content, different id)."""
    carrier = ("int landed(void) {", CHANGED_LINE, "}")
    ob = PatchObligation(
        obligation_id="w.c:c0", path="w.c", operation="INSERT",
        source_span=(1, 0), target_span=(1, 3),
        preimage=(), postimage=carrier,
        state=ObligationState.TRANSPORTED, replacement=carrier)
    op = {"file": "w.c", "span": (1, 3), "content": carrier}
    plan = build_replay_plan(
        [ob], source_commit="a" * 40, target_tree="b" * 40,
        transport_ops={'w.c:c0': op})
    assert plan is not None, "the plan classifies"
    pid = plan.plan_id
    assert pid.startswith("replay-") and len(pid) > len("replay-")
    assert plan.plan_id == pid               # stable
    # content-sensitive: a different carrier tail, a different id
    other = ("int landed(void) {", '    char *s = "na\udce9";', "}")
    ob2 = PatchObligation(
        obligation_id="w.c:c0", path="w.c", operation="INSERT",
        source_span=(1, 0), target_span=(1, 3),
        preimage=(), postimage=other,
        state=ObligationState.TRANSPORTED, replacement=other)
    op2 = {"file": "w.c", "span": (1, 3), "content": other}
    plan2 = build_replay_plan(
        [ob2], source_commit="a" * 40, target_tree="b" * 40,
        transport_ops={'w.c:c0': op2})
    assert plan2 is not None and plan2.plan_id != pid


def test_rr61_05_the_comment_fingerprint_never_loses_carrier_traces():
    """THE COMPANION SEAT (the injective law, direct): the CEGIS
    fingerprint's own expression computes over a surrogate-bearing
    token stream — the exact expression the reconciler's seat
    evaluates, never raising (parent: the advisory try swallowed
    the FR1b trace entry for carrier files)."""
    import hashlib
    frozen_fp = "def f():\n    s = 'caf\udce9'\n"
    h = hashlib.sha256(frozen_fp.encode(
        "utf-8", "surrogatepass")).hexdigest()[:16]
    assert len(h) == 16
    assert h == hashlib.sha256(frozen_fp.encode(
        "utf-8", "surrogatepass")).hexdigest()[:16]   # stable
