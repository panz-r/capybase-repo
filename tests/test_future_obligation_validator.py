"""Tests for the FutureObligationValidator (#idea 7 — obligations as evidence).

A candidate that fails future obligations now flows through the verification
pipeline like any other validator: it produces a warning named "future_obligation"
+ feature keys (future_obligation_count etc.) that reach risk, accept reports,
dry-run, and calibration uniformly. The inline orchestrator gate is removed.
"""

from __future__ import annotations

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.verification import (
    FutureObligationValidator,
    ValidationConfig,
    VerificationEngine,
)


def _unit(base="def helper():\n    return 1\n", current="def helper():\n    return 2\n",
          replayed="def helper():\n    return 3\n"):
    return ConflictUnit(
        session_id="s", step_index=0, path="cfg.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=current),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=replayed),
        original_worktree_text=base, marker_span=(0, 0),
    )


def _cand(resolved):
    return CandidateResolution(
        candidate_id="u:c", unit_id="u", model_name="m",
        prompt_version="resolve_text_block.v5", resolved_text=resolved,
        provenance="plain_llm",
    )


def _obligations():
    """Build a FutureObligations requiring helper to survive."""
    from capybase.future_obligations import FutureObligation, FutureObligations
    return FutureObligations(obligations=[
        FutureObligation(kind="symbol_survival", symbol="helper",
                         commit_subject="use helper", required=True),
    ])


def _engine():
    return VerificationEngine.default(ValidationConfig(), extra_validators=[])


# ---------------------------------------------------------------------------
# the validator
# ---------------------------------------------------------------------------


def test_no_obligations_is_a_pass():
    """When no obligations are set, the validator passes (no-op)."""
    v = FutureObligationValidator()
    v.set_obligations(None)
    # Verify against any candidate — should pass with zero counts.
    from types import SimpleNamespace
    ctx = SimpleNamespace(
        unit=_unit(), candidate=_cand("def helper():\n    return 2\n"),
        config=ValidationConfig(),
    )
    result = v.verify(ctx)
    assert result.passed
    assert result.features["future_obligation_count"] == 0


def test_candidate_keeping_symbol_passes():
    """A candidate that keeps helper passes the future-obligation check."""
    v = FutureObligationValidator()
    v.set_obligations(_obligations())
    from types import SimpleNamespace
    ctx = SimpleNamespace(
        unit=_unit(), candidate=_cand("def helper():\n    return 2\n"),
        config=ValidationConfig(),
    )
    result = v.verify(ctx)
    assert result.passed
    assert result.features["future_obligation_count"] == 1
    assert result.features["future_obligation_dropped_count"] == 0


def test_candidate_dropping_symbol_warns_with_features():
    """A candidate that drops helper produces a warning + the feature keys."""
    v = FutureObligationValidator()
    v.set_obligations(_obligations())
    from types import SimpleNamespace
    ctx = SimpleNamespace(
        unit=_unit(), candidate=_cand("# helper removed\npass\n"),
        config=ValidationConfig(),
    )
    result = v.verify(ctx)
    assert not result.passed
    assert result.severity == "warning"
    assert result.name == "future_obligation"
    assert result.features["future_obligation_count"] == 1
    assert result.features["future_obligation_dropped_count"] == 1
    assert "helper" in result.features["future_obligation_dropped_symbols"]


def test_validator_integrates_into_verify_pipeline():
    """The FutureObligationValidator runs as part of verify() and its warning
    reaches the VerificationResult.warnings list (so the risk engine sees it)."""
    v = FutureObligationValidator()
    v.set_obligations(_obligations())
    engine = _engine()
    engine.register(v)
    # A candidate dropping helper.
    result = engine.verify(_unit(), _cand("# helper removed\npass\n"))
    warning_names = {w.validator for w in result.warnings}
    assert "future_obligation" in warning_names
    assert result.features.get("future_obligation_dropped_count") == 1


def test_risk_engine_retries_on_future_obligation_warning():
    """The risk engine retries on the future_obligation warning (not just the
    orchestrator's removed inline gate)."""
    from capybase.risk import RiskEngine
    from capybase.conflict_model import VerificationResult, VerificationWarning

    result = VerificationResult(
        candidate_id="u:c", unit_id="u", passed=True, hard_failures=[],
        warnings=[VerificationWarning(validator="future_obligation",
                                       message="dropped helper")],
        features={"future_obligation_dropped_count": 1},
    )
    engine = RiskEngine(max_retries_per_unit=3)
    decision = engine.decide(result, retry_count=0)
    assert decision.action == "retry"


