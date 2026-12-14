"""Pins of this fix round without a home in the listed suite files.

The rust pin holds the unit validator's record against the declined
oracle: ``_compile_rust`` answers ``(True, "... not checked")`` whenever
a copy carrying ``include_str!``/``include_bytes!`` cannot be judged
from its temp location, and the unit-level validator took that boolean
for a syntax-checked pass — where the whole-file gate's Rust branch and
the repair-damage revert read the same pair as UNKNOWN.
"""

from __future__ import annotations

import capybase.verification as V
from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    CandidateResolution,
)

#: `_compile_rust`'s own undecidable-location answer (the include_str!
#: temp-copy decline, axum-0005's class)
_UNDECIDABLE = ("rustc temp-copy: include_str/include_bytes "
                "undecidable from this location; not checked")


def _rust_unit() -> ConflictUnit:
    worktree = (
        "pub fn label() -> String {\n"
        "<<<<<<<\n    format!(\"x\")\n=======\n    format!(\"y\")\n>>>>>>>\n"
        "}\n"
    )
    return ConflictUnit(
        session_id="s", step_index=0, path="a.rs", language="rust",
        conflict_type="UU", unit_id="u",
        unit_kind="text_marker_block",
        base=ConflictSide(
            label="BASE",
            text='pub fn label() -> String {\n    format!("x")\n}\n'),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text='    format!("x")'),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text='    format!("y")'),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def test_rust_validator_abstains_on_the_declined_oracle(monkeypatch):
    """A conflict unit carrying include_str! cannot be judged from a
    temp copy: the compile helper declines with (True, "... not
    checked"). The gate's rust branch and the repair-damage revert read
    that pair as UNKNOWN; the unit validator took the boolean and
    recorded the unit as syntax-checked and passed without a compile —
    a record a downstream reader can only read as evidence the oracle
    never produced. The validator abstains like its siblings."""
    monkeypatch.setattr(
        V.RustSyntaxValidator, "_resolve_compiler",
        lambda self, cfg: "rustc")
    monkeypatch.setattr(V, "_compile_rust",
                        lambda *a, **kw: (True, _UNDECIDABLE))
    v = V.RustSyntaxValidator()
    ctx = V.VerificationContext(
        unit=_rust_unit(),
        candidate=CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v",
            resolved_text='    let s = include_str!("docs.md");'),
        config=V.ValidationConfig(), repo_root="")
    res = v.verify(ctx)
    assert res.passed is True            # an abstention, not a failure
    assert res.unknown is True
    assert res.features.get("rust_syntax_checked") is False
    assert res.features.get("syntax_outcome") == "unknown"
    assert res.features.get("syntax_passed") is not True
