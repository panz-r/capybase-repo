"""Round 28 review pass — the changes' own residual defects, found
re-reviewing the round: the report renderer's pass-by-absence prose
and whole-file blind spot, and the stats sweep's exists-then-stat
TOCTOU residual."""


def test_review_marker_renderer_absence_is_not_cleanliness():
    """The accept-report renderer asserted "no conflict markers" for a
    features dict with NO marker key (the oracle never ran — the exact
    absence RR28-14 made the acceptance layer decline on), and blessed
    a WHOLE-FILE leak whenever the per-unit key was clean (risk.py
    reads both keys; the renderer read one)."""
    from types import SimpleNamespace
    from capybase.accept_report import _validation_lines

    # the oracle never ran — the report must say so, not claim clean
    out = _validation_lines(
        SimpleNamespace(features={"syntax_passed": True}, hard_failures=[]))
    assert any("marker oracle NOT RUN" in ln for ln in out), out
    assert not any(ln == "- no conflict markers" for ln in out), out

    # the whole-file leak drives the leak line even with a clean
    # per-unit key
    out2 = _validation_lines(SimpleNamespace(
        features={"syntax_passed": True, "markers_remaining": 0,
                  "whole_file_markers_remaining": 1},
        hard_failures=[]))
    assert any("conflict markers remain" in ln for ln in out2), out2

    # controls: clean both keys reads clean; per-unit leak reads leak
    out3 = _validation_lines(SimpleNamespace(
        features={"markers_remaining": 0,
                  "whole_file_markers_remaining": 0},
        hard_failures=[]))
    assert "- no conflict markers" in out3, out3
    out4 = _validation_lines(SimpleNamespace(
        features={"markers_remaining": 1}, hard_failures=[]))
    assert any("conflict markers remain" in ln for ln in out4), out4
    # None validation keeps its explicit "(not run)" line
    assert _validation_lines(None) == ["- validation: (not run)"]


def test_review_stats_mtime_key_survives_the_stat_race(tmp_path):
    """The RR28-20 hardening: exists()-then-stat() still TOCTOUs (the
    file can vanish BETWEEN the two calls); the key's try/except
    collapses the class — a vanished candidate sorts last and never
    kills the sweep."""
    from pathlib import Path as P
    from capybase.patch_map.stats import _mtime_or_zero

    class _Vanished(P):
        def stat(self, *a, **k):
            raise FileNotFoundError(str(self))

    assert _mtime_or_zero(_Vanished(tmp_path / "gone.jsonl")) == 0.0
    real = tmp_path / "here.txt"
    real.write_text("x")
    assert _mtime_or_zero(real) == real.stat().st_mtime
