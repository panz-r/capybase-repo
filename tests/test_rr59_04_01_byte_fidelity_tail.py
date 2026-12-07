"""RR59-04 + RR59-01 — the byte-fidelity campaign's tail (Phase A).

RR59-04: Phase 1 (bd498d9c) cured the front door, the stall seats,
and the writers — non-UTF-8 files REACH the ladder as intact
surrogate carriers — but the ladder's own READS still minted:
the micro-CEGIS read-inject-ship path re-encoded the WHOLE file
through U+FFFD for a one-line edit; the cfr/regen refreshes
re-judged the round's repair on minted text; the rollback pair
read the pre-seam tree through the mint and wrote it back strict
under its own "byte-identical" claim (the double defect); the
stall-fork's probe WRITE strict-raised on a carrier side (the
R66-IC1 crash posture, a partial write escaping the restore).

RR59-01: the gate-pass stash's identity hash was the RR58-02
sweep's surviving member — a carrier strict-raised inside the
best-effort guard and the near-oracle silently dropped from the
t44 rescue memory (extracted to `_gate_pass_stash` so the law has
a seat).

Every pin drives the REAL producer (RF-977): the real
_micro_inject_missing_symbols with the real writer, the real
_try_micro_cegis rollback, the real stash helper, the real
_try_stall_frame_fork probe loop.
"""
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.git_backend import GitBackend
from capybase.orchestrator import Orchestrator


DECL = "int missing_helper(int x);"
ERROR = "p.c:9:5: error: implicit declaration of function 'missing_helper'"


def _latin1_file(tmp_path: Path) -> bytes:
    """A C file carrying one raw latin-1 byte (0xE9) in a string."""
    original = (
        b'#include <stdio.h>\n'
        b'int main(void) {\n'
        b'    char *s = "caf\xe9";\n'
        b'    missing_helper();\n'
        b'    return 0;\n'
        b'}\n')
    (tmp_path / "p.c").write_bytes(original)
    return original


def _orch(tmp_path: Path, events: list) -> Orchestrator:
    """A minimal orchestrator around a real GitBackend write seat."""
    o = Orchestrator.__new__(Orchestrator)
    g = GitBackend.__new__(GitBackend)
    g.repo = tmp_path
    o.git = g
    o.journal = NS(emit=lambda name, payload, **kw: events.append(
        (name, payload)))
    o.step = 1
    o._micro_patched_paths = []
    return o


def test_rr59_04_micro_inject_ships_byte_faithful(tmp_path, monkeypatch):
    """THE REPORT'S PIN: a latin-1 file through the real inject — the
    shipped bytes carry the 0xE9 intact (the parent's minted read
    shipped U+FFFD for every non-UTF-8 byte of the whole file)."""
    original = _latin1_file(tmp_path)
    o = _orch(tmp_path, [])
    cur_side = f"/* side */\n{DECL}\nint other(void);\n"
    monkeypatch.setattr(
        o, "_micro_stage_sides",
        lambda path: ({"current": cur_side, "replayed": ""}, ""))
    assert o._micro_inject_missing_symbols(["p.c"], [ERROR]) is True
    shipped = (tmp_path / "p.c").read_bytes()
    assert DECL.encode() in shipped            # the edit landed
    # byte-faithful except the injected line: removing it restores
    # the ORIGINAL bytes exactly (0xE9 survives, no U+FFFD mint)
    stripped = shipped.decode("utf-8", "surrogateescape").replace(
        DECL + "\n", "")
    assert stripped.encode("utf-8", "surrogateescape") == original


def test_rr59_04_rollback_restores_exact_pre_seam_bytes(
        tmp_path, monkeypatch):
    """THE REPORT'S SECOND PIN (the double defect): an un-shipped
    stage edit on a latin-1 file rolls back to the EXACT pre-seam
    bytes — the parent read the snapshot through the mint and wrote
    it back mojibake under the byte-identical claim."""
    original = _latin1_file(tmp_path)
    events: list = []
    o = _orch(tmp_path, events)
    result = NS(units_by_path={"p.c": [NS(unit_id="p:1:0")]})
    # the duplicates stage writes an un-shipped edit, the re-gate fails
    def _edit(_paths, _errors):
        (tmp_path / "p.c").write_bytes(b"broken edit\n")
        return True
    monkeypatch.setattr(o, "_micro_repair_duplicates", _edit)
    monkeypatch.setattr(o, "_micro_re_gate", lambda *a, **k: False)
    monkeypatch.setattr(o, "_micro_inject_missing_symbols",
                        lambda *a: False)
    monkeypatch.setattr(o, "_micro_patch_missing_symbols",
                        lambda *a: False)
    o._last_attributed_merge_errors = [ERROR]
    assert o._try_micro_cegis(result) is False
    assert (tmp_path / "p.c").read_bytes() == original
    assert any(n == "micro_cegis_stage_rollback" for n, _p in events)


def test_rr59_01_carrier_buffer_lands_in_the_stash(tmp_path):
    """RR59-01: a surrogate-carrier buffer that passed the gate LANDS
    in the t44 rescue memory — the parent's strict-encode hash raised
    inside the best-effort guard and the near-oracle silently
    dropped (the rescue memory systematically missing the non-UTF-8
    cases, precisely where the ladder thrashes)."""
    o = _orch(tmp_path, [])
    carrier = 'int main(void) {\n    char *s = "caf\udcff";\n}\n'
    o._gate_pass_stash("p.c", carrier)
    _lst = o._gate_pass_cache["p.c"]
    assert _lst and _lst[0][1] == carrier      # the buffer IS recorded
    # dedup by the surrogate-aware identity: the same carrier again
    o._gate_pass_stash("p.c", carrier)
    assert len(o._gate_pass_cache["p.c"]) == 1


def test_rr59_04_stall_fork_probe_writes_and_restores_carriers(
        tmp_path, monkeypatch):
    """THE SEAT BEYOND THE ROSTER (found while fixing the substrate):
    the fork's probe writes a SIDE's whole file — a carrier side
    strict-raised at the write (the R66-IC1 crash posture) with a
    partial write escaping the restore. The probe's on-disk bytes are
    the side's exact bytes, and the restore returns the pre-seam
    bytes."""
    original = _latin1_file(tmp_path)
    events: list = []
    o = _orch(tmp_path, events)
    o.config = NS(features=NS(stall_frame_decision=True))
    cur_carrier = 'int cur(void) {\n    char *s = "caf\udcff";\n}\n'
    rep_carrier = 'int rep(void) {\n    char *s = "na\udcffe";\n}\n'
    monkeypatch.setattr(o, "_stall_attributed_path",
                        lambda result: "p.c")
    monkeypatch.setattr(o, "_stall_stage_sides",
                        lambda path: {"current": cur_carrier,
                                      "replayed": rep_carrier})
    gated_bytes: list = []
    def _gate(result, *, stage=False):
        gated_bytes.append((tmp_path / "p.c").read_bytes())
        return False
    monkeypatch.setattr(o, "_micro_re_gate", _gate)
    result = NS(units_by_path={"p.c": [NS(unit_id="p:1:0")]})
    assert o._try_stall_frame_fork(result) is False
    # both probes wrote their side's EXACT bytes (round-trip carriers)
    assert b'cur(void)' in gated_bytes[0]
    assert gated_bytes[0] == cur_carrier.encode(
        "utf-8", "surrogateescape")
    assert b'rep(void)' in gated_bytes[1]
    assert gated_bytes[1] == rep_carrier.encode(
        "utf-8", "surrogateescape")
    # and the restore handed back the pre-seam bytes exactly
    assert (tmp_path / "p.c").read_bytes() == original