def test_calibration_sees_future_obligation_features():
    """The future_obligation feature keys are in _FEATURE_KEYS so calibration
    can learn from them."""
    from capybase.calibration import _FEATURE_KEYS
    assert "future_obligation_count" in _FEATURE_KEYS
    assert "future_obligation_dropped_count" in _FEATURE_KEYS


def test_rr14_08_rust_import_shapes_registered():
    """RR14-08 (fails pre-fix): _imports_from_added's tail-only grab
    refused every idiomatic Rust import shape — group imports (the
    tail was the literal "{Client, Server}"), `pub use` re-exports
    (never matched by ^use), and aliases (the tail was "Client as
    MyClient") — so a future commit importing our symbols yielded an
    EMPTY required_symbols and a candidate silently deleting them
    passed re-validation (E0432 at replay time). All three shapes
    register; unknown symbols stay ignored."""
    from capybase.future_obligations import _imports_from_added
    defined = {"Client", "Server", "Config"}
    got = _imports_from_added(
        "use crate::network::{Client, Server};\n"
        "pub use crate::network::Client;\n"
        "use crate::net::Client as MyClient;\n"
        "use crate::Config;\n", defined)
    assert got == {"Client", "Server", "Config"}
    # controls: unknown symbols ignored; python path unchanged
    assert _imports_from_added("from net import Client, Other\n",
                               defined) == {"Client"}
    assert _imports_from_added("use crate::other::Thing;\n", defined) == set()


def test_rr17_12_dropped_keys_counts_absent_keys_not_the_bool():
    """RR17-12: the dropped-KEYS metric gated on `not satisfied` — a
    BOOL about required SYMBOLS — so one legitimately dropped
    deprecated symbol attributed EVERY expected config key as dropped
    (probe shape: port+host intact, metric 2). The count is each
    expected key GENUINELY absent from the resolved text (same
    `key =`/`key:` presence shape the extractor keyed on); the
    blueprint's hardcoded 0 rejected — it kills the metric."""
    from types import SimpleNamespace
    from capybase.future_obligations import (
        FutureObligation, FutureObligations,
    )
    v = FutureObligationValidator()
    v.set_obligations(FutureObligations(obligations=[
        FutureObligation(kind="symbol_survival", symbol="helper",
                         commit_subject="use helper", required=True),
        FutureObligation(kind="key_edit", key="port",
                         commit_subject="tune", required=False),
        FutureObligation(kind="key_edit", key="host",
                         commit_subject="tune", required=False),
    ]))
    # the victim: helper legitimately dropped, port+host INTACT
    ctx = SimpleNamespace(
        unit=_unit(), candidate=_cand("port = 1\nhost = 2\n"),
        config=ValidationConfig(),
    )
    f = v.verify(ctx).features
    assert f["future_obligation_dropped_count"] == 1     # helper
    assert f["future_obligation_dropped_keys"] == 0      # pre-fix: 2
    # a genuinely dropped key counts — exactly once
    ctx2 = SimpleNamespace(
        unit=_unit(), candidate=_cand("port = 1\n"),
        config=ValidationConfig(),
    )
    f2 = v.verify(ctx2).features
    assert f2["future_obligation_dropped_keys"] == 1


def test_rr20_05_multiline_grouped_use_imports_register():
    """RR20-05 (fails pre-fix: imported == set()): rustfmt's grouped
    imports span lines — `use crate::service::{\\n A,\\n B,\\n};` —
    and the per-line regex required the `;` on the OPENING line, so
    every grouped import in a future commit was invisible to the
    obligation engine (renames/deletes of those symbols passed
    validation unconstrained)."""
    from capybase.future_obligations import _imports_from_added
    defined = {"AuthenticationBackend", "SessionValidator", "Unused"}
    added = (
        "use crate::service::{\n"
        "    AuthenticationBackend,\n"
        "    SessionValidator as Validator,\n"
        "};\n"
    )
    got = _imports_from_added(added, defined)
    assert got == {"AuthenticationBackend", "SessionValidator"}


def test_rr20_05_qualified_visibility_use_forms():
    """RR20-05 leg 2 (fails pre-fix): pub(crate)/pub(super) re-exports
    refused by the bare-`pub` group — single-line AND multiline."""
    from capybase.future_obligations import _imports_from_added
    defined = {"EngineContext", "Helper"}
    got = _imports_from_added(
        "pub(crate) use crate::engine::EngineContext;\n", defined)
    assert got == {"EngineContext"}
    got2 = _imports_from_added(
        "pub(super) use crate::engine::{\n    EngineContext,\n};\n",
        defined)
    assert got2 == {"EngineContext"}


