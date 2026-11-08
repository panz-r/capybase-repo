"""R32-F1(a) — RR32-07: RR29-83's None contract at the last three
bundle-print sites (the interactive menu, the escalated-and-aborted
summary, the resurrection stop). The menu drive is the real
interactive_resolve print; the faces pin the helper's two forms."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parent.parent


def _menu_orch(final: Path) -> tuple:
    from capybase.orchestrator import Orchestrator, StepResult
    orch = object.__new__(Orchestrator)
    orch.paths = NS(final=final)
    out: list[str] = []
    orch.out = out.append
    orch.journal = NS(emit=lambda *a, **k: None)
    orch.step = 1
    orch.git = NS()
    orch._gather_step = lambda: StepResult(
        step_index=1, escalated=True, reason="x", units_by_path={})
    result = StepResult(
        step_index=1, escalated=True, reason="boom", units_by_path={})
    return orch, result, out


def test_rr32_07_menu_prints_the_bundles_truth(tmp_path):
    """RR32-07 (fails pre-fix): the interactive menu printed the
    bundle PATH unconditionally — on a write failure the menu's own
    premise ("Review the context") pointed at a file that does not
    exist. The menu now states the artifact's truth: the failure
    note when nothing is on disk, the path when it is."""
    import tempfile
    final = Path(tempfile.mkdtemp())  # no review-bundle.md on disk
    orch, result, out = _menu_orch(final)
    res = orch.interactive_resolve(result)
    assert res.escalated                      # the bail path returns
    assert "review bundle NOT written" in out[0]
    assert "review-bundle.md" not in out[0].split("NOT written")[0]
    # the bundle exists → the path prints (the menu's premise
    # holds). MOVED-LAW PIN (RR35-36): the exists-fallback NAMES its
    # premise (an earlier step's write; this step's result not
    # captured) — a step-2 failed write over step-1's bundle no
    # longer prints the path as if current.
    (final / "review-bundle.md").write_text("x", encoding="utf-8")
    out.clear()
    orch.interactive_resolve(result)
    assert f"review bundle exists: {final / 'review-bundle.md'}" \
        in out[0]
    assert "earlier step's write" in out[0]
    assert "NOT written" not in out[0]


def test_rr32_07_the_helper_faces_and_the_wiring():
    """The helper's capture face (the adjacent write's return at the
    resurrection stop) and the wiring: all three sites route through
    _bundle_note — no unconditional path print survives anywhere."""
    import tempfile
    from capybase.orchestrator import Orchestrator
    final = Path(tempfile.mkdtemp())
    orch = object.__new__(Orchestrator)
    orch.paths = NS(final=final)
    # capture face: an explicit None (the adjacent write failed) is
    # the failure note EVEN IF a stale bundle sits on disk — the
    # print must state THIS write's truth, not the file's past
    (final / "review-bundle.md").write_text("stale", encoding="utf-8")
    assert "NOT written" in Orchestrator._bundle_note(orch, None)
    assert "review bundle:" in Orchestrator._bundle_note(
        orch, final / "review-bundle.md")
    # RF-811 moved-law carry: the class's source now lives in
    # orchestrator.py + the three concern mixins; the count spans all
    # four (the call sites did not change).
    src = "".join(
        (REPO / f"src/capybase/{m}.py").read_text()
        for m in ("orchestrator", "test_execution", "reporting",
                  "interactive"))
    # four call sites (menu, abort summary, resurrection stop, +
    # RR35-23's warn arm — the fourth dangling pointer, now fixed)
    assert src.count("self._bundle_note(") == 4
    assert "review bundle: {self.paths" not in src
