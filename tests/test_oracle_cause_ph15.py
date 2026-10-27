"""FU-PH15-2: the oracle probe's False is GU evidence only when the
failure is CONTENT-caused.

sqlite-0117 (TRIAL-PH15): our runner build failed on real merge-defect
errors (the dropped both-sides lines) while the oracle's targeted
failure was the tree's own era class — the pristine REPLAYED side fails
the same targeted build the same way. The outcome-level False equated
the two and the 0.95 GU door reclassified a genuine content rejection
as a sandbox artifact. The probe now rebuilds both pristine sides
through the same targeted command: a side-shared failure reads None
(undecidable) and the GU doors close.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "live_eval_ph15_cause",
        Path(__file__).resolve().parent.parent / "scripts" / "live_eval_realworld.py",
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_ph15_cause"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_ERA_ERR_A = "src/vdbe.c:101:5: error: 'sqlite3' has no member named 'xPreUpdateCallback'"
_ERA_ERR_B = "src/vdbe.c:202:9: error: implicit declaration of function 'sqlite3VdbePreUpdateHook'"


def _case(cid="sqlite-history-9117"):
    return SimpleNamespace(
        id=cid, language="c", dataset="sqlite-history",
        path="src/vdbe.c",
        current="int current_side;\n",
        replayed="int replayed_side;\n",
        expected_resolved="int oracle_text;\n",
    )


def _fake_c_builds(mod, diag_by_text):
    """The targeted build's stand-in: a text present in ``diag_by_text``
    FAILS with its recorded diag lines (exactly what _c_builds leaves in
    _LAST_C_BUILD_DIAG); every other text passes and contributes no
    stale diag."""
    def fake(repo, case, timeout_s=None):
        text = (repo / case.path).read_text(encoding="utf-8")
        if text in diag_by_text:
            mod._LAST_C_BUILD_DIAG[case.id] = diag_by_text[text]
            return False
        mod._LAST_C_BUILD_DIAG.pop(case.id, None)
        return True
    return fake


def _materialized(tmp_path: Path, case) -> Path:
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    target = tmp_path / "src" / "vdbe.c"
    target.write_text(case.current, encoding="utf-8")  # conflicted content
    return target


def test_side_shared_oracle_failure_reads_none(tmp_path, monkeypatch):
    mod = _load_module()
    case = _case()
    target = _materialized(tmp_path, case)
    monkeypatch.setattr(mod, "_c_builds", _fake_c_builds(mod, {
        case.expected_resolved: f"{_ERA_ERR_A}\n{_ERA_ERR_B}\n",
        # the replayed side reproduces BOTH era errors — at DIFFERENT
        # line numbers; the comparison must normalize locations away
        case.replayed:
            "src/vdbe.c:301:5: error: 'sqlite3' has no member named 'xPreUpdateCallback'\n"
            "src/vdbe.c:402:9: error: implicit declaration of function 'sqlite3VdbePreUpdateHook'\n",
    }))
    out = mod._oracle_builds(tmp_path, case, None)
    assert out is None, (
        "an oracle failure whose every error a pristine side reproduces "
        "measured the tree, not the resolution — undecidable, and the GU "
        "doors close")
    assert mod._ORACLE_PROBE_CAUSE.get(case.id) == "side_shared"
    # the probe never leaves probe text staged: exact restoration
    assert target.read_text() == case.current


def test_oracle_specific_failure_keeps_false(tmp_path, monkeypatch):
    mod = _load_module()
    case = _case("sqlite-history-9118")
    _materialized(tmp_path, case)
    # only the oracle text fails — with an error the clean sides never
    # produce: a genuine content rejection
    monkeypatch.setattr(mod, "_c_builds", _fake_c_builds(mod, {
        case.expected_resolved:
            f"{_ERA_ERR_A}\nsrc/vdbe.c:9:9: error: 'iMeta' undeclared\n",
    }))
    assert mod._oracle_builds(tmp_path, case, None) is False
    assert case.id not in mod._ORACLE_PROBE_CAUSE


def test_partly_shared_oracle_failure_keeps_false(tmp_path, monkeypatch):
    """Sharing must be TOTAL: an oracle that shares the era error but
    adds one error of its own is still rejectable content."""
    mod = _load_module()
    case = _case("sqlite-history-9121")
    _materialized(tmp_path, case)
    monkeypatch.setattr(mod, "_c_builds", _fake_c_builds(mod, {
        case.expected_resolved:
            f"{_ERA_ERR_A}\nsrc/vdbe.c:9:9: error: 'iGen' undeclared\n",
        case.replayed: f"{_ERA_ERR_A}\n",
    }))
    assert mod._oracle_builds(tmp_path, case, None) is False
    assert case.id not in mod._ORACLE_PROBE_CAUSE


def test_no_diag_keeps_false(tmp_path):
    mod = _load_module()
    case = _case("sqlite-history-9119")
    target = _materialized(tmp_path, case)
    out = mod._oracle_probe_cause(tmp_path, case, target, "", None)
    assert out is False, "nothing recorded — conservative: today's verdict"


def test_broken_side_leg_keeps_false(tmp_path, monkeypatch):
    mod = _load_module()
    case = _case("sqlite-history-9120")

    def boom(repo, case_, timeout_s=None):
        raise RuntimeError("side leg could not run")

    monkeypatch.setattr(mod, "_c_builds", boom)
    target = _materialized(tmp_path, case)
    out = mod._oracle_probe_cause(
        tmp_path, case, target, f"{_ERA_ERR_A}\n", None)
    assert out is False
    assert case.id not in mod._ORACLE_PROBE_CAUSE


def test_verdict_chain_side_shared_closes_the_gu_door():
    """The sqlite-0117 rerun shape: a completed session, marker-free,
    compiles=False on real content errors, sim 0.9996 — with the probe
    undecidable (None) the 0.95 GU door no longer fires and the row
    reads the honest content verdict."""
    mod = _load_module()
    r = SimpleNamespace(
        escalated=False, marker_free=True, compiles=False,
        matches_oracle=0.9996, toolchain_dead=False, oracle_builds=None,
        oracle_check_inapplicable=False,
    )
    assert mod._verdict_chain(r) == "ORACLE_DIVERGENT"
    # the control: with the outcome-level False the door opened (GU)
    r2 = SimpleNamespace(
        escalated=False, marker_free=True, compiles=False,
        matches_oracle=0.9996, toolchain_dead=False, oracle_builds=False,
        oracle_check_inapplicable=False,
    )
    assert mod._verdict_chain(r2) == "GATE_UNAVAILABLE"