def test_rr20_05_single_line_shapes_unchanged():
    """Controls: the RR14-08 single-line shapes (plain path, group,
    pub re-export, alias) behave identically through the joiner."""
    from capybase.future_obligations import _imports_from_added
    defined = {"Client", "Alpha", "Beta", "Alias"}
    assert _imports_from_added("use crate::net::Client;\n", defined) \
        == {"Client"}
    assert _imports_from_added("use crate::x::{Alpha, Beta};\n", defined) \
        == {"Alpha", "Beta"}
    assert _imports_from_added("pub use crate::x::{Alpha as Alias};\n",
                               defined) == {"Alpha"}
    # python's per-line scan is untouched
    assert _imports_from_added("from net import Client\n", defined) \
        == {"Client"}


def test_rr20_06_required_obligations_survive_the_cap():
    """RR20-06 (fails pre-fix: required_symbols == set()): the return
    sliced encounter order, so a config-heavy EARLIER future commit's
    advisory key_edits saturated the 8-slot budget and the required
    symbol_survival obligations of a LATER commit were sliced away —
    obligations_satisfied then saw NO required symbols and a candidate
    deleting them passed clean. Required first now."""
    from capybase.future_obligations import extract_future_obligations
    from capybase.history import ReplayCommit

    c1 = ReplayCommit(oid="cfg", parent_oid="p", subject="tune config",
                      body_summary="", touched_files=["cfg.toml"],
                      diffstat={}, patch_id="", index=1)
    c2 = ReplayCommit(oid="code", parent_oid="cfg", subject="add endpoint",
                      body_summary="", touched_files=["main.py"],
                      diffstat={}, patch_id="", index=2)
    cfg_patch = (
        "diff --git a/cfg.toml b/cfg.toml\n--- a/cfg.toml\n+++ b/cfg.toml\n"
        "@@ -1,2 +1,10 @@\n"
    ).encode() + b"".join(
        f"+k{i} = v{i}\n".encode() for i in range(9))
    code_patch = (
        "diff --git a/main.py b/main.py\n--- a/main.py\n+++ b/main.py\n"
        "@@ -1,1 +1,2 @@\n+start_health_server()\n"
    ).encode()
    resolved = "def start_health_server():\n    pass\n"
    obls = extract_future_obligations(
        resolved_text=resolved, future_commits=[c1, c2],
        patches={"cfg": cfg_patch, "code": code_patch})
    assert "start_health_server" in obls.required_symbols  # pre-fix: empty
    # the required obligation rides the prompt block too
    assert "start_health_server" in obls.render_block()
    # advisory keys fill the REMAINING slots (9 keys, cap 8, one required)
    # RR37-08 MOVED-LAW CARRY: the cap moved to RENDER time only — the
    # collection holds every obligation (the validator's input, the
    # obligations.py law) and the rendered block caps at eight
    assert len(obls.obligations) == 10
    assert obls.obligations[0].required is True


def test_rr20_06_subcap_mix_orders_required_first():
    """The new ordering law: under the cap (no displacement), required
    obligations list BEFORE advisory ones — the prompt leads with the
    compile-breaking constraints."""
    from capybase.future_obligations import extract_future_obligations
    from capybase.history import ReplayCommit

    c1 = ReplayCommit(oid="cfg", parent_oid="p", subject="cfg",
                      body_summary="", touched_files=["cfg.toml"],
                      diffstat={}, patch_id="", index=1)
    c2 = ReplayCommit(oid="code", parent_oid="cfg", subject="code",
                      body_summary="", touched_files=["main.py"],
                      diffstat={}, patch_id="", index=2)
    cfg_patch = (
        "diff --git a/cfg.toml b/cfg.toml\n--- a/cfg.toml\n+++ b/cfg.toml\n"
        "@@ -1,1 +1,2 @@\n+timeout = 30\n"
    ).encode()
    code_patch = (
        "diff --git a/main.py b/main.py\n--- a/main.py\n+++ b/main.py\n"
        "@@ -1,1 +1,2 @@\n+close_pool()\n"
    ).encode()
    obls = extract_future_obligations(
        resolved_text="def close_pool():\n    pass\n",
        future_commits=[c1, c2],
        patches={"cfg": cfg_patch, "code": code_patch})
    assert len(obls.obligations) == 2
    assert obls.obligations[0].kind == "symbol_survival"
    assert obls.obligations[1].kind == "key_edit"
