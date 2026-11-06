"""Round-36 review pass — four fix-of-fix pins against the four
REVIEW-REPORT-23 phase commits (the review's own finds, stash-
verified red pre-fix):

- the doc-mask diff walk treats ``---``/``+++`` as file headers only
  BEFORE the first ``@@`` (a removed ``-- sanity check`` line is
  CONTENT — RF-725's law at the helper RR35-06 introduced),
- the two-sided obligation walk rides the same real-index doc mask
  (RR35-06's law at its third seat — the twin walk in the same
  function kept the sequence mask AND the header ambiguity),
- ``save_priors`` rides the shared atomic writer (allow_nan=False at
  the seat — priors are floats; a NaN prior was the RR35-25 class),
- ``atomic_write_json`` fsyncs the tmp before the replace (the
  vector_index family law the consolidation skipped).
"""

from __future__ import annotations

from pathlib import Path

import pytest


# ---------------------------------------------------------- the walk

def test_doc_mask_walk_header_vs_content():
    """A removed ``-- sanity check`` line arrives as ``--- sanity
    check`` INSIDE a hunk — content, not a file header (fails
    pre-fix: skipped, and the hunk's position counters stalled)."""
    from capybase.change_accounting import _iter_changed_with_doc_mask
    diff = ["--- a/f.sql", "+++ b/f.sql",
            "@@ -1,2 +1,2 @@",
            "--- sanity check",   # removed line: '-' + '-- sanity check'
            "+kept"]
    got = list(_iter_changed_with_doc_mask(
        diff, ["old", "x"], ["-- sanity check", "kept"]))
    assert ("removed", "-- sanity check", False) in got
    assert ("added", "kept", False) in got
    # control: REAL file headers (before the first @@) still skip
    got2 = list(_iter_changed_with_doc_mask(
        ["--- a/f", "+++ b/f", "@@ -1 +1 @@", "+new"],
        ["old"], ["new"]))
    assert got2 == [("added", "new", False)]


def test_two_sided_walk_docstring_body_defers_not_executes():
    """RR35-06's law at the THIRD seat (fails pre-fix): the two-sided
    per-side walk in derive_missing_obligations kept the sequence
    mask — a docstring body edit with an unchanged opener classified
    EXECUTABLE (a phantom obligation rejecting a valid candidate)."""
    from capybase.change_accounting import derive_missing_obligations
    base = ('def f(x):\n    """Docs.\n\n    Body prose.\n'
            '    """\n    return x\n')
    current = ('def f(x):\n    """Docs.\n\n'
               '    Does it with retries=3, using backoff.\n'
               '    """\n    return x\n')
    replayed = ('def f(x):\n    """Docs.\n\n    Body prose.\n'
                '    """\n    y = x + 1\n    return x\n')
    resolved = ('def f(x):\n    """Docs.\n\n    Body prose.\n'
                '    """\n    y = x + 1\n    return x\n'
                '# synthesized tiebreaker\n')
    assert resolved != current and resolved != replayed  # two-sided
    obs = derive_missing_obligations(base, current, replayed, resolved)
    # current's prose edit sits INSIDE the docstring — the comment
    # channel; no phantom executable obligation (replayed's addition
    # is present in resolved; the tiebreaker is resolved-only)
    assert obs == []


# ------------------------------------------------- the shared writer

def test_save_priors_nan_refuses(tmp_path):
    """Priors are floats — a NaN prior persisted as a bare token was
    the RR35-25 class (fails pre-fix: the bare write kept it)."""
    from capybase.calibration_priors import load_priors, save_priors
    p = tmp_path / "p" / "priors.json"
    with pytest.raises(ValueError):
        save_priors({"python": {"n": float("nan"), "pass_rate": 0.4}}, p)
    assert not p.exists()          # save-time error, no artifact
    good = {"python": {"n": 25, "pass_rate": 0.4}}
    save_priors(good, p)
    assert load_priors(p) == good


def test_atomic_write_fsync_source_form():
    """The family's vector_index variant fsyncs before the replace;
    the consolidation must carry the leg (a namespace-atomic replace
    without a content fsync graduates an unflushed page-cache state
    on power loss). Source-form pin (behavioral fsync needs a
    fault-injection harness the family itself never built)."""
    import capybase.atomic_io as atomic_io
    assert "os.fsync" in Path(atomic_io.__file__).read_text()
