"""RR58-08 + RR58-09 + RR58-02 — the byte-fidelity straggler trio
(RF-978's law: a fix that changes a text's encoding domain must sweep
the downstream carriers its bytes reach; the roster re-run found the
FRONT DOOR and the stall seam still on replace-decode, and the
writers crashing on the carriers RR57-29 minted).

RR58-08: the extraction FRONT DOOR decodes surrogateescape — a
latin-1-printable file passes looks_like_text and previously minted
U+FFFD into every unit's sides before any merge (RF-965's strongest
straggler).

RR58-09: the stall seam's ref fallback (and the multi-frame blobs /
snapshots / repair buffer, same class) — RR57-29's exact
replace+normalize disease, shipping whole-file.

RR58-02: the two worktree writers take surrogateescape carriers —
RR57-29's carriers reached `buffer.encode("utf-8")` and raised
UnicodeEncodeError mid-resolve (the R66-IC1 case-killing posture);
the RR57-90 idiom round-trips exactly.
"""
from pathlib import Path

from capybase.git_backend import GitBackend
from capybase.conflict_extractor import ConflictExtractor


LATIN1 = "int x;  // caf\xe9 na\xefve\r\nint y;\r\n".encode("latin-1")


def _conflicted_repo(repo: Path) -> None:
    import subprocess

    def git(*a, check=True):
        return subprocess.run(["git", "-C", str(repo)] + list(a),
                              check=check, capture_output=True)
    git("init", "-q", "-b", "main")
    (repo / "f.c").write_bytes(b"int x;\r\n")
    git("add", "-A"); git("commit", "-qm", "base")
    git("checkout", "-q", "-b", "replayed")
    (repo / "f.c").write_bytes(LATIN1)
    git("add", "-A"); git("commit", "-qm", "rep")
    git("checkout", "-q", "main")
    (repo / "f.c").write_bytes(b"int x;\r\nint z;\r\n")
    git("add", "-A"); git("commit", "-qm", "cur")
    # a REBASE conflict (the stall seam's own posture: REBASE_HEAD
    # exists mid-rebase; a plain merge has none)
    git("checkout", "-q", "replayed")
    git("rebase", "main", check=False)      # the conflict is the point


def test_rr58_08_front_door_carries_surrogates_not_mojibake(repo):
    """A latin-1 side through the real extractor on a real conflict:
    the unit's side text carries the exact bytes as surrogates — NO
    U+FFFD minted before any merge, CRLF preserved."""
    _conflicted_repo(repo)
    ex = ConflictExtractor(GitBackend(repo))
    units = ex.extract_file_units("f.c", step_index=1, session_id="s1")
    assert units
    joined = "\n".join(
        (u.current.text or "") + "\n" + (u.replayed.text or "")
        for u in units)
    assert "\ufffd" not in joined          # the mint is gone
    assert "\udce9" in joined              # the latin-1 payload rides (surrogates)
    assert "\udcef" in joined


def test_rr58_09_stall_refs_no_replace_no_normalize(repo):
    """The ref fallback at the pre-continue seam: latin-1 blobs come
    back as surrogate carriers with the CRLF PRESERVED (the old seat
    replace-decoded and normalized)."""
    _conflicted_repo(repo)
    from capybase.orchestrator import Orchestrator
    import capybase.orchestrator as orch_mod
    o = Orchestrator.__new__(Orchestrator)
    o.git = GitBackend(repo)
    orig = orch_mod._true_stage_sides
    orch_mod._true_stage_sides = lambda git, path: None
    try:
        sides = o._stall_stage_sides("f.c")
    finally:
        orch_mod._true_stage_sides = orig
    assert sides is not None
    assert "\ufffd" not in sides["current"]
    assert "\r\n" in sides["current"]       # no CRLF rewrite


def test_rr58_02_writers_take_carriers_without_raising(repo):
    """A surrogate-carrying buffer through BOTH real writers on a real
    repo: no UnicodeEncodeError, and the bytes on disk round-trip
    exactly (the RR57-90 idiom)."""
    _conflicted_repo(repo)
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    cfg = Config()
    cfg.model.model = "fake"
    carrier = LATIN1.decode("utf-8", "surrogateescape")
    for use_stage in (False, True):
        o = Orchestrator(
            cfg, repo=str(repo),
            resolution_engine=ResolutionEngine(cfg.model),
            out=lambda *_a, **_k: None)
        from types import SimpleNamespace as NS
        meth = ("_write_and_stage" if use_stage
                else "_write_worktree_only")
        if use_stage:
            getattr(o, meth)("f.c", carrier,
                             NS(step_index=1), accepted=None)
        else:
            getattr(o, meth)("f.c", carrier, accepted=None)
        assert (repo / "f.c").read_bytes() == LATIN1, meth
