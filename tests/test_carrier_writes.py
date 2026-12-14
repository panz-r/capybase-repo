"""Carrier-bearing writes preserve non-UTF-8 bytes instead of truncating.

Files decoded with surrogateescape carry non-UTF-8 bytes as lone
surrogates (U+DC80..U+DCFF). Strict Path.write_text(..., encoding="utf-8")
truncates the target to zero bytes before raising UnicodeEncodeError.
These tests pin the worktree and artifact writers across verification,
resolution_engine, and orchestrator so carrier bytes round-trip cleanly.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine
from capybase.verification import temp_worktree_file

RAW_BYTES = b'/* caf\xff */\nint main(void) { return 0; }\n'
CARRIER_TEXT = RAW_BYTES.decode("utf-8", "surrogateescape")
EDITED_BYTES = b'/* caf\xff */\nint main(void) { return 1; }\n'
EDITED_TEXT = EDITED_BYTES.decode("utf-8", "surrogateescape")


def test_temp_worktree_file_round_trips_carrier_bytes(tmp_path):
    target = tmp_path / "a.c"
    target.write_bytes(RAW_BYTES)

    with temp_worktree_file(str(tmp_path), "a.c", EDITED_TEXT) as p:
        assert p == target
        assert p.read_bytes() == EDITED_BYTES

    assert target.read_bytes() == RAW_BYTES


def test_resolution_engine_log_prompt_writes_carrier_bytes(tmp_path):
    import itertools

    eng = ResolutionEngine.__new__(ResolutionEngine)
    eng._log_prompts_dir = tmp_path
    eng._prompt_log_seq = itertools.count(1)
    unit = NS(unit_id="u:1", path="src/a.c", language="c")

    eng._log_prompt(f"fix:\n{CARRIER_TEXT}", unit=unit, prompt_version="v1")

    files = list(tmp_path.glob("*.md"))
    assert len(files) == 1
    assert RAW_BYTES in files[0].read_bytes()


def test_dump_conflict_bundles_preserves_carrier_bytes_and_all_units(tmp_path):
    orch = Orchestrator.__new__(Orchestrator)
    orch.paths = NS(final=tmp_path / "final")

    u1 = NS(
        unit_id="u:1",
        path="a.c",
        language="c",
        base=NS(text=CARRIER_TEXT),
        current=NS(text=CARRIER_TEXT),
        replayed=NS(text=EDITED_TEXT),
        refined_sides=(CARRIER_TEXT, CARRIER_TEXT, EDITED_TEXT),
        marker_span=(1, 2),
        structural_metadata={},
    )
    u2 = NS(
        unit_id="u:2",
        path="b.c",
        language="c",
        base=NS(text="clean\n"),
        current=NS(text="clean\n"),
        replayed=NS(text="clean2\n"),
        refined_sides=None,
        marker_span=None,
        structural_metadata={},
    )
    o1 = NS(
        unit=u1,
        accepted=NS(resolved_text=EDITED_TEXT, provenance="model"),
        attempts=[],
        reason="",
    )
    o2 = NS(
        unit=u2,
        accepted=None,
        attempts=[NS(resolved_text="clean2\n")],
        reason="escalated",
    )
    orch._dump_conflict_bundles(NS(outcomes=[o1, o2]))

    d1 = tmp_path / "final" / "debug" / "u_1"
    d2 = tmp_path / "final" / "debug" / "u_2"
    assert (d1 / "base.txt").read_bytes() == RAW_BYTES
    assert (d1 / "candidate.txt").read_bytes() == EDITED_BYTES
    assert (d1 / "refined_replayed.txt").read_bytes() == EDITED_BYTES
    assert (d2 / "last_attempt.txt").read_bytes() == b"clean2\n"


def test_context_fault_round_restores_carrier_bytes_on_failed_regate(tmp_path):
    """When re-gating fails on a carrier-bearing file, the restore must
    write back the exact pre-round bytes (not truncate to 0 bytes and
    raise UnicodeEncodeError)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "a.c"
    target.write_bytes(RAW_BYTES)

    events = []
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = NS(repo=repo, stage_paths=lambda paths: None,
                  write_worktree_file=lambda path, data:
                  (repo / path).write_bytes(data))
    orch.step = 1
    orch.journal = NS(emit=lambda *a, **kw: events.append((a, kw)))
    orch._micro_patched_paths = []
    orch._last_context_owned_skip = (1, "a.c")
    orch._last_attributed_merge_errors = ["a.c:2: error: fail"]
    orch._last_gate_cmd = "make"
    orch.config = NS(
        model=NS(model="m", provider="p", max_tokens=2048),
        policy=NS(),
    )
    orch.resolution_engine = NS(
        config=NS(max_tokens=2048),
        raw_complete=lambda *a, **kw: NS(
            text=(
                '{"edits": [{"search": "return 0;", '
                '"replace": "return 1;"}]}'
            ),
        ),
    )
    orch._write_worktree_only = (
        lambda p, buf, accepted=None: (repo / p).write_bytes(
            buf.encode("utf-8", "surrogateescape")
        )
    )
    orch._micro_re_gate = lambda result: False

    ok = orch._try_context_fault_round(NS(outcomes=[]))
    assert ok is False
    assert target.read_bytes() == RAW_BYTES
    assert "a.c" not in orch._micro_patched_paths
    assert any(
        ev[0][1].get("outcome") == "regate_failed" for ev in events
    ), events
