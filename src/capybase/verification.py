"""Verification: plugin validators producing structured VerificationResults.

Every check is a small ``Validator`` with a stable ``name`` and a ``verify``
method that returns a ``VerificationCheckResult``. The engine aggregates
checks into one ``VerificationResult`` and collects machine-learnable
``features`` on the way — the future calibration spine.

MVP validators are text-level (no tree-sitter). Later plugins
(``PyrightValidator``, ``CargoCheckValidator``, ``SemgrepValidator``,
``MutationValidator``, ``VerifierModelValidator``, ``ConformalRiskValidator``)
drop in without orchestrator changes.
"""

from __future__ import annotations

import subprocess
import tempfile
import re
import os
import shutil
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
import ast
from typing import Callable, Iterator, Protocol, runtime_checkable

from capybase.adapters.parsers import (
    contains_markers,
    splice_all_resolutions,
    splice_resolution,
)
from capybase.causal_validation import linker_undefined_symbols
from capybase.carrier import carrier_key
from capybase.conflict_model import (
    CandidateResolution,
    ConflictUnit,
    VerificationFailure,
    VerificationResult,
    VerificationWarning,
    estimate_tokens, reply_budget, window_fits,
)
from capybase.brace_depth import agreed_arms_depth, depth_feedback, net_brace_depth
from capybase.future_obligations import _KEY_RE as _EXTRACTOR_KEY_RE
from capybase.git_backend import replace_worktree_file
from capybase.provenance import provenance_mechanism
from capybase.langs import DUPLICATE_CHECK_LANGUAGES, LITERAL_MASK_LANGUAGES, STRUCTURAL_GATE_LANGUAGES, has_structural_tooling, is_c_family, is_cpp
from capybase.adapters.language import extensions_of, is_header_path


@dataclass
class VerificationContext:
    """All inputs a validator may need."""

    unit: ConflictUnit
    candidate: CandidateResolution
    config: "ValidationConfig"
    # Repo root for path-aware validators (edition inference from Cargo.toml,
    # include-path resolution). Empty when unknown — validators must degrade
    # gracefully (default edition, no includes), never fail, on an empty root.
    repo_root: str = ""
    # The file's pristine side texts (the merge index's stages), read on
    # demand by path — the terms on which a brace count can be trusted on
    # a file (the whole-file gate's own exemption). None, or a None return,
    # where the session has no sides to read: the validator claims nothing.
    pristine_sides_of: "Callable[[str], list[str] | None] | None" = None


#: A temp-file path prefix on a compiler/interpreter diagnostic line.
#: Every standalone compile writes its own temp file (tempfile honors
#: TMPDIR — /tmp, /var/tmp under redirected runs), so baseline-vs-
#: candidate comparisons must strip the path to compare the diagnostic
#: itself. RR8-40: any path-like token (contains a separator) ending
#: in a known code extension — the old /tmp/+C-family pattern left
#: TMPDIR-redirected paths UNSTRIPPED-AT-THE-TAIL (the unanchored
#: regex matched the /tmp/ SUFFIX mid-path, leaving '/var<file>:') and
#: ignored .rs/.py/.go entirely. Over-stripping a REAL repo path is
#: safe: both sides of every comparison normalize identically. TRIAL-R43
#: IC3: only a LOCATION (a path followed by its line number) is masked —
#: `fatal error: absl/status/status.h: No such file` kept the include's
#: NAME masked too, and the gate's message said `<file>: No such file`.
_CC_TMPFILE_RE = re.compile(
    r"\S*[\\/]\S*\.(?:c|cc|cpp|cxx|h|hpp|hh|hxx|rs|py|go|java|ts|tsx|js|cs|kt|swift):(?=\d)",
    re.IGNORECASE)

#: The full position prefix of a gcc/clang diagnostic (``file:line:col:``) —
#: used by the multiset excuse, where the MESSAGE (not the position) is the
#: identity of an error and multiplicity carries the count.
_CC_DIAG_POSITION_RE = re.compile(r"^\S+:\d+:\d+: ")


def _first_error_line(message: str) -> str:
    """The FIRST gcc diagnostic line, normalized (path-stripped)."""
    for ln in (message or "").splitlines():
        s = ln.strip()
        if "error" in s or "warning" in s:
            return _CC_TMPFILE_RE.sub("<file>:", s)
    return ""


def _last_error_line(message: str) -> str:
    """The last gcc/diagnostic line of a validator message, normalized.

    Validator messages end with the compile's last error line (the
    ``_compile`` contract). Strip temp-file paths so the pristine-side
    comparison is path-independent.
    """
    for ln in reversed((message or "").splitlines()):
        s = ln.strip()
        if "error" in s or "warning" in s:
            return _CC_TMPFILE_RE.sub("<file>:", s)
    return ""


@dataclass
class VerificationCheckResult:
    name: str
    passed: bool
    severity: str = "error"  # "error" | "warning"
    message: str = ""
    detail: dict = field(default_factory=dict)
    features: dict[str, float | int | str | bool] = field(default_factory=dict)
    # Candidate-ref design P3 (s27): the acceptance subsystem's core rule —
    # UNKNOWN IS NOT PASS. True when this oracle could not run (missing/
    # vanished tool, undecidable location). ``passed`` stays True for
    # acceptance-compatibility (minimal installs must not hard-fail), but
    # the evidence records the truth: features["<oracle>_outcome"] = "unknown",
    # quality scores withhold credit, risk bumps, and the completion trust
    # tier degrades. A check that did not run must never look like one that
    # passed.
    unknown: bool = False


@runtime_checkable
class Validator(Protocol):
    name: str

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult: ...


# Default generation budget for the verifier critic's verdict call. Fits a
# non-reasoning model's short JSON verdict; reasoning models override this via
# the model config's max_tokens (threaded at registration) so their <think>
# chain doesn't exhaust the budget before the verdict is emitted.
_CRITIC_DEFAULT_MAX_TOKENS = 1024


# Lightweight config mirror to avoid an import cycle with config.py.
@dataclass
class ValidationConfig:
    require_no_markers: bool = True
    require_exact_splice_scope: bool = True
    require_syntax_if_supported: bool = True
    reject_if_copies_one_side: bool = True
    # Sprint-19 P2 churn-aware preservation heuristic (mirrors
    # config.ValidationConfig; the gate's getattr default kept a configured
    # False from ever reaching it).
    preservation_deletion_carveout: bool = True
    # Both-sides-represented: flag a
    # candidate that drops a side's additions entirely. Companion to
    # reject_if_copies_one_side — that catches verbatim copies; this catches
    # tweaked-but-still-one-sided merges. Advisory warning (feeds risk/retry).
    reject_if_drops_a_side: bool = True
    # Side-obligation contract (#3): flag a candidate that reverts a side's
    # MODIFICATION of an existing line back to base, or drops a side's added line.
    # Advisory warning (feeds retry). Kept in sync with config.py's pydantic
    # ValidationConfig.reject_if_drops_obligation.
    reject_if_drops_obligation: bool = True
    # Dependency preservation (necessary condition): warn
    # when a merge drops a base-referenced symbol that has an in-repo definition
    # and neither side removed. Companion to both-sides-represented — that
    # guards a side's additions; this guards a shared base dependency. Advisory
    # warning. Only active when the orchestrator registers the validator with
    # slice config; inert otherwise (the table gate is a second safety).
    reject_if_drops_referenced_symbol: bool = True
    reject_if_model_needs_human: bool = True
    require_whole_file_validation: bool = True
    require_ast_preservation: bool = True
    # Intent-coverage floor (mirrors config.ValidationConfig; see docs there).
    min_preservation_ratio: float = 0.5
    enable_lsp_diagnostics: bool = False
    pyright_path: str = "pyright"
    rust_analyzer_path: str = "rust-analyzer"
    cargo_path: str = "cargo"
    # Rust compile floor (mirrors config.ValidationConfig; the live flags).
    rustc_path: str = "rustc"
    rust_edition: str = ""
    # Repo root the validators run against (set by the orchestrator after
    # from_dict; empty = unavailable). Feeds the per-unit Rust gate's edition
    # inference — the unit path alone is repo-relative and cannot be walked to
    # a Cargo.toml without knowing the root.
    repo_root: str = ""
    # Rust error codes to suppress in the delta (mirrors config.ValidationConfig).
    rust_suppress_codes: list[str] = field(default_factory=list)
    # C/C++ compile floor (mirrors config.ValidationConfig; gcc/clang -fsyntax-only).
    cc_path: str = "gcc"
    cxx_path: str = "g++"
    c_std: str = "c11"
    cpp_std: str = "c++17"
    # When set, the whole-file C/C++ verify_file branch runs this build command
    # in the repo dir (save/write/restore the resolved file): the oracle for
    # real-world C, which resolves sibling #include headers the way the
    # project does. Empty (default) = no build command: a C/C++ file is then
    # judged by its compile database entry alone, and with neither the gate
    # REFUSES the file. Set by the orchestrator from tests.pre_continue, or
    # by the live-eval driver from C_BUILD_COMMANDS.
    cc_build_command: str = ""
    # S28-345 sequenced syntax-first preflight (mirrors config.ValidationConfig
    # — the config twin is the LIVE flag, default True since the pilot
    # graduated; this mirror declares the SAME default, so an unbridged
    # construction reads what a real session reads — the bridge always
    # writes the live value anyway). A
    # parse-failed C/C++ buffer retires its first full-build window without
    # the (retired 300s-cap) full build — builds run UNBOUNDED, S30-240.
    # NOTE: a field that exists only on config.py's
    # pydantic twin is silently dropped by from_dict
    # (tests/test_validation_bridge_parity_s28.py guards the set).
    enable_syntax_preflight: bool = True
    # Clippy lint check (mirrors config.ValidationConfig; the live flags).
    enable_clippy: bool = False
    clippy_severity: str = "warning"
    enable_shadow_tests: bool = False
    # The test command the project registered and the line its output must
    # carry to prove a green run (mirrors config.ValidationConfig): where one
    # is set, the Rust shadow seat runs it in place of a bare cargo test.
    # Empty (default) = the bare run. Set by the orchestrator from the
    # session's suite (tests.suite, tests.suite_ok).
    rust_test_command: str = ""
    rust_test_ok: str = ""
    # Verifier-model critic (mirrors config.ValidationConfig; the live flags).
    # OPT-OUT: default ON in production; the hermetic test suite opts out via
    # the autouse _isolate_verifier_critic conftest fixture (fake clients can't
    # answer critic prompts, so the check would be meaningless noise there).
    enable_verifier_model: bool = True
    verifier_severity: str = "warning"
    # Critic guardrail phases (mirror config.ValidationConfig).
    enable_verifier_reflection: bool = True
    enable_verifier_guardrail: bool = True
    verifier_reflection_coverage_floor: float = 0.9
    enable_recovery_retry: bool = True
    enable_per_unit_syntax_check: bool = True
    # VeriGuard policy gate (mirrors config.ValidationConfig).
    enable_policy_gate: bool = False
    policy_rules: tuple = ()  # tuple of config.PolicyRule; default empty = no-op
    # LLM code-smell checks (mirrors config.ValidationConfig).
    enable_code_smell_checks: bool = False
    code_smell_severity: str = "warning"

    @classmethod
    def from_dict(cls, d: dict) -> "ValidationConfig":
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        kwargs = {k: v for k, v in d.items() if k in known}
        # policy_rules cross the config boundary as plain dicts (config.PolicyRule
        # is pydantic; this dataclass is not). Reconstruct PolicyRule objects so
        # the gate's attribute access (rule.kind, rule.pattern, ...) works.
        if "policy_rules" in kwargs and kwargs["policy_rules"]:
            from capybase.config import PolicyRule

            rebuilt = []
            for r in kwargs["policy_rules"]:
                if isinstance(r, PolicyRule):
                    rebuilt.append(r)
                elif isinstance(r, dict):
                    rebuilt.append(PolicyRule(**r))
            kwargs["policy_rules"] = tuple(rebuilt)
        return cls(**kwargs)


# ---------------------------------------------------------------------------
# Individual validators
# ---------------------------------------------------------------------------


class NoConflictMarkersValidator:
    name = "no_conflict_markers"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        text = ctx.candidate.resolved_text
        leaked = contains_markers(text)
        return VerificationCheckResult(
            name=self.name,
            passed=not leaked,
            message="resolved text still contains conflict markers"
            if leaked
            else "no conflict markers",
            features={"markers_remaining": int(leaked)},
        )


class BraceDepthValidator:
    """The region's net brace depth against its arms' agreement, judged
    where the model's answer stands (``brace_depth`` states the fact).

    php-history-0095, fmt-history-0005: both arms left the block at one
    net depth and the answer left it at another — the first had swallowed
    the closing brace of the construct around the block, the second moved
    one out of a string literal — and the unit validation passed both.
    The fact was computed only by the whole-file fault attribution, after
    the gate failed. In between the first answer's file was "balanced" by
    the coherence repair deleting the function's own closing brace, and
    nothing on the machine compiles that file, so a broken buffer shipped.
    The answer is refused here with the depths as the failure, and the
    retry that follows is the unit's own.

    The MODEL'S answers only. A deterministic composition's imbalance
    (a side rule's, a combination's) is the file's to cure: the whole-file
    gate's coherence repair puts it right without a model call.

    Judged on the whole-file brace gate's terms — a brace language, syntax
    required — and only where that gate could attribute anything: a
    pristine side that fails the counter leaves it unreliable on the file
    (it is preprocessor-blind), and then nothing is claimed; a session
    with no sides to read claims nothing either. ``features["brace_depth"]``
    records which it was: ``agrees``, ``disagrees``, or ``unjudged`` (a
    disagreement seen and not judged for want of trusted sides); absent
    where nothing can be claimed."""

    name = "brace_depth"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        unit = ctx.unit
        language = unit.language
        candidate = ctx.candidate
        if (language not in DUPLICATE_CHECK_LANGUAGES
                or not ctx.config.require_syntax_if_supported
                or provenance_mechanism(
                    getattr(candidate, "provenance", "")) != "llm"):
            return VerificationCheckResult(name=self.name, passed=True)
        d_arms = agreed_arms_depth(unit, language)
        if d_arms is None:
            return VerificationCheckResult(name=self.name, passed=True)
        region_depth = net_brace_depth(
            getattr(candidate, "resolved_text", "") or "", language)
        if region_depth == d_arms:
            return VerificationCheckResult(
                name=self.name, passed=True, features={"brace_depth": "agrees"})
        sides = None
        if ctx.pristine_sides_of is not None:
            try:
                sides = ctx.pristine_sides_of(unit.path)
            except Exception:  # noqa: BLE001 — unreadable sides judge nothing
                sides = None
        if (not sides
                or any(_brace_imbalance_line(t, language) is not None
                       for t in sides)):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=("the region's net brace depth disagrees with its "
                         "arms; the brace count is not trusted on this file"),
                features={"brace_depth": "unjudged"},
            )
        return VerificationCheckResult(
            name=self.name,
            passed=False,
            severity="error",
            message=depth_feedback(d_arms, region_depth),
            detail={"brace_depth_region": region_depth,
                    "brace_depth_arms": d_arms},
            features={"brace_depth": "disagrees"},
        )


class NonEmptyResolutionValidator:
    """Reject a candidate whose ``resolved_text`` is empty or whitespace-only.

    An empty resolution is never a correct merge — it means the model produced
    nothing (a parse salvage that extracted only prose, or a refusal that slipped
    through as needs_human=False with empty text). Without this guard, an empty
    candidate passes every other validator (no markers, splices to nothing, no
    entities to drop) and produces a corrupted splice that deletes the conflict
    region's content. Surfaced as a hard failure so the CEGIS loop retries with
    concrete feedback ("produced empty resolution") rather than accepting a
    silently-destructive merge.

    Runs FIRST (before the marker/scope checks) so an empty candidate is rejected
    before any splicing or parsing. Does NOT fire on a deliberate deletion (a
    modify/delete where the correct resolution IS empty) — that case is handled
    by the block-capture / structural-resolver layers before the LLM loop, so a
    candidate reaching here with empty text is a model failure, not a deletion.
    """

    name = "non_empty_resolution"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        text = ctx.candidate.resolved_text or ""
        is_empty = not text.strip()
        # Block-capture's accept_deletion deliberately produces an empty
        # resolved_text (deleting the block IS the correct resolution). Skip the
        # guard for block-capture candidates — the empty text is intentional, not
        # a model failure. Detected via the prompt_version (PROMPT_BLOCK_CAPTURE)
        # or provenance ("block_capture").
        pv = getattr(ctx.candidate, "prompt_version", "") or ""
        prov = getattr(ctx.candidate, "provenance", "") or ""
        # A deliberate deletion is identified by the MECHANISM that produced the
        # candidate, NOT by the conflict shape. Keying on the conflict shape (a
        # modify/delete where one side is empty) over-broadly accepted ANY empty
        # candidate — including a ``plain_llm`` candidate that simply failed to
        # produce text — as a "deliberate deletion" (silent wrong merge / data
        # loss). Only block-capture and the structural resolver's ``delete_side``
        # (which set explicit provenance) are deliberate deletions; an empty LLM
        # candidate is a model failure and must retry.
        is_deliberate_deletion = (
            pv.startswith("block_capture")
            or prov == "block_capture"
            or prov == "deterministic_structural"
            or pv.startswith("structural.")
            or prov == "deterministic_empty_side"
        )
        if is_empty and is_deliberate_deletion:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="empty resolution is a deliberate deletion",
                features={"empty_resolution": False},
            )
        return VerificationCheckResult(
            name=self.name,
            passed=not is_empty,
            severity="error",
            message="model produced an empty resolution (no resolved_text); retry",
            features={"empty_resolution": is_empty},
        )


class ExactSpliceScopeValidator:
    """The resolved text, when spliced, must not change lines outside the
    conflict block — i.e. splicing only replaces the marker block."""

    name = "exact_splice_scope"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        unit = ctx.unit
        if unit.marker_span is None:
            return VerificationCheckResult(
                name=self.name, passed=True, message="no marker span (non-marker unit)"
            )
        before = unit.original_worktree_text
        after = splice_resolution(before, unit.marker_span, ctx.candidate.resolved_text)
        start, end = unit.marker_span
        before_lines = before.split("\n")
        after_lines = after.split("\n")
        # Lines strictly before the block must be identical...
        head_ok = before_lines[:start] == after_lines[:start]
        # ...and the trailing lines (everything after the block) must be too.
        expected_tail = before_lines[end + 1 :]
        actual_tail = after_lines[len(after_lines) - len(expected_tail):] if expected_tail else []
        tail_ok = expected_tail == actual_tail
        passed = head_ok and tail_ok
        return VerificationCheckResult(
            name=self.name,
            passed=passed,
            severity="error",
            message=(
                "splice touched lines outside the conflict block"
                if not passed
                else "splice confined to marker block"
            ),
            detail={"head_preserved": head_ok, "tail_preserved": tail_ok},
            features={"splice_scope_ok": passed},
        )


def _classify_exclusive_choice(
    ctx: VerificationContext, missing: list,
) -> str:
    """Classify an exclusive-choice conflict into a proof class.

    Not all exclusive choices are equally safe. Version bumps and config
    values are defensible either/or choices (SAFE_SCALAR). Delete-vs-modify
    conflicts may represent deliberate intent (DELETE_MODIFY). Structural
    code conflicts (field types, function signatures) require a primitive or
    compiler proof (STRUCTURAL_CODE). Unrecognized shapes default to the
    generic pass (GENERIC_EXCLUSIVE).

    Uses signals from ``structural_metadata`` (conflict_features,
    merge_direction) that are already computed at extraction time.
    """
    unit = ctx.unit
    # RR15-44: pydantic normalizes None -> {} at construction but not
    # on attribute assignment — every metadata read takes the None.
    meta = unit.structural_metadata or {}
    cf = meta.get("conflict_features")
    cf = cf if isinstance(cf, dict) else {}
    md = meta.get("merge_direction")
    md = md if isinstance(md, dict) else {}
    path = unit.path or ""
    lang = unit.language or ""

    # DELETE_MODIFY: one side deleted the block, the other modified it.
    # This is genuinely ambiguous — the deletion may be intentional. Don't
    # auto-pass without evidence (rename/move/replacement).
    if md.get("kind") == "modify_delete" or md.get("deleting_side"):
        return "DELETE_MODIFY"

    # STRUCTURAL_CODE: the conflict touches a structural definition (struct,
    # enum, fn signature, impl) in a .rs source file. These require a
    # structure-specific primitive or compiler-backed verification.
    if lang == "rust" and path.endswith(".rs"):
        if cf.get("touches_definition"):
            return "STRUCTURAL_CODE"
        # Also check entity-level ops: if both sides modified existing
        # entities (not just added new ones), it's a structural rewrite.
        ops_modified = cf.get("ops_modified", 0)
        if ops_modified and ops_modified > 0:
            return "STRUCTURAL_CODE"

    # SAFE_SCALAR: version bumps, config values, doc URLs, changelog entries.
    # Picking either side is defensible for these scalar/config choices.
    if cf.get("commit_change_type") == "config_update":
        return "SAFE_SCALAR"
    if cf.get("value_resolution"):
        return "SAFE_SCALAR"
    # README.md and Cargo.toml version strings. RR30-27: the
    # extension arm is gated on the SCALAR shape — the dropped side's
    # exclusive lines must share ONE anchor (the version-string
    # specimen: both sides changed the same key). A multi-anchor
    # .md/.toml exclusive set (a features-table reorganization:
    # same-anchor rows rewritten differently per side) is an
    # additive-loss shape the extension is not proof of — it falls to
    # the general ladder (GENERIC_EXCLUSIVE: unrecognized, not
    # claimed-scalar). Calibrated stance: risk.py's RR-F-26 discard
    # set treats SAFE_SCALAR and GENERIC_EXCLUSIVE identically, so
    # this is LABEL honesty (census/journal consumers read the true
    # class), not a routing change.
    if lang in ("markdown", "toml") or path.endswith((".md", ".toml")):
        from capybase.change_accounting import _anchor_of
        _anchors = {_anchor_of(getattr(o, "line", "")) for o in missing}
        if len(_anchors) <= 1:
            return "SAFE_SCALAR"
    # .stderr files (compiler diagnostic snapshots).
    if path.endswith(".stderr"):
        return "SAFE_SCALAR"

    # GENERIC_EXCLUSIVE: unrecognized exclusive shape. Default to the
    # current behavior (PASS) — the model made a defensible choice.
    return "GENERIC_EXCLUSIVE"


class PreservationHeuristicValidator:
    """Detect when a candidate copies one side verbatim and drops the other.

    Copying one side wholesale is a strong signal the model didn't actually
    merge — it picked a winner. We flag it so risk policy can retry/escalate.
    """

    name = "preservation_heuristic"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        cur = ctx.unit.current.text.strip()
        rep = ctx.unit.replayed.text.strip()
        resolved = ctx.candidate.resolved_text.strip()
        copied_current = bool(cur) and resolved == cur
        copied_replayed = bool(rep) and resolved == rep
        # Empty-side copy: when the candidate is empty AND one side is empty,
        # the model resolved to the deletion side. The bool(side) guard above
        # would miss this (empty is falsy). Allow copied_one=True for the
        # empty-side case so change-accounting can classify it (it's usually
        # an exclusive choice — delete vs add — which should PASS).
        if not resolved and not cur:
            copied_current = True
        if not resolved and not rep:
            copied_replayed = True
        copied_one = copied_current or copied_replayed
        # Value-resolution fast path: when both sides preserve the same statement
        # shape and only a value diverged (a return, an assignment to the same
        # target), a verbatim copy of one side is the CORRECT resolution — the
        # base operation is preserved and the value is resolved. Don't flag it.
        # BUT only when the merge IS genuinely one-sided (copied_one) — a
        # SYNTHESIZED resolution (neither side verbatim) is NOT automatically
        # safe even for a value-resolution conflict; it could drop a side-effect
        # call. Phase 5.1: enforce the one-sided-merge contract at the carve-out.
        cf = (ctx.unit.structural_metadata or {}).get("conflict_features")
        if (
            isinstance(cf, dict)
            and cf.get("value_resolution")
            and copied_one
        ):
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity="warning",
                message="value-resolution conflict: one side's value selected (base op preserved)",
                features={
                    "copied_one_side": True,
                    "value_resolution": True,
                },
            )
        # Change accounting: "candidate == one side" is not itself proof of a
        # lost intent. The other side's base-relative changes may be already
        # present (EQUIVALENT — the copy is correct), comment-only (DEFERRED —
        # the comment pass handles them), formatting (IGNORED), or genuinely
        # missing executable code (the actionable case). Compute the SPECIFIC
        # missing obligations so the repair loop can give the model a
        # constructive counterexample ("integrate THIS line") instead of the
        # generic "you copied one side" that small models can't act on.
        #
        # When the copy is fully accounted for (no missing executable/directive
        # obligations), PASS — this is the fix for false-positive convergence
        # where copying one side IS correct (the other side's changes are all
        # present/equivalent/comment-only). When obligations are missing, carry
        # the exact missing lines in `detail` for the repair prompt.
        # RR30-09: the unsafe exclusive classes fall through to a FAILED
        # warning (the additive-missing site when the shape is mixed, the
        # generic one-side flag when the missing set is all-exclusive) —
        # the class identity rides along in features so downstream seats
        # (the convergence hatch) can decline on it instead of reading
        # validator NAMES alone. Bound at function scope: both landing
        # sites are outside the copied_one branch that computes it.
        _fallen_exclusive_class = ""
        if copied_one:
            try:
                from capybase.change_accounting import (
                    derive_missing_obligations, derive_deferred_comments,
                )
                # Use the base HUNK, not the full base file. The conflict unit's
                # base side is the ENTIRE base file (set at extraction time),
                # but current/replayed are the marker-block interiors (hunk-
                # sized). Diffing full_file → hunk produces thousands of
                # spurious "removed" lines that drown the real obligation signal.
                # The diff3-refined base hunk (already computed by the conflict
                # extractor, or re-derivable via _base_hunk_via_diff3) is the
                # correct shape: it matches the current/replayed hunk scope.
                # This mirrors _value_resolution_of's base-text derivation
                # (conflict_extractor.py:704-718).
                base_raw = ctx.unit.base.text or ""
                refined = (ctx.unit.structural_metadata or {}).get("diff3_refined")
                if isinstance(refined, dict) and refined.get("base") is not None:
                    base_raw = refined["base"]
                else:
                    from capybase.conflict_extractor import _base_hunk_via_diff3
                    base_hunk = _base_hunk_via_diff3(
                        ctx.unit.base.text or "", cur, rep)
                    if base_hunk is not None:
                        base_raw = base_hunk
                missing = derive_missing_obligations(
                    base_raw, cur, rep, resolved)
                deferred = derive_deferred_comments(
                    base_raw, cur, rep, resolved)
            except Exception:  # noqa: BLE001 — best-effort; fall back to flag
                missing, deferred = None, []
            # When ALL missing obligations are EXCLUSIVE (mutually-exclusive
            # alternatives at the same position — the candidate chose one side's
            # value for a field/type/assignment the other side changed
            # differently), copying one side is a VALID resolution: the model
            # made a defensible choice between two alternatives. PASS — there
            # are no genuinely-dropped ADDITIONS. Only ADDITIVE missing
            # obligations (real new content the candidate lacks) warrant a
            # repair. This is the fix for exclusive-conflict convergence: the
            # heuristic no longer forces a retry on a correct either/or choice.
            additive_missing = ([o for o in missing if not o.exclusive]
                                if missing is not None else None)
            if missing is not None and not additive_missing:
                # The copy is fully accounted for — either no missing
                # obligations at all, or all missing ones are EXCLUSIVE
                # (mutually-exclusive alternatives where the model's choice is
                # defensible).
                all_excl = bool(missing) and all(o.exclusive for o in missing)
                excl_lines = ([o.line.strip() for o in missing[:8]]
                              if all_excl else [])
                if not all_excl:
                    # No missing obligations at all (or only PRESENT/comment-only).
                    # The copy is fully accounted for. CLEAR pass.
                    return VerificationCheckResult(
                        name=self.name,
                        passed=True,
                        severity="warning",
                        message=(
                            "resolved text copies one side verbatim, but every "
                            "executable change from the other side is accounted for "
                            "(present or comment-only-deferred)"
                        ),
                        detail={
                            "copied_current": copied_current,
                            "copied_replayed": copied_replayed,
                            "change_accounting": "all_accounted_for",
                            "deferred_comments": len(deferred),
                        },
                        features={
                            "copied_one_side": True,
                            "copied_current_side": copied_current,
                            "copied_replayed_side": copied_replayed,
                            "change_accounted": True,
                            "preservation_result": "clear",
                        },
                    )
                # All missing obligations are EXCLUSIVE. Apply proof-class
                # classification: not all exclusive choices are equally safe.
                # The review feedback (Phase 5) correctly identifies that
                # version bumps, struct field types, import restructures, and
                # delete-vs-add are fundamentally different merge problems.
                proof_class = _classify_exclusive_choice(ctx, missing)
                # RR30-09: the unsafe classes fall through to a FAILED
                # warning below — the class identity rides along so the
                # hatch can decline on it, not on validator names.
                _fallen_exclusive_class = proof_class
                if proof_class in ("DELETE_MODIFY", "STRUCTURAL_CODE"):
                    # Unsafe exclusive: the choice may violate branch intent.
                    # Not auto-passed. Nothing is additive here by
                    # construction, so control goes past the additive-missing
                    # path to the generic flag at the end of the check: a
                    # failed warning carrying the class, which the hatch
                    # declines on.
                    pass  # fall through to the warning below
                else:
                    # Safe exclusive (SAFE_SCALAR or GENERIC_EXCLUSIVE):
                    # the model made a defensible choice. PASS — there are no
                    # genuinely-dropped ADDITIONS. preservation_result =
                    # CHOICE_REQUIRED so downstream consumers know this is an
                    # auditable choice, not proof of semantic correctness.
                    return VerificationCheckResult(
                        name=self.name,
                        passed=True,
                        severity="warning",
                        message=(
                            "resolved text copies one side verbatim, but every "
                            "executable change from the other side is an "
                            f"exclusive choice ({proof_class})"
                        ),
                        detail={
                            "copied_current": copied_current,
                            "copied_replayed": copied_replayed,
                            "change_accounting": "choice_required",
                            "exclusive_choices": excl_lines,
                            "exclusive_proof_class": proof_class,
                            "deferred_comments": len(deferred),
                        },
                        features={
                            "copied_one_side": True,
                            "copied_current_side": copied_current,
                            "copied_replayed_side": copied_replayed,
                            "change_accounted": True,
                            "preservation_result": "choice_required",
                            "exclusive_proof_class": proof_class,
                        },
                    )
            if additive_missing:
                # Actionable: name the specific obligations so the model can
                # act on them. Separate ADDITIONS (lines to add) from
                # DELETIONS (lines the other side removed that the candidate
                # still has — should be deleted). EXCLUSIVE obligations already
                # PASSED above.
                add_lines = [o.line.strip() for o in additive_missing
                             if o.operation == "added"][:8]
                del_lines = [o.line.strip() for o in additive_missing
                             if o.status == "DROPPED_DELETION"][:8]
                missing_lines = add_lines + del_lines  # backwards-compatible
                any_exclusive = any(o.exclusive for o in missing)
                copied_label = "CURRENT" if copied_current else "REPLAYED"
                other_label = "REPLAYED" if copied_current else "CURRENT"
                if any_exclusive:
                    conflict_type = "mixed"
                    action = ("Some are mutually-exclusive choices (keep or "
                              "switch) and some are changes to apply.")
                elif del_lines and not add_lines:
                    conflict_type = "deletion"
                    action = "remove the line(s) below from the candidate"
                elif del_lines and add_lines:
                    conflict_type = "mixed_add_del"
                    action = ("add the marked additions AND remove the marked "
                              "deletions from the candidate")
                else:
                    conflict_type = "additive"
                    action = "integrate them into the candidate"
                # Sprint-19 P2, churn-aware heuristic: when the loser side's
                # ONLY unaccounted churn is a pure deletion of base content
                # (no additions, no exclusive choices), a verbatim copy of
                # the other side PASSES — a deletion-only loser churn is
                # more likely superseded than one adding functionality
                # (tokio-0037: oracle == current verbatim; the heuristic's
                # forced retries degraded into syntax errors and the case
                # escalated). The file-level gates still run: the
                # side-collapse guard adjudicates both-rewrite shapes and
                # Phase 2 compiles the spliced buffer. Gated by
                # validation.preservation_deletion_carveout.
                if (conflict_type == "deletion"
                        and ctx.config.preservation_deletion_carveout):
                    return VerificationCheckResult(
                        name=self.name,
                        passed=True,
                        severity="warning",
                        message=(
                            f"resolved text copies {copied_label} verbatim; "
                            f"{other_label}'s only unaccounted change is a "
                            f"pure deletion of base content (likely "
                            f"superseded)"
                        ),
                        detail={
                            "copied_current": copied_current,
                            "copied_replayed": copied_replayed,
                            "deletion_lines": del_lines,
                            "deletion_count": len(del_lines),
                            "copied_side": copied_label.lower(),
                            "conflict_type": conflict_type,
                        },
                        features={
                            "copied_one_side": True,
                            "copied_current_side": copied_current,
                            "copied_replayed_side": copied_replayed,
                            "change_accounted": True,
                            "preservation_result": "deletion_superseded",
                        },
                    )
                return VerificationCheckResult(
                    name=self.name,
                    passed=False,
                    severity="warning",
                    message=(
                        f"resolved text copies {copied_label} verbatim, but "
                        f"{other_label} has unaccounted changes ({conflict_type})"
                    ),
                    detail={
                        "copied_current": copied_current,
                        "copied_replayed": copied_replayed,
                        "missing_lines": missing_lines,
                        "addition_lines": add_lines,
                        "deletion_lines": del_lines,
                        "missing_count": len(additive_missing),
                        "copied_side": copied_label.lower(),
                        "conflict_type": conflict_type,
                        "action": action,
                        "deferred_comments": len(deferred),
                        # RR30-09: VerificationWarning carries DETAIL (the
                        # check-result features are dropped at this boundary)
                        # — the class rides here for the hatch.
                        "exclusive_proof_class": _fallen_exclusive_class or "",
                    },
                    features={
                        "copied_one_side": True,
                        "copied_current_side": copied_current,
                        "copied_replayed_side": copied_replayed,
                        "change_accounted": False,
                        "conflict_exclusive": False,
                        # RR30-09: the exclusive-choice class when the
                        # fall-through brought us here (empty for the
                        # genuinely-mixed shape) — the hatch's
                        # decline set reads THIS, not validator names.
                        "exclusive_proof_class":
                            _fallen_exclusive_class or "",
                    },
                )
            # missing is None (change-accounting failed) → fall back to flag.
        # For genuine merges (not copied_one), run the extended change-
        # accounting that checks BOTH sides' additions against the candidate.
        # This catches compile-valid wrong merges where the model silently
        # drops a branch's contribution from a synthesized merge.
        if not copied_one:
            try:
                from capybase.change_accounting import derive_missing_obligations
                base_raw = ctx.unit.base.text or ""
                refined = (ctx.unit.structural_metadata or {}).get("diff3_refined")
                if isinstance(refined, dict) and refined.get("base") is not None:
                    base_raw = refined["base"]
                else:
                    from capybase.conflict_extractor import _base_hunk_via_diff3
                    base_hunk = _base_hunk_via_diff3(base_raw, cur, rep)
                    if base_hunk is not None:
                        base_raw = base_hunk
                genuine_missing = derive_missing_obligations(
                    base_raw, cur, rep, resolved)
                if genuine_missing:
                    # The genuine merge dropped branch changes. Produce an
                    # advisory warning with specific line-level detail (for
                    # the BothSidesRepresentedValidator and the jury to use).
                    # Use passed=True so this doesn't force a retry — the
                    # BothSidesRepresentedValidator already handles genuine
                    # merges with its own retry budget. The detail enriches
                    # the warning for auditability.
                    add_lines = [o.line.strip() for o in genuine_missing
                                 if o.operation == "added"][:8]
                    return VerificationCheckResult(
                        name=self.name,
                        passed=True,
                        severity="warning",
                        message=(
                            f"genuine merge may have dropped {len(genuine_missing)} "
                            f"branch change(s) from "
                            f"{', '.join(set(o.side for o in genuine_missing))}"
                        ),
                        detail={
                            "copied_current": False,
                            "copied_replayed": False,
                            "missing_lines": add_lines,
                            "genuine_merge_dropped": True,
                            "missing_count": len(genuine_missing),
                        },
                        features={
                            "copied_one_side": False,
                            "change_accounted": True,
                            "genuine_merge_dropped": True,
                        },
                    )
            except Exception:  # noqa: BLE001 — best-effort
                pass
        message = (
            "resolved text copies one side verbatim"
            if copied_one
            else "resolved text differs from both sides"
        )
        return VerificationCheckResult(
            name=self.name,
            passed=not copied_one,
            severity="warning",
            message=message,
            detail={
                "copied_current": copied_current,
                "copied_replayed": copied_replayed,
                # RR30-09: this flag is where an ALL-exclusive unsafe
                # class lands (additive_missing is empty by definition
                # in that shape) — without the class here the hatch
                # would read a bare name and accept the escalation
                # candidate.
                "exclusive_proof_class": _fallen_exclusive_class or "",
            },
            features={
                "copied_one_side": copied_one,
                "copied_current_side": copied_current,
                "copied_replayed_side": copied_replayed,
                "exclusive_proof_class": _fallen_exclusive_class or "",
            },
        )


class BothSidesRepresentedValidator:
    """Cheap necessary condition for semantic conflict-freedom.

    The expensive formulation (SafeMerge) treats merge as a 4-program relation:
    a candidate M is semantically conflict-free only if, wherever a side diverged
    from base, M carries that side's change. Building the product program to
    *prove* that is out of scope, but there is a cheap *necessary* condition
    capybase can check deterministically: a valid combination must contain at
    least one distinctive TOKEN from EACH side that added content (RR29-39
    honesty note: the enforced condition is token-granular — one incidental
    token hit, not a line, marks the side represented; a merge dropping a
    multi-line side addition over one shared type name passes here.
    Deliberately weak: this validator biases toward retry, and the risk
    engine weighs it with the preservation and intent-coverage signals
    rather than gating on it alone). A merge that
    silently drops a side's additions violates §5.1 by construction.

    This complements :class:`PreservationHeuristicValidator`, which only catches
    *verbatim* copies. A candidate can tweak one side (so it no longer matches
    that side verbatim) while still omitting the other side's additions entirely
    — the copy heuristic misses that, but this check flags it.

    Pure token-set logic (no I/O, no parser). A side that only DELETED base
    content (no additions) imposes no requirement here, so pure-deletion sides
    don't trip false positives. Severity ``warning`` (bias toward retry, like the
    copy heuristic) — it's a necessary-not-sufficient signal, so it feeds the
    risk/retry engine rather than hard-rejecting.
    """

    name = "both_sides_represented"

    @staticmethod
    def _token_set(text: str, lang: str | None = None) -> set[str]:
        """Word-tokens of a side, for distinctive-addition matching.

        Matching at LINE granularity is too coarse for line-*modifications*: if
        a side's addition is a modified version of an existing line (e.g.
        appending an element to a list), the whole modified line is treated as
        the "addition" and the merge's different-but-related line won't match
        it. Token granularity recognizes that a merge carrying ``scheduler``
        represents a side that changed the line to add ``scheduler``, even
        though the surrounding punctuation/formatting differs.

        ``\\w+`` (underscores included by default) extracts identifier-like
        tokens, ignoring brackets/quotes/commas/operators — so the distinctive
        *content* a side added (a new element, a new symbol) is what's matched,
        not incidental formatting. Splitting on whitespace alone would keep
        ``"scheduler"]`` as one token and miss the match against a merge that
        wrote ``"scheduler",``.

        COMMENTS and STRING LITERALS are blanked first — the UNIT'S
        LANGUAGE selects the comment style (RR-N-07: the old
        language-omitted call rode the lexer's Family-B default, so for
        every Family-A unit ``//`` and ``/* */`` comments were NOT
        blanked — a dropped symbol named in a comment read as
        represented — while ``#include``/``#[derive]`` directives WERE
        blanked as comments, making dropped directives unflaggable;
        unknown languages keep the Family-B default). Without blanking,
        a side's distinctive addition that was DROPPED from the code but
        survived in a comment or string satisfied the "represented"
        check → a false PASS (silent data loss). Mirrors the
        comment/string blanking in :func:`structural.referenced_symbols`.
        """
        from capybase.adapters.structural import _blank_text_strings, _blank_comments
        blanked = _blank_text_strings(text or "")
        blanked = _blank_comments(blanked, lang)
        return set(re.findall(r"\w+", blanked))

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        # Value-resolution fast path: when both sides preserve the same statement
        # shape and only a value diverged (a return, an assignment to the same
        # target), a one-sided merge (picking either side's value) is the correct
        # resolution — the base operation is preserved. The token-set "both sides
        # represented" pressure is wrong here (two return values or two assignments
        # to the same target don't compose), so don't flag a dropped side.
        # Value-resolution fast path (Phase 5.1 contract enforcement): only
        # suppress the both-sides-represented check when the candidate IS a
        # one-sided merge (verbatim copy of one side). A SYNTHESIZED resolution
        # (neither side verbatim) is NOT automatically safe even for a value-
        # resolution conflict — it could drop a side-effect call. The carve-out
        # relieves the token-set pressure that's wrong for two-values-same-target,
        # but only when the merge genuinely picked one value.
        cur_text = (ctx.unit.current.text or "").strip()
        rep_text = (ctx.unit.replayed.text or "").strip()
        resolved_text = (ctx.candidate.resolved_text or "").strip()
        copied_one = (
            (bool(cur_text) and resolved_text == cur_text)
            or (bool(rep_text) and resolved_text == rep_text)
        )
        cf = (ctx.unit.structural_metadata or {}).get("conflict_features")
        if (
            isinstance(cf, dict)
            and cf.get("value_resolution")
            and copied_one
        ):
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity="warning",
                message="value-resolution conflict: base operation preserved, value/expression resolved",
                detail={"value_resolution": cf["value_resolution"]},
                features={
                    "dropped_a_side": False,
                    "value_resolution": True,
                },
            )
        _bsr_lang = getattr(ctx.unit, "language", None)
        base = self._token_set(ctx.unit.base.text, _bsr_lang)
        cur = self._token_set(ctx.unit.current.text, _bsr_lang)
        rep = self._token_set(ctx.unit.replayed.text, _bsr_lang)
        merged = self._token_set(ctx.candidate.resolved_text, _bsr_lang)
        # Distinctive additions: tokens a side added that weren't in base.
        cur_added = cur - base
        rep_added = rep - base
        # A side is "represented" if either it added nothing (pure deletion — no
        # requirement) or the merge carries at least one of its added tokens.
        cur_missing = bool(cur_added) and not (cur_added & merged)
        rep_missing = bool(rep_added) and not (rep_added & merged)
        dropped = cur_missing or rep_missing
        return VerificationCheckResult(
            name=self.name,
            passed=not dropped,
            severity="warning",
            message=(
                "resolved text drops a side's additions"
                if dropped
                else "resolved text represents both sides' additions"
            ),
            detail={
                "current_additions_dropped": cur_missing,
                "replayed_additions_dropped": rep_missing,
            },
            features={
                "dropped_a_side": dropped,
                "dropped_current_additions": cur_missing,
                "dropped_replayed_additions": rep_missing,
            },
        )


class IntentCoverageValidator:
    """Deterministic per-side structural-intent coverage.

    The hard coverage guarantee: of the logical units (function/method/class/
    field) each side ADDED beyond base, the resolution must preserve at least a
    configured fraction. Computed via the abstract parser's ``enumerate_entities`` — no
    LLM, fully deterministic. Complements the LLM critic: where the critic is a
    qualitative judge (uncertain, degrades silently), this is a quantitative
    floor ("2/3 replayed-side units preserved → ratio 0.67") that fires even
    when the critic is skipped or returns a low-confidence pass.

    Warning severity (feeds the critic retry path, same as the other soft drops).
    Only fires when a side added ≥1 structural entity, so value-only conflicts
    (e.g. changing a constant) are unaffected — the token-set
    :class:`BothSidesRepresentedValidator` remains the backstop there.
    Inert when the structural parser is unavailable for the language.
    """

    name = "intent_coverage"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        unit = ctx.unit
        lang = unit.language
        floor = ctx.config.min_preservation_ratio
        if not floor or not has_structural_tooling(lang):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="intent coverage skipped (disabled or unsupported language)",
                features={"intent_coverage_checked": False},
            )
        try:
            from capybase.adapters import structural
        except Exception:  # noqa: BLE001
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="intent coverage skipped (parser unavailable)",
                features={"intent_coverage_checked": False},
            )
        if not structural.is_available(lang):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=f"intent coverage skipped (no {lang} grammar)",
                features={"intent_coverage_checked": False},
            )
        base = unit.base.text or ""
        cur = unit.current.text or ""
        rep = unit.replayed.text or ""
        resolved = ctx.candidate.resolved_text or ""
        cur_cov = structural.preservation_coverage(base, cur, resolved, lang)
        rep_cov = structural.preservation_coverage(base, rep, resolved, lang)
        if cur_cov is None or rep_cov is None:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="intent coverage skipped (parse failed)",
                features={"intent_coverage_checked": False},
            )
        # A side below the floor (and it added something) is a coverage failure.
        cur_bad = cur_cov.added > 0 and cur_cov.ratio < floor
        rep_bad = rep_cov.added > 0 and rep_cov.ratio < floor
        failed = cur_bad or rep_bad
        dropped_names = []
        if cur_bad:
            dropped_names += [f"current:{e.kind} '{e.name}'" for e in cur_cov.dropped]
        if rep_bad:
            dropped_names += [f"replayed:{e.kind} '{e.name}'" for e in rep_cov.dropped]
        return VerificationCheckResult(
            name=self.name,
            passed=not failed,
            severity="warning",
            message=(
                f"intent coverage below floor ({floor:.0%}): dropped "
                f"{', '.join(dropped_names)}"
                if failed
                else "intent coverage above floor for both sides"
            ),
            detail={
                "current_ratio": cur_cov.ratio,
                "current_preserved": cur_cov.preserved,
                "current_total": cur_cov.added,
                "replayed_ratio": rep_cov.ratio,
                "replayed_preserved": rep_cov.preserved,
                "replayed_total": rep_cov.added,
                "dropped": dropped_names,
            },
            features={
                "intent_coverage_checked": True,
                "intent_coverage_failed": failed,
                "current_preservation_ratio": cur_cov.ratio,
                "replayed_preservation_ratio": rep_cov.ratio,
            },
        )


class UnattributedCodeValidator:
    """Deterministic spurious-addition guard.

    The INVERSE of :class:`IntentCoverageValidator`: where coverage checks that
    no side's unit was DROPPED, this checks that the merge added no unit present
    in NONE of the three sides — a hallucinated helper, an extra branch, a
    synthesized function. LLMs add "helpful" logic no side asked for; this is the
    only check for surplus code, completing the "neither dropped nor spurious"
    guarantee. Computed via the abstract parser's ``unattributed_entities`` (no LLM).

    Warning severity (feeds the retry path, like the other soft signals). A unit
    is "unattributed" if its NAME appears in none of base/current/replayed — so a
    legitimate extracted helper (genuinely needed but newly named) also flags;
    the model can justify keeping it on retry, and the message names the specific
    unit so a human can judge. Inert when the structural parser is unavailable for the language.
    """

    name = "unattributed_code"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        unit = ctx.unit
        lang = unit.language
        if not has_structural_tooling(lang):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="unattributed code skipped (unsupported language)",
                features={"unattributed_code_checked": False},
            )
        try:
            from capybase.adapters import structural
        except Exception:  # noqa: BLE001
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="unattributed code skipped (parser unavailable)",
                features={"unattributed_code_checked": False},
            )
        if not structural.is_available(lang):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=f"unattributed code skipped (no {lang} grammar)",
                features={"unattributed_code_checked": False},
            )
        unattributed = structural.unattributed_entities(
            unit.base.text or "", unit.current.text or "",
            unit.replayed.text or "", ctx.candidate.resolved_text or "", lang,
        )
        if unattributed is None:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="unattributed code skipped (parse failed)",
                features={"unattributed_code_checked": False},
            )
        names = ", ".join(f"{e.kind} '{e.name}'" for e in unattributed)
        failed = bool(unattributed)
        return VerificationCheckResult(
            name=self.name,
            passed=not failed,
            severity="warning",
            message=(
                f"unattributed code: {len(unattributed)} unit(s) in the merge "
                f"appear in neither side: {names}"
                if failed
                else "no unattributed code"
            ),
            detail={"unattributed": [e.name for e in unattributed]},
            features={
                "unattributed_code_checked": True,
                "unattributed_code_count": len(unattributed),
            },
        )


class ObligationValidator:
    """Side-obligation contract (#3): a candidate must preserve each side's edits.

    Derives per-side obligations (what each side added/changed/removed vs base)
    via :func:`capybase.obligations.extract_obligations` and checks the candidate
    carries them. This is the additive layer the token-set/verbatim heuristics
    structurally miss:

    - a side **modified an existing line** (no new distinctive token) —
      :class:`BothSidesRepresentedValidator` (token-set) sees no "addition" and
      passes; this validator flags a resolution that **reverted** the edit to base;
    - a side **added a whole line** that the merge dropped — caught here at line
      granularity (complements the token-set check, which a reformatting can
      defeat).

    A deliberate deletion (a side's ``removed`` obligation) is HONORED, not
    required — flagging a clean delete would conflict with the modify/delete
    machinery. Pure line-diff logic (no I/O, no parser). Severity ``warning``
    (a necessary-not-sufficient signal → feeds retry, like the copy heuristic).

    Gated by ``config.reject_if_drops_obligation`` (default on).
    """

    name = "obligation"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        from capybase.obligations import (
            extract_obligations,
            obligations_satisfied,
        )

        obligations = extract_obligations(ctx.unit)
        # An unchanged-on-both-sides conflict (or one with no load-bearing edits)
        # imposes no obligation — pass cleanly so the validator is a no-op there.
        if obligations.current.empty and obligations.replayed.empty:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="no side obligations (both sides unchanged)",
                features={"obligation_checked": False},
            )
        satisfied, dropped = obligations_satisfied(
            obligations, ctx.candidate.resolved_text or ""
        )
        cur_drops = [d for d in dropped if d.startswith("CURRENT")]
        rep_drops = [d for d in dropped if d.startswith("REPLAYED")]
        return VerificationCheckResult(
            name=self.name,
            passed=satisfied,
            severity="warning",
            message=(
                "resolved text drops a side obligation"
                if dropped
                else "resolved text preserves both sides' obligations"
            ),
            detail={"dropped_obligations": dropped[:8]},
            features={
                "obligation_checked": True,
                "dropped_obligation": bool(dropped),
                "dropped_current_obligation": bool(cur_drops),
                "dropped_replayed_obligation": bool(rep_drops),
            },
        )


#: RR17-12: the `key =` / `key:` presence shape — the extractor's own
#: law (future_obligations._KEY_RE), re-flagged MULTILINE: the recount
#: runs finditer over the whole buffer where the extractor matches
#: line-wise, so a widening of the extractor's grammar flows through.
_KEY_PRESENCE_RE = re.compile(_EXTRACTOR_KEY_RE.pattern, re.MULTILINE)


class FutureObligationValidator:
    """Future-obligation contract (#idea 7): a candidate must keep symbols later
    source commits depend on.

    Mirrors :class:`ObligationValidator` (the side-obligations check) but for
    FUTURE obligations — symbols/imports/keys derived from later replayed commits'
    patches (what the rest of the source branch expects to still exist). The
    obligations are derived orchestrator-side (they need git + a history plan, which
    :class:`VerificationContext` doesn't carry — the :class:`DependencyPreservationValidator`
    injection pattern) and injected via :meth:`set_obligations` before each verify.

    Severity ``warning`` (the ObligationValidator precedent): feeds retry via the
    risk engine, like any other validator warning — NOT a hard reject. This makes a
    candidate that fails future obligations look like any other failed validator
    result: retryable, explainable, calibratable. The features it emits
    (``future_obligation_count`` etc.) flow to risk, accept reports, dry-run, and
    calibration uniformly.
    """

    name = "future_obligation"

    def __init__(self) -> None:
        # Per-unit mutable state: the orchestrator sets the obligations before
        # each verify() call (derived from the unit's snapshot, #idea 5). None
        # when no future obligations apply (the validator is a no-op).
        self._obligations = None

    def set_obligations(self, obligations) -> None:
        """Inject the per-unit FutureObligations (or None for a no-op).

        Called by the orchestrator before verify(); the obligations come from the
        unit's memoized HistoryDecisionContext snapshot (so the git patch-fetch
        runs once per unit, not per verify call).
        """
        self._obligations = obligations

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        from capybase.future_obligations import obligations_satisfied

        obls = self._obligations
        if obls is None or obls.empty:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="no future obligations (no later commits depend on this region)",
                features={"future_obligation_count": 0, "future_obligation_dropped_count": 0},
            )
        satisfied, dropped = obligations_satisfied(obls, ctx.candidate.resolved_text or "")
        # Split the dropped symbols by obligation kind for the feature spine.
        required = obls.required_symbols
        expected_keys = obls.expected_keys
        return VerificationCheckResult(
            name=self.name,
            passed=satisfied,
            severity="warning",
            message=(
                "resolution drops symbol(s) a later commit needs"
                if dropped
                else "resolution preserves all future obligations"
            ),
            detail={"dropped_symbols": dropped[:16]},
            features={
                "future_obligation_count": len(obls.obligations),
                "future_obligation_dropped_count": len(dropped),
                "future_obligation_dropped_symbols": ",".join(sorted(dropped))[:200],
                "future_obligation_dropped_imports": len(
                    [o for o in obls.obligations if o.kind == "import" and o.symbol in dropped]
                ),
                # RR17-12: count keys GENUINELY absent from the
                # resolved text — the old `if not satisfied` guard
                # (a BOOL about required SYMBOLS) attributed EVERY
                # expected key as dropped whenever one deprecated
                # symbol legitimately vanished (probe: port+host
                # intact, metric said 2). The blueprint's hardcoded
                # 0 rejected — it kills the metric; the honest count
                # re-checks each key's presence with the same
                # `key =`/`key:` shape the extractor keyed on.
                "future_obligation_dropped_keys": len(expected_keys - {
                    m.group(1)
                    for m in _KEY_PRESENCE_RE.finditer(
                        ctx.candidate.resolved_text or "")
                }),
            },
        )


class DependencyPreservationValidator:
    """SafeMerge necessary-condition: don't drop a base dependency.

    The verification-time complement to the prompt-time dependency context (P1).
    Both-sides-represented ensures a side's *additions* survive, but neither it
    nor any validator catches the Rover/WizardMerge failure mode where the merge
    silently removes a dependency that BASE and both sides relied on — e.g. the
    model drops a ``validate(input)`` call, a safety check, or a resource release
    that base + both edited sides all kept. That is a semantic regression the
    syntactic validators are structurally blind to.

    SafeMerge's full condition (build a 4-program product relation and prove
    conflict-freedom for every input/output) is out of scope, but there is a
    cheap deterministic *necessary* condition: if BASE references a symbol that
    has an in-repo definition, and NEITHER side removed it, then a valid merge
    must still reference it. Dropping it can't be justified by either branch's
    change, so the merge is suspect.

    Severity ``warning`` — a necessary-not-sufficient signal, so it feeds the
    risk/retry engine rather than hard-rejecting (a symbol name can legitimately
    appear in the resolution under a different spelling the heuristic misses).
    Inert by default: it only runs when the orchestrator registers it with slice
    config (search globs + repo root). When no in-repo definitions are found it
    records no warning — it can't flag a drop it never located.
    """

    name = "referenced_symbol_dropped"

    def __init__(
        self,
        slice_search_globs: list[str] | None = None,
        slice_repo_root: str | None = None,
        max_symbols: int = 12,
    ) -> None:
        self.slice_search_globs = slice_search_globs or ["**/*.py", "**/*.rs"]
        self.slice_repo_root = slice_repo_root
        self.max_symbols = max_symbols

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        lang = ctx.unit.language
        if not has_structural_tooling(lang):
            return self._pass("dependency check skipped (unsupported language)")
        try:
            from capybase.adapters import structural
        except Exception:  # noqa: BLE001
            return self._pass("dependency check skipped (structural adapter absent)")

        base_text = ctx.unit.base.text or ""
        cur_text = ctx.unit.current.text or ""
        rep_text = ctx.unit.replayed.text or ""
        merged_text = ctx.candidate.resolved_text or ""

        base_refs = set(_referenced_symbols(base_text, lang))
        if not base_refs:
            return self._pass("base references no symbols")

        # Only symbols that have an IN-REPO definition can be meaningfully
        # flagged — a stdlib/builtin drop is undetectable without resolution,
        # and flagging it would be pure false positive. So resolve base refs to
        # those with a definition, capped to keep the check cheap.
        globs = self._abs_globs()
        try:
            # RR39-20: SORTED before the cap — set iteration order is
            # hash-salt-randomized, so list(base_refs)[:12] sampled a
            # different arbitrary population per process: a candidate
            # dropping one referenced symbol warned in one process and
            # passed in the next, and dropped_symbol_count (a
            # calibration feature) carried hash-seed noise.
            snippets = structural.find_symbol_definitions(
                sorted(base_refs)[: self.max_symbols], globs, lang,
                max_per=1
            )
        except Exception:  # noqa: BLE001
            return self._pass("dependency check skipped (slice failed)")
        defined = {s.reason for s in snippets}
        if not defined:
            # No base dependency has a resolvable definition — can't flag a drop.
            return self._pass("no in-repo dependency definitions found")

        merged_tokens = set(_referenced_symbols(merged_text, lang))
        # A symbol is "dropped" if: base referenced it, it has an in-repo
        # definition, NEITHER side removed it (so the drop isn't a branch's
        # intent), and the merge no longer references it.
        cur_tokens = set(_referenced_symbols(cur_text, lang))
        rep_tokens = set(_referenced_symbols(rep_text, lang))
        kept_by_both = base_refs & cur_tokens & rep_tokens
        dropped: list[str] = []
        for sym in sorted(defined):
            if sym in kept_by_both and sym not in merged_tokens:
                dropped.append(sym)

        if not dropped:
            return self._pass("all in-repo base dependencies preserved")
        return VerificationCheckResult(
            name=self.name,
            passed=False,
            severity="warning",
            message=(
                f"resolved text drops base-referenced symbol(s) neither side "
                f"removed: {', '.join(dropped)}"
            ),
            detail={"dropped_symbols": dropped},
            features={
                "dropped_referenced_symbol": True,
                "dropped_symbol_count": len(dropped),
            },
        )

    def _pass(self, msg: str) -> VerificationCheckResult:
        return VerificationCheckResult(
            name=self.name,
            passed=True,
            severity="warning",
            message=msg,
            features={
                "dropped_referenced_symbol": False,
                "dropped_symbol_count": 0,
            },
        )

    def _abs_globs(self) -> list[str]:

        if not self.slice_repo_root:
            return self.slice_search_globs
        return [
            g if os.path.isabs(g) else os.path.join(self.slice_repo_root, g)
            for g in self.slice_search_globs
        ]


def _referenced_symbols(text: str, language: str) -> list[str]:
    """Identifier extraction shared with the structural adapter.

    Delegates to ``structural.referenced_symbols`` so the validator and the
    context-builder slicer agree on what counts as a "reference". Imported
    lazily; returns an empty list if the adapter is unavailable.
    """
    try:
        from capybase.adapters import structural
    except Exception:  # noqa: BLE001
        return []
    return structural.referenced_symbols(text, language)


_ENGINE_FAILURE_WORDS = {
    # the three reasons a reply is cut (the adapter's
    # TRUNCATED_FINISH): the words named one of them, and a reply
    # stopped by the server's own cap or a content filter read as a
    # length limit
    "truncated": "no usable answer — the response was stopped before it "
                 "was complete (finish_reason: length, max_tokens or "
                 "content_filter)",
    "empty": "no usable answer — the response was empty",
    "parse_failed": "no usable answer — the response did not parse",
    # a transport/endpoint failure never reached the model (the engine
    # stamps it needs_human=False; the recovery bullet still reads it)
    "request_failed": "no usable answer — the request failed: a "
                      "transport/endpoint error, not a model verdict",
}


class NeedsHumanValidator:
    name = "needs_human"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        nh = bool(ctx.candidate.needs_human)
        # TRIAL-R41 fix 12: the engine stamps needs_human on its own
        # failed candidates (truncated / empty / unparseable output) —
        # three of tikv-0015's four "model self-reported needs_human"
        # rejections were length truncations the model never reported
        kind = getattr(ctx.candidate, "failure_kind", "") or ""
        message = (_ENGINE_FAILURE_WORDS.get(
                       kind, "model self-reported needs_human=true")
                   if nh else "model did not request human")
        return VerificationCheckResult(
            name=self.name,
            passed=not nh,
            severity="error",
            message=message,
            # the routing feature keeps its meaning (recovery and the
            # strict modes key on it); only the words change
            features={"model_needs_human": nh,
                      "engine_failure": kind if nh and kind in
                      _ENGINE_FAILURE_WORDS else ""},
        )


class VerifierModelValidator:
    """LLM critic that checks a resolution preserves BOTH sides' intent.

    This is the verifier-model seam (Proposer-Critic): every
    other validator is syntactic/structural — conflict markers, splice scope,
    AST preservation, syntax, LSP diagnostics, one-side-copy heuristic. None can
    catch a merge that parses cleanly but *semantically drops a side's intent*
    (e.g. it omits a guard one branch added). An LLM judge is the one check for
    that, run on the same black-box API client already in the orchestrator.

    Cost & safety contract:

    - **Opt-out.** Runs by default (``enable_verifier_model`` defaults True —
      it's the only check for silently-dropped intent). Set false to disable.
      The gate is read from ``ctx.config`` so it mirrors the LSP/shadow wiring.
    - **Graceful degrade.** Any failure to call the client or parse the verdict
      yields ``verifier_checked=False`` and ``passed=True`` — a flaky or
      malformed critic must never crash resolution or reject a valid merge.
    - **Severity configurable.** Defaults to ``"warning"`` (bias toward
      retry/escalate, not hard-reject); strict deployments set ``"error"``.

    The client is injected at construction (the ``Validator.verify`` protocol
    only receives a ``VerificationContext``, which carries no client).
    """

    name = "verifier_model"

    def __init__(
        self,
        client: object,
        model_name: str = "",
        *,
        json_mode: bool = True,
        max_tokens: int = 0,
        context_window: int = 0,
        prompt_builder=None,
        name_suffix: str = "",
    ) -> None:
        # ``client`` is the same LLMClient the resolution engine uses. Typed as
        # ``object`` to avoid an import cycle (adapters → ... → verification);
        # it only needs a ``complete`` method.
        self.client = client
        self.model_name = model_name
        self.json_mode = json_mode
        # Generation budget for the verdict call. Reasoning models (e.g.
        # VibeThinker/DeepSeek- style) emit a long <think> chain BEFORE the
        # JSON verdict; a fixed-small budget (the old 512) runs out mid-thought
        # (finish_reason=length) and the verdict is never produced → the critic
        # silently degrades to verifier_checked=False. Threaded from the model
        # config so it scales with the resolver's own budget. 0 = fall back to a
        # default that fits a non-reasoning model's verdict.
        self.max_tokens = max_tokens or _CRITIC_DEFAULT_MAX_TOKENS
        # The model's configured window, where the config names one: the
        # reply budget of each call is the maximum above capped by what
        # that window leaves (``_call``). Unstated (0) is no window: no
        # prompt is declined and no budget is capped.
        self.context_window = int(context_window or 0)
        # PoLL jury (§2.1): a second critic with a DIFFERENT prompt focus. The
        # default builder judges intent preservation; a jury member passes a
        # complementary builder (e.g. conflict/contradiction focus) so the union
        # of both critics' flags broadens coverage. Lazy-imported to avoid a
        # cycle (resolution_engine → ... → verification).
        self._prompt_builder = prompt_builder
        # Distinguishes jury members in features/warnings: "verifier_model" (the
        # default preservation critic) vs "verifier_model_conflict". The risk
        # engine matches the ``verifier_model*`` prefix so all jury members route
        # to the critic retry path.
        if name_suffix:
            self.name = f"verifier_model_{name_suffix}"

    def _call(self, ctx: VerificationContext, messages: list) -> "tuple[object, str]":
        """The critic's one call. Returns the response, or None with the
        reason no verdict can be read: the call failed, or the prompt
        cannot stand beside the verdict's budget inside the configured
        window, less the drift margin, and was not made. A server
        would refuse that call, and the refusal read as the critic's
        failure; the run loop's seats make the same pre-flight."""
        ptok = estimate_tokens(
            "".join(str(m.get("content") or "") for m in messages))
        # the verdict needs what a verdict needs, and never more than the
        # budget configured for it; with no window configured nothing is
        # over a window and nothing is capped (window_fits, reply_budget)
        floor = min(self.max_tokens, _CRITIC_DEFAULT_MAX_TOKENS)
        if not window_fits(ptok, floor, self.context_window):
            return None, "verifier prompt over the window; skipped"
        budget = reply_budget(ptok, output_tokens=0, window=self.context_window,
                              model_max=self.max_tokens)
        try:
            resp = self.client.complete(
                messages,
                model=self.model_name or _default_model(ctx),
                temperature=0.0,
                max_tokens=budget,
                json_mode=self.json_mode,
            )
        except Exception:  # noqa: BLE001 - degrade, never crash resolution
            return None, "verifier model call failed; skipped"
        return resp, ""

    def _build_prompt(self, unit, candidate, context):
        if self._prompt_builder is not None:
            return self._prompt_builder(unit, candidate, context)
        from capybase.resolution_engine import build_verifier_prompt
        # Phase 1 (critic guardrail): the deterministic assertion is always
        # injected — no tree writes an opt-out, so the prompt builder's own
        # default is the only switch. The validator recomputes the same
        # signal for the Phase 3 hard-backstop after parsing the verdict.
        return build_verifier_prompt(
            unit, candidate, context, assertion_enabled=True
        )

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        cfg = ctx.config
        # Activation authority: [features] llm_critic gates REGISTRATION (the
        # orchestrator only builds this validator when the feature is on) and
        # the engine's ValidationConfig mirror carries the seeded flag. A
        # config object WITHOUT the attribute (e.g. the pydantic
        # ValidationConfig section, which no longer has the field) means
        # "no opinion" — enabled.
        if not getattr(cfg, "enable_verifier_model", True):
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity=cfg.verifier_severity,
                message="verifier model disabled",
                features={"verifier_checked": False},
            )
        # S28-77 (model-when-needed audit): a DETERMINISTIC candidate is the
        # cascade's deliberate answer, produced without the model — a pristine
        # side-take "drops" the other side by definition, so an intent-preservation
        # judge has nothing to add and its calls (two critics, every validated
        # candidate) would re-introduce model cost into model-free resolutions.
        # The same provenance convention as the tiered-budget model-used check.
        if str(getattr(ctx.candidate, "provenance", "") or "").startswith(
            "deterministic"
        ):
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity=cfg.verifier_severity,
                message="deterministic candidate: intent-judging skipped",
                features={"verifier_checked": False},
            )
        from capybase.adapters.parsers import parse_resolution_json

        prompt = self._build_prompt(ctx.unit, ctx.candidate, _verifier_context(ctx))
        messages = [
            {"role": "system", "content": "You are a strict code reviewer."},
            {"role": "user", "content": prompt},
        ]
        resp, failed = self._call(ctx, messages)
        if resp is None:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity=cfg.verifier_severity,
                message=failed,
                features={"verifier_checked": False},
            )
        data, _ = parse_resolution_json(resp.text or "")
        if not data:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity=cfg.verifier_severity,
                message="verifier model returned unparseable verdict; skipped",
                features={"verifier_checked": False},
            )
        # RR57-46: stringified booleans coerce TRUTHILY — a small
        # model's {"preserves_current": "false"} read bool("false")
        # -> True, suppressing the drop flag in the pass direction;
        # and a MISSING key defaulted True, so a truncated-then-
        # repaired partial verdict also read pass. Only JSON booleans
        # (plus an explicit string table) count; any other shape —
        # including absence — is an unparseable verdict -> skip-with-
        # telemetry, never default-pass.
        def _as_bool(v: "object") -> bool:
            if isinstance(v, bool):
                return v
            if isinstance(v, str) and v.strip().lower() in (
                    "true", "false"):
                return v.strip().lower() == "true"
            raise ValueError(f"unparseable boolean: {v!r}")

        try:
            preserves_current = _as_bool(data.get("preserves_current"))
            preserves_replayed = _as_bool(data.get("preserves_replayed"))
        except ValueError:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity=cfg.verifier_severity,
                message="verifier model returned unparseable verdict; skipped",
                features={"verifier_checked": False},
            )
        # RR36-02 (RF-723): the finite wall — a "nan" string (past any
        # strict-decoder wall upstream) or a bare NaN token read NaN, and
        # risk's `NaN >= threshold` is False: a budget-exhausted critic
        # flag fell to accept instead of escalating. 0.0 keeps the
        # documented low-confidence semantics honestly.
        from capybase.numeric import finite_float
        confidence = finite_float(data.get("confidence", 0.0), 0.0)
        preserves_both = preserves_current and preserves_replayed
        dropped = []
        if not preserves_current:
            dropped.append("current")
        if not preserves_replayed:
            dropped.append("replayed")
        # Value-resolution override (Phase 5.1 contract enforcement): when both
        # sides preserved the same statement shape and only a value diverged, a
        # ONE-SIDED merge IS the correct resolution. The critic judges "did the
        # resolution preserve each side's intent?", which for a value conflict
        # means "did it keep one of the divergent values?" — picking either side
        # satisfies that. BUT only when the candidate IS genuinely one-sided
        # (verbatim copy of one side). A SYNTHESIZED resolution (neither side
        # verbatim) is NOT automatically safe even for a value-resolution — it
        # could drop a side-effect call. The critic must still judge those.
        cur_text = (ctx.unit.current.text or "").strip()
        rep_text = (ctx.unit.replayed.text or "").strip()
        resolved_text = (ctx.candidate.resolved_text or "").strip()
        copied_one = (
            (bool(cur_text) and resolved_text == cur_text)
            or (bool(rep_text) and resolved_text == rep_text)
        )
        cf = (ctx.unit.structural_metadata or {}).get("conflict_features")
        if (
            isinstance(cf, dict)
            and cf.get("value_resolution")
            and not preserves_both
            and copied_one
        ):
            preserves_both = True
            dropped = []
        # Critic guardrail telemetry — accumulates across the phases below.
        guardrail_suppressed = False
        guardrail_reason = ""
        reassessed = False
        reassessment_outcome = ""
        reassessment_evidence_verified = False
        if not preserves_both:
            from capybase.resolution_engine import (
                DeterministicPreservation,
                _deterministic_preservation,
                build_verifier_reassessment_prompt,
            )

            cur_lines, base_lines, rep_lines = _verifier_sides(ctx.unit)
            dp = _deterministic_preservation(
                ctx.unit, ctx.candidate, cur_lines, rep_lines, base_lines,
            )
            # Phase 3 — hard backstop: if the deterministic coverage is UNANIMOUSLY
            # perfect (both ratios 1.0, no dropped additions), the math definitively
            # contradicts the critic. Suppress regardless of confidence — zero
            # extra LLM calls. Never fires on a genuine drop (which lowers a ratio).
            if cfg.enable_verifier_guardrail and dp.unanimous:
                preserves_both = True
                dropped = []
                guardrail_suppressed = True
                guardrail_reason = (
                    "deterministic preservation unanimous "
                    f"(cur={dp.cur_ratio:.2f}, rep={dp.rep_ratio:.2f}, "
                    "no dropped additions)"
                )
            # Phase 2 — show-your-work reflection: the critic flagged but entity
            # coverage is high (not a clear structural drop). Demand it quote the
            # exact missing/mangled snippet; verify the citation programmatically.
            # Null/fabricated evidence squashes the flag. Skipped below the coverage
            # floor — when entities are genuinely missing, the critic is likely
            # right and a reassessment call would waste budget.
            elif (
                cfg.enable_verifier_reflection
                and getattr(dp, "structural_participated", True)
                and dp.min_ratio >= cfg.verifier_reflection_coverage_floor
            ):
                rev_ok = self._reassess(
                    ctx, data, dp,
                    build_verifier_reassessment_prompt,
                )
                reassessed = True
                if rev_ok is True:
                    # Critic revoked (null/fabricated evidence) → squash.
                    preserves_both = True
                    dropped = []
                    reassessment_outcome = "revoke"
                    reassessment_evidence_verified = True
                elif rev_ok is False:
                    # Critic held with grounded, verifiable evidence → stand.
                    reassessment_outcome = "hold"
                    reassessment_evidence_verified = True
                else:
                    # Reassessment call failed/unparseable → can't override; stand.
                    reassessment_outcome = "skip"
        return VerificationCheckResult(
            name=self.name,
            passed=preserves_both,
            severity=cfg.verifier_severity,
            message=(
                "resolution preserves both sides' intent"
                if preserves_both
                else f"verifier: resolution may drop {', '.join(dropped)} side intent"
            ),
            detail={"reason": str(data.get("reason", ""))},
            features={
                "verifier_checked": True,
                "verifier_preserves_current": preserves_current,
                "verifier_preserves_replayed": preserves_replayed,
                "verifier_confidence": confidence,
                "verifier_guardrail_suppressed": guardrail_suppressed,
                "verifier_guardrail_reason": guardrail_reason,
                "verifier_reassessed": reassessed,
                "verifier_reassessment_outcome": reassessment_outcome,
                "verifier_reassessment_evidence_verified": reassessment_evidence_verified,
            },
        )

    def _reassess(
        self,
        ctx: VerificationContext,
        original_verdict: dict,
        dp: "DeterministicPreservation | None",
        prompt_builder,
    ) -> bool | None:
        """Phase 2 show-your-work reflection (critic guardrail).

        A second LLM call demanding the critic quote the exact missing/mangled
        snippet. Returns:
        - True: the critic REVOKED (evidence null/fabricated) → squash the flag.
        - False: the critic HELD with grounded, verifiable evidence → stand.
        - None: the call failed/unparseable → can't override (stand, no telemetry
          claim).

        Evidence verification is PROGRAMMATIC (substring match against the actual
        sides + resolved text), not another model judgment — so it doesn't inherit
        the critic's bias. A snippet that isn't a verbatim substring of any side
        is fabricated → revoke. The sides are the two the reflection's prompt
        shows: text only the base carries was dropped by both, and no drop claim
        stands on it.
        """
        from capybase.adapters.parsers import parse_resolution_json

        prompt = prompt_builder(ctx.unit, ctx.candidate, original_verdict, dp)
        messages = [
            {"role": "system", "content": "You are re-examining your own verdict rigorously."},
            {"role": "user", "content": prompt},
        ]
        resp, _failed = self._call(ctx, messages)
        if resp is None:
            return None
        rdata, _ = parse_resolution_json(resp.text or "")
        if not rdata:
            return None
        accurate = bool(rdata.get("original_verdict_accurate", True))
        evidence = rdata.get("evidence_snippet")
        # If the critic revoked itself, squash.
        if not accurate:
            return True
        # If it held but provided no evidence, it can't ground the claim → squash.
        if not evidence or not str(evidence).strip():
            return True
        # Verify the evidence is a VERBATIM substring of a side or the resolved
        # text. A fabricated citation (not found anywhere) → squash. A genuine
        # snippet from a side that's absent from the resolved text → stand.
        ev = str(evidence)
        cur_lines, _base_lines, rep_lines = _verifier_sides(ctx.unit)
        resolved = ctx.candidate.resolved_text or ""
        in_resolved = ev in resolved
        in_current = ev in cur_lines
        in_replayed = ev in rep_lines
        # Grounded evidence: the snippet is real text (appears in a side) AND is
        # genuinely absent from the resolution (the drop claim is real). If it
        # appears in the resolution, the critic is wrong (it's present) → squash.
        if in_resolved:
            return True  # the "missing" text is actually present → revoke
        # Absent from resolved — is it real text from a side that should be there?
        if in_current or in_replayed:
            return False  # grounded, verifiable, genuinely absent → stand
        # No side's text → revoke. That is a citation made up whole, and also one
        # copied from the base alone: the first call shows the base, the
        # reflection's prompt does not, and text only the base carries was
        # dropped by both sides — a resolution that leaves it out drops neither.
        return True


def _verifier_sides(unit):
    """The conflict sides for the critic prompt (diff3-refined when available)."""
    refined = unit.refined_sides
    if refined is not None:
        return refined
    return unit.current.text, unit.base.text, unit.replayed.text


def _verifier_context(ctx: VerificationContext) -> "ContextBundle":
    """Rebuild a minimal ContextBundle for the critic prompt.

    The critic prompt needs the structural anchor (enclosing node) and primary
    context window. VerificationContext carries only the unit + candidate +
    config, so we reconstruct the lightweight bundle the prompt builder reads.
    """
    from capybase.context_builder import ResolveContextBuilder

    return ResolveContextBuilder().build(ctx.unit)


def _default_model(ctx: VerificationContext) -> str:
    """Best-effort model name when none was injected: read config if present."""
    cfg = getattr(ctx, "config", None)
    name = getattr(cfg, "model", None) or getattr(cfg, "model_name", None)
    return str(name) if name else "default"


# ---------------------------------------------------------------------------
# VeriGuard-style deterministic policy gate
#
# The only validator that inspects WHAT a patch introduces (every other
# validator is syntactic/structural). Statically extracts import/call facts
# from the candidate's resolved text via stdlib ast (Python only) and evaluates
# them against a configurable ruleset. Fully deterministic at runtime — no LLM,
# no execution. Tags violations onto ConflictUnit.risk_tags (the vestigial seam
# this fills) and returns a VerificationCheckResult like any validator.
# ---------------------------------------------------------------------------


@dataclass
class PolicyFacts:
    """Static facts extracted from a candidate's resolved text."""

    imports: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)


class _PolicyFactExtractor(ast.NodeVisitor):
    """ast visitor collecting imported modules and call targets (Python)."""

    def __init__(self) -> None:
        self.imports: set[str] = set()
        self.calls: set[str] = set()

    def visit_Import(self, node) -> None:  # noqa: N802 - ast convention
        for alias in node.names:
            if alias.name:
                self.imports.add(alias.name)

    def visit_ImportFrom(self, node) -> None:  # noqa: N802 - ast convention
        if node.module:
            self.imports.add(node.module)

    def visit_Call(self, node) -> None:  # noqa: N802 - ast convention
        name = _dotted_name(node.func)
        if name:
            self.calls.add(name)
        self.generic_visit(node)


def _dotted_name(node) -> str:
    """Render an ast function-reference node as a dotted name (eval, os.system)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _extract_policy_facts(text: str, language: str | None) -> PolicyFacts:
    """Extract import/call facts from Python source. Empty for other languages
    or unparseable text (the syntax validator catches syntax errors separately;
    a parse failure here must never crash the gate).

    The resolved_text is a splice FRAGMENT (the merged code replacing a conflict
    marker block), not a whole module — so it may contain a bare ``return`` or
    leading-indent statements that aren't valid at module scope. We parse it as
    a module first; on SyntaxError we retry wrapped in a dummy function body, so
    the fragment's imports and calls become extractable regardless of scope.
    """
    if language != "python" or not text:
        return PolicyFacts()

    tree = _safe_parse_fragment(text)
    if tree is None:
        return PolicyFacts()
    extractor = _PolicyFactExtractor()
    extractor.visit(tree)
    return PolicyFacts(imports=extractor.imports, calls=extractor.calls)


def _safe_parse_fragment(text: str):
    """Parse ``text`` as a Python module, tolerating splice-fragment scope.

    Thin delegate to the canonical ``value_resolution._safe_parse_fragment``
    with ``unwrap=False`` (the policy-fact extractor recurses via
    ``NodeVisitor.generic_visit``, so the wrapper module is returned as-is).
    """
    from capybase.value_resolution import _safe_parse_fragment as _canonical
    return _canonical(text, unwrap=False)


class PolicyGateValidator:
    """Deterministic safety gate over candidate import/call facts.

    Evaluates a configured ruleset (``PolicyRule``) against statically-extracted
    facts. A ``forbid_import`` rule matches when its pattern is a prefix of any
    imported module; ``forbid_call`` when its pattern is a prefix of any call
    target. Violations tag ``ConflictUnit.risk_tags`` and fail the check;
    at error severity they become hard failures that block auto-apply, at
    warning severity they ride the result's warnings.

    Cost & safety contract:

    - **Opt-in + needs rules.** Inert unless ``enable_policy_gate`` is on AND
      ``policy_rules`` is non-empty. No rules → no-op even when enabled (the
      code ships none; deployments define their own).
    - **Deterministic.** No LLM call, no execution — stdlib ast only.
    - **Graceful.** Non-Python language and unparseable text yield empty facts
      (the gate passes; syntax errors are the syntax validator's job).
    """

    name = "policy_gate"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        cfg = ctx.config
        rules = list(cfg.policy_rules or ())
        if not cfg.enable_policy_gate or not rules:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity="error",
                message="policy gate disabled or no rules configured",
                features={"policy_checked": False},
            )

        facts = _extract_policy_facts(
            ctx.candidate.resolved_text, ctx.unit.language
        )
        features: dict[str, float | int | str | bool] = {"policy_checked": True}
        violations: list[tuple[str, str, str]] = []  # (name, severity, reason)
        max_sev = "warning"  # escalate only on an error-severity violation

        def _rule_field(rule, name, default=""):
            """Read a rule field whether the rule is a PolicyRule object or a
            plain dict (rules can cross the pydantic/dataclass boundary as dicts)."""
            if isinstance(rule, dict):
                return rule.get(name, default)
            return getattr(rule, name, default)

        for rule in rules:
            kind = _rule_field(rule, "kind", "")
            pattern = _rule_field(rule, "pattern", "")
            severity = _rule_field(rule, "severity", "error")
            hit = False
            if kind == "forbid_import":
                hit = any(m == pattern or m.startswith(pattern + ".")
                          for m in facts.imports)
            elif kind == "forbid_call":
                hit = any(m == pattern or m.startswith(pattern + ".")
                          for m in facts.calls)
            if hit:
                rname = _rule_field(rule, "name", pattern)
                violations.append((
                    rname,
                    severity,
                    _rule_field(rule, "reason", "") or f"{kind} {pattern}",
                ))
                features[f"policy_{rname}_violated"] = True

        features["policy_violation_count"] = len(violations)
        if any(sev == "error" for _, sev, _ in violations):
            max_sev = "error"

        # Tag the unit's vestigial risk_tags with the violation names.
        if violations:
            existing = set(ctx.unit.risk_tags)
            for vname, _, _ in violations:
                existing.add(f"policy:{vname}")
            ctx.unit.risk_tags = sorted(existing)

        # a finding fails the check whatever its severity: the engine
        # drops a passing check before the warnings list, and only the
        # severity decides hard failure from warning (the file's law)
        passed = not violations
        msg = (
            "policy gate: " + "; ".join(reason for _, _, reason in violations)
            if violations else "policy gate: no violations"
        )
        return VerificationCheckResult(
            name=self.name,
            passed=passed,
            severity=max_sev,
            message=msg,
            detail={"violations": [{"name": n, "severity": s, "reason": r}
                                   for n, s, r in violations]},
            features=features,
        )


# ---------------------------------------------------------------------------
# LLM code-smell detection
#
# A cheap pre-test quality filter for smells common in LLM-generated code,
# detected statically via stdlib ast. A sibling of the policy gate: same
# fragment-tolerant parsing (_safe_parse_fragment), same NodeVisitor pattern,
# same Validator -> VerificationCheckResult protocol. Only the AST-clean smells
# are implemented; dataflow smells (scaling/leakage/hyperparameters) need
# richer analysis and are deferred.
# ---------------------------------------------------------------------------


@dataclass
class SmellFinding:
    """One detected code smell."""

    name: str        # canonical smell id, e.g. "nan_comparison"
    detail: str      # short human message


class _SmellDetector(ast.NodeVisitor):
    """ast visitor collecting LLM-specific code smells (Python).

    Three AST-clean detectors (single pass over a fragment):

    - ``nan_comparison``: ``x == np.nan`` / ``x != np.nan``. NaN compares
      unequal to everything in IEEE 754, so these are always False/True — a
      classic LLM bug. The correct idiom is ``np.isnan``.
    - ``chain_indexing``: ``df[a][b]`` — a Subscript whose value is itself a
      Subscript over a likely DataFrame (Name/Attribute). Ambiguous, the
      SettingWithCopyWarning source. A tuple subscript
      (``df.loc[0, 'b']``) is not flagged; a chained one
      (``df.loc[0]['b']``) is.
    - ``unseeded_randomness``: calls to ``random.*`` / ``numpy.random.*`` with
      no ``random.seed``/``numpy.random.seed`` anywhere in the fragment.
      Affects reproducibility.
    """

    # Module names whose ``.nan`` attribute is a float NaN.
    _NAN_MODULES = {"numpy", "np", "math"}
    # Random-call prefixes (dotted); matched as startswith.
    _RANDOM_PREFIXES = ("random.", "numpy.random.", "np.random.")
    _SEED_CALLS = {"random.seed", "numpy.random.seed", "np.random.seed"}

    def __init__(self) -> None:
        self.findings: list[SmellFinding] = []
        self._random_calls: int = 0
        self._has_seed: bool = False

    # --- NaN comparison -------------------------------------------------
    def visit_Compare(self, node) -> None:  # noqa: N802 - ast convention
        # RR29-38: the LEFT operand too — the docstring's own first
        # example is the left-side form (np.nan == x), the always-false
        # comparison the detector exists for.
        if self._is_nan(node.left) or any(
                self._is_nan(cmp) for cmp in node.comparators):
            self.findings.append(SmellFinding(
                name="nan_comparison",
                detail="comparison to nan is always False/True; use isnan()",
            ))
        self.generic_visit(node)

    @staticmethod
    def _is_nan(node) -> bool:
        # np.nan / numpy.nan / math.nan
        if isinstance(node, ast.Attribute) and node.attr == "nan":
            base = node.value
            return isinstance(base, ast.Name) and base.id in _SmellDetector._NAN_MODULES
        # bare `nan` name (rare without a binding, but detectable)
        return isinstance(node, ast.Name) and node.id == "nan"

    # --- Pandas chain indexing ------------------------------------------
    def visit_Subscript(self, node) -> None:  # noqa: N802 - ast convention
        inner = node.value
        if (
            isinstance(inner, ast.Subscript)
            and isinstance(inner.value, (ast.Name, ast.Attribute))
            and not isinstance(node.slice, ast.Tuple)
        ):
            self.findings.append(SmellFinding(
                name="chain_indexing",
                detail="chained subscript df[a][b] is ambiguous; use .loc/.iloc",
            ))
        self.generic_visit(node)

    # --- Uncontrolled randomness ----------------------------------------
    def visit_Call(self, node) -> None:  # noqa: N802 - ast convention
        name = _dotted_name(node.func)
        if name:
            if any(name.startswith(p) for p in self._RANDOM_PREFIXES):
                if name not in self._SEED_CALLS:
                    self._random_calls += 1
            if name in self._SEED_CALLS:
                self._has_seed = True
        self.generic_visit(node)

    def finalize(self) -> list[SmellFinding]:
        """Emit the unseeded-randomness finding (needs the full pass first to
        know whether a seed appeared). Call after ``visit``."""
        if self._random_calls > 0 and not self._has_seed:
            self.findings.append(SmellFinding(
                name="unseeded_randomness",
                detail=f"{self._random_calls} random call(s) with no seed set; "
                       "reproducibility at risk",
            ))
        return self.findings


def _detect_code_smells(text: str, language: str | None) -> list[SmellFinding]:
    """Detect LLM code smells in Python source. Empty for other languages or
    unparseable text (reuses the policy gate's fragment-tolerant parser)."""
    if language != "python" or not text:
        return []
    tree = _safe_parse_fragment(text)
    if tree is None:
        return []
    detector = _SmellDetector()
    detector.visit(tree)
    return detector.finalize()


class CodeSmellValidator:
    """Deterministic LLM code-smell checker.

    Statically detects smells common in LLM-generated code (NaN comparison,
    pandas chain indexing, uncontrolled randomness) via stdlib ast and returns a
    VerificationCheckResult like any validator. A sibling of PolicyGateValidator:
    same fragment-tolerant parsing, same NodeVisitor pattern, same opt-in gate.

    Cost & safety contract:

    - **Opt-in.** Inert unless ``enable_code_smell_checks`` is on.
    - **Deterministic.** No LLM call, no execution — stdlib ast only.
    - **Graceful.** Non-Python language and unparseable text yield no findings.
    - **Severity configurable.** Defaults to ``"warning"`` (smells are quality
      issues that bias toward review, not always correctness bugs); strict
      deployments set ``"error"`` to hard-block smelly patches.
    """

    name = "code_smell"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        cfg = ctx.config
        if not cfg.enable_code_smell_checks:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                severity=cfg.code_smell_severity,
                message="code smell checks disabled",
                features={"smell_checked": False},
            )

        findings = _detect_code_smells(ctx.candidate.resolved_text, ctx.unit.language)
        severity = cfg.code_smell_severity
        features: dict[str, float | int | str | bool] = {"smell_checked": True}
        for f in findings:
            features[f"smell_{f.name}"] = True
        features["smell_count"] = len(findings)

        # Tag the unit's risk_tags with the smell names.
        if findings:
            existing = set(ctx.unit.risk_tags)
            for f in findings:
                existing.add(f"smell:{f.name}")
            ctx.unit.risk_tags = sorted(existing)

        # a finding fails the check whatever its severity: the engine
        # drops a passing check before the warnings list, and only the
        # severity decides hard failure from warning (the file's law)
        passed = not findings
        msg = (
            "code smells: " + "; ".join(f.detail for f in findings)
            if findings else "code smells: none"
        )
        return VerificationCheckResult(
            name=self.name,
            passed=passed,
            severity=severity,
            message=msg,
            detail={"findings": [{"name": f.name, "detail": f.detail}
                                  for f in findings]},
            features=features,
        )


def _resolve_tool(name: str) -> str | None:
    """Resolve an executable name to a path via shutil.which, or None."""
    from shutil import which

    return which(name)


# Rust diagnostics with an ``E0xxx`` code are SEMANTIC (type-check, borrow-check,
# name resolution, missing-field), not parse errors. A per-unit standalone rustc
# compile can't resolve crate dependencies or know the full struct/function
# context, so these surface as artifacts of compiling a fragment out of crate
# context — NOT defects in the merge. Only true PARSE/syntax errors (which rustc
# emits WITHOUT an E0xxx code, e.g. ``error: expected `;`...``) are candidate
# defects at the per-unit level. Semantic errors defer to Phase B (whole-file
# cargo check) where the full crate context is available.
_RUST_SEMANTIC_ERROR = re.compile(r"error\[E\d{4}\]")
# Resolution-shaped diagnostics rustc emits WITHOUT a bracketed E-code
# (macro/name resolution): "error: cannot find macro `X` in this scope",
# "error: use of undeclared crate or module `X`". Same semantic-artifact
# class as E0432/E0433 — crate-internal references a standalone rustc
# fragment cannot resolve (tokio-0108: the model's merge references
# tokio's own `cfg_not_io_util!` macro, defined elsewhere in the crate;
# classified as a parse defect it wrongly hard-failed two substantive
# candidates into a no-progress escalate).
_RUST_RESOLUTION_SHAPES = re.compile(
    r"error: (?:cannot find (?:value|type|macro)|use of undeclared "
    r"(?:crate or module|type|value)|unresolved import)")


def _is_rust_resolution_error(msg: str) -> bool:
    """True when a rustc diagnostic is a semantic (E0xxx) error, not a parse error.

    Per-unit standalone rustc produces semantic errors (missing fields, type
    mismatches, unresolved names) as artifacts of the fragment lacking crate
    context. These are NOT candidate defects. Only parse/syntax errors (emitted
    WITHOUT an ``E0xxx`` code) are real defects at this level — e.g. the
    malformed ``format!`` macro reads ``error: expected`` with no code.
    Resolution-shaped uncoded errors ("cannot find macro", "use of
    undeclared") are semantic too — rustc emits macro resolution failures
    without a bracketed code, but they are artifacts of the missing crate
    context, not parse defects.
    """
    if not msg:
        return False
    return bool(_RUST_SEMANTIC_ERROR.search(msg)
                or _RUST_RESOLUTION_SHAPES.search(msg))


# C/C++ diagnostics that indicate a RESOLUTION / type problem, NOT a parse
# defect. Standalone ``gcc``/``clang -fsyntax-only`` on a fragment can't resolve
# symbols from another translation unit or a header not pre-declared in the
# fragment, so it surfaces these as artifacts of compiling out of context — NOT
# merge defects. Only PARSE errors (``expected ';'``, ``unexpected``, ``stray``,
# ``unterminated``) are real defects at the per-unit level. Semantic errors defer
# to Phase B (whole-file check) where the full translation-unit context is
# available. gcc/clang have no tidy E-code scheme like rustc, so classify by
# message-text prefixes (matched case-insensitively). The list is conservative —
# a prefix not listed here is treated as a parse error (surfaced), erring toward
# catching real defects over suppressing noise.
_CCS_SEMANTIC_PATTERNS = (
    "undeclared identifier",          # gcc/clang C++: use of undeclared identifier
    "' undeclared",                   # gcc C-mode (LC_ALL=C): 'varname' undeclared
    "\u2019 undeclared",              # gcc C-mode (UTF-8 locale): ‘varname’ undeclared
    "implicit declaration of function",  # gcc C-mode: undeclared function (C-specific)
    "was not declared in this scope",  # g++ scope resolution
    "has not been declared",          # g++ forward-decl-only
    "no matching function",           # overload resolution (needs full TU)
    "cannot convert",                 # type conversion (needs full decls)
    "incomplete type",                # forward-declared, definition elsewhere
    "is not a member of",             # struct member resolution
    "does not name a type",           # typedef / class-name resolution (clang)
    "unknown type name",              # gcc: "unknown type name 'u8'" — undefined
                                     # typedef (project-internal type defined in a
                                     # sibling header standalone gcc can't see). The
                                     # gcc wording for what clang calls "does not
                                     # name a type". Surfaced in the C live-eval
                                     # (sqlite vdbe.h, btree.h, vdbeInt.h referencing
                                     # u8, sqlite3_vfs, BtCursor from sqliteInt.h).
    "no member named",                # struct field resolution
    "undefined reference",            # linker-level (defensive; -fsyntax-only skips link)
    "suggest an alternative",         # clang "did you mean?" (resolution, not parse)
    # Missing project-internal headers (#include "server.h", "sqliteInt.h") —
    # standalone -fsyntax-only has no -I flags and runs in /tmp, so any sibling
    # header is unresolved. The C analog of "undeclared identifier": an artifact
    # of compiling a fragment out of translation-unit context, NOT a parse
    # defect. Surfaced in the C live-eval (redis pubsub.c, sqlite mutex_w32.c)
    # as false-positive hard failures that escalated sim-0.99 merges. The
    # whole-file build command (make) is the authoritative oracle for these.
    "fatal error",                    # gcc: "fatal error: X.h: No such file..."
    "no such file or directory",      # trailing detail of the same diagnostic
)
_CCS_SEMANTIC_RE = re.compile(
    "|".join(re.escape(p) for p in _CCS_SEMANTIC_PATTERNS), re.IGNORECASE
)

#: The standalone-artifact subset — the members that are false positives
#: of compiling a fragment WITHOUT its translation unit (missing project
#: headers, project-internal types, overload resolution). Named once
#: beside the master table: the strict mode (a source-portfolio
#: candidate) filters exactly this subset, so the next artifact pattern
#: the master table learns is picked up by editing it here and nowhere
#: else. The complement ("undeclared identifier", "was not declared",
#: "has not been declared", "cannot convert", "is not a member of",
#: "no member named") stays out: for such a candidate those are REAL
#: errors — the side's code does not fit the merged context.
_CCS_STANDALONE_ARTIFACT_PATTERNS = (
    "unknown type name",      # project typedef in sibling header
    "does not name a type",   # same (clang wording)
    "fatal error",            # missing #include
    "no such file or directory",
    "incomplete type",        # forward-declared type
    "no matching function",   # overload resolution (needs full TU)
    "suggest an alternative", # clang "did you mean?"
)


# GCC/clang parse-error categories that a deterministic repair beam can target.
# Each maps a substring of the gcc error message to a category that determines
# the repair action. Validated against gcc 14's output format. Used by the
# compiler-diagnostic-driven repair beam in orchestrator._try_deterministic_cc_repair.
_CCS_PARSE_ERROR_CATEGORIES: dict[str, str] = {
    # Order matters: longer/more-specific patterns first.
    # Patterns use the SEMANTIC content of gcc's message (not the quote chars,
    # which gcc emits as curly '…' quotes). We match case-insensitively on
    # the message text, stripping/normalizing quotes.
    "expected declaration or statement at end of input": "missing_close_brace",
    "expected } at end of input": "missing_close_brace",
    "expected ; before": "missing_semicolon",
    "expected ;": "missing_semicolon",
    "expected identifier or ( before }": "extra_close_brace",
    "expected identifier or (": "extra_close_brace",
    # R68-IC1 (duckdb-0094, TRIAL-R68): a stray '}' that CLOSED the
    # scope surfaces as the NEXT construct appearing where a
    # declaration cannot be — gcc points one line LATE. The repair's
    # brace-balance validation declines wrong picks (a missing ';'
    # before a definition pairs with an "expected ;" diagnostic that
    # matches earlier in this table).
    "expected unqualified-id before": "extra_close_brace",
    "expected declaration before": "extra_close_brace",
    "stray": "stray_character",
    "unterminated": "unterminated_literal",
    "missing terminating": "unterminated_literal",
    "expected )": "missing_close_paren",
    "expected ]": "missing_close_bracket",
    "redefinition of": "duplicate_entity",
    "duplicate definition": "duplicate_entity",
    "expected expression": "expected_expression",
}


def _classify_ccs_parse_error(msg: str) -> str | None:
    """Classify a gcc/clang parse error message into a repair-actionable category.

    Returns a category string (e.g. ``"missing_semicolon"``) when the message
    matches a known parse-error pattern, or ``None`` when it doesn't classify
    (semantic errors, unknown shapes). Used by the deterministic repair beam
    to select the appropriate repair action.

    Strips ALL quote characters (gcc wraps tokens in curly/single/double
    quotes) before case-insensitive substring matching against
    ``_CCS_PARSE_ERROR_CATEGORIES``, with longer patterns checked first.
    """
    if not msg:
        return None
    # Strip all quote-like chars so patterns match token content directly.
    # R69-IC1: rustc wraps tokens in BACKTICKS ("expected `;`, found
    # keyword `use`") — stripping them lets the existing "expected ;"
    # pattern match rustc's phrasing of the same defect.
    normalized = msg.translate(str.maketrans({
        "\u2018": " ", "\u2019": " ", "\u201c": " ", "\u201d": " ",
        "'": " ", '"': " ", "`": " ",
    })).lower()
    # Collapse double spaces from the stripping.
    while "  " in normalized:
        normalized = normalized.replace("  ", " ")
    for pattern, category in _CCS_PARSE_ERROR_CATEGORIES.items():
        if pattern.lower() in normalized:
            return category
    return None


def _is_ccs_resolution_error(msg: str) -> bool:
    """True when a gcc/clang diagnostic is semantic (resolution/type), not parse.

    Per-unit standalone ``-fsyntax-only`` produces semantic errors (undeclared
    identifiers, type mismatches, unresolved members) as artifacts of the
    fragment lacking full translation-unit context. These are NOT candidate
    defects. Only parse/syntax errors (``expected ';'``, ``stray '\\xxx'``,
    ``unterminated``) are real defects at this level — they don't match any of
    the semantic patterns and so return False (surfaced).
    """
    return bool(msg and _CCS_SEMANTIC_RE.search(msg))


def _mask_strings_and_comments(
        text: str, language: str | None, *,
        unclosed_string_out: "list[tuple[int, str]] | None" = None,
) -> str:
    """Mask string/char literals and strip line comments, language-aware.

    Masks strings/chars FIRST (so a comment marker or ``{``/``}`` inside a
    string is hidden), then strips the language-correct line-comment marker.
    Without string-first ordering, a ``//`` or ``#`` inside a string cut it
    open and a brace before it counted as code → phantom imbalance.

    Uses the canonical :mod:`string_lexer` so EVERY string form is handled
    (Rust raw ``r#\"...\"#``, C++ raw ``R\"(...)\"``, Python triple-quotes,
    char literals vs lifetimes) — the prior regex-based mask leaked raw-string
    content, corrupting the brace count when a raw string contained ``{``/``}``.
    """
    from capybase.adapters.string_lexer import blank_strings_and_comments
    # blank_strings_and_comments is length-preserving (strings → '_', comments →
    # ' '). For brace counting, any non-brace placeholder is equivalent; we use
    # the default masking and let callers count braces on the result. The
    # comment-stripping (to end-of-line) the prior code did is subsumed: the
    # lexer blanks the comment content in-place, which is brace-neutral.
    # R30-F1: the opt-in unclosed-string report passes through verbatim.
    return blank_strings_and_comments(
        text, language, unclosed_string_out=unclosed_string_out)


#: Extensions whose content is source code for the language-structural gates
#: (brace balance, py_compile, AST sanity). Everything else — markdown,
#: TOML/lockfiles, plain text — has no brace semantics: brace-counting prose
#: rejects perfect merges because a code fence or template placeholder had an
#: unbalanced brace (axum CHANGELOG.md ×4 at sim 1.000, sprint-16 census).
#: Extensionless files (LICENSE, README, CHANGELOG) are not code either.
#:
#: The catalog's suffixes for the languages the gates cover
#: (``langs.STRUCTURAL_GATE_LANGUAGES``), so a suffix the catalog gives one of
#: them is gated the day it is listed — the hand-kept list carried two of
#: JavaScript's four. The catalog's other families are not supported languages
#: and are gated nowhere. Four suffixes the catalog does not name stay by
#: hand, each source the gates read: ``.hxx`` (a C++ header spelling),
#: ``.ipp`` and ``.inl`` (C++ implementation includes), ``.pyi`` (a Python
#: stub).
_STRUCTURAL_CODE_EXTS = frozenset(
    extensions_of(*STRUCTURAL_GATE_LANGUAGES)
    | {".hxx", ".ipp", ".inl", ".pyi"})


def structural_gate_applies(path: str | None) -> bool:
    """Whether the file at ``path`` should run the code-structural gates.

    False for markdown/config/prose files: their merge quality is judged by
    marker-free-ness and content similarity alone. The single allowlist used
    by the live eval's post-hoc compiles check, the true-side portfolio's
    brace sanity check, and the wholesale winner floor.
    """
    if not path:
        return False
    ext = os.path.splitext(path)[1].lower()
    return ext in _STRUCTURAL_CODE_EXTS if ext else False


def _braces_balanced(text: str, language: str | None = None) -> bool:
    """Cheap structural sanity check: are ``{}`` braces balanced?

    A per-unit splice that fills a marker span inside a larger construct (e.g.
    a bare ``Config { ... }`` initializer extracted without the surrounding
    ``impl``/``fn``) produces structurally-incomplete code that rustc rejects
    with a spurious parse error (``error: missing `struct` for struct
    definition``) — a false positive, since the merge is correct in context.
    This guard skips the compile when the spliced text has unbalanced braces,
    deferring to Phase B (whole-file cargo) where the full context is available.
    String/comment contents are ignored (naive but sufficient — a literal ``{``
    inside a string that throws off the count is rare and the guard only SKIPS,
    never false-fails). Comments (``//`` to EOL, ``#`` to EOL) are stripped first.
    """
    return _brace_imbalance_line(text, language) is None


def _brace_imbalance_line(text: str, language: str | None = None) -> int | None:
    """The 0-based line where ``{}`` braces first diverge, or None if balanced.

    Tracks running brace depth line-by-line; returns the line of the FIRST
    closing ``}`` that makes depth negative (an extra close), or the LAST line
    if depth ends positive (an unclosed ``{``). Used by the post-splice coherence
    gate (Fix #2a) to attribute the imbalance to a unit and point the repair
    feedback at the right line. Strings/comments are stripped first (same
    normalization as ``_braces_balanced``).
    """
    if not text:
        return None
    cleaned = _mask_strings_and_comments(text, language)
    depth = 0
    last_line = 0
    for line_no, line in enumerate(cleaned.split("\n")):
        last_line = line_no
        for ch in line:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0:
                    return line_no  # extra closing brace here
    if depth != 0:
        return last_line  # unclosed opening brace; point at the end
    return None


# RR-quote (the IC22 replay's lesson): gcc/clang emit CURLY quotes in
# these diagnostics ('X' as U+2018/U+2019) under UTF-8 locales — both
# spellings match, or none.
#
# RR43-21 (RF-897): the ONE-regex form carried the optional file-prefix
# group ``(?:(?:[^\s:][^:\n]*):)?`` — on a colon-free failure line the
# engine rescans to the line end from EVERY start offset (O(n²); the
# reviewer measured a 200k-char message line at 43.5s per repair round,
# ~20 minutes at 1MB — and build stderr tails ride failure messages
# byte-capped at 64MB). The scan is now TWO-PHASE LINEAR: find the
# invariant diagnostic CORE (a literal-first pattern — the engine's
# literal scan runs at memmem speed), then parse THAT LINE'S head for
# the file:line:col prefix — bounded by the line, never the message.
_DECL_DEF_CONFLICT_CORE_RE = re.compile(
    r"error:\s*conflicting types for "
    # RR44-17 (RF-905): the optional-quote capture skips the
    # "built-in function" WARNING shape — the first hit on
    # "conflicting types for built-in function 'x'
    # [-Wbuiltin-declaration-mismatch]" captured sym='built' and the
    # scan RETURNED, never examining the true conflict on the next
    # line (the base ASCII-quote-required core skipped it).
    r"['\"\u2018\u2019]?(\w++)(?!-?in\b)['\"\u2018\u2019]?")
_DECL_DEF_CONFLICT_HEAD_RE = re.compile(
    r"(\d+):(\d+):\s*(?:fatal\s+)?$")


def _decl_def_conflict_scan(msgs: str) -> "tuple[int, str, str] | None":
    """RR43-21: the linear decl/def-conflict locator — ``(def_line,
    symbol, diag_file)`` or None. Iterates the (few) core occurrences;
    each head parse is bounded by ITS line (``rfind`` to the line
    start), so a hostile colon-free megabyte costs one literal pass,
    never a quadratic rescan. ``diag_file`` ("" when the diagnostic
    carries no file evidence) is RR43-19's anchor — a foreign file's
    line numbers may coincide with this unit's.

    RR44-17 (RF-905, the scanner bounds law): the head parse searches
    only the line's LAST 256 characters — the ``$``-anchored
    ``line:col:`` tail lives there and no real path is longer; a pure
    DIGIT-run head drove the unbounded ``search`` quadratic (20k →
    0.65s, 40k → 2.7s, probed — the pinned colon-free-LETTERS fix
    never covered the digit class)."""
    for m in _DECL_DEF_CONFLICT_CORE_RE.finditer(msgs or ""):
        head = msgs[msgs.rfind("\n", 0, m.start()) + 1: m.start()]
        _win = head[-256:]
        hm = _DECL_DEF_CONFLICT_HEAD_RE.search(_win)
        if hm:
            diag_file = (
                (head[:len(head) - len(_win)] if len(head) > 256
                 else "") + _win[:hm.start()]).rstrip(": \t")
            return int(hm.group(1)), m.group(1), diag_file
    return None


#: RR44-01 (RF-903): tempfile.mkstemp's own name shape — "tmp" + eight
#: characters of tempfile's random alphabet (letters, digits AND the
#: underscore — the alphabet carries it, so the class must too; the
#: suffix is the unit's language extension). Tight enough that a repo
#: file named tmp_parser.c can never match, loose enough for TMPDIR
#: relocation.
_CC_STANDALONE_TMP_RE = re.compile(
    r"(?:^|[/\\])tmp[A-Za-z0-9_]{8}\."
    r"(?:c|cc|cpp|cxx|h|hpp|hh|hxx)$", re.IGNORECASE)


def _resolve_diag_file(diag_file: str, unit_path: str) -> str:
    """RR44-01 (RF-903): normalize the diagnostic's file against the
    shapes the harness's OWN producers mint, so the matcher validates
    against the producer corpus rather than one of its four forms.

    The four whole-file C failure producers emit:
    - route A — ``_first_error_line`` path-strips the temp file to the
      literal ``<file>:`` placeholder (BY CONSTRUCTION the conflict
      file's own copy compiled — the placeholder IS this unit);
    - route A′ — the S28-345 preflight wraps the standalone's message
      in ``build: preflight syntax failure (…)`` prose (S28-349 already
      rewrote the tmp stem to the unit path — the real path rides after
      the wrap's open paren);
    - route C — ``_compile_ccs`` emits the raw ``/tmp/tmpXXXXXXXX.c``
      standalone-copy path (the copy IS the unit's text);
    - route B — the full build's raw relative/absolute path (the only
      form RR43-19's gate accepted — the rung was dead on the other
      three routes, ``foreign_file_diagnostic`` on the harness's own
      diagnostics).
    A GENUINE foreign file (``inc/x.h`` vs ``main/t.c``) survives every
    normalization and still declines."""
    a = (diag_file or "").strip()
    if not a:
        return a
    # route A′: the preflight prose wrap — take the path after the LAST
    # open paren (the wrap opens once; a path containing parens is
    # exotic enough to fall through unchanged and decline honestly)
    if "(" in a:
        a = a.rsplit("(", 1)[-1].strip()
    # route A: the path-stripped placeholder — the unit's own copy
    if a == "<file>":
        return unit_path or a
    # route C: the standalone compile's mkstemp copy — the unit's text
    if _CC_STANDALONE_TMP_RE.search(a.replace("\\", "/")):
        return unit_path or a
    return a


def _diag_file_matches(diag_file: str, unit_path: str) -> bool:
    """RR43-19 (RF-895): does the diagnostic's file resolve to THIS
    unit? Suffix match in either direction (compilers report relative
    or absolute); no file evidence on either side cannot disqualify.
    RR44-01 (RF-903): the diagnostic's file is first normalized through
    ``_resolve_diag_file`` — the harness's own placeholder, prose-wrap,
    and standalone-copy shapes resolve to the unit BY CONSTRUCTION.
    Case-folded like the family's other path matchers (_cc_parent_parts,
    _cc_attribution, find_replacement_line's basename): compilers
    normalize path case on some toolchains, and a case-differing
    spelling of the unit's own file must not read as foreign."""
    a = _resolve_diag_file(diag_file or "", unit_path or "").replace(
        "\\", "/").lower()
    b = (unit_path or "").replace("\\", "/").lower()
    if a.startswith("./"):
        a = a[2:]
    if b.startswith("./"):
        b = b[2:]
    if not a or not b:
        return True
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


#: every ``line:col`` pair a diagnostic names — the raw material of the
#: "which line does this diagnostic name" law the error-driven rungs
#: share.
_DIAG_LINECOL_RE = re.compile(r":(\d+):(\d+)")


def _diag_positions(msg: str) -> "list[tuple[int, int]]":
    """Every ``(line, col)`` position the diagnostic names, in message
    order."""
    return [(int(m.group(1)), int(m.group(2)))
            for m in _DIAG_LINECOL_RE.finditer(msg or "")]


def _diag_last_position_before(
        msg: str, phrase: str) -> "tuple[int, int] | None":
    """The diagnostic's OWN position: the LAST ``line:col`` BEFORE the
    key phrase. An include-chain preface names the includers' lines
    first (find_misplaced_declaration's law, stated at the dup-def
    locator: the FIRST match anchored a preface line and cut a
    legitimate repair), so the phrase — not the message head — bounds
    the search: the ordered positions of the message UP TO the phrase
    (the locator's own spelling). When no position precedes the
    phrase, the locator's own fallback applies: the FIRST position
    anywhere."""
    text = msg or ""
    at = text.find(phrase or "")
    if at < 0:
        at = len(text)
    before = _diag_positions(text[:at])
    if before:
        return before[-1]
    hit = _diag_positions(text)
    return hit[0] if hit else None


def _brace_depth_before(masked_lines: "list[str]", idx: int) -> int:
    """RR43-18 (RF-895): the brace depth at the START of line ``idx``
    over the MASKED buffer — 0 is file scope (a prototype's home), >= 1
    is a statement context (a live call's home)."""
    d = 0
    for ln in masked_lines[:idx]:
        d += ln.count("{") - ln.count("}")
    return d


def _decl_attributes(line: str) -> "list[str]":
    """RR44-07 (review pass): the declaration line's ``__attribute__``
    decorations with BALANCED parens — the non-greedy regex clipped
    the closing paren on nested-paren arguments
    (``__attribute__((visibility("default")))`` emitted
    ``...("default"))`` — a malformed declaration the gate then
    rejected: conservative, but a wasted revalidation and tried-mark,
    the exact class the rider targets)."""
    # RR45-09 (RF-904's rider, house law 8): the paren walk runs over
    # the MASKED line — an unbalanced paren inside an attribute STRING
    # (section("foo(") / alias("foo)")) shifted depth: the attribute
    # silently DROPPED or truncated into a malformed declaration.
    # The keyword search between attributes runs on the MASKED line too:
    # a `__attribute__` quoted or commented between two real attributes
    # would else start the next span inside the string/comment and append
    # the raw text through the next real attribute's closer.
    try:
        masked = _mask_strings_and_comments(line, "cpp")
    except Exception:  # noqa: BLE001 — the repair's own masker-fallback
        masked = line   # law: a masker failure falls back raw
    attrs: list[str] = []
    i = masked.find("__attribute__")
    while i >= 0:
        j = masked.find("(", i)
        if j < 0:
            break
        depth = 0
        k = j
        while k < len(masked):
            if masked[k] == "(":
                depth += 1
            elif masked[k] == ")":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        if depth != 0:
            break  # unbalanced — leave the rest of the line alone
        attrs.append(line[i:k + 1])
        i = masked.find("__attribute__", k + 1)
    return attrs


def _pp_continuation(masked_lines: "list[str]", idx: int,
                     cap: int = 64) -> bool:
    """RR44-02 (RF-904): True when line ``idx`` continues a
    preprocessor directive — a chain of backslash continuations
    reaching a ``#``-line. ``\\``-continued ``#define`` bodies put
    call-shaped text on lines that do NOT start with ``#``; the
    declaration matcher must skip those too. A chain that runs past
    ``cap`` lines reads as a continuation (the conservative decline —
    a 64-line backslash chain in real C is one giant macro, never a
    prototype)."""
    if idx <= 0:
        return False  # no predecessor — the file's first line
    j = idx
    steps = 0
    while j > 0 and steps < cap:
        prev = masked_lines[j - 1].rstrip()
        if not prev.endswith("\\"):
            return False
        if prev.lstrip().startswith("#"):
            return True
        j -= 1
        steps += 1
    # RR45-12: the BOF exit — a chain that reaches top-of-file without
    # ever finding a #-line has NO directive root (probed: ["int a; \\",
    # "int b;"] read True and the matcher declined a genuine prototype —
    # a lost repair). Only the cap exhaustion keeps the conservative
    # True (a 64+-line chain is one giant macro).
    return steps >= cap


def _decl_def_signature_repair(
    text: str, msgs: str, language: str | None, *,
    path: str | None = None,
    decline: "list[str] | None" = None,
) -> tuple[str, dict] | None:
    """TRIAL-R46 IC20 (php-0051): align a stale declaration with its
    definition when a refactor was split across its own decl/def.

    The shape: git auto-merged the refactor's DEFINITIONS to one side's
    new signatures as clean context while the conflicted DECLARATION
    region resolved to the other side's stale prototypes — gcc answers
    ``error: conflicting types for 'foo'; have ...`` at the DEFINITION
    line. The definition is the truth (it is what the tree now
    implements); the repair rewrites the nearest earlier declaration
    line from the definition's own signature prefix verbatim and
    appends ``;``. Mechanical, diagnostic-driven, one line.

    Returns ``(new_text, {"symbol", "decl_line", "def_line"})`` or None
    (not the shape: no conflicting-types diagnostic, non-C-family, the
    definition's parameter list spans lines (conservative bail), no
    earlier one-line declaration exists, or it already matches).

    RR43-18/19/20/27 (RF-895) — the role-verification laws:
    the diagnostic's file must resolve to THIS unit (a foreign file's
    line numbers coincide freely); the anchored line must BE a
    definition (a body brace follows the parameter list before any
    ``;`` — a ;-terminated anchor is a prototype and the truth
    direction becomes a coin flip); the GNU split shape walks UP to
    the declaration head (a bare declarator ships an implicit-int
    prototype that both -std=c11 and -std=gnu89 accept); the
    declaration search runs on MASKED text at brace depth 0 (a comment
    or a live call statement is lexically a prototype to the raw
    regex — the probe's buffer had the CALL replaced by the prototype
    and shipped, gcc rc=0, the repair deleting the evidence of its own
    harm). ``decline`` (optional list) receives the reason string.
    """
    def _no(reason: str):
        if decline is not None:
            decline.append(reason)
        return None

    if not is_c_family(language):
        return _no("not_c_family")
    hit = _decl_def_conflict_scan(msgs or "")
    if hit is None:
        return _no("no_conflicting_types_diagnostic")
    def_line, sym, diag_file = hit
    if not _diag_file_matches(diag_file, (path or "")):
        return _no("foreign_file_diagnostic")
    lines = (text or "").split("\n")
    if not 1 <= def_line <= len(lines):
        return _no("diagnostic_line_out_of_range")
    def_idx = def_line - 1
    # RR43-27: the matchers run on MASKED text (house law 8) — the
    # mask is length-preserving, so every index stays aligned.
    try:
        masked = _mask_strings_and_comments(
            text or "", language).split("\n")
    except Exception:  # noqa: BLE001 — masker failure falls back raw
        masked = lines
    if len(masked) != len(lines):
        masked = lines
    dline = lines[def_idx]
    mline = masked[def_idx]
    pm = re.search(rf"\b{re.escape(sym)}\s*\(", mline)
    if not pm:
        return _no("symbol_not_on_diagnostic_line")
    # The definition's signature prefix: through the parameter list's
    # matching close paren, ON THIS LINE (multi-line parameter lists
    # bail — the rewrite would need the continuation lines too). The
    # paren walk reads the MASKED line — a ';'/brace inside a string
    # or comment no longer truncates the signature.
    depth = 0
    close = -1
    for j in range(pm.end() - 1, len(mline)):
        if mline[j] == "(":
            depth += 1
        elif mline[j] == ")":
            depth -= 1
            if depth == 0:
                close = j
                break
    if close < 0:
        return _no("split_parameter_list")
    # RR43-19: the anchor must BE the definition — a body brace before
    # any ';' in the short window after the close paren; a ;-terminated
    # anchor is a prototype. The first-of-{;} scan (not a startswith
    # on the stripped tail) admits the legal in-between shapes — C++
    # constructor initializer lists (`Foo::Foo(int x) : x_(x) {`),
    # attribute suffixes (`__attribute__((unused)) {`), and trailing
    # specifiers (`const noexcept {`) are all definitions.
    _tail_win = mline[close + 1:] + "".join(
        masked[def_idx + k] for k in (1, 2)
        if def_idx + k < len(masked))
    _brace = _tail_win.find("{")
    _semi = _tail_win.find(";")
    if _brace < 0 or (0 <= _semi < _brace):
        return _no("anchor_not_definition")
    # RR43-20: the GNU split shape — the declarator line begins AT the
    # symbol because the type/storage-class prefix lives on the
    # previous line(s). Walk up while the line above plausibly
    # continues the declaration head (no parens, no statement
    # terminators, no control keywords, no PREPROCESSOR lines — an
    # `#include <stdio.h>` directly above an implicit-int declarator
    # would otherwise ride the walked-up signature — cap 3 lines).
    # RR44-07 (RF-895's riders): a declarator-line prefix of ONLY
    # pointer stars / calling-convention tokens (`int`newline
    # `*log_name(...)`) is the same split shape — the type lives above
    # and the star belongs to the declarator; without this arm the
    # walk skipped and the rewrite emitted the TYPELESS
    # `*log_name(...)` prototype (gcc accepts it — RR43-20's harm one
    # sibling over). A pointer head with no resolvable prefix line
    # declines by name instead.
    _ptr_head = bool(re.match(
        r"^[\*\s]+(?:__\w+\s+|\brestrict\b\s+)*$",
        dline[:pm.start()])) and bool(dline[:pm.start()].strip())
    first_line = def_idx
    if not dline[:pm.start()].strip() or _ptr_head:
        _k = def_idx - 1
        while _k >= 0 and def_idx - _k <= 3:
            _s = masked[_k].strip()
            if (not _s or "(" in _s or _s.startswith("#")
                    or _s.endswith((";", "{", "}", "#"))
                    or re.match(r"^(if|for|while|switch|return|else|do)\b",
                                _s)):
                break
            first_line = _k
            _k -= 1
        if first_line == def_idx:
            return _no("pointer_head_unresolved" if _ptr_head
                       else "split_definition_head_unresolved")
        # RR44-07: a `//` comment on a head line must not join into the
        # rewritten declaration (the probed `int  // returns the level`
        # head shipped `int // returns the level log_name(...)` — the
        # gate rejects, but the revalidation and tried-mark were spent)
        sig = " ".join(
            re.sub(r"//.*$", "", lines[kk]).strip()
            for kk in range(first_line, def_idx)
        ) + " " + dline[: close + 1].strip()
    else:
        sig = dline[: close + 1].rstrip()
    if not sig.strip():
        return _no("empty_signature")
    # The nearest earlier one-line DECLARATION: ``foo(...);`` with no
    # statement separator before the parameter block (a second
    # definition ``foo(...) {`` cannot match — no trailing ``;``).
    # RR43-18: at brace depth 0 on the MASKED buffer — a match inside
    # a function body is a live CALL statement, not a prototype.
    decl_re = re.compile(rf"^[^;{{}}]*\b{re.escape(sym)}\s*\([^;]*\)\s*;\s*$")
    for i in range(def_idx - 1, -1, -1):
        if not decl_re.match(masked[i]):
            continue
        # RR44-02 (RF-904, the line-role composition law): a
        # preprocessor line — or a backslash CONTINUATION of one — is
        # never a rewrite target. A #define BODY (``#define LOG(x)
        # log_name(x, 1);``) sits textually at brace depth 0 exactly
        # like a prototype; rewriting it into the declaration deletes
        # the live call at every expansion site (the RR43-18 harm
        # through its sibling shape — probed: the macro's body line
        # was rewritten and the buffer went rc=1 → rc=0). The head
        # walk (RR43-20's GNU `#`-line guard) covers the definition
        # side; this is the declaration matcher's own guard.
        if masked[i].lstrip().startswith("#") or _pp_continuation(
                masked, i):
            continue
        if _brace_depth_before(masked, i) > 0:
            continue  # a statement context — a call, not a prototype
        new_decl = sig + ";"
        # RR44-07: the declaration's own ATTRIBUTE decorations ride the
        # rewrite — `__attribute__((weak))` is codegen (visibility/
        # linkage semantics the def may simply not restate), not part
        # of the conflicting TYPE; dropping it silently flipped the
        # symbol's binding. Storage classes do NOT ride: static/extern
        # IS the linkage conflict and the definition is the truth.
        _attrs = _decl_attributes(lines[i])
        if _attrs:
            new_decl = " ".join(_attrs) + " " + new_decl
        if lines[i].strip() == new_decl.strip():
            return _no("already_coherent")  # not this shape
        out = list(lines)
        out[i] = new_decl
        return "\n".join(out), {
            "symbol": sym, "decl_line": i + 1, "def_line": def_line}
    return _no("no_declaration_found")


def _wf_repair_window(
    lines: list[str], language: str | None, err_idx: int, *,
    radius: int = 12,
) -> tuple[int, int, int, int | None, str]:
    """TRIAL-R44 IC18: the whole-file region repair's window.

    The legacy window is a blind ±``radius`` around the ERROR line — for a
    nesting defect that is the SYMPTOM seat, not the root: php-0024's
    composed buffer had one ``if (...) {`` the splice left unclosed ~540
    lines above gcc's first ``invalid storage class for function``, and the
    model, shown only the symptom window, pasted already-misplaced content
    over a function header. This walk reads the buffer's own brace depth:
    the first UNMATCHED OPENER above the error line is the construct that
    swallowed everything between — the missing closer belongs at its end.

    Returns ``(win_start, win_end, focus_idx, opener_idx, mode)`` (all
    0-based, win_end exclusive, bounded into ``lines``):

    - ``"error"`` — no unmatched opener above the error (or it already
      sits inside the default window): today's window, focus on the error.
    - ``"opener_extended"`` — the opener is nearby (≤60 lines above):
      the window stretches up to cover opener→error so the model sees
      both ends of the never-closed construct.
    - ``"seam"`` — the opener is FAR above: the window relocates to the
      construct's seam (the first non-blank line after the opener at the
      opener's own indentation or shallower — where the closer belongs),
      focus on the seam line. The caller's prompt carries the opener as
      read-only context. No seam found (the construct swallows to the
      error) falls back to ``"error"``.

    Strings/comments are masked (length-preserving) before any counting;
    non-brace languages keep today's window (the walk finds no opener).
    """
    n = len(lines)
    focus = min(max(err_idx, 0), max(0, n - 1))
    win_start = max(0, focus - radius)
    win_end = min(n, focus + radius + 1)
    default = (win_start, win_end, focus, None, "error")
    masked = _mask_strings_and_comments("\n".join(lines), language).split("\n")
    if len(masked) != n:
        return default
    # Walk UP from ABOVE the error (its own line's braces belong to the
    # nested construct itself, not the enclosing defect) accumulating
    # closers-minus-openers; the first line whose reversed running total
    # dips negative HOLDS an opener that nothing below (up to the error)
    # ever closed — the innermost unmatched one.
    depth = 0
    opener_idx: int | None = None
    for j in range(min(err_idx - 1, n - 1), -1, -1):
        mline = masked[j]
        depth += mline.count("}") - mline.count("{")
        if depth < 0:
            opener_idx = j
            break
    if opener_idx is None or opener_idx >= win_start:
        return default
    if err_idx - opener_idx <= 60:
        ws = max(0, opener_idx - 4)
        return (ws, win_end, focus, opener_idx, "opener_extended")
    # Far opener: hunt the seam — the first non-blank line after the
    # opener at the opener's own indentation or shallower (a sibling
    # construct start; the never-closed construct's content is deeper).
    def _indent(raw: str) -> int:
        s = raw[: len(raw) - len(raw.lstrip())]
        return len(s.expandtabs())
    opener_indent = _indent(lines[opener_idx])
    for j in range(opener_idx + 2, err_idx):
        if not masked[j].strip():
            continue
        if _indent(lines[j]) <= opener_indent:
            ws = max(0, j - 10)
            we = min(n, j + 9)
            return (ws, we, min(j, max(0, n - 1)), opener_idx, "seam")
    return default


def _strip_strings_comments(text: str, language: str | None = None) -> list[str]:
    """Mask string/char literals then strip line comments (language-aware).

    Returns the cleaned lines (without the trailing-join). Shared by the brace
    gate (:func:`_brace_imbalance_line`) and the deterministic repair
    (:func:`_try_balance_braces`) so the two agree on what counts as a brace.
    Masks strings FIRST so a comment marker or brace inside a string is hidden;
    strips only the language-correct comment marker (``//`` for brace langs,
    ``#`` for Python/Ruby).
    """
    return _mask_strings_and_comments(text, language).split("\n")


# Preprocessor directive patterns for C/C++ — C23/C++23's #elifdef/
# #elifndef ride the else arm (RR21-58: with only (else|elif)\b they
# were INVISIBLE, so a dropped #if before an #elifdef was misread as
# an extra #endif two lines late, and a bare #elifdef passed as valid).
_PP_OPEN_RE = re.compile(r"^\s*#\s*(if|ifdef|ifndef)\b")
_PP_ELSE_RE = re.compile(r"^\s*#\s*(else|elif(?:def|ndef)?)\b")
_PP_CLOSE_RE = re.compile(r"^\s*#\s*endif\b")
#: The directives that ride an open ``#if``'s else arm, as the bare word a
#: scan reads off the line — the regexes' four, for every scan that walks
#: alternative arms: the raw-line duplicate scan here, and the
#: duplicate-definition evidence. One tuple, so a directive added for the
#: balance is added for them.
_PP_ELSE_ARMS = ("else", "elif", "elifdef", "elifndef")


def _preprocessor_imbalance_line(text: str) -> int | None:
    """The 0-based line where ``#if/#endif`` nesting first diverges, or None.

    A push-down automaton over C/C++ preprocessor directives: ``#if``,
    ``#ifdef``, ``#ifndef`` push; ``#endif`` pops. Returns the line of the
    FIRST ``#endif`` that makes the stack go negative (extra close), or the
    LAST line if the stack ends non-empty (unclosed ``#if``). ``#else`` /
    ``#elif`` (and C23/C++23 ``#elifdef``/``#elifndef``) without a
    matching ``#if`` is also an error.

    Strings/comments are masked first (so a ``#if`` inside a string literal
    doesn't count). Recognizes ``#`` only at the first non-whitespace position
    on a line (the C preprocessor rule). Handles ``\\`` line continuations
    (splices continued lines before scanning).

    This catches merge artifacts (missing ``#endif``, broken ``#ifdef`` guard)
    that build-pass can't detect when the region is platform-guarded (e.g.
    ``#ifdef SQLITE_MUTEX_W32`` stripped on Linux, hiding conflict markers
    inside the region).
    """
    if not text:
        return None
    # Mask strings/comments so directives inside them don't count.
    masked = _mask_strings_and_comments(text, "c")
    # Splice line continuations: join lines ending with `\` into logical lines.
    # Track the original line number of the first physical line in each splice.
    logical_lines: list[tuple[int, str]] = []
    pending = ""
    pending_line = 0
    for line_no, line in enumerate(masked.split("\n")):
        if pending:
            pending += line
        else:
            pending_line = line_no
            pending = line
        # RR21-58: a continuation backslash may carry trailing blanks
        # or a CRLF's \r — the raw endswith("\\") missed both, breaking
        # the splice on every Windows-line-ending file.
        stripped = pending.rstrip(" \t\r")
        if stripped.endswith("\\"):
            pending = stripped[:-1]
            continue
        logical_lines.append((pending_line, pending))
        pending = ""
    if pending:
        logical_lines.append((pending_line, pending))

    depth = 0
    last_line = 0
    for orig_line, line in logical_lines:
        last_line = orig_line
        if _PP_OPEN_RE.match(line):
            depth += 1
        elif _PP_ELSE_RE.match(line):
            if depth <= 0:
                return orig_line  # #else/#elif without matching #if
        elif _PP_CLOSE_RE.match(line):
            depth -= 1
            if depth < 0:
                return orig_line  # extra #endif
    if depth != 0:
        return last_line  # unclosed #if/#ifdef/#ifndef
    return None


# ---------------------------------------------------------------------------
# C1 (sprint-22): deterministic missing-symbol repair — pure helpers.
#
# The compiler says exactly which symbol is missing; the merge sides
# contain its declaration (the conflict unit just doesn't include it —
# often hundreds of lines away, invisible to the model). These helpers
# connect the two WITHOUT inventing content: only exact declaration
# lines found in base/current/replayed are injected, verbatim, at the
# language-correct import/declaration point, and the result is re-gated
# by the caller's normal compile authority.
# ---------------------------------------------------------------------------

# (language, pattern) — first match group is the missing symbol. The
# unified cross-language table from the shard evidence: C's undeclared
# identifiers/implicit declarations/unknown types, Rust's
# cannot-find/unresolved-import/unknown-prefix/undeclared-module.
_MISSING_SYMBOL_PATTERNS: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("c", re.compile(
        r"['\u2018\u2019]([A-Za-z_]\w*)['\u2018\u2019] (?:does not name a type"
        r"|was not declared|is not a member of)")),
    ("c", re.compile(
        r"['\u2018]([A-Za-z_]\w*)['\u2019] undeclared")),
    ("c", re.compile(
        r"implicit declaration of function ['\u2018]([A-Za-z_]\w*)['\u2019]")),
    ("c", re.compile(
        r"unknown type name ['\u2018]([A-Za-z_]\w*)['\u2019]")),
    ("c", re.compile(
        r"type defaults to ['\u2018]int['\u2019] in declaration of "
        r"['\u2018]([A-Za-z_]\w*)")),
    # P4b (sprint-24): struct-member pattern — redis-0047's
    # "'struct config' has no member named 'interactive'" → inject
    # the member declaration from the parent that has it
    ("c", re.compile(
        r"['\u2018]struct (?:\w+)['\u2019] has no member named "
        r"['\u2018](\w+)['\u2019]")),
    # P4c (sprint-24): incompatible-pointer errors — extract the
    # function name so C1b can search parents for the correct call
    # (redis-0040: "passing argument 2 of 'output_help' from
    # incompatible pointer type" → the correct call exists in replayed)
    ("c", re.compile(
        r"passing argument \d+ of ['\u2018]([A-Za-z_]\w*)['\u2019] "
        r"from incompatible")),
    # S30-118b: the NOT-FOUND phrase mirrors THE ONE shared source
    # (RUST_NOT_FOUND_SYM, at the use rung) — both quote eras and
    # the compound constructor form (the S30-115b probe) — plus
    # THIS consumer's own MACRO alternative (C1 can act on macros
    # via use lines; the rung's vocabulary deliberately excludes
    # them). A drift-guard pin ties the two together.
    ("rust", re.compile(
        r"cannot find (?:type|value|macro|function"
        r"(?:, tuple struct or tuple variant)?)"
        r" [\x60'\u2018]([A-Za-z_]\w*)[\x60'\u2019] in this scope")),
    ("rust", re.compile(r"unresolved import `([A-Za-z_][\w:]*)`")),
    ("rust", re.compile(r"prefix `([A-Za-z_]\w*)` is unknown")),
    ("rust", re.compile(
        r"use of undeclared (?:crate or module|type|value) `([A-Za-z_]\w*)`")),
)


def parse_missing_symbols(error_text: str, language: str | None) -> list[str]:
    """Missing symbols named by compiler diagnostics, unique.

    Ordered by first appearance in the diagnostic text (the
    first-reported symbol is fixed first). ``language`` selects which
    signature family matches ("rust" vs the C family for c/cpp/c++);
    None tries both (diagnostics are unambiguous in practice)."""
    lang = (language or "").lower()
    hits: list[tuple[int, str]] = []
    for fam, pat in _MISSING_SYMBOL_PATTERNS:
        if lang and fam != ("rust" if lang == "rust" else "c"):
            continue
        for m in pat.finditer(error_text or ""):
            s = m.group(1).rsplit("::", 1)[-1]
            if s:
                hits.append((m.start(), s))
    hits.sort()
    out: list[str] = []
    for _pos, s in hits:
        if s not in out:
            out.append(s)
    return out[:6]


def find_symbol_declaration_lines(
    symbol: str, language: str | None, *texts: str,
) -> list[str]:
    """Injectable single-line declarations of ``symbol`` in ``texts``.

    v1 scope — only lines that are complete declarations on their own:
      * rust: ``use a::b::Symbol;`` / ``use a::{X, Symbol};`` /
        ``mod symbol;``
      * C:   prototypes (``... symbol(...);``), typedefs
        (``typedef ... symbol;``), forward declarations
        (``struct symbol;``)
    Definitions (``=``, ``{`` bodies) and comment lines are excluded —
    a partial snippet cannot be spliced verbatim. Order preserved
    (first-seen wins; callers pass sides in preference order)."""
    lang = (language or "").lower()
    is_rust = lang == "rust"
    out: list[str] = []
    for text in texts:
        if not text:
            continue
        for raw in text.splitlines():
            s = raw.strip()
            if not s or s.startswith(("//", "*", "/*", "#")):
                # A `#include` line cannot pass the declaration shape test
                # below (no directive ends with `;`) — there is no
                # directive arm to waive anything into.
                continue
            if s in out:
                continue
            if is_rust:
                if s.startswith("mod ") and s.endswith(";"):
                    m_mod = re.match(r"mod\s+([A-Za-z_]\w*)\s*;$", s)
                    if m_mod and m_mod.group(1) == symbol:
                        out.append(s)
                    continue
                if not (s.startswith("use ") and s.endswith(";")):
                    continue
                if symbol not in re.findall(r"[A-Za-z_]\w*", s):
                    continue
                out.append(s)
            else:
                if "{" in s or "=" in s or not s.endswith(";"):
                    continue
                idents = re.findall(r"[A-Za-z_]\w*", s)
                if symbol not in idents:
                    continue
                # RR13-07: a DECLARATION SHAPE, never a call — the old
                # bare `symbol(` test matched `foo(a, b);` and
                # `return foo(x);`, and the caller injected the CALL at
                # file scope (or aborted believing it present). A
                # prototype has type/storage tokens before the symbol
                # (the RR13-05 shape family); statement keywords never.
                if re.match(r"\s*(?:return|if|while|for|switch)\b", s):
                    continue
                if re.match(
                        rf"\s*(?:(?:extern|static|inline|virtual)\s+)*"
                        rf"(?:[\w:*&<>]+\s+)+"
                        rf"\b{re.escape(symbol)}\s*\(", s):
                    out.append(s)
                elif s.startswith("typedef") and idents[-1] == symbol:
                    out.append(s)
                elif re.match(
                        rf"(struct|union|enum)\s+{re.escape(symbol)}\s*;$", s):
                    out.append(s)
                elif (not re.search(r"[({]", s) and idents[-1] == symbol
                      and idents[0].lower() not in _NON_DECL_KEYWORDS):
                    # plain variable declaration: ``Type name;`` — the
                    # redis-0002 shape (a dropped local's declaration is
                    # injectable verbatim; initializers stay excluded via
                    # the '=' check above). S28-230: the FIRST identifier
                    # must not be a control-flow keyword — "return rule;"
                    # matched as a declaration of `rule` and the injection
                    # ladder inserted the statement as garbage (duckdb-0063).
                    out.append(s)
    return out[:4]


def symbol_injection_point(buffer: str, language: str | None) -> int:
    """0-based line index where an import/declaration line belongs.

    RF-01/RR13-09: ONE anchor law for the whole codebase — families'
    ``import_insert_at`` (after the LAST top-level import/include —
    multiline imports extended to their closer; when the file has
    none, after the leading META region: ``#``-directives, comments,
    blanks — NEVER line 0, which displaced shebangs, landed before
    ``#![no_std]`` (E0753) and outside C include guards). The
    ``language`` parameter is retained for API stability and ignored
    — the law is language-shaped by the lines themselves.
    R34 REVIEW PASS: the walk rides the ``\\r\\n``/``\\n`` axis
    (union_text.file_lines) — the old ``splitlines()`` counted a
    form-feed/U+2028 as a line terminator while RR34-01b moved the
    CONSUMER (``inject_symbol_declaration``) to ``split("\\n")``
    cells, so any exotic break above the anchor overshot the insert
    (live-probed: ``'# hdr\\x0c\\n#include <a.h>\\nint f...'`` put
    the declaration BELOW the function, inside the code body). The
    anchor and the cells now count the same lines — the anchor law's
    own seat, one grid end-to-end."""
    from capybase.families import import_insert_at
    from capybase.union_text import file_lines
    return import_insert_at(file_lines(buffer or ""))

def inject_symbol_declaration(
    buffer: str, decl_line: str, language: str | None,
) -> str | None:
    """Splice ``decl_line`` at the language-correct point, or None.

    None when the declaration is already present (dedup) or malformed."""
    s = (decl_line or "").strip()
    if not s.endswith(";") or "\n" in s:
        return None
    # RR34-01b (found while fixing the relocation grid): the
    # reassembly rode splitlines() + a bare-LF join — a CRLF buffer
    # came back whole-file LF (live-probed; the RR24-41 family law
    # at this chain's emit). RF-701: union_text.line_cells — cells
    # keep their own \r and map 1:1 to splitlines indexes; the
    # inserted line rides the buffer's own convention; the join is
    # byte-exact either way (a trailing terminator is the phantom
    # "" cell, no suffix).
    from capybase.union_text import join_cells, line_cells
    lines = line_cells(buffer or "")
    norm = s.replace(" ", "")
    for ln in lines:
        if ln.strip().replace(" ", "") == norm:
            return None  # already imported/declared
    at = symbol_injection_point(buffer, language)
    lines.insert(at, s + ("\r" if "\r\n" in (buffer or "") else ""))
    return join_cells(lines)


def inject_local_declaration(
    buffer: str, decl_line: str, symbol: str, *,
    use_idx_hint: int | None = None,
) -> str | None:
    """S28-197: insert a FUNCTION-LOCAL declaration before the symbol's
    first use. ``inject_symbol_declaration`` splices at the file-scope
    import point — correct for prototypes/includes, invalid for locals
    with constructor arguments (the tokenizer family of the census: the
    pristine side carries a local such as `SampleCodec codec(behavior,
    keyword_helper);` and the model's splice dropped it; a use-site
    line swap just renames the missing symbol — whack-a-mole, measured
    34/34 in the corpus).
    Insert-before-first-use is the side's own relative position; the
    whole-file compile gate owns the verdict. None when the declaration
    is already present or the symbol has no use site.

    v3.4 ``use_idx_hint``: the FAILING use's line (parsed from the
    compiler error) — first-use is the wrong anchor when other functions
    mention the symbol before the failing function does (pilot4 0126:
    first use sat in an earlier donor function at line 43 while the
    failing use sat at 375; the insert landed in the donor's scope)."""
    s = (decl_line or "").strip()
    if not s or "\n" in s:
        return None
    # R34 REVIEW PASS: RR34-01b's law at the SIBLING — the walk and
    # the reassembly ride ONE grid (RF-701: union_text.line_cells —
    # cells keep their own \r; the trailing terminator is the
    # phantom "" cell). The old splitlines() + bare-LF join returned
    # a pure-CRLF buffer as whole-file LF — the family's most-pinned
    # corruption shape one function below the one the round fixed.
    # The inserted line rides the buffer's own convention.
    from capybase.union_text import join_cells, line_cells
    lines = line_cells(buffer or "")
    norm = s.replace(" ", "")
    pat = re.compile(rf"\b{re.escape(symbol)}\b")
    use_idx = None
    if use_idx_hint is not None and 0 <= use_idx_hint < len(lines) \
            and pat.search(lines[use_idx_hint]):
        use_idx = use_idx_hint
    for i, ln in enumerate(lines):
        if use_idx is None and pat.search(ln):
            use_idx = i
    if use_idx is None:
        return None
    # v3.5 scope-aware dedup (the pilot4 0127 read): an identical
    # declaration in a DONOR function must not block the insert — only
    # a declaration in the failing use's own scope does (each function
    # carries its own local; the side's pattern).
    for i, ln in enumerate(lines):
        if ln.strip().replace(" ", "") == norm and _same_function(
                lines, i, use_idx):
            return None  # already declared in this scope
    lines.insert(use_idx, s + ("\r" if "\r\n" in (buffer or "") else ""))
    return join_cells(lines)


# v3.4: the \b before {sym} is load-bearing — without it the type token
# backtracks to absorb an underscore prefix and `local_cache = ...`
# matches as a declaration of `cache` (pilot4 0126: the false _existing
# guard then skipped the insert for the failing function's own local).
_NON_DECL_KEYWORDS = frozenset((
    "return", "break", "continue", "goto", "case", "default", "else",
    "do", "delete", "new", "throw", "co_return", "co_await", "co_yield"))


# RR13-08: statement keywords never head a declaration — `return
# sym;` matched the shape with `return` as the "type" and the hoist
# moved the RETURN above the use, terminating the function early.
_DECL_SHAPE_TEMPLATE = (
    r"^\s*(?!(?:" + "|".join(_NON_DECL_KEYWORDS) + r")\b)"
    r"(?:auto\s*&?|[\w:<>]+(?:\s*[&*])?)\s*\b{sym}\s*(?:\(|=|;)"
)


def _declaration_line_idx(
        lines: list[str], symbol: str,
        in_scope_with: int | None = None) -> int | None:
    """Index of the first line that DECLARES ``symbol`` (the declaration
    shape: `Type sym(`, `Type sym =`, `Type sym;`, `auto& sym =`).

    RR9-42: with ``in_scope_with``, only a declaration in the SAME
    function as that line counts — a common name declared in a DONOR
    function earlier in the file must not capture the lookup (it
    aborted the hoist as 'already ordered' and made the orchestrator's
    existing-declaration guard miss the target's own scope, feeding
    duplicate-declaration injections)."""
    pat = re.compile(_DECL_SHAPE_TEMPLATE.format(sym=re.escape(symbol)))
    for i, ln in enumerate(lines):
        if pat.match(ln):
            if in_scope_with is None or _same_function(
                    lines, i, in_scope_with):
                return i
    return None


def _linker_definition_evidence(sym: str, side_texts) -> bool:
    """RR31-05/RR32-25: does any pristine side carry DEFINITION
    evidence for a linker-reported symbol? The old \b{sym}\b
    occurrence test let a side that merely CALLS the symbol flag
    merge-attribution — rejecting on linker infra the excuse arm was
    built to grant. The bar: _extract_definition_names with
    ;-terminated DECLARATIONS dropped, over ALL CONTIGUOUS SUBCHAINS
    of the demangled name (for ns::Foo::bar: the class Foo, the
    qualified ns::Foo, the method Foo::bar, the qualified method,
    the namespace ns — the old outermost-only split yielded the
    NAMESPACE and evidence failed for every three-segment shape).
    The chain regex matches the def line's HEAD (before the body
    brace) — an out-of-line void ns::Foo::bar() { matches; a def
    line merely CONTAINING the call does not.

    The symbol arrives as the linker prints it, and an overloaded name
    is printed WITH its parameter list (``bar(int)``,
    ``ns::bar(int)``, ``Foo::operator()(int)``). The demangled NAME is
    the chain; the signature is not part of it, so each member is read
    up to its first parenthesis — with the list kept, no definition
    matched an overloaded name a pristine side defined, and the merge
    that dropped it was excused as infrastructure."""
    from capybase.structural_resolver import (
        _extract_definition_names as _eln)
    parts = [member.split("(", 1)[0] for member in sym.split("::")]
    parts = [member for member in parts if member] or [sym]
    cands = {"::".join(parts)}
    for lo in range(len(parts)):
        for hi in range(lo + 1, len(parts) + 1):
            cands.add("::".join(parts[lo:hi]))
    for txt in side_texts or ():
        names = _eln((txt or "").split("\n"))
        defs = [ln for ln in names.values()
                if not ln.rstrip().endswith(";")]
        if any(n in cands for n in names
               if not names[n].rstrip().endswith(";")):
            return True
        heads = "\n".join(ln.split("{")[0] for ln in defs)
        for c in cands:
            if "::" in c and re.search(rf"\b{re.escape(c)}\b", heads):
                return True
        # RR34-15: the bare-tail leg reads the MASKED text and
        # demands SCOPE evidence — the raw search minted evidence
        # from '// struct bar {' comment ghosts and from an
        # unrelated bare `struct bar` in a DIFFERENT namespace (the
        # blame direction the arm was calibrated to avoid). The
        # enclosing chain's first member must be defined/opened in
        # the same text (namespace/class/struct/enum ns for
        # ns::Foo::bar); a genuinely bare symbol has no scope to
        # demand and keeps today's def-head evidence.
        _mtxt = _mask_strings_and_comments(txt or "", "cpp")
        _scope = parts[0] if len(parts) > 1 else None
        for bare in (c for c in cands if "::" not in c):
            if re.search(
                    rf"\b(?:class|struct|enum)\s+"
                    rf"{re.escape(bare)}\b[^;]*\{{",
                    _mtxt) and (
                    _scope is None or re.search(
                        rf"\b(?:namespace|class|struct|enum)\s+"
                        rf"{re.escape(_scope)}\b", _mtxt)):
                return True
    return False


def _brace_depths(
        lines: list[str], language: str | None = "cpp") -> list[int]:
    """Depth AFTER each line (string/comment masked); 0 = outside any
    block — the file's top level. The module's ONE depth producer:
    callers deriving a before-line view shift it one
    (``[0] + depths[:-1]``, the hoist rung's spelling). ``language``
    selects the mask — the default "cpp" is the historical hard-coded
    mask; the brace balancer's sanity check passes its caller's so the
    walk no longer keeps a private masked running depth whose mask
    could drift from this authority's."""
    depths: list[int] = []
    d = 0
    masked = _mask_strings_and_comments(
        "\n".join(lines), language) if lines else ""
    for ln in masked.split("\n"):
        d += ln.count("{") - ln.count("}")
        depths.append(d)
    return depths


def _same_function(lines: list[str], a: int, b: int) -> bool:
    """True when a declaration at line ``a`` would still be IN SCOPE at
    line ``b`` — no line between them closes below the declaration's own
    enclosing depth. The s27 original keyed on depth-0 lines, which is
    namespace-blind: in `namespace duckdb { ... }` the entire file sits
    at depth >= 1 and function boundaries never reach 0, so ANY two
    lines tested same-function (pilot4 0126: line 34 vs 375, different
    functions). The enclosing-depth drop is also the C++ visibility
    rule itself: a local declared inside an if-block (depth 3) is out
    of scope once the block closes (back to 2), and a namespace-scope
    declaration (depth 1) stays visible across the functions between."""
    depths = _brace_depths(lines)
    lo, hi = min(a, b), max(a, b)
    # RR13-08: the DECLARATION's enclosing depth is the floor — the
    # contract is directional ("a declaration at line a is in scope at
    # line b"), but the old base keyed on the EARLIER line: when the
    # hoist passed decl-after-use (the out-of-order shape, a's whole
    # purpose) the base came from the use's nested block, its close
    # dipped below it, and a perfectly in-scope function-scope
    # declaration read as a different function. The block-visibility
    # law (a block-local is dead after its block closes) is preserved:
    # a's enclosing depth is exactly what closing must not dip below.
    base = depths[a - 1] if a > 0 else 0
    for i in range(lo, hi + 1):
        if depths[i] < base:
            return False
    return True


def hoist_local_declaration(
        buffer: str, symbol: str,
        use_idx_hint: int | None = None) -> str | None:
    """S28-197 v2: MOVE an existing declaration above the symbol's first
    use — the out-of-order subclass, SAME FUNCTION ONLY (0126: `auto&
    cache = GetCache();` existed in an earlier function; a cross-function
    hoist would break the donor, and the use's scope still needs its own
    local). A move, not an insert: no new content enters the file.

    RR9-42: the declaration lookup is SCOPED to the failing use's
    function (use_idx_hint) — the old file-wide first-match bound a
    DONOR function's declaration of a common name, whose earlier use
    then aborted the hoist ('already ordered') before the target's own
    out-of-order pair was ever examined. The scope check now precedes
    the order check: a different function's use is never evidence
    about ours."""
    # RR39-01: the walk AND the reassembly ride ONE grid — the RR34-01b
    # grid law (union_text.line_cells) this ladder's two injectors
    # already ride. The old splitlines() + bare-LF join returned a
    # pure-CRLF buffer as whole-file LF (a silent ending rewrite on a
    # pure MOVE) and split \x0c-bearing lines mid-literal.
    from capybase.union_text import join_cells, line_cells
    lines = line_cells(buffer or "")
    decl_idx = _declaration_line_idx(
        lines, symbol, in_scope_with=use_idx_hint)
    if decl_idx is None:
        return None
    use_pat = re.compile(rf"\b{re.escape(symbol)}\b")
    for i, ln in enumerate(lines):
        if i == decl_idx:
            continue
        if use_pat.search(ln):
            if not _same_function(lines, decl_idx, i):
                continue  # a different function's use — not ours to fix
            if i > decl_idx:
                return None  # already ordered (in scope)
            # RR29-57: scope-narrowing guard — the move places the
            # declaration just above THIS use, INSIDE its enclosing
            # block (scope is braces, not indentation — the decl line
            # keeps its own text). A later in-scope use is visible
            # only while that block stays OPEN: if the brace depth
            # ever dips below the destination's between here and the
            # use, the use lives in a sibling block. Decline: a move
            # that narrows scope is not the neutrality the rung
            # claims ("a move, not an insert").
            # RR31-03: count braces on MASKED lines — a string-literal
            # brace ('char* s = "{"';') inflated the raw series so a
            # REAL scope dip between the destination and a later use
            # read open: the hoist narrowed scope, the later use went
            # undeclared, and the repaired text failed compile on the
            # rung's own watch. R31-F1 (RF-694): the series DERIVES
            # from the module's ONE depth authority (_brace_depths —
            # after-line depths masked by the same law); the hoist's
            # before-line view is the after-line series shifted one.
            _da = _brace_depths(lines)
            _depths: list[int] = [0] + _da[:-1]
            _D = _depths[i]
            for j in range(i + 1, len(lines)):
                if j == decl_idx:
                    continue  # the declaration line itself is not a use
                _lj = lines[j]
                if not use_pat.search(_lj):
                    continue
                if not _same_function(lines, decl_idx, j):
                    continue
                if _depths[j] < _D or min(_depths[i:j + 1]) < _D:
                    return None
            decl_line = lines.pop(decl_idx)
            lines.insert(i, decl_line)
            # join_cells is the cells grid's exact inverse: a trailing
            # terminator is the phantom "" cell, so the suffix dance
            # splitlines forced is gone — the move is byte-exact.
            return join_cells(lines)
    return None


def inject_local_block(
    buffer: str, block_lines: list[str], symbol: str, *,
    use_idx_hint: int | None = None,
) -> str | None:
    """S28-197 v3: transplant a CONTIGUOUS DECLARATION BLOCK (the
    declaring line plus its referenced locals' declaring lines, bounded)
    before the symbol's first use. The 0127 lesson: the single-line
    insert's own arguments were undeclared (state -> tokens, depth >= 3
    vs a budget of 2) — the block moves together, exactly as the real
    resolution moved it. None when the block is already present or the
    symbol has no use site. v3.4 ``use_idx_hint``: insert before the
    FAILING use (compiler-named), not the first mention — see
    ``inject_local_declaration``."""
    if not block_lines or any("\n" in ln for ln in block_lines):
        return None
    # RR39-01: the RR34-01b grid law at the block transplant — cells
    # keep their own \r (the phantom "" cell carries the terminator),
    # and the inserted block lines ride the buffer's own convention
    # (the sibling injector's inserted-line law).
    from capybase.union_text import join_cells, line_cells
    _crlf = "\r\n" in (buffer or "")
    lines = line_cells(buffer or "")
    use_pat = re.compile(rf"\b{re.escape(symbol)}\b")
    use_idx = None
    if use_idx_hint is not None and 0 <= use_idx_hint < len(lines) \
            and use_pat.search(lines[use_idx_hint]):
        use_idx = use_idx_hint
    if use_idx is None:
        for i, ln in enumerate(lines):
            if use_pat.search(ln):
                use_idx = i
                break
    if use_idx is None:
        return None
    # v3.5 (the pilot4 0127 read): presence keys on the ANCHOR — the
    # block line that declares the symbol — and is scope-aware. The
    # v3 key keyed on block_lines[0], which after side-order
    # preservation is the first GENERIC local (`vector<MatcherToken>
    # tokens;`): a donor function's identical local nulled the whole
    # transplant, and the single-line fallback then re-inserted that
    # generic line (or declined on it) — the symbol's declaration
    # never moved. Only an anchor IN THE USE'S OWN SCOPE blocks.
    anchor = next((ln for ln in block_lines
                   if re.match(_DECL_SHAPE_TEMPLATE.format(
                       sym=re.escape(symbol)), ln)), None)
    if anchor is None:
        return None
    a_norm = anchor.strip().replace(" ", "")
    for i, ln in enumerate(lines):
        if (ln.strip().replace(" ", "") == a_norm
                and _same_function(lines, i, use_idx)):
            return None  # already declared in this scope
    out = (lines[:use_idx]
           + [ln + ("\r" if _crlf and not ln.endswith("\r") else "")
              for ln in block_lines]
           + lines[use_idx:])
    return join_cells(out)


def expand_declaration_block(
    side_text: str, decl_line: str, symbol: str, *, max_lines: int = 5,
) -> list[str]:
    """S28-197 v3: expand a declaring line into its contiguous
    declaration block from the side — the declaring line plus the
    contiguous lines above/below it (within the bound) that themselves
    declare locals referenced in the declaring line's arguments.

    v3.5 (the pilot4 0127 read): the walk is CONTIGUOUS in both
    directions from the anchor and the anchor is kept as its RAW side
    line. The v3.1 window walked a ±12 range and rebuilt the block by
    side membership — which (a) let a same-text local from ANOTHER
    function enter the block, and (b) dropped the anchor itself
    whenever the side line carried leading whitespace: the anchor was
    stored stripped (from find_symbol_declaration_lines) and the
    membership rebuild compared raw lines against it, so
    ``MatchState state(...);`` never matched its own tab-prefixed
    copy — the "block" shipped without the symbol's declaration."""
    lines = (side_text or "").splitlines()
    idx = next((i for i, ln in enumerate(lines)
                if ln.strip() == decl_line.strip()), None)
    if idx is None:
        return [decl_line]
    raw_decl = lines[idx]
    # locals referenced in the declaration (constructor args / initializer)
    arg_pat = re.compile(r"\b([a-z_][a-z0-9_]*)\b")
    keywords = {symbol, "auto", "const", "static", "true", "false", "nullptr"}
    referenced = {t for t in arg_pat.findall(raw_decl)
                  if t not in keywords and not t[0].isupper()}
    if not referenced:
        return [raw_decl]

    def _declares(ln: str) -> bool:
        return any(re.match(_DECL_SHAPE_TEMPLATE.format(sym=re.escape(s)), ln)
                   for s in referenced)

    # v3.5: contiguous walk — nearest neighbours ABOVE first (the C++
    # local-declaration convention), then below, capped by max_lines.
    block = [raw_decl]
    i = idx - 1
    while i >= 0 and len(block) < max_lines and _declares(lines[i]):
        block.insert(0, lines[i])
        i -= 1
    j = idx + 1
    while (j < len(lines) and len(block) < max_lines
           and _declares(lines[j])):
        block.append(lines[j])
        j += 1
    return block


def _token_skeleton_ok(bad: str, best: str, floor: float = 0.3) -> bool:
    """S28-241.3(c): the replacement must share a token skeleton with the
    replaced line beyond the raw ratio floor. Jaccard on identifier
    tokens — the 0127 garbage (line 1 replaced by a function header
    dissimilar to everything) scores ~0 and declines; a true
    counterpart of the same statement shares most tokens and passes."""
    toks_a = set(re.findall(r"[A-Za-z_]\w*", bad))
    toks_b = set(re.findall(r"[A-Za-z_]\w*", best))
    if not toks_a or not toks_b:
        return False
    return (len(toks_a & toks_b) / len(toks_a | toks_b)) >= floor


def find_replacement_line(
    buffer: str, error_text: str, language: str | None,
    *parent_texts: str,
    file_path: str | None = None,
) -> tuple[int, str] | None:
    """C1b REPLACE mode: find the corrupted line and its parent replacement.

    For type-default/corrupted-line errors (``type defaults to 'int'``,
    ``expected identifier``), the correct line often exists verbatim in a
    parent side. Returns (buffer_line_index, replacement_line) or None.
    Nothing invented — the replacement must appear verbatim in a parent.

    S28-241.3 attribution guards (the 0127 regression: an included-header
    error anchored the BUFFER's line 1 and the rung replaced it with an
    unrelated function header):
    (a) when ``file_path`` is given, the error's own file:line:col must
        name THE CONFLICT FILE (stem match) — included-header and
        sibling-file errors skip the rung entirely;
    (b) the anchor is that error's line — never a first-match from
        another file's include chain;
    (c) the replacement must clear the token-skeleton floor
        (:func:`_token_skeleton_ok`).
    """
    import difflib as _dl

    def _basename(p: str) -> str:
        # RR15-38: EXACT basename, extension kept — the extension-
        # stripping _stem conflated an included header with its
        # implementation file (lexer.h:42 anchored lexer.c's line 42
        # and the rung replaced an innocent line with parent text).
        # Case-insensitive: compilers normalize path case on some
        # toolchains; the extension still discriminates.
        return p.replace("\\", "/").rsplit("/", 1)[-1].lower()

    lines = buffer.split("\n")
    # The live-follower scan below reads MASKED cells (the mask is
    # length-preserving, so every index stays aligned): a comment blanks
    # out and the not-_ns arm skips it, while a live C statement may BEGIN
    # with '*' (*out = 2;) — the scan's raw-line skip list, copied from
    # the declaration scanner where a '*' line continues a comment, took
    # the dereference for a comment and read the block as ended, admitting
    # the jump over it. A '}' inside a multi-line string is masked too and
    # no longer ends the block.
    try:
        _masked_lines = _mask_strings_and_comments(
            buffer, language).split("\n")
    except Exception:  # noqa: BLE001 — masker failure falls back raw
        _masked_lines = lines
    if len(_masked_lines) != len(lines):
        _masked_lines = lines
    # Locate the error line — attributed (a): among ALL file:line:col
    # matches in the error text, only those naming the conflict file
    # may anchor the buffer.
    err_line = None
    matches = list(re.finditer(r"(\S+?):(\d+):\d+", error_text))
    if file_path:
        want = _basename(file_path)
        for m in matches:
            if _basename(m.group(1)) == want:
                err_line = int(m.group(2)) - 1  # 0-based
                break
        if err_line is None:
            return None  # the errors name other files — not ours to fix
    else:
        m = re.search(r":(\d+):\d+", error_text)
        if not m:
            return None
        err_line = int(m.group(1)) - 1
    if err_line < 0 or err_line >= len(lines):
        return None
    bad = lines[err_line]

    for parent in parent_texts:
        if not parent:
            continue
        p_lines = parent.split("\n")
        # Find the most similar parent line (the bad line's counterpart)
        best = max(
            p_lines,
            key=lambda pl: _dl.SequenceMatcher(
                None, bad.strip(), pl.strip(), autojunk=False).ratio(),
            default=None,
        )
        if best is None:
            continue
        ratio = _dl.SequenceMatcher(
            None, bad.strip(), best.strip(), autojunk=False).ratio()
        if (0.3 < ratio < 1.0 and best.strip() and best.strip() != bad.strip()
                and _token_skeleton_ok(bad, best)):
            # Do not replace a non-exiting statement with an unconditional
            # jump/return when live statements follow it in the same block:
            # that turns the remaining statements into unreachable dead code
            # while making the buffer appear to compile (php-history-0076).
            _jump_re = re.compile(
                r"^(?:return|break|continue|goto|throw|raise)\b")
            if (_jump_re.match(best.strip())
                    and not _jump_re.match(bad.strip())):
                _next_live = False
                for _nxt in _masked_lines[err_line + 1:]:
                    _ns = _nxt.strip()
                    if (not _ns or _ns.startswith(("//", "/*", "#"))):
                        continue
                    # A block/case boundary or label means nothing live
                    # follows in this block.
                    if (_ns.startswith(("}", "case ", "default:"))
                            or re.match(r"^[A-Za-z_]\w*\s*:$", _ns)):
                        break
                    # For indentation-delimited languages (Python), a dedent
                    # ends the block.
                    if (language == "python"
                            and (len(_nxt) - len(_nxt.lstrip()))
                            < (len(bad) - len(bad.lstrip()))):
                        break
                    _next_live = True
                    break
                if _next_live:
                    continue
            return (err_line, best)
    return None


#: C1b guard (G2, redis-0014): statement headers are not definitions. The
#: definition matcher feeds any ``{``-terminated line containing the symbol
#: here; an ``if ((pid = wait3(&statloc,...)) != 0) {`` header mechanically
#: became ``...);`` — a STATEMENT injected at file scope, itself a syntax
#: error ('expected identifier or ( before if'). Only definition-shaped
#: lines (return-type + identifier + params) may yield prototypes.
_PROTO_CTRL_RE = re.compile(
    r"^\s*(?:}?\s*else\s+)?(if|for|while|switch|do|else|return)\b")


def derive_prototype(definition_line: str) -> str | None:
    """C1b: derive a forward declaration from a definition signature.

    ``static int foo(void) {`` → ``static int foo(void);`` — a mechanical
    transform of verbatim side content (redis-0013's cliSwitchProto).
    Control-flow headers are rejected (statement, not declaration)."""
    s = definition_line.rstrip()
    if not s.endswith("{"):
        return None
    if _PROTO_CTRL_RE.match(s):
        return None
    return s[:-1].rstrip() + ";"


def _split_use_group(canonical: str):
    """Split a canonical use statement into ``(prefix, items)`` when it is a
    flat single-level group (``pub use crate::{a,b}`` → ``("pub use
    crate::", {a, b})``); None otherwise (nested groups, plain paths).

    Items are opaque strings — ``error::*`` and ``a as b`` compare literally,
    which is exactly the binding semantics for same-prefix groups: dropping
    ``{A,B}`` when ``{A,B,error::*}`` exists binds A and B identically (a
    ``*`` item glob-imports its module's contents, not sibling items).
    """

    m = re.match(
        r"^((?:pub(?:\([^)]*\))?\s+)?use\s+[A-Za-z_][\w:]*::)\{([^{}]*)\}$",
        canonical)
    if not m:
        return None
    items = frozenset(i.strip() for i in m.group(2).split(",") if i.strip())
    if not items:
        return None
    return m.group(1), items


def _use_stmt_canonical_key(stmt_text: str) -> str | None:
    """Canonical comparison form of a use statement, or None when unsafe.

    Whitespace is collapsed; items inside each brace group are sorted;
    trailing ``;`` and ``,`` are stripped. Two statements with the same key
    bind identical names (module paths included in the key verbatim), so
    removing the later one never changes semantics. Returns None when the
    statement has unbalanced/unusually-nested braces — the caller then
    skips dedup for it (conservative).
    """

    t = re.sub(r"\s+", " ", stmt_text).strip().rstrip(";").strip()
    if t.count("{") != t.count("}"):
        return None

    def _sort_group(m: "re.Match[str]") -> str:
        items = [i.strip().rstrip(",") for i in m.group(1).split(",") if i.strip()]
        return "{" + ",".join(sorted(items)) + "}"

    # Innermost-first for nested groups: repeatedly sort brace-free groups.
    # Braces remain in the canonical form (they are use syntax) — the loop
    # just needs to reach a fixed point.
    for _ in range(3):
        new = re.sub(r"\{([^{}]*)\}", _sort_group, t)
        if new == t:
            break
        t = new
    return t


def _dedup_rust_use_statements(text: str) -> str | None:
    """R2 (sprint-22) + P1c (sprint-24): remove duplicate ``use`` statements.

    Union-merged re-export lists can carry the same ``use`` line twice —
    rustc rejects each duplicate with "the name `X` is defined multiple
    times" (sea-orm-0021: 17 errors from three duplicated re-exports).
    Removing the duplicate never changes semantics. Scope-aware: dedup
    only within the same enclosing BLOCK (IC8, TRIAL-R42: the scope was
    the indentation level, and sibling blocks at one depth collided —
    sea-orm-0027's match arms each open their own block with a
    block-scoped ``use sqlx::Row;``; the dedup deleted 8 of the 10 the
    oracle carries, so ``row.try_get`` no longer resolved in those arms,
    and the same law deleted ``mod b``'s import because ``mod a`` had one).

    The sweep works over LOGICAL statements (multi-line groups end at
    their closing ``;``) with canonical-form comparison:

    - ``pub use`` lines (the original sweep only matched ``use `` — the
      sea-orm re-export class was invisible to it);
    - order/whitespace-normalized keys (``{b, c}`` ≡ ``{c , b}`` ≡ a
      multi-line group);
    - SUBSET collapse (cycle-G): when two same-(indent, attrs, prefix)
      groups overlap, the smaller is absorbed — every name it binds is
      bound by the larger, in BOTH drop directions. The sea-orm cascade
      merges produce union groups plus residual side fragments (subset
      overlap, not exact duplicates); exact-only matching left the
      "defined multiple times" errors standing.
    - attribute context (``#[cfg(...)]``) is part of the identity: the
      sea-orm oracle has two ``pub use crate::{...}`` groups distinguished
      ONLY by cfg feature — cfg-distinct groups never collide.

    ONE OF TWO DEDUP LAWS, DELIBERATE — the mirror of the note at
    file_linker.deduplicate_imports. This sweep is the whole-file
    candidate pass, the law above: one law per LOGICAL statement, the
    canonical key built by ``_use_stmt_canonical_key``. The linker is
    the spliced-file pass, one law per PHYSICAL line — leaf identity is
    (path, binding, visibility), depth 0 only, a cfg attribute above
    makes the line ineligible, and a line that does not parse is
    skipped. The two disagree by design on ``use a::X;`` against
    ``use a::{X};`` (the canonical forms differ, the leaf identity does
    not), on multi-line groups (merged here, never entered there) and
    on cfg-prefixed lines (context here, ineligible there). The
    whole-file gate judges whatever either law deletes.

    Returns the deduped text, or None when nothing changed.
    """
    if not text:
        return None
    lines = text.split("\n")
    # RR28-09 (RF-685): the group-span walk counts braces on MASKED
    # lines — the RR17-40 pattern this file already applies 90 lines
    # away. A `{`-bearing comment inside a grouped use held depth > 0
    # past the group's `};` (the span swallowed the following
    # statements, canonical came back None, and real duplicate uses
    # below the group escaped dedup entirely); a `}`-bearing comment
    # truncated the span. Length-preserving mask — indices align.
    from capybase.brace_utils import masked_lines as _mlines
    mlines = _mlines(text, "rust")
    # The innermost enclosing block of each line (the line index of its
    # opening brace; -1 = module scope) — the dedup's scope identity.
    block_of: list[int] = []
    _open: list[int] = []
    for _k, _ml in enumerate(mlines):
        block_of.append(_open[-1] if _open else -1)
        for _ch in _ml:
            if _ch == "{":
                _open.append(_k)
            elif _ch == "}" and _open:
                _open.pop()
    # Parse into logical statements: (start, end_exclusive, attrs_start,
    # indent, attrs, canonical, split) — split is (prefix, items) for flat
    # groups, None otherwise.
    stmts: list[dict] = []
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        s = ln.strip()
        if not s.startswith(("use ", "pub use ", "pub(crate) use ")):
            i += 1
            continue
        # RR15-39 (leg 2): multi-line attributes — #[cfg(\n  feature
        # = "x"\n)] — the old scan required every attribute line to
        # start with #[, so the closer `)]` stopped it and a dropped
        # duplicate orphaned the attribute above it (live probe). The
        # blueprint's walk was rejected: its continuation test
        # (`not prev.endswith("]")`) absorbs ANY preceding code line
        # not ending in `]` — a use/stmt above the attribute included.
        # Backward state machine instead: a `]`-ending non-#[ line is
        # a multi-line CLOSER; its opener must be found above, and an
        # unfinished walk (stray `]` with no opener) reverts to the
        # last COMPLETE attribute boundary — never swallows code.
        attrs_start = i
        last_complete = i
        in_attr = False
        while attrs_start > 0:
            prev = lines[attrs_start - 1].strip()
            if in_attr:
                attrs_start -= 1
                if prev.startswith("#["):
                    in_attr = False
                    last_complete = attrs_start
                continue
            if prev.startswith("#["):
                attrs_start -= 1
                if prev.endswith("]"):
                    last_complete = attrs_start  # single-line attribute
                continue
            if prev.endswith("]"):
                attrs_start -= 1
                in_attr = True
                continue
            break
        attrs_start = last_complete
        stmt_lines = [ln]
        depth = (mlines[i].count("{") - mlines[i].count("}")
                 if i < len(mlines) else
                 ln.count("{") - ln.count("}"))
        j = i
        # RR15-39 (leg 1): strip trailing // comments before the
        # terminator test — `use a::B; // shared` ends with "shared",
        # and the old test swallowed the FOLLOWING statement into the
        # use span (hiding a duplicate use from dedup entirely; on a
        # key collision the swallowed statement was deleted with the
        # duplicate).
        while (depth > 0 or not re.sub(
                r"//.*$|/\*.*?\*/", "", stmt_lines[-1]).rstrip()
                .endswith(";")) \
                and j + 1 < n:
            j += 1
            stmt_lines.append(lines[j])
            mln = mlines[j] if j < len(mlines) else lines[j]
            depth += mln.count("{") - mln.count("}")
            if depth < 0:
                break  # malformed — treat as non-dedupable
        stmt = "\n".join(stmt_lines)
        # RR28-09 leg 2: canonicalization sees the statement WITHOUT
        # line comments — a trailing `// old { names` unbalanced the
        # brace count and the whole group read non-dedupable even with
        # the span fixed (the same comment class RR15-39's terminator
        # test already strips; the kept line keeps its comment).
        stmt_clean = "\n".join(
            re.sub(r"//.*$|/\*.*?\*/", "", sl) for sl in stmt_lines)
        canonical = _use_stmt_canonical_key(stmt_clean) if depth == 0 else None
        split = _split_use_group(canonical) if canonical else None
        stmts.append({
            "attrs_start": attrs_start, "start": i, "end": j + 1,
            "indent": len(ln) - len(ln.lstrip()),
            "block": block_of[i] if i < len(block_of) else -1,
            "attrs": tuple(l.strip() for l in lines[attrs_start:i]),
            "canonical": canonical, "split": split,
        })
        i = j + 1

    # Decide keeps: exact duplicates, then subset absorption (both
    # directions) among same-(block, attrs, prefix) flat groups.
    keep = [True] * len(stmts)
    removed = 0
    seen_exact: set[str] = set()
    kept_groups: list[tuple[int, int, tuple, str, frozenset]] = []
    for idx, st in enumerate(stmts):
        if st["canonical"] is None:
            continue
        key = f"{st['block']}:{st['attrs']}:{st['canonical']}"
        if key in seen_exact:
            keep[idx] = False
            removed += 1
            continue
        seen_exact.add(key)
        if st["split"] is None:
            continue
        _block, _attrs, _prefix, _items = (
            st["block"], st["attrs"], st["split"][0], st["split"][1])
        absorbed = False
        for g_idx, g_block, g_attrs, g_prefix, g_items in kept_groups:
            if (g_idx != idx and _block == g_block and _attrs == g_attrs
                    and _prefix == g_prefix):
                if g_items >= _items:
                    # An earlier kept group already binds everything —
                    # drop this one.
                    keep[idx] = False
                    removed += 1
                    absorbed = True
                    break
                if _items > g_items:
                    # This group absorbs the earlier smaller one.
                    keep[g_idx] = False
                    removed += 1
        if absorbed:
            continue
        kept_groups.append((idx, _block, _attrs, _prefix, _items))
        # Drop absorbed groups from kept_groups (their keep flag is False).
        kept_groups = [g for g in kept_groups if keep[g[0]]]

    if not removed:
        return None
    drop_ranges = set()
    for idx, st in enumerate(stmts):
        if not keep[idx]:
            drop_ranges.update(range(st["attrs_start"], st["end"]))
    out = [l for k, l in enumerate(lines) if k not in drop_ranges]
    return "\n".join(out)


def _try_repair_string_literal(
    text: str, language: str | None = None
) -> str | None:
    """Sprint-22 pre-eval item 2: repair an unterminated quote literal.

    A splice can leave a line with an odd count of unescaped single or
    double quotes — the classic 'missing terminating ' character' error
    (protobuf-0034's exposed defect). Conservative: only when exactly
    ONE line in the whole file is unbalanced, and only by appending the
    missing terminator to that line (never removing or editing content
    — the model's text is preserved, just closed).

    Parity runs on the MASKED line (strings/comments hidden): an
    apostrophe inside a comment ("the virtual machine's program" —
    sqlite-0113/0118) is not a literal delimiter, but raw parity counted
    it, the repair appended a stray ' AFTER the comment, and that quote
    then poisoned string-masking for the rest of the file — every brace
    below became invisible and the coherence gate reported a phantom
    "missing closing brace" on a balanced, oracle-equal splice. A
    genuinely unterminated literal in code stays visible in the masked
    view (the masker only masks what it can close), so the true case is
    preserved.

    ``language`` gates the Rust lifetime exemption: ``'a`` in Rust is a
    lifetime, not an unterminated char literal (counting it made a
    5-lifetime signature line "unbalanced" and the repair appended a
    stray quote after a ``{``). In C/C++ the same shape IS a broken
    char literal (``char c = 'a;``) and must count.
    """
    if not text:
        return None
    _rust = (language or "").lower() in ("rust",)
    # Masked parity for c-family AND rust (both maskers are
    # language-aware and handle char-literal-with-quote correctly: rust's
    # `'"'` masks as a unit — raw parity counted its inner double-quote
    # and the repair appended a stray `"` to PRISTINE axum-0019 sides).
    # The generic masker (language=None) treats a broken char literal as
    # a string and MASKS it — hiding the defect the repair exists to fix
    # (test_unterminated_char_literal_fixed); python prose has no char
    # literals to repair anyway.
    _use_masked = (language or "").lower() in (
        LITERAL_MASK_LANGUAGES)
    # R30-F1: the unclosed-string report rides the same mask call —
    # an unclosed " swallows everything below the opener in the
    # masked view (zero visible quotes anywhere), so the parity scan
    # below structurally cannot see the STRING shape; the lexer's EOF
    # state names the opening line.
    _unclosed: list[tuple[int, str]] = []
    _masked_lines = (
        _mask_strings_and_comments(
            text, language, unclosed_string_out=_unclosed).split("\n")
        if _use_masked else text.split("\n"))

    def _quote_parity(line: str) -> tuple[int, int]:
        """(singles, doubles) count of unescaped quotes.

        Lifetime-aware (rust only): a ``'`` that starts an identifier
        run with NO closing ``'`` within a char-literal's width (≤4
        chars) is a Rust lifetime (``'a``, ``'b``, ``'_``), not a
        literal delimiter.
        """
        singles = doubles = 0
        escaped = False
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if escaped:
                escaped = False
                i += 1
                continue
            if ch == "\\":
                escaped = True
                i += 1
                continue
            if ch == "'" and _rust:
                nxt = line[i + 1] if i + 1 < n else ""
                if nxt and (nxt.isalnum() or nxt == "_"):
                    # `'a` — char literal only when a closing `'` follows
                    # within char-literal width; otherwise a lifetime.
                    closer = line.find("'", i + 2, i + 6)
                    if closer != -1:
                        singles += 2  # the pair
                        i = closer + 1
                        continue
                    i += 1  # lifetime — not a delimiter
                    continue
                singles += 1
            elif ch == "'":
                singles += 1
            elif ch == '"':
                doubles += 1
            i += 1
        return singles, doubles

    bad_lines = []
    for i, line in enumerate(_masked_lines):
        s, d = _quote_parity(line)
        if s % 2 == 1 or d % 2 == 1:
            bad_lines.append((i, s, d))
    # R30-F1: exactly one defect of exactly one shape repairs — a
    # VISIBLE parity break (the char-literal class, the sqlite-0113
    # masked law), or ONE unclosed one-line quote whose line-end
    # closer the splice dropped (the protobuf-0034 string class: the
    # masked view hides it whole, so the lexer's EOF state supplies
    # the opening line; the closer belongs at that line's END — the
    # content below the opener is intact code the swallow merely
    # misread). Triple-quoted/raw shapes close on a LATER line and
    # decline. BOTH signals = two defects — not a single-line fix,
    # decline (the rung's own one-shot law).
    q, i = "", -1
    if len(bad_lines) == 1 and not _unclosed:
        _bi, s, d = bad_lines[0]
        if s % 2 == 1:
            q, i = "'", _bi
        elif d % 2 == 1:
            q, i = '"', _bi
    elif (not bad_lines and len(_unclosed) == 1
              and _unclosed[0][1] in ('"', "'", "char")):
        i, _kind = _unclosed[0]
        q = "'" if _kind in ("'", "char") else '"'
    if i < 0:
        return None  # multiple, zero, mixed, or a multi-line closer shape
    lines = text.split("\n")
    # RR39-19: a CRLF cell ends with \r — the closer belongs BEFORE
    # it, on the literal's own line. Appending after the \r minted
    # `'a;\r'` (a two-char literal holding the CR) with the terminator
    # at column 1 of the next line, and gcc rejected the repair's own
    # artifact ('missing terminating ' character') — the working
    # one-edit fix lost, retry feedback poisoned.
    _cell = lines[i]
    lines[i] = (_cell[:-1] + q + "\r") if _cell.endswith("\r") \
        else (_cell + q)
    # verify: no remaining unbalanced lines. RR30-11: MASKED parity —
    # the detection above ran masked (an apostrophe inside a comment is
    # not a literal delimiter), so the re-verify must too: raw parity
    # here made any comment line with an odd apostrophe count ("// the
    # user's config") force return None AFTER a correct repair — the
    # rung was silently unavailable on essentially every realistic
    # C/C++ candidate, and the budget flowed to the LLM path with a
    # reason no journal named. The repaired line ITSELF stays raw: the
    # masker's own char-literal handling is asymmetric on the repaired
    # shape ('a;' masks unevenly) and masked parity would false-fail
    # the fix it just made.
    if _use_masked:
        _re_masked = _mask_strings_and_comments(
            "\n".join(lines), language).split("\n")
        if len(_re_masked) != len(lines):  # masker must preserve structure
            return None
    else:
        _re_masked = lines
    for j, line in enumerate(lines):
        s2, d2 = _quote_parity(line if j == i else _re_masked[j])
        if s2 % 2 == 1 or d2 % 2 == 1:
            return None
    return "\n".join(lines)


def _delimiter_imbalance_line(
    text: str, language: str | None,
) -> tuple[int, str] | None:
    """(0-based line, char) of the first unmatched ) or ], or None.

    String/comment stripped via _strip_strings_comments (same
    foundations as the brace checker); parens/brackets stack-walked
    together so nesting mismatches surface."""
    cleaned = _strip_strings_comments(text, language)
    stack: list[tuple[int, int, str]] = []
    _pairs = {"(": ")", "[": "]", ")": "(", "]": "["}
    for li, line in enumerate(cleaned):
        for ci, ch in enumerate(line):
            if ch in "([":
                stack.append((li, ci, ch))
            elif ch in ")]":
                _expected_open = _pairs[ch]  # ")" -> "(", "]" -> "["
                if not stack or stack[-1][2] != _expected_open:
                    return (li, ci)
                stack.pop()
    return None


def _try_repair_delimiter(
    text: str, language: str | None,
) -> str | None:
    """Single-edit repair for one unmatched ) or ].

    An unmatched close means either a stray closer (delete it) or a
    missing opener earlier on the line. Conservative: only the
    stray-closer deletion (the zenodo-0085 shape: a portfolio splice
    left one ')' too many); anything needing an invented opener
    declines."""
    imb = _delimiter_imbalance_line(text, language)
    if imb is None:
        return None
    li, ci = imb
    lines = text.split("\n")
    if li >= len(lines):
        return None
    line = lines[li]
    if ci >= len(line):
        return None
    # delete the stray closer at the reported column
    candidate = line[:ci] + line[ci + 1:]
    lines[li] = candidate
    out = "\n".join(lines)
    if _delimiter_imbalance_line(out, language) is None:
        return out
    return None


def _try_balance_braces_iterated(
    text: str, language: str | None = None, *,
    max_rounds: int = 3,
) -> str | None:
    """Iterated single-imbalance repair for multi-gap failures.

    The single-shot rung declines anything needing more than one edit;
    multi-unclosed-brace failures (sqlite-0019: 2, sqlite-0029: 4) got
    zero deterministic attempts. Each round applies the one-edit repair
    and re-checks; the first non-improving round returns what we have
    (only if fully balanced) or None.

    P6 (sprint-23 batch E): 3-round convergence stop. If the imbalance
    location KEEPS MOVING after 3 repairs, the structure is fundamentally
    corrupted (e.g., a missing `}` for an entire impl block). Deterministic
    patching cannot safely guess the correct structure beyond 3 attempts.
    Escalation is the honest outcome."""
    current = text
    last_imbalance = None
    for round_n in range(max_rounds):
        imb = _brace_imbalance_line(current, language)
        if imb is None:
            return current if current != text else None
        # P6: if the imbalance is at the SAME line as the previous round,
        # the repair isn't converging — stop (fundamental corruption)
        if last_imbalance is not None and imb == last_imbalance:
            break
        last_imbalance = imb
        repaired = _try_balance_braces(current, language)
        if repaired is None or repaired == current:
            break
        current = repaired
    if current != text and _brace_imbalance_line(current, language) is None:
        # P6/cycle B (sprint-24): sanity-check the result — balanced braces
        # don't guarantee valid syntax (sqlite-0019: the inserted brace
        # created "expected identifier before 'if'" despite balancing).
        # A quick heuristic: the result shouldn't have syntax-keyword lines
        # at brace-depth 0 that don't look like top-level constructs.
        if is_c_family(language):
            # RR9-41: the old depth check crashed — sum() over a single
            # INTEGER (TypeError: 'int' object is not iterable) on the
            # FIRST keyword line any repaired candidate carried, and its
            # current.index(line) was a first-occurrence BYTE index even
            # absent the crash. The before-line depths derive from the
            # module's ONE depth producer (the hoist rung's own
            # spelling), through this rung's language — the private
            # masked running walk is gone (its mask could drift from
            # the authority's hard-coded one).
            _depths = [0] + _brace_depths(
                current.split("\n"), language)[:-1]
            for i, line in enumerate(current.split("\n")):
                stripped = line.strip()
                # A line starting with 'if' or 'for' at depth 0 (no
                # enclosing brace) is a syntax error in C (statements
                # can't appear at file scope)
                if (stripped.startswith(("if ", "if(", "for ", "for(",
                                          "while ", "while(", "return"))
                        and i > 0):
                    if _depths[i] == 0:
                        return None  # bad insertion — revert
        return current
    return None


def whole_file_dead_code_repair(
    resolved_text: str, failures: list,
) -> tuple[str, int] | None:
    """Deterministic repair for the whole-file ``unreachable_code`` gate
    (S28-102 TASK 3, built S28-133): a stacked-return merge — a small model
    emits both sides' return statements one after the other — hard-fails
    the validator; the second statement is dead.

    Deletes the flagged unreachable statements (whole spans, multi-line
    included) from the merged file and re-checks with the same detector:
    the repair must clear it completely. Refuses a deletion that would
    empty the file. Returns ``(repaired_text, deleted_line_count)`` or
    None when the failures aren't this shape / the repair doesn't clear /
    there is nothing unreachable.
    """
    if not failures or not resolved_text.strip():
        return None
    if not any(getattr(f, "validator", "") == "unreachable_code"
               for f in failures):
        return None
    spans = _py_unreachable_spans(resolved_text)
    if not spans:
        return None
    # RR32-05: sweep ONLY the flagged occurrences. The validator's
    # baseline suppression (RR29-12/RR30-45) deliberately does NOT
    # flag pre-existing dead code — but the old sweep ran the raw
    # detector over the whole text and its adopt gate demanded the
    # detector come back EMPTY, impossible without deleting the
    # baseline's dead lines too: in any file with pre-existing dead
    # code the rung either declined forever or shipped having
    # deleted lines the merge never touched — the no-worse-than-
    # before doctrine inverted by the validator's own repair seat.
    _flagged: set[int] = set()
    for f in failures:
        if getattr(f, "validator", "") != "unreachable_code":
            continue
        _ln = (getattr(f, "detail", None) or {}).get("line")
        if isinstance(_ln, int):
            _flagged.add(_ln - 1)          # 0-based
    lines = resolved_text.split("\n")
    delete: set[int] = set()
    _kept: list = []
    for _func, _kind, start1, end1 in spans:
        start0 = start1 - 1
        end0 = end1  # exclusive
        if start0 < 0 or end0 > len(lines):
            return None
        if _flagged and not (set(range(start0, end0)) & _flagged):
            _kept.append((_func, _kind, start1, end1))  # baseline
            continue
        delete.update(range(start0, end0))
    if not delete:
        return None
    kept = [line for i, line in enumerate(lines) if i not in delete]
    if not any(line.strip() for line in kept):
        return None  # the deletion would empty the file — refuse
    repaired = "\n".join(kept)
    # adopt gate: every FLAGGED defect cleared, and nothing NEW.
    # The remaining spans match the surviving baseline class BY
    # SIGNATURE (func, kind, length) — deletion SHIFTS line numbers,
    # so a coordinate comparison would read the shifted survivor as
    # new dead code and decline the exact repair the law wants.
    _sig = lambda sp: sorted((f, k, e - s) for f, k, s, e in sp)
    _rem = _py_unreachable_spans(repaired)
    if _sig(_rem) != _sig(_kept):
        return None  # something survived that should not, or the
        # deletion itself created new dead code
    return repaired, len(delete)


def delimiter_failure_shape(messages: list[str]) -> str | None:
    """Classify failure messages into P6b's splice-repair shapes.

    Returns ``"delim"`` (unmatched paren/bracket), ``"brace"`` (mismatched
    closing delimiter / brace imbalance / unmatched brace), ``"pystring"``
    (unterminated python triple-quoted string — S28-79), ``"pp"``
    (unbalanced preprocessor conditional), or ``None``.
    Single source for both the candidate-level P6b check and the
    whole-file repair beam rung (s27-extend-21: they were two copies of
    the same string heuristics).
    """
    for m in messages:
        if ("unmatched '" in m and ("}" not in m) and (")" in m or "]" in m)):
            return "delim"
    for m in messages:
        if ("mismatched closing delimiter" in m
                or "brace imbalance detected" in m
                or ("unmatched '" in m and "}" in m)):
            return "brace"
    for m in messages:
        if "unterminated" in m and "string literal" in m:
            return "pystring"
    for m in messages:
        if "unbalanced preprocessor" in m:
            return "pp"
    return None


def splice_level_delimiter_repair(
    original_worktree_text: str,
    marker_span: tuple[int, int],
    resolved_text: str,
    messages: list[str],
    language: str | None,
) -> tuple[str, str] | None:
    """P6b's splice-level delimiter/brace surgery — the single implementation.

    Splices ``resolved_text`` into the unit's worktree text, repairs the
    delimiter/brace imbalance on the SPLICED WHOLE FILE (position-correct,
    unlike a whole-buffer balancer whose append lands at EOF), remaps the
    marker span through the line diff (the brace repair may delete lines),
    and extracts the repaired REGION back out so the result stays
    splice-safe for any caller.

    Returns ``(repaired_region, form)`` with form in ``{"delim", "brace",
    "pystring", "pp"}``, or None when the messages aren't a repairable shape /
    the repair didn't change anything / the extracted region is empty.

    Used by BOTH the candidate-level P6b check (unit validation failures)
    and the whole-file repair beam rung (whole-file gate failures) —
    s27-extend-21 closed the wiring gap where whole-file-gate failures with
    the same message shape never reached this surgery.
    """
    shape = delimiter_failure_shape(messages)
    if shape is None or not resolved_text.strip() or marker_span is None:
        return None
    from capybase.adapters.parsers import _resolved_splice_lines

    try:
        spliced = splice_resolution(
            original_worktree_text, marker_span, resolved_text)
    except Exception:  # noqa: BLE001 — splice on bad spans is caller's error
        return None
    repaired = None
    if shape == "delim":
        if _delimiter_imbalance_line(spliced, language) is not None:
            repaired = _try_repair_delimiter(spliced, language)
            if (repaired is not None
                    and _delimiter_imbalance_line(repaired, language) is not None):
                repaired = None
    if repaired is None:  # brace shape, or the delim repair declined
        braced = _try_balance_braces(spliced, language)
        if braced is not None and braced != spliced:
            repaired = braced
            shape = "brace"
    if repaired is None and shape == "pp":
        # S28-106: unclosed #if/#ifdef at the region — the fragment dropped
        # the closer that lived at the original block's end. The whole-text
        # balancer's sibling-boundary heuristic can target the WRONG opener
        # (libuv-0089: it inserted before the last #ifdef, leaving depth 1,
        # and declined); the position-correct edit is the REGION END. Only
        # the deficit>0 shape (missing #endif); deletions stay with the
        # existing balancer's directive-only path.
        _masked = _mask_strings_and_comments(spliced, "c")
        _masked_lines = _masked.split("\n")
        _def = _directive_depth(_masked_lines)
        if _def > 0:
            _sp = spliced.split("\n")
            # RR39-02: the closer's insertion index counts the
            # fragment on the SAME \n grid the splice itself and the
            # region remap below ride (_resolved_splice_lines — the
            # file's own quoted law). The old splitlines() count split
            # a \x0c-bearing literal, the #endif landed below the
            # region, and the remap cut it back out: the "repaired"
            # region returned UNCHANGED under the 'pp' success form.
            _at = marker_span[0] + len(_resolved_splice_lines(
                resolved_text,
                followed=(marker_span[1] + 1) < len(
                    original_worktree_text.split("\n"))))
            # The close at the region end is taken only when the region
            # accounts for the whole deficit by itself. When the text
            # after the region closes a directive the region opened, the
            # region opens more than the file is short of, and where its
            # closer belongs — inside the region or at its end — is not
            # in the count (sqlite-history-0053: the union of two halves
            # that each rely on the #endif shared after the conflict; the
            # close at the region end left the first half wrapped around
            # the second). Read on the masked lines only where they share
            # the spliced text's line grid.
            _region_net = _def
            if len(_masked_lines) == len(_sp):
                _region_net = (
                    _directive_depth(_masked_lines[:_at])
                    - _directive_depth(_masked_lines[:marker_span[0]]))
            if _at <= len(_sp) and _region_net == _def:
                _cand = _sp[:_at] + ["#endif"] * _def + _sp[_at:]
                _cand_txt = "\n".join(_cand) + ("\n" if spliced.endswith("\n") else "")
                if _cand_txt != spliced and _preprocessor_imbalance_line(
                        _cand_txt) is None:
                    repaired = _cand_txt
    if repaired is None and shape == "pystring":
        # S28-79/S28-90: unterminated python triple-quoted string on the
        # SPLICED file — the fragment is often balanced and the splice is
        # what broke (the conflict sat inside a docstring). Two candidates,
        # each judged by py_compile on the whole spliced file:
        #
        # 1. STATE BRIDGE (primary, preservation-safe by construction):
        #    the scanner's unpaired delimiter T is the ORIGINAL tail's
        #    closer misread as an opener (the fragment dropped/changed the
        #    span's opener pairing). Re-insert the matching opener right
        #    after the fragment region: the tail's docstring body returns
        #    to string state and T closes it — the original pairing,
        #    restored. Nothing is swallowed (the bridged region is exactly
        #    the original docstring body).
        # 2. CALIBRATED CLOSE: python's "detected at line N" is the EOF
        #    line (S28-90); the closer goes AFTER it. Compile-judged, so a
        #    code-swallowing candidate is rejected only by ... nothing —
        #    this candidate is last-resort and the downstream oracle-sim
        #    catches semantic loss.
        detected = None
        for m in messages:
            _m = re.search(r"detected at line (\d+)", m or "")
            if _m:
                detected = int(_m.group(1))
                break
        imb = _py_string_imbalance(spliced)
        if imb is not None:
            _t_line, delim = imb
            sp_lines = spliced.split("\n")
            # RR39-02's grid law at the state-bridge seat — the bridge
            # delimiter lands right after the fragment's RENDERED
            # lines (\n grid), never one line late.
            bridge_at = marker_span[0] + len(_resolved_splice_lines(
                resolved_text,
                followed=(marker_span[1] + 1) < len(
                    original_worktree_text.split("\n"))))
            if bridge_at <= len(sp_lines):
                sp_lines.insert(bridge_at, delim)
                candidate = "\n".join(sp_lines) + (
                    "\n" if spliced.endswith("\n") else "")
                # an oracle that timed out is not a clean compile — the
                # undecidable message declines the adoption
                _ok, _msg = _compile_python(candidate)
                if (candidate != spliced and _ok
                        and _msg != _PY_COMPILE_UNDECIDABLE):
                    repaired = candidate
        if repaired is None and detected is not None:
            sp_lines = spliced.split("\n")
            if 1 <= detected <= len(sp_lines):
                sp_lines.insert(detected, '"""')
                candidate = "\n".join(sp_lines)
                _ok, _msg = _compile_python(candidate)
                if (candidate != spliced and _ok
                        and _msg != _PY_COMPILE_UNDECIDABLE):
                    repaired = candidate
        if repaired is None and _py_string_imbalance(spliced) is not None:
            repaired = _try_close_unterminated_string(
                spliced, detected_line=detected)
            if (repaired is not None
                    and _py_string_imbalance(repaired) is not None):
                repaired = None
    if repaired is None:
        return None
    # Remap the marker span through the line diff (the brace repair may
    # have deleted lines; the paren repair is single-char, indices never
    # move but the remap is harmless for it).
    # RR10-45: the region is anchored in SPLICED coordinates by the
    # SPLICE ITSELF — the resolved text renders its OWN line count
    # (almost always fewer than the marker block it replaces; the
    # markers add three-plus lines), and the old end-anchored slice
    # measured the ORIGINAL marker extent, swallowing every line
    # between the region's true end and the old marker end into the
    # unit's text (whole following functions DUPLICATED into the file
    # on the back-splice). The diff remap is bidirectional now: an
    # insert before the region shifts it right (the old delete-only
    # accounting truncated inserted closers off the region's tail).
    start, end = marker_span
    rendered = len(_resolved_splice_lines(
        resolved_text, followed=(end + 1) < len(
            original_worktree_text.split("\n"))))
    reg_start = start                 # [reg_start, reg_end) in SPLICED space
    reg_end = start + rendered
    sp_lines = repaired.split("\n")
    orig_lines = spliced.split("\n")
    if len(orig_lines) != len(sp_lines):
        import difflib as _dl

        sm = _dl.SequenceMatcher(None, orig_lines, sp_lines, autojunk=False)

        def _map_idx(idx: int) -> int:
            shift = 0
            for _tag, i1, i2, j1, j2 in sm.get_opcodes():
                if _tag == "equal":
                    continue
                if i2 <= idx:          # wholly before the boundary
                    shift += (j2 - j1) - (i2 - i1)
                elif i1 < idx:         # straddles: land at the change's start
                    # RR15-42: the change's start in sp-space IS j1 —
                    # the old idx + shift + (j1 - i1) double-counted the
                    # accumulated shift (j1 - i1 == shift by opcode
                    # construction: idx + 2*shift), and with shift == 0
                    # it returned idx UNMAPPED — a straddling delete run
                    # sliced the FOLLOWING FUNCTION into the region (the
                    # RR10-45 corruption class, live-probed).
                    return j1
                else:
                    break
            return idx + shift

        rs = _map_idx(reg_start)
        re_ = _map_idx(reg_end)
    else:
        rs, re_ = reg_start, reg_end
    region = "\n".join(sp_lines[rs:max(rs, re_)])
    if not region.strip():
        return None
    return region, shape


#: TRIAL-R43 (IC7): openers whose contents conventionally do NOT indent —
#: a C++ namespace and an extern "C" linkage block. Never the construct
#: that lost its closer, and their first definition is no "sibling".
_CONTAINER_OPENER_RE = re.compile(
    r'^\s*(?:(?:inline\s+)?namespace\b[^;{]*|extern\s+"C(?:\+\+)?"\s*)'
    r'\{\s*(?://.*|/\*.*)?$')
#: a statement label / access specifier / case arm — sits at its own
#: block's indentation in common styles, so it never abandons the block
_BLOCK_LABEL_RE = re.compile(
    r"^(?:case\b.*|default\s*:.*|(?:public|private|protected)\b[^:]*:\s*$"
    r"|[A-Za-z_]\w*\s*:(?!:).*)$")
_CONT_TAILS = (",", "(", "&&", "||", "+", "-", "*", "/", "%", "=", "?",
               ":", "<", ">", "|", "&", "^", "!", "\\", ".", "->", "[")
_CONT_HEADS = (":", ",", "&&", "||", ".", "->", "?", "+", "-", "<<", ">>")


def _is_container_opener(raw: str) -> bool:
    return bool(_CONTAINER_OPENER_RE.match(raw or ""))


def _repair_abandoned_opener(lines: list[str],
                             cleaned: list[str]) -> str | None:
    """TRIAL-R43 (IC7): the one missing ``}`` placed where indentation
    shows a block was abandoned — or None when nothing shows it.

    A block's body indents deeper than the statement that opened it. Two
    signals mark the lost closer: a ``}`` lining up LEFT of the block it
    pops (it belongs to an outer one), or a new construct (``name(...)
    {``) at or left of the innermost open block's indentation. An
    opener's indentation is its STATEMENT's (a wrapped ``if (a &&`` /
    ``b) {`` measures from ``if``). Container openers are skipped. When
    the abandoned opener is a whitespace-only duplicate of the
    signature line before it (two sides' copies — duckdb-0052), the
    duplicate is DELETED: a closer would nest one copy in the other."""
    n = min(len(lines), len(cleaned))

    def _ind(i: int) -> int:
        e = lines[i].expandtabs(4)
        return len(e) - len(e.lstrip())

    def _prev(i: int) -> int | None:
        return next((j for j in range(i - 1, -1, -1)
                     if cleaned[j].strip()), None)

    def _stmt_ind(i: int) -> int:
        j = i
        while True:
            p = _prev(j)
            if p is None or _BLOCK_LABEL_RE.match(cleaned[p].strip()):
                break
            if (cleaned[p].rstrip().endswith(_CONT_TAILS)
                    or cleaned[j].lstrip().startswith(_CONT_HEADS)):
                j = p
                continue
            break
        return _ind(j)

    stack: list[tuple[int, int]] = []
    for i in range(n):
        c = cleaned[i].strip()
        if not c:
            continue
        top = stack[-1] if stack else None
        if top is not None and not _is_container_opener(lines[top[0]]):
            ind = _ind(i)
            abandoned = (
                (c.startswith("}") and ind < top[1])
                or (not c.startswith(("}", "{")) and "(" in c
                    and c.endswith("{") and ind <= top[1]
                    and not _BLOCK_LABEL_RE.match(c)))
            if abandoned:
                op = top[0]
                prev = _prev(op)
                if (prev is not None and "(" in cleaned[op]
                        and "".join(lines[prev].split())
                        == "".join(lines[op].split())):
                    return "\n".join(lines[:op] + lines[op + 1:])
                lead = lines[op][:len(lines[op]) - len(lines[op].lstrip())]
                return "\n".join(lines[:i] + [lead + "}"] + lines[i:])
        for ch in cleaned[i]:
            if ch == "{":
                stack.append((i, _stmt_ind(i)))
            elif ch == "}" and stack:
                stack.pop()
    return None


def _try_balance_braces(text: str, language: str | None = None) -> str | None:
    """Deterministically repair a single brace imbalance, or return None.

    The live eval exposed a recurring failure: the model merges each hunk of a
    multi-hunk conflict correctly *in isolation*, but the spliced result has an
    extra or missing ``}`` at the hunk junction. Even with repair feedback the
    model reproduces the same error across 4 retries — it can't *see* the
    junction because it only ever sees one unit at a time. This function is the
    cheap deterministic fallback: when the imbalance is a single stray brace
    (one edit away from balanced), fix it directly and skip the LLM call.

    Conservative by design — it acts ONLY when a single edit fully balances the
    text, and never on lines where a brace shares space with code (e.g.
    ``} else {``), where a blind removal would corrupt structure. Two cases:

    * **depth goes negative** (extra ``}``): the line where depth first dips
      below 0 carries a stray close. If that line is a *brace-only* line
      (whitespace + ``}``, possibly a trailing comment), drop it. Otherwise
      return None — the error is structural, not a dropped stray brace.
    * **depth ends positive** (unclosed ``{``): append the deficit of ``}`` to
      the end of the last non-blank, non-brace-only line. This closes a
      truncated construct (the common splice-junction case where the model's
      hunk ends mid-block).

    Re-checks after the edit; returns None if still unbalanced so the caller
    falls through to the LLM repair path. Strings/comments are masked first so
    a literal brace inside a string isn't counted or touched.
    """
    if not text:
        return None
    lines = text.split("\n")
    cleaned = _strip_strings_comments(text, language)

    # Walk depth to classify the imbalance (extra-close vs unclosed-open).
    # Walk the WHOLE text (don't break at the first negative) so the final
    # depth reflects the true deficit — duplicate stray braces (the splice-
    # junction case) drive depth to -2 or lower, and we need to remove all of
    # them, not just the first.
    depth = 0
    neg_line: int | None = None
    for line_no, cline in enumerate(cleaned):
        for ch in cline:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth < 0 and neg_line is None:
                    neg_line = line_no
        # Don't break — keep walking to accumulate the full deficit.

    if neg_line is not None:
        # Extra closing brace(s): depth dipped below zero. The stray closes are
        # the trailing brace-only lines at/after the divergence point — the common
        # splice-junction case where the model's hunk carries duplicate closers.
        # Collect ALL consecutive brace-only lines from the divergence point
        # onward (each is "whitespace + }"), removing only enough to bring depth
        # back to zero. This handles both a single stray and the duplicate-pair
        # case (two extra ``}`` from a duplicated hunk boundary). Conservative:
        # if the divergence line carries real code (not brace-only), bail — the
        # error is structural, not a dropped stray.
        to_remove: list[int] = []
        deficit = abs(depth) if depth < 0 else 1  # how many stray } to drop
        for i in range(neg_line, len(lines)):
            if deficit <= 0:
                break
            raw = lines[i]
            c = _strip_strings_comments(raw, language)[0] if i < len(cleaned) else raw
            if c.strip() == "}":
                to_remove.append(i)
                deficit -= 1
            elif c.strip() == "":
                continue  # skip blank lines between stray braces
            else:
                break  # hit real code → stop collecting stray braces
        if not to_remove or deficit > 0:
            # Fallback: the extra } may be glued to the end of a code line
            # (e.g. ``return foo();}``) rather than on its own brace-only line.
            # Try removing ONE trailing } from the divergence line itself.
            # Conservative: only the last } on the line, only when deficit==1,
            # only when the non-brace content ends with a statement terminator
            # (``;`` or ``:``) — meaning the } is trailing junk after a
            # complete statement, NOT sharing the line with an expression like
            # ``bar() }`` where removal would corrupt structure. The result is
            # always re-validated.
            if deficit == 1 and neg_line < len(lines):
                raw = lines[neg_line]
                cleaned_neg = cleaned[neg_line] if neg_line < len(cleaned) else raw
                _non_brace = cleaned_neg.replace("}", "").replace("{", "").strip()
                _terminates = bool(_non_brace) and _non_brace[-1] in (";", ":")
                last_brace = raw.rfind("}")
                if last_brace >= 0 and _terminates:
                    patched = raw[:last_brace] + raw[last_brace + 1:]
                    candidate = list(lines)
                    candidate[neg_line] = patched
                    result = "\n".join(candidate)
                    if _brace_imbalance_line(result, language) is None:
                        return result
            # Sprint-21 (a) — the 0034/0049 class: the stray '}' sits on a
            # code line WITHOUT a statement terminator (e.g. a bare
            # ``foo()}`` call or a glued close after an expression). Scan
            # FORWARD from the divergence line for the first line that IS
            # brace-terminated junk: content + trailing '}'s where removing
            # the LAST '}' leaves a line whose remaining content is a
            # complete token sequence (ends with ')', ';', identifier, or is
            # empty after brace-stripping with other code lines around it).
            # One edit, deficit==1, always re-validated.
            if deficit == 1:
                for j in range(neg_line, min(neg_line + 25, len(lines))):
                    raw = lines[j]
                    c = cleaned[j] if j < len(cleaned) else raw
                    if "}" not in c:
                        continue
                    stripped = c.replace("}", "")
                    # ')' is deliberately EXCLUDED: 'bar() }' is a legal
                    # one-liner block close, not junk (guard-pinned by
                    # test_balance_braces_code_line_not_touched).
                    _ok_tail = (not stripped.strip()
                                or stripped.rstrip().endswith(
                                    (";", ",", ":")))
                    if not _ok_tail:
                        continue
                    last_brace = raw.rfind("}")
                    patched = raw[:last_brace] + raw[last_brace + 1:]
                    candidate = list(lines)
                    candidate[j] = patched
                    result = "\n".join(candidate)
                    if _brace_imbalance_line(result, language) is None:
                        return result
                    break  # first candidate only — conservative
            return None  # couldn't collect enough stray brace-only lines
        candidate = [l for i, l in enumerate(lines) if i not in set(to_remove)]
        result = "\n".join(candidate)
        if _brace_imbalance_line(result, language) is None:
            return result
        return None

    if depth > 0:
        # Unclosed opening brace(s): insert the deficit of ``}`` closers.
        # The placement matters: for a file ending with structural closers
        # (``};`` for a class, ``}`` for namespaces), inserting at the very
        # last content line (which is often the ``};``) puts the closers in
        # the WRONG scope (after the class/namespace closers, not before).
        # This produces a brace-balanced file that fails the gcc build because
        # the closers are in the wrong scope.
        #
        # Strategy: try multiple insertion points, best-first:
        #  1. Before trailing brace-only lines: walk backward past trailing
        #     ``}``-only and blank lines, then find the last content line
        #     BEFORE those structural closers. This places closers inside
        #     the correct scope (after the function body, before class/ns
        #     closers). This is the nlohmann-0033 case.
        #  2. After the last content line (the original strategy): catches
        #     the case where the file doesn't end with structural closers.
        suffix = "}" * depth

        # TRIAL-R43 (IC7): the abandoned-opener locator runs first — the
        # stack's unmatched opener below is the OUTERMOST pending one
        # (every later '}' pairs with the nearest '{'), so in a
        # namespace-wrapped file candidate 0 closed the NAMESPACE at its
        # first definition: duckdb-0127 shipped that file, and duckdb-0052's
        # gate errors moved out of the unit, starving its repair loop.
        if depth == 1:
            _located = _repair_abandoned_opener(lines, cleaned)
            if (_located is not None
                    and _brace_imbalance_line(_located, language) is None):
                return _located

        # Candidate 0 (sprint-20 S20.7): insert at the next SIBLING construct
        # boundary. The fmt-0003 shape: a construct's closer is lost MID-FILE
        # (e.g. a TEST-macro block) and the file continues with sibling
        # constructs and trailing structural closers — EOF or trailing-closer
        # insertion lands in the wrong scope (brace-balanced, gcc-broken).
        # Signal: after the innermost unclosed opener every depth reading is
        # +depth too high, so a sibling that truly starts at scope depth 0
        # reads depth-BEFORE == depth. Guards: the line must look like a
        # construct start (a call/signature followed by '{'), sit at or left
        # of the opener's indentation (same scope — body content indents
        # deeper), and the result must re-validate balanced. A container
        # opener (namespace / extern "C") is never the construct that lost
        # its closer (IC7).
        if depth == 1:
            dbefore: list[int] = []
            _d = 0
            for cline in cleaned:
                dbefore.append(_d)
                _d += cline.count("{") - cline.count("}")
            stack: list[int] = []
            for i, cline in enumerate(cleaned):
                for _ch_i, ch in enumerate(cline):
                    if ch == "{":
                        stack.append(i)
                    elif ch == "}" and stack:
                        stack.pop()
            if stack and not (stack[-1] < len(lines)
                              and _is_container_opener(lines[stack[-1]])):
                opener = stack[-1]
                # ``cleaned`` (strings/comments stripped) can have a different
                # line count than ``lines`` on multi-line-literal inputs —
                # every cross-index access is length-guarded (sqlite-0113:
                # IndexError when dbefore ran short).
                _n_lines = min(len(lines), len(cleaned), len(dbefore))
                if opener >= _n_lines:
                    opener = _n_lines - 1 if _n_lines > 0 else 0
                    opener_indent = 0
                else:
                    opener_indent = len(lines[opener]) - len(lines[opener].lstrip())
                for i in range(opener + 1, _n_lines):
                    c = cleaned[i].strip()
                    if (not c or c == "}" or c.startswith(("#", "//"))
                            or dbefore[i] != depth or "{" not in c
                            or "(" not in c):
                        continue
                    indent = len(lines[i]) - len(lines[i].lstrip())
                    if indent > opener_indent:
                        continue  # body content (deeper) — not a sibling
                    candidate_0 = lines[:i] + [suffix] + lines[i:]
                    result_0 = "\n".join(candidate_0)
                    if _brace_imbalance_line(result_0, language) is None:
                        return result_0
                    break  # first sibling only — fall through to 1/2

        # Candidate 1: before trailing brace-only lines.
        # Walk backward past pure-``}`` and blank lines to find the
        # last content line before the structural closers. Also skip lines
        # that are structural closers with trailing punctuation (``};``,
        # ``})``, ``},``) — these close class/struct/namespace scopes and
        # should NOT be treated as "content".
        _trailing_start = len(lines)
        for i in range(len(cleaned) - 1, -1, -1):
            c = cleaned[i].strip()
            if c == "" or c == "}" or c in ("};", "})", "},", "})/", "}}"):
                continue
            # Found the last content line before trailing braces.
            _trailing_start = i + 1
            break
        if _trailing_start < len(lines):
            # There ARE trailing brace-only lines — insert before them.
            candidate_1 = lines[:_trailing_start] + [suffix] + lines[_trailing_start:]
            result_1 = "\n".join(candidate_1)
            if _brace_imbalance_line(result_1, language) is None:
                return result_1

        # Candidate 2: after the last content line (original strategy).
        insert_at = len(lines)
        for i in range(len(cleaned) - 1, -1, -1):
            content = cleaned[i].replace("{", "").replace("}", "").strip()
            if content:
                insert_at = i + 1
                break
        candidate_2 = lines[:insert_at] + [suffix] + lines[insert_at:]
        result_2 = "\n".join(candidate_2)
        if _brace_imbalance_line(result_2, language) is None:
            return result_2
        return None

    # Already balanced.
    return None


#: RR40-33: the duplicate-definition diagnostic vocabulary — the
#: validator's aggregate ('defined more than once'), gcc's two shapes
#: ('redeclaration of' for declarations, 'redefinition of' for
#: conflicting BODIES — clang emits it for every body collision), and
#: the compilers' phrasings ('already defined', 'is defined multiple
#: times').
_DUP_DEF_DIAG_PATTERNS = (
    "defined more than once", "redeclaration of", "redefinition of",
    "already defined", "is defined multiple times",
)

#: The enrichment pass's vocabulary: the union of the enricher's own
#: three-phrase table ("cannot be overloaded" — gcc's shape when a
#: candidate re-defines an existing overload set; the bare "redefinition";
#: "redeclared" — gcc's `'x' redeclared as different kind of entity`,
#: which matches none of the eradicator's phrases) with every diagnostic
#: the eradicator fires on. ONE table both seats read; a copy that drops
#: a phrase lets a diagnosed failure retry without the
#: existing-definition context its siblings carried.
_DUP_DEF_ENRICHMENT_MARKERS = _DUP_DEF_DIAG_PATTERNS + (
    "cannot be overloaded",
    "redeclared",
    "redefinition",
)


def _dup_def_diagnostic(msg: object) -> str | None:
    """The first duplicate-definition phrase in ``msg``, or None."""
    _m = str(msg or "")
    for _pat in _DUP_DEF_DIAG_PATTERNS:
        if _pat in _m:
            return _pat
    return None


def _try_eradicate_duplicate_definitions(text, error_msg, language):
    """S30-43(a)/S30-50: the duplicate-definition eradication — cut
    the later duplicate blocks (keep the first), masked-brace extents.
    Error-driven on the duplicate-definition diagnostic vocabulary
    (RR40-33: 'redefinition of' — the canonical gcc/clang shape for
    conflicting function BODIES — was missing and the arm declined at
    the door); detection reuses the validator's own finder
    (structural.duplicate_definitions — the repair family's one
    finder). The re-verify is the rail."""
    if language not in ("c", "cpp", "c++", "rust"):
        return None
    if _dup_def_diagnostic(error_msg) is None:
        return None
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        from capybase.adapters import structural
    except Exception:  # noqa: BLE001
        return None
    if not structural.is_available(language):
        return None
    dupes = structural.duplicate_definitions(text, language)
    if not dupes:
        pass  # the finder found nothing — the error-driven local cut below may still fire
    # RR39-01: the cut rides the \n grid — the Family-A finder counts
    # rows on \n only (abstract_parser's line index), and the gcc line
    # in the message-driven leg is physical; splitlines() here
    # misaddressed \x0c-bearing files (a string truncated at the form
    # feed, both duplicates kept) and the bare-LF rejoin rewrote a
    # CRLF file's every ending. line_cells: cells keep their own \r,
    # the phantom "" cell carries the terminator; the masker is
    # length-preserving so the two grids agree index-for-index.
    from capybase.union_text import join_cells, line_cells
    lines = line_cells(text)
    masked = line_cells(_mask_strings_and_comments(text, language))
    cuts: list[tuple[int, int]] = []
    for _kind, _name, starts in dupes:
        for ln in starts[1:]:  # keep the FIRST occurrence
            i = ln - 1
            if not (0 <= i < len(lines)):
                continue
            depth, opened, j = 0, False, i
            while j < len(lines):
                mline = masked[j] if j < len(masked) else ""
                depth += mline.count("{") - mline.count("}")
                if "{" in mline:
                    opened = True
                if opened and depth <= 0:
                    break
                if not opened and (";" in mline or (j > i
                                                   and not mline.strip())):
                    break
                j += 1
            cuts.append((i, min(j, len(lines) - 1)))
    if not cuts:
        # S30-50: the LOCAL-VARIABLE redeclaration (the S30-49 live
        # specimen's shape — 'redeclaration of
        # 'duckdb::vector<MatcherToken> tokens'') is outside the
        # finder's function/method coverage. The diagnostic names the
        # LINE and the NAME: when that line is a single-line
        # declaration of the name (keep-first semantics — the FIRST
        # declaration stands), cut exactly that line. The re-parse is
        # the rail.
        _msg_s = str(error_msg or "")
        if _dup_def_diagnostic(_msg_s) is None:
            return None
        # the diagnostic's OWN position: the LAST path:line:col before
        # the duplicate phrase (an include-chain preface names other
        # lines — find_misplaced_declaration's law; the FIRST match cut
        # a legitimate line from the preface's position)
        _phrase_at = _msg_s.find(_dup_def_diagnostic(_msg_s))
        _ln_m = None
        for _lm in re.finditer(r":(\d+):\d+", _msg_s[:_phrase_at]):
            _ln_m = _lm
        if _ln_m is None:
            _ln_m = re.search(r":(\d+):\d+", _msg_s)
        # RR40-33: either anchor shape names the symbol — in ASCII,
        # gcc's typographic quotes (the UTF-8-locale era; the sibling
        # rung's S30-156a bracket class), or rustc's backticks
        _qo, _qc, _qb = ("['`\u2018\u201c]", "['`\u2019\u201d]",
                         "[^'`\u2019\u201d]+")
        _nm_m = (re.search(r"re(?:declaration|definition) of\s+"
                            + _qo + "(" + _qb + ")" + _qc, _msg_s)
                 or re.search(_qo + "(" + _qb + ")" + _qc
                               + r" is already defined", _msg_s)
                 or re.search(_qo + "(" + _qb + ")" + _qc
                               + r" is defined multiple times", _msg_s))
        if not _ln_m or not _nm_m:
            return None  # no line/name anchor — decline (never guess)
        i = int(_ln_m.group(1)) - 1
        name = (_nm_m.group(1) or "").split()[-1]
        if not name or not (0 <= i < len(lines)):
            return None
        ln = lines[i].strip()
        if not (ln.endswith(";") and name in ln
                and f"{name}(" not in ln):
            return None
        out = lines[:i] + lines[i + 1:]
        repaired = join_cells(out)
        if repaired and not repaired.endswith("\n"):
            # the cut consumed the phantom cell: the LF is missing,
            # and the CR rides on the last kept cell already
            repaired += ("\n" if repaired.endswith("\r")
                         else ("\r\n" if text.endswith("\r\n") else "\n"))
        return repaired if repaired != text else None
    out = list(lines)
    for i, j in sorted(cuts, reverse=True):
        if j + 1 < len(out) and not out[j + 1].strip():
            j += 1
        del out[i:j + 1]
    repaired = join_cells(out)
    if repaired and not repaired.endswith("\n"):
        repaired += ("\n" if repaired.endswith("\r")
                     else ("\r\n" if text.endswith("\r\n") else "\n"))
    return repaired if repaired != text else None



# S30-118: THE ONE RUST NOT-FOUND SHAPE SOURCE — public and
# capturing (group 1 = the symbol), probed against live rustc 1.92
# (backticked symbols, the compound constructor enumeration; the
# straight-quote era accepted too). Consumers: the use rung's
# extraction, the cargo fire-site's admission filter, the
# cluster-repair M3 remedy, and the resolution-engine declaration
# guard — one source, no drift (the house law).
RUST_NOT_FOUND_SYM = re.compile(
    r"cannot find (?:type|value|function"
    r"(?:, tuple struct or tuple variant)?)"
    r" [\x60'\u2018](\w+)[\x60'\u2019] in this scope")

# RF-06 (the C twin of the house law above): gcc/clang member
# diagnostics, BOTH quote eras (ASCII and the U+2018/U+2019 a
# standard UTF-8 locale emits). Consumers: the receiver-adaptation
# remedy and the cross-TU member injection — one source, no drift
# (the two were inline duplicates drifting apart since M12-7).
_CC_NO_MEMBER_RE = re.compile(
    r"['\u2018](?:struct|class)\s+([\w:]+)['\u2019] has no member "
    r"named ['\u2018](\w+)['\u2019]")

# S30-115: the fire-site filter — the shared source above (admission
# only; the rung's extraction stays the truth via the same regex).


def _try_cross_file_use(whole: str, error_msg: str,
                        repo_root, path: str) -> "str | None":
    """M12-7 slice 5 (S30-114): THE RUST USE RUNG — the module-ref
    arm's consumer (the resolver's seat): a rustc not-found
    diagnostic names the symbol; the repo-wide lookup locates the
    definition (rust-aware shapes already: fn/enum/type/def);
    the module-path resolver DERIVES-BY-CONVENTION-AND-VERIFIES
    the use line; apply_use_line inserts it under the rust
    placement law. ONE SYMBOL PER FIRE. NO standalone reparse
    (unlike the C rungs — a single module file cannot resolve
    crate-relative uses standalone; the OUTER cargo gate is the
    verification). None on any refusal (no diagnostic, no repo,
    no definition, the resolver refused the layout, the line
    already present, or a non-rust conflict path)."""
    if not repo_root:
        return None
    if not str(path).endswith(".rs"):
        return None
    # S30-115b/S30-118: the PROBED live shapes via the ONE shared
    # source (modern rustc renders symbols in BACKTICKS and the
    # constructor-call miss as a compound enumeration; the S30-114
    # straight-quote forms never matched a real message — the rung
    # was dead until the fire-site exposed it). Both quote eras
    # accepted; a message carries at most one such phrase.
    m = RUST_NOT_FOUND_SYM.search(error_msg or "")
    sym = m.group(1) if m else ""
    if not sym:
        return None
    from capybase.member_lookup import (
        apply_use_line,
        locate_member,
        resolve_use_line,
        variant_enum_name,
    )
    try:
        loc = locate_member(repo_root, "", sym,
                            conflict_path=path, max_files=20)
        rs_defs = [s for s in loc.definitions
                   if s.path.endswith(".rs")]
        if not rs_defs:
            return None
        for site in rs_defs:
            use_line = resolve_use_line(
                repo_root, site.path, path, sym)
            if use_line is None:
                continue
            # S30-116: THE VARIANT-AWARE PATH — a variant-shaped
            # definition needs its ENUM in the path (`use
            # ...::Enum::Sym;`; the bare form dies E0432 — the
            # S30-115b probe). A wrong enum guess cannot escape:
            # the fire-site's clean-re-gate adoption is the
            # verifier.
            venum = variant_enum_name(repo_root, site.path, sym)
            if venum is not None:
                head, sep, _ = use_line.rpartition(f"::{sym};")
                if sep:
                    use_line = f"{head}::{venum}::{sym};"
            out = apply_use_line(whole, use_line)
            if out is not None:
                return out
        return None
    except Exception:  # noqa: BLE001 — the rung declines
        return None


def _try_cross_file_includes(whole: str, error_msg: str,
                             repo_root, path: str) -> "str | None":
    """M12-7 slice 4 (S30-110): THE MULTI-FILE INCLUDE RUNG — the
    13-case territory the S30-106b census measured: the member is
    in NO side (the inject rung declined) but IS in the repo.
    ERROR-DRIVEN (the not-declared diagnostic names the symbol —
    the closed gcc/clang shapes) and REPO-SOURCED (locate_member
    over the WORKTREE — the built prefix is checked out; the
    conflict file's own hits excluded as the premise): the
    cross-file plan's INCLUDE rows applied as include inserts
    (apply_include_rows). ONE SYMBOL PER FIRE — the ladder's law:
    the re-gate's next error drives the next rung. None when any
    precondition fails (no diagnostic, no repo, no located
    definition, nothing to insert)."""
    if not repo_root:
        return None
    # The symbol comes from the shared missing-symbol table: it matches
    # both quote eras (gcc/clang print CURLY quotes under a UTF-8
    # locale — "both spellings match, or none"), so the rung no longer
    # declines on one era. The clang undeclared-identifier phrase stays
    # this rung's own alternative beside the table (the table carries
    # gcc's "'foo' undeclared" only), spelled for both eras like every
    # sibling matcher in this file.
    _syms = parse_missing_symbols(error_msg or "", "c")
    sym = _syms[0] if _syms else ""
    if not sym:
        m = re.search(
            r"use of undeclared identifier ['\u2018]?(\w+)['\u2019]?",
            error_msg or "")
        sym = m.group(1) if m else ""
    if not sym:
        return None
    from capybase.member_lookup import (
        ACTION_INCLUDE,
        ROLE_DEFINITION,
        apply_include_rows,
        cross_file_plan,
        include_form_resolves,
        locate_member,
        observed_include_form,
    )
    try:
        loc = locate_member(repo_root, "", sym,
                            conflict_path=path, max_files=20)
        if not loc.definitions:
            return None
        plan = cross_file_plan(loc, whole)
        # S30-124: THE FORM-DERIVATION — the emitted include TEXT
        # follows the repo's own convention for that header (the
        # corpus-measured 7% repo-relative / 33% file-relative /
        # 58% include-root distribution; the shortest observed
        # referencing form wins, the verbatim site path as
        # fallback — the reparse's -I repo_root always resolves
        # it and verifies whatever text lands). S30-124b: THE
        # RESOLUTION GUARD — a derived form is admitted only when
        # it resolves to THE SAME header under the verifier's own
        # include model (a shadowing name would mis-text the
        # insert, fail the reparse, and deadlock the fire loop —
        # the verbatim form never getting its chance)
        headers = []
        for r in plan.rows:
            if r.role != ROLE_DEFINITION \
                    or r.action != ACTION_INCLUDE:
                continue
            form = observed_include_form(repo_root, r.header)
            if form != r.header and not include_form_resolves(
                    repo_root, path, form, r.header):
                form = r.header
            headers.append(form)
        return apply_include_rows(whole, headers)
    except Exception:  # noqa: BLE001 — the rung declines
        return None


def _try_adapt_member_receiver(whole: str, error_msg: str, sides):
    """M12-7 (S30-51): the receiver-adaptation rung — the 0126/0130
    class resolved by the answer key: the build error names
    (struct X, member Y), the member is NOT declared in any side (the
    inject declines), but a SIDE carries the correct CALL PATTERN —
    a different receiver ('GetGrammar().GetTokenizer()' beside the
    merged 'cache->GetTokenizer()'). ERROR-DRIVEN (the error's line
    names the failing call) and SIDES-SOURCED (the receiver prefix
    comes verbatim from a side's corresponding line; the tails from
    the MEMBER onward must match — anchored at the member so an
    arrow receiver matches a side's dot receiver, the real 0126
    shape). One call per fire; None on any precondition failure."""
    m = _CC_NO_MEMBER_RE.search(error_msg or "")
    if not m:
        return None
    member = m.group(2)
    # the diagnostic's OWN position: the LAST path:line:col before the
    # no-member phrase (an include-chain preface names other lines —
    # find_misplaced_declaration's law; the FIRST match anchored a
    # preface line and the rung lost the repair)
    pos = _diag_last_position_before(error_msg or "", m.group(0))
    if pos is None:
        return None
    lines = whole.split("\n")
    i = pos[0] - 1
    if not (0 <= i < len(lines)):
        return None
    failing = lines[i]
    _tail_m = re.search(
        rf"(?:\.|-\>)\s*({re.escape(member)}\b.*)$", failing)
    if _tail_m is None:
        return None
    tail = _tail_m.group(1)
    fpos = failing.find(tail)
    for side in (sides or []):
        for sln in (side or "").split("\n"):
            pos = sln.find(tail)
            if pos <= 0:
                continue
            if sln[:pos].rstrip() == failing[:fpos].rstrip():
                continue  # the same receiver — nothing to adapt
            lines[i] = sln[:pos] + failing[fpos:]
            out = "\n".join(lines)
            return out if out != whole else None
    return None

def _try_restore_side_includes(whole: str, sides) -> str | None:
    """M12-7 (S30-49): the lost-include rung — a merge that dropped
    ``#include`` lines its sides carried (duckdb-0127: 'vector does
    not name a type' at line 1). SIDES-SOURCED and deterministic:
    restore every side include line missing from the merge, inserted
    after the merge's last ``#include`` (or at the very top). One
    shot; None when nothing is missing."""
    have = set(re.findall(r"^\s*#include\s.*$", whole, re.M))
    missing: list[str] = []
    for side in (sides or []):
        for ln in re.findall(r"^\s*#include\s.*$", side or "", re.M):
            if ln not in have and ln not in missing:
                missing.append(ln)
    if not missing:
        return None
    lines = whole.split("\n")
    last_inc = -1
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("#include"):
            last_inc = i
    if last_inc < 0:
        # RR13-09: never line 0 — inside the #ifndef guard region is
        # the C header's legal include territory (families' anchor
        # knows the guard/pragma/meta shapes).
        from capybase.families import import_insert_at
        idx = import_insert_at(lines)
        return "\n".join(lines[:idx] + missing + lines[idx:])
    out = lines[:last_inc + 1] + missing + lines[last_inc + 1:]
    return "\n".join(out)


def _try_inject_missing_member(whole: str, error_msg: str, sides):
    """M12-7 (S30-49): the cross-TU member wall — the merged header
    dropped a member other unconflicted TUs call (duckdb-0126/0130:
    'struct duckdb::ParserCache' has no member named
    'GetTokenizer'). ERROR-DRIVEN (the diagnostic names struct and
    member) and SIDES-SOURCED (the declaration line comes verbatim
    from a side — never synthesized): find the member's declaration
    in a side, insert it before the struct's closing brace in the
    merged text. One member per fire — the re-gate's next error
    drives the next insert. None when any precondition fails."""
    m = _CC_NO_MEMBER_RE.search(error_msg or "")
    if not m:
        return None
    qual, member = m.group(1), m.group(2)
    short = qual.split("::")[-1]
    decl = None
    for side in (sides or []):
        for ln in (side or "").split("\n"):
            s = ln.strip()
            # a DECLARATION, not a call: the member is declared (a
            # paren follows), the line terminates, and no member-
            # access operator precedes it (S30-49b: a call line
            # 'return c.GetTokenizer();' also contains the member and
            # ends with ';' — inserting a call into the struct was the
            # weak guard's failure shape).
            # RR13-05: a DECLARATION SHAPE, not a call — the member
            # at declaration position (type tokens before it, the line
            # starting with the type), taking either a parameter list
            # or a bare `;`. The old `member\s*\(` test was blind to
            # FIELD declarations (int timeout;) and a call whose
            # result sat at line start could pass; the shape test
            # excludes both, and the access-operator guard stays
            # (defense in depth).
            if (s.endswith(";")
                    and re.match(
                        rf"\s*(?:[\w:*&<>]+\s+)+"
                        rf"\b{re.escape(member)}\b\s*(?:\(|;)", s)
                    and not re.search(rf"[.>]\s*{re.escape(member)}\b", s)
                    and "=" not in s.split(member)[0]):
                decl = s
                break
        if decl:
            break
    if decl is None:
        return None
    lines = whole.split("\n")
    masked_all = _mask_strings_and_comments(whole, "cpp").split("\n")
    struct_idx = None
    for i, ln in enumerate(lines):
        # RR13-05: the introducer at LINE START — a function signature
        # taking/returning `struct Foo *` mid-line also matched the
        # bare word test, bound the FUNCTION as the struct (its own
        # `{` defeated the forward-decl walk), and the member was
        # injected into the function body.
        if not re.match(
                rf"\s*(?:typedef\s+)?(struct|class)\s+"
                rf"{re.escape(short)}\b(?!\s*[*&])", ln):
            continue
        # RR12-55: skip FORWARD declarations — a `struct Foo;`
        # terminated before any '{' is a declaration, not the
        # definition; binding it walked past into the NEXT struct and
        # injected Foo's member into the wrong type.
        _fwd = False
        for k in range(i, len(lines)):
            mln = masked_all[k] if k < len(masked_all) else ""
            if "{" in mln:
                break
            if mln.rstrip().endswith(";"):
                _fwd = True
                break
        if _fwd:
            continue
        struct_idx = i
        break
    if struct_idx is None:
        return None
    # the struct's closing brace: masked walk from the opening brace
    masked = _mask_strings_and_comments(whole, "cpp").split("\n")
    depth, opened, close_idx = 0, False, None
    for i in range(struct_idx, len(lines)):
        mline = masked[i] if i < len(masked) else ""
        depth += mline.count("{") - mline.count("}")
        if "{" in mline:
            opened = True
        if opened and depth <= 0:
            close_idx = i
            break
    if close_idx is None:
        return None
    indent = "    "
    lines.insert(close_idx, indent + decl)
    return "\n".join(lines)


def _try_repair_struct_semicolon(text: str, error_msg: str):
    """M12-7 (S30-48): the missing member-end semicolon — gcc's
    ``expected ';' after struct/class/union/enum definition``. The
    brace balancers cannot see it (the braces ARE balanced — only the
    terminating ``;`` is missing, the interlocked-parser merge's
    signature: duckdb-0063/0093's wall). The error names the line;
    insert ``;`` after that line's closing brace. One-shot; declines
    when no closing brace is findable."""
    sm = re.search(
            r"expected ';' after (?:struct|class|union|enum) "
            r"definition", error_msg or "")
    if not sm:
        return None
    # the diagnostic's OWN position: the LAST path:line:col before the
    # error phrase (an include-chain preface names other lines —
    # find_misplaced_declaration's law; the FIRST match anchored a
    # preface line and the ';' landed on another construct's brace)
    pos = _diag_last_position_before(error_msg or "", sm.group(0))
    if pos is None:
        return None
    lines = text.split("\n")
    i = pos[0] - 1
    if not (0 <= i < len(lines)):
        return None
    # the error may point at the NEXT construct's line — walk back to
    # the closing brace. RR30-24: the walk reads MASKED lines (the
    # masking law every sibling rung follows — the inject rung's own
    # masked walk sits directly above): a box-comment's decorative
    # ' * }' bound the raw walk's anchor and the ';' landed INSIDE the
    # comment — the standalone reparse failed unchanged-cause (a
    # wasted round, and the escalation cited a repair that never had
    # a chance). Depth-accounting verification was calibrated out: a
    # depth-0 requirement regresses namespace-wrapped structs (the
    # closer's cumulative depth is the namespace's 1), and the inner-
    # lambda misbind stays contained by the re-verify rail exactly as
    # before — masked anchoring removes the comment leg without
    # trading it for a namespace leg.
    masked = _mask_strings_and_comments(text, "cpp").split("\n")
    j = i
    while j >= 0 and not masked[j].rstrip().endswith("}"):
        j -= 1
    if j < 0 or j >= len(lines):
        return None
    # RR31-19: insert after the BRACE POSITION, not raw EOL — the
    # masked anchor binds j but the raw append put the ';' INSIDE a
    # trailing comment ('} // S' -> '} // S;'), leaving the struct
    # unterminated on a reparse-unchanged cause: a wasted round and
    # the escalation citing a repair that changed nothing. The mask
    # preserves offsets, so the masked line's trailing '}' index IS
    # the raw brace's index; splice there.
    _k = len(masked[j].rstrip()) - 1
    lines[j] = lines[j][:_k + 1] + ";" + lines[j][_k + 1:]
    return "\n".join(lines)


def _try_balance_preprocessor(text: str, decline: list | None = None) -> str | None:
    """Compose the single-edit balancer to a FIXPOINT (bounded).

    S28-262/278 (the php-0005 measurement): the php_zip.c units each
    carry half a directive pair, so the assembled buffer holds SEVERAL
    imbalances and the single-edit balancer cleared only the first
    (decline `revalidation_failed_multi` / `revalidation_failed_insert`).
    The composition iterates {classify -> stray-removal -> positional-
    insertion} up to 3 passes, each re-validated by
    :func:`_preprocessor_imbalance_line`, until balanced. Each pass's
    decline reasons are appended raw in order (the caller reads the last
    entry, so a pass-0 decline is byte-compatible with the legacy
    single-edit behavior); a multi-pass decline ends with
    ``multi_imbalance_passes=N`` naming how many passes ran, and an
    unreached fixpoint ends with ``composition_fixpoint_unreached``.
    """
    if decline is not None:
        decline.clear()
    if not text:
        if decline is not None:
            decline.append("empty")
        return None
    current = text
    for attempt in range(3):
        pass_decline: list = []
        nxt = _try_balance_preprocessor_once(
            current, pass_decline, allow_eof_fallback=attempt >= 1)
        if nxt is None:
            if pass_decline:
                if decline is not None:
                    decline.extend(pass_decline)
                    if attempt > 0:
                        decline.append(f"multi_imbalance_passes={attempt + 1}")
                return None
            # Classified as already balanced: `current` is the answer.
            if attempt == 0:
                return None  # legacy: nothing to balance in the input
            return current
        if pass_decline and nxt == current:
            # A partial pass made no progress: stop rather than spin.
            if decline is not None:
                decline.extend(pass_decline)
                if attempt > 0:
                    decline.append(f"multi_imbalance_passes={attempt + 1}")
            return None
        current = nxt
    if _preprocessor_imbalance_line(current) is None:
        return current
    if decline is not None:
        decline.append("composition_fixpoint_unreached")
    return None


def _directive_depth(physical: list[str]) -> int:
    """Net count of ``#if`` directives left open over masked lines."""
    depth = 0
    for line in physical:
        if _PP_OPEN_RE.match(line):
            depth += 1
        elif _PP_CLOSE_RE.match(line):
            depth -= 1
    return depth


def _eof_close_is_the_only_reading(physical: list[str]) -> bool:
    """Whether ``#endif`` appended at the end is the file's one reading of
    its unclosed directives: nothing that closes by itself opens after the
    first of them. A complete block opening after an unclosed directive is
    textually inside it, and the same text reads as a sibling after it, so
    the closer's place is then not in the text (sqlite-history-0053: two
    option halves unioned under one closer — the append balanced the count
    and put the rest of the file inside a branch the build does not take).
    ``physical`` is the masked text, one entry per line."""
    still_open: list[int] = []
    last_closed_opener = -1
    for line_no, line in enumerate(physical):
        if _PP_OPEN_RE.match(line):
            still_open.append(line_no)
        elif _PP_CLOSE_RE.match(line) and still_open:
            last_closed_opener = max(last_closed_opener, still_open.pop())
    return not still_open or min(still_open) > last_closed_opener


def _try_balance_preprocessor_once(
        text: str, decline: list | None = None,
        allow_eof_fallback: bool = False) -> str | None:
    r"""Deterministically repair a single C preprocessor ``#if/#endif`` imbalance.

    The entity-splitting + splice pipeline can produce a whole-file
    ``#endif`` imbalance that no single sub-unit owns — e.g. when a conflict
    region is a mid-file slice that opens an ``#if`` without its ``#endif``
    (the matching directive sits upstream of the marker block). The coherence
    gate (:func:`_preprocessor_imbalance_line`) flags it; this function is the
    cheap deterministic fallback before the LLM repair path. Mirrors
    :func:`_try_balance_braces` for the preprocessor case.

    Conservative by design — acts ONLY when a single edit fully balances, and
    re-validates with :func:`_preprocessor_imbalance_line` before returning.
    Two cases:

    * **depth goes negative** (extra ``#endif``): the line where depth first
      dips below 0 carries a stray close. If that line is a *directive-only*
      line (whitespace + ``#endif``, possibly a trailing comment), drop it.
      Otherwise return None — removing code would corrupt structure.
    * **depth ends positive** (unclosed ``#if``): insert the deficit of
      ``#endif`` before the next same-scope directive block, or append it
      at the end of the text when no such boundary exists. This closes a
      truncated construct (the slice case where the region's ``#if`` was
      left open). The close at the end is taken only when it is the file's
      one reading (:func:`_eof_close_is_the_only_reading`); otherwise the
      function returns None with ``eof_scope_ambiguous``.

    Returns ``None`` when the imbalance is ambiguous (the error is structural,
    e.g. a directive that shares a line with code, or multiple separate
    stray directives the PDA can't unambiguously resolve) so the caller falls
    through to the LLM repair path. Strings/comments are masked first so a
    directive inside a string isn't counted or touched.

    S28-262: when ``decline`` (a list) is passed, the decline REASON is
    appended to it on every None exit — the coherence failure's detail
    journals it, turning each declined imbalance into a classified shape
    (php-0005's whack-a-mole: the LLM repair moved the imbalance 3471
    -> 3472 and the balancer declined the new buffer; the reason names
    which guard fired so the extension targets the measured shapes).
    """
    if decline is not None:
        decline.clear()
    if not text:
        if decline is not None:
            decline.append("empty")
        return None
    # Reuse the PDA to classify the imbalance, but walk the masked physical
    # lines directly (not the logical-line view) so edits map to real lines.
    masked = _mask_strings_and_comments(text, "c")
    physical = masked.split("\n")

    # Walk depth to find the divergence line and the final deficit. Walk the
    # WHOLE text (don't break at the first negative) so the final depth reflects
    # the true deficit — the same rationale as _try_balance_braces.
    depth = 0
    neg_line: int | None = None
    for line_no, line in enumerate(physical):
        if _PP_OPEN_RE.match(line):
            depth += 1
        elif _PP_CLOSE_RE.match(line):
            depth -= 1
            if depth < 0 and neg_line is None:
                neg_line = line_no
        # #else/#elif without #if is an error the PDA flags, but it's not
        # fixable by a single add/remove — defer to the LLM.

    lines = text.split("\n")

    if neg_line is not None:
        # Truncated-slice guard: if the negative-depth #endif is at or near the
        # END of the file (only blanks/whitespace after it), the text is a mid-
        # file slice missing the content that would have rebalanced the count.
        # Removing this trailing #endif balances the depth count but is
        # semantically WRONG — the real fix is the missing content the model
        # must generate (observed on sqlite-0040: the current side had 143
        # directives vs the oracle's 240). Defer to the LLM path rather than
        # producing a depth-balanced-but-wrong file. A stray #endif with real
        # content (code or directives) after it IS the removable case.
        has_content_after = any(
            physical[j].strip() != ""
            for j in range(neg_line + 1, len(physical))
        )
        if not has_content_after:
            if decline is not None:
                decline.append("truncated_slice")
            return None  # truncated slice → defer to the model
        # Extra #endif(s): depth dipped below zero. Collect ALL consecutive
        # directive-only #endif lines from the divergence point onward,
        # removing only enough to bring depth back to zero. Conservative: if
        # the divergence line carries real code (not a bare #endif), bail.
        to_remove: list[int] = []
        deficit = abs(depth) if depth < 0 else 1  # how many stray #endif to drop
        i = neg_line
        # RR13-06: NESTING-AWARE collection — a #if/#ifdef opened after
        # the divergence owns its own closer; the old flat scan ate a
        # nested block's legitimate #endif as a stray (a stray before
        # the block + one after: the block's closer was deleted, the
        # trailing stray kept, and everything after the block rode
        # INSIDE the #if).
        local_depth = 0
        while i < len(lines) and deficit > 0:
            raw = lines[i]
            m = _mask_strings_and_comments(raw, "c")
            stripped = m.strip()
            if _PP_OPEN_RE.match(stripped) or _PP_OPEN_RE.match(raw.strip()):
                local_depth += 1
            # A bare #endif line: optional leading ws, #endif, optional comment.
            elif (_PP_CLOSE_RE.match(stripped)
                    or _PP_CLOSE_RE.match(raw.strip())):
                if local_depth > 0:
                    local_depth -= 1   # a nested block's own closer
                else:
                    to_remove.append(i)
                    deficit -= 1
            # S28-262/278: real code between strays no longer aborts the
            # collection — the php-0005 measurement showed the assembled
            # buffer holds SEVERAL imbalances with code between them, and
            # only bare #endif lines are ever removed, so scanning past
            # code is safe. (Legacy behavior broke at the first code line
            # and could never reach the second stray.)
            i += 1
        if not to_remove or deficit > 0:
            if decline is not None:
                decline.append(
                    "stray_collection_failed" if to_remove
                    else "divergence_line_has_code")
            return None  # couldn't collect enough bare #endif lines
        candidate = [l for j, l in enumerate(lines) if j not in set(to_remove)]
        result = "\n".join(candidate)
        if _preprocessor_imbalance_line(result) is None:
            return result
        # S28-262/278: a SECOND imbalance remains — the composed wrapper
        # re-enters this balancer on the partial result (bounded passes);
        # the reason still records the shape for the census.
        if decline is not None:
            decline.append("revalidation_failed_multi")
        return result

    if depth > 0:
        # Unclosed #if(s). Sprint-21 (b) — positional insertion, the mirror
        # of the sibling-brace logic: appending at EOF closes the construct
        # in the WRONG scope when the #if opened mid-file and same-scope
        # content follows (sqlite-0040: the EOF append produced a depth-
        # balanced file that regressed sim to 0.015). Insert the deficit
        # #endif BEFORE the next same-scope directive block — the first
        # #if/#else after the point where depth returns to the opener's
        # level — falling back to EOF when no such boundary exists.
        suffix_lines = ["#endif"] * depth
        insert_at = len(lines)
        _d3 = 0
        for i, line in enumerate(physical):
            if _PP_OPEN_RE.match(line):
                _d3 += 1
            elif _PP_CLOSE_RE.match(line):
                _d3 -= 1
                if _d3 == depth - 1:
                    # depth returned to the opener's level: the next
                    # same-level directive is the sibling boundary
                    for j in range(i + 1, len(physical)):
                        if (_PP_OPEN_RE.match(physical[j])
                                or _PP_ELSE_RE.match(physical[j])):
                            insert_at = j
                            break
                    if insert_at != len(lines):
                        break
        # No such boundary: the close goes at the end only when that is
        # the file's one reading. A complete block opening after the first
        # unclosed directive is textually inside it, and the same text
        # reads as a sibling after it — the closer's place is not in the
        # text (sqlite-history-0053: two option halves unioned under one
        # closer; the append balanced the count and put the rest of the
        # file inside a branch the build does not take).
        if (insert_at == len(lines)
                and not _eof_close_is_the_only_reading(physical)):
            if decline is not None:
                decline.append("eof_scope_ambiguous")
            return None
        candidate = lines[:insert_at] + suffix_lines + lines[insert_at:]
        result = "\n".join(candidate)
        if _preprocessor_imbalance_line(result) is None:
            return result
        # S28-262/278: the sibling-boundary insertion left an imbalance.
        # Under composition (pass >= 1), the sibling heuristic had its
        # chance — try the EOF close (the deficit opener is often the LAST
        # #if in generated-code soup, where scope semantics are weak).
        # Gated so the single-edit sqlite-0040 shape keeps its legacy
        # sibling-only position, and by the same reading test as the
        # close above.
        if (allow_eof_fallback
                and _eof_close_is_the_only_reading(physical)):
            eof_result = "\n".join(lines + suffix_lines)
            if _preprocessor_imbalance_line(eof_result) is None:
                return eof_result
        # The insertion improved but an imbalance remains — the composed
        # wrapper re-enters on the partial result.
        if decline is not None:
            decline.append("revalidation_failed_insert")
        return result

    # S28-262: the PDA flags #else/#elif without a matching #if, but the
    # depth walk above only counts OPEN/CLOSE — an #else-imbalance lands
    # here looking "already balanced". Name it so the census can count
    # the shape (single-edit unfixable by construction).
    # RR15-41: the old scan fired on ANY #else in the text — a BALANCED
    # #if/#else/#endif polluted the census with else_without_if, and in
    # the composed fixpoint the pass-N re-entry on a fully repaired
    # buffer saw the non-empty decline and DISCARDED the repair
    # (multi-pass repair never converged on any #else-bearing file).
    # Hunt the shape only when the PDA flags something, and only at
    # directive depth 0 — an #else under an open #if is legal.
    if _preprocessor_imbalance_line(text) is not None:
        _else_depth = 0
        for line in physical:
            if _PP_OPEN_RE.match(line):
                _else_depth += 1
            elif _PP_CLOSE_RE.match(line):
                _else_depth -= 1
            elif _PP_ELSE_RE.match(line) and _else_depth <= 0:
                if decline is not None:
                    decline.append("else_without_if")
                break

    # Already balanced.
    return None


class _StandaloneSyntaxValidator:
    """Base for per-unit standalone-compile syntax validators (CEGIS hardening).

    The three language validators (Rust / C-C++ / Python) share the same 6-step
    skeleton: language guard → marker-span guard → empty-text guard → splice +
    blank sibling markers → (optional) brace-balance guard → resolve tool →
    compile in try/except → (optional) resolution-error filter → result. This
    base centralizes that control flow; each subclass overrides the language-
    specific hooks. Previously each validator copied the boilerplate verbatim
    (~70 lines each), drifting on exception handling and result construction.

    Hooks a subclass MUST override:
      ``_languages``   — the set of languages this validator handles.
      ``_feature_key`` — the features-dict key (e.g. ``"rust_syntax_checked"``).

    Hooks a subclass MAY override:
      ``_skip_before_compile(ctx)``  — extra pre-compile skip (C's header-skip).
      ``_check_braces``              — whether to run the brace-balance guard.
      ``_resolve_compiler(cfg)``     — tool path or None (None → skip).
      ``_compile(spliced, cfg)``     — the (ok, msg) compile call.
      ``_is_resolution_error(msg)``  — filter for context-dependent errors.
    """

    _languages: tuple[str, ...] = ()
    _feature_key: str = ""
    _check_braces: bool = False

    def _skip_before_compile(self, ctx: VerificationContext) -> VerificationCheckResult | None:
        return None

    def _resolve_compiler(self, cfg: object) -> str | None:
        raise NotImplementedError

    def _compile(self, spliced: str, tool: str, cfg: object) -> tuple[bool, str]:
        raise NotImplementedError

    def _is_resolution_error(self, msg: str) -> bool:
        return False

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        fk = self._feature_key
        if ctx.unit.language not in self._languages:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=f"not {self._lang_label()}; syntax check skipped",
                features={fk: False},
            )
        skip = self._skip_before_compile(ctx)
        self._last_candidate_range = None
        if skip is not None:
            return skip
        if not ctx.candidate.resolved_text:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="empty resolved_text; syntax check skipped",
                features={fk: False},
            )
        if ctx.unit.marker_span is None:
            # Whole-file unit (marker_span None): the resolved_text IS the
            # file. A blanket pass here let a model answer a whole-file
            # prompt with BLOCK-interior content — sqlite-0029's candidate
            # began with `if( job->state & JOB_QUEUED ){` at file
            # scope, skipped unit validation entirely, and only the file-
            # level build caught it (too late for a cheap retry). Compile
            # the raw text through the same pipeline: parse errors (the
            # wrong-shape signature) fail; standalone-unresolvable errors
            # still defer via _is_resolution_error.
            spliced = _blank_markers(
                ctx.candidate.resolved_text, ctx.unit.language)
        else:
            # S30-188: SIBLING-COMPOSED buffer — when the orchestrator has
            # published the SAME path's already-accepted units, splice them
            # in too instead of leaving their marker blocks at the current
            # side. The old world (blanked/replayed-commented siblings)
            # manufactured cross-unit starvation: duckdb-0137's fixed
            # context carried a LIVE use of `owned_tokens` whose
            # declaration lives in unit 0's REPLAYED side — every unit-1
            # candidate was rejected with "not declared" at a line outside
            # its region (the check was unpassable by construction,
            # S30-187). Published siblings are the truth the file gate
            # will judge; un-published ones keep the current-side floor.
            # RR-F-07: the composition is ONE batch call, not a sequential
            # splice loop — the loop spliced each sibling at its ORIGINAL
            # marker_span into an ALREADY-SHIFTED buffer (any earlier
            # sibling that changed line counts moved every later line),
            # overwriting the wrong lines and leaving the later siblings'
            # conflict markers in the composed buffer. The batch splice
            # applies all spans against the same original in one pass.
            _sibs = getattr(self, "_sibling_resolutions", None) or {}
            try:
                from capybase.adapters.parsers import (
                    splice_all_resolutions_with_ranges,
                )
                _pairs = [(ctx.unit.marker_span,
                           ctx.candidate.resolved_text)]
                if (ctx.unit.path and _sibs.get("path") == ctx.unit.path):
                    _pairs.extend(
                        (sp, tx)
                        for sp, tx in (_sibs.get("spans") or {}).items()
                        if sp != ctx.unit.marker_span and tx is not None
                    )
                _t, _entries = splice_all_resolutions_with_ranges(
                    ctx.unit.original_worktree_text, _pairs)
                spliced = _blank_markers(_t, ctx.unit.language)
                # S30-188b: the candidate's composed LINE range in that
                # buffer — the line-scoped own-file verdict. An error at a
                # line OUTSIDE the candidate's region (fixed context
                # starving off a sibling's accepted text, duckdb-0137's
                # ln 291) is the COMPOSITION's deficiency, not the
                # candidate's: the file gate + the composed-range
                # attribution own it.
                self._last_candidate_range = next(
                    (r for sp, r in _entries
                     if sp == ctx.unit.marker_span), None)
            except Exception:  # noqa: BLE001 — best-effort composition
                spliced = _blank_markers(
                    splice_resolution(
                        ctx.unit.original_worktree_text,
                        ctx.unit.marker_span,
                        ctx.candidate.resolved_text,
                    ),
                    ctx.unit.language,
                )
                self._last_candidate_range = None
        # S30-174: expose the spliced text to subclass stage-2 hooks (the
        # per-unit real-TU semantics check needs exactly this buffer).
        self._last_spliced = spliced
        if self._check_braces and not _braces_balanced(spliced, ctx.unit.language):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message="spliced text has unbalanced braces; deferring to whole-file check",
                # The whole-file gate owns syntax here — this check claims
                # neither pass nor unknown (no credit, no double-count).
                features={fk: False},
            )
        import time as _ev_time
        _ev_t0 = _ev_time.perf_counter()
        tool = self._resolve_compiler(ctx.config)
        if tool is None:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=f"{self._lang_label()} compiler not available; syntax not checked",
                features={fk: False, "syntax_outcome": "unknown"},
                unknown=True,
            )
        try:
            ok, msg = self._compile(spliced, tool, ctx.config)
        except FileNotFoundError:
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=f"{self._lang_label()} compiler vanished; syntax not checked",
                features={fk: False, "syntax_outcome": "unknown"},
                unknown=True,
            )
        except Exception as exc:  # noqa: BLE001 - never crash resolution
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=f"{self._lang_label()} syntax check error: {exc}",
                features={fk: False, "syntax_outcome": "unknown"},
                unknown=True,
            )
        if ok and ("not checked" in (msg or "")
                   or (msg or "") == _PY_COMPILE_UNDECIDABLE):
            # A declined oracle answers (True, its declined phrase) — a
            # pass it never ran to produce is no evidence, and UNKNOWN is
            # not pass (the whole-file gate's rust branch and the repair-
            # damage revert carry the same sniff). Two spellings today,
            # each read by what its compiler answers: _compile_rust
            # declines with "… not checked" when a copy carrying
            # include_str!/include_bytes! cannot be judged from its temp
            # location, and _compile_python with its own constant when a
            # py_compile outlives its ceiling.
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=msg,
                features={fk: False, "syntax_outcome": "unknown"},
                unknown=True,
            )
        if not ok and self._is_resolution_error(msg):
            return VerificationCheckResult(
                name=self.name, passed=True,
                message=(
                    f"{self._lang_label()} standalone-compile showed resolution/type "
                    f"errors (not a syntax defect); deferring to whole-file check"
                ),
                # The oracle RAN (and deferred its verdict to the whole-file
                # gate) — the evidence fingerprint still applies (s27-42:
                # the live smoke showed defer-path units losing their tool/
                # duration records).
                features={
                    fk: True, "syntax_passed": True,
                    "syntax_scope": "unit",
                    "syntax_tool": _tool_version(tool),
                    "syntax_duration_ms": int(
                        (_ev_time.perf_counter() - _ev_t0) * 1000),
                },
            )
        detail = {"diagnostic": msg}
        # TRIAL-R100-c (cython-0153): the py_compile tail names a TMP
        # file and its line ("(tmpehqwng3l.py, line 1414)") — the
        # model cannot map that onto its own text, and the retry
        # reproduced the IDENTICAL IndentationError. Quote the
        # offending line ±2 from the SPLICED buffer (the candidate in
        # composition) so the counterexample is the text itself — the
        # CEGIS doctrine the failure renderer exists for. Any
        # "line N" diagnostic rides (python's tmp-file form, the c
        # family's path:line:col).
        if not ok:
            _lm = re.search(r"line (\d+)", msg or "")
            if not _lm:
                _lm = re.search(r":(\d+):\d+:", msg or "")
            if _lm:
                _ln = int(_lm.group(1))
                _lines = (spliced or "").split("\n")
                if 1 <= _ln <= len(_lines):
                    _lo = max(0, _ln - 3)
                    _hi = min(len(_lines), _ln + 2)
                    _win = []
                    for _i in range(_lo, _hi):
                        _mark = ">" if _i == _ln - 1 else " "
                        _win.append(
                            f"{_mark}{_i + 1:5d}| {_lines[_i][:120]}")
                    detail["offending_source"] = "\n".join(_win)
        result = VerificationCheckResult(
            name=self.name,
            passed=ok,
            severity="error",
            message=msg,
            detail=detail,
            # Evidence envelope (s27-extend-42): the RAN check records its
            # fingerprint — tool version, duration, scope — so acceptance
            # evidence is attributable and reproducible.
            features={
                fk: True, "syntax_passed": ok,
                "syntax_scope": "unit",
                "syntax_tool": _tool_version(tool),
                "syntax_duration_ms": int(
                    (_ev_time.perf_counter() - _ev_t0) * 1000),
            },
        )
        if not result.passed:
            self._maybe_excuse_preexisting(ctx, result, spliced)
        return result

    def _error_lines_for_excuse(
        self, ctx: VerificationContext, source: str, tool: str,
    ) -> "list[str] | None":
        """The diagnostic SET of a compile, for the pre-existing-error delta.

        ``None`` (default): this validator has no set form — the excuse falls
        back to comparing the single normalized line from ``_compile`` (the
        sqlite-0039 legacy semantics). A list: every error line of the
        compile, so the excuse can require the candidate to introduce NO
        error the baseline didn't already have (a single-line compare lets a
        pre-existing FIRST error mask any candidate defect behind it).
        """
        return None

    def _maybe_excuse_preexisting(
        self, ctx: VerificationContext, result: VerificationCheckResult,
        spliced: str,
    ) -> None:
        """Excuse a failure the pre-conflict file already had (in place).

        The per-unit gate compiles the whole spliced file, so an error in the
        PRISTINE region outside the marker block — a template language that
        never parses standalone (sqlite-0039's lemon ``%`` directives), era
        syntax the toolchain rejects everywhere (tikv's rust-2015 ``box``,
        removed by rustc 1.92 under every edition) — fails EVERY candidate.
        Baseline = the original conflicted file with markers blanked, the
        same body the candidate was compiled in. When the baseline shows
        every error the candidate produced, nobody introduced anything:
        excuse and defer to the whole-file gate (which runs its own
        original-vs-resolved delta). Lifted from CcsSyntaxValidator
        (sqlite-0039) to the shared base in s27-44 so Rust gets the same
        doctrine.
        """
        unit = ctx.unit
        tool = self._resolve_compiler(ctx.config)
        if tool is None:
            return
        # The refined side text alone is region-only and compiles standalone;
        # it can't witness errors in the surrounding file — the blanked
        # original is the only honest baseline.
        baseline = _blank_markers(
            unit.original_worktree_text or "", unit.language)
        # S30-18: the SET form needs no message extraction (its own
        # compile is the extractor) — python's bare single-line
        # diagnostics ("SyntaxError: ... (at line N)") defeat
        # _last_error_line's path-prefixed shapes, and the legacy bail
        # was killing the excuse before the set branch ran.
        cand_set = (self._error_lines_for_excuse(ctx, spliced, tool)
                    if baseline.strip() else None)
        base_set = (
            self._error_lines_for_excuse(ctx, baseline, tool)
            if cand_set is not None else None)
        if cand_set is not None and base_set is not None:
            # Multiset form: excuse iff the candidate introduced no error
            # line the baseline lacks, COUNTING multiplicity — a candidate
            # that adds a second occurrence of an identical pre-existing
            # message (another ``box`` expression) introduced an error and
            # must not be excused by the first occurrence's presence.
            from collections import Counter
            if cand_set and not (Counter(cand_set) - Counter(base_set)):
                self._excuse_preexisting(result, cand_set[0])
                return
            # M12-1 (S30-13): THE SIDES-UNION EXTENSION. The blanked
            # original's marker region contains NEITHER side's content,
            # so a merge legitimately CARRYING a side's era code (tikv's
            # replayed-side ``try!`` under a modern rustc) shows a
            # multiset diff that is not the merge's doing — the transport
            # of an input, not the introduction of an error. The honest
            # baseline for the region is the INPUTS: each side spliced
            # into the original, compiled, unioned with the original's
            # set. The merge introduced nothing iff it introduced
            # nothing beyond its inputs. Multiset branch only — the
            # legacy single-line form keeps its stricter shape until it
            # adopts sets.
            _side_union: "Counter[str] | None" = None
            for _side in (unit.current, unit.replayed):
                _stext = (getattr(_side, "text", "") or "").strip()
                if not _stext:
                    continue
                try:
                    if unit.marker_span is not None:
                        _sspliced = _blank_markers(
                            splice_resolution(
                                unit.original_worktree_text,
                                unit.marker_span, _stext),
                            unit.language)
                    else:
                        # whole-file unit: the side IS the file (tikv's
                        # 1:0 shape) — no splice, blank any residual
                        # markers, compile it as-is.
                        _sspliced = _blank_markers(_stext, unit.language)
                    # S30-13b: the side's compile rides the SAME guard —
                    # a side baseline that raises (tool vanished, parse
                    # host hiccup) skips that side, never the verdict.
                    _ss = self._error_lines_for_excuse(
                        ctx, _sspliced, tool)
                except Exception:  # noqa: BLE001 — side baseline is
                    continue          # best-effort, never the verdict
                if _ss:
                    _side_union = (
                        (Counter(_ss) if _side_union is None
                         else _side_union + Counter(_ss)))
            if (cand_set and _side_union is not None
                    and not (Counter(cand_set)
                             - (Counter(base_set) + _side_union))):
                self._excuse_preexisting(
                    result, cand_set[0], side_union=True)
            return
        # Legacy single-line form (Ccs/sqlite-0039 semantics).
        cand_msg = _last_error_line(result.message)
        if not cand_msg or not baseline.strip():
            return
        try:
            ok, bmsg = self._compile(baseline, tool, ctx.config)
        except Exception:  # noqa: BLE001 - baseline is best-effort
            return
        if not ok and _last_error_line(bmsg) == cand_msg:
            self._excuse_preexisting(result, cand_msg)

    @staticmethod
    def _excuse_preexisting(
        result: VerificationCheckResult, msg: str,
        *, side_union: bool = False,
    ) -> None:
        result.passed = True
        result.unknown = False
        # s27-67d (V1): the evidence features must agree with the verdict —
        # acceptance reads syntax_passed and Tier-C STOPs on accepted-but-
        # failing evidence, so leaving False meant every excused unit (the
        # tikv box trio, sqlite-0039's lemon templates) was accepted by the
        # validator then stopped by the policy. Both language feature keys
        # are set; the resolution-defer path does the same.
        result.features["syntax_passed"] = True
        result.features["syntax_excused_preexisting"] = True
        if side_union:
            # S30-13: the excuse's provenance — pre-existing alone vs
            # side-transported (the analysis splits the classes; a
            # side-union excuse is one compile-run deeper of evidence).
            result.features["syntax_excused_side_union"] = True
        if "rust_syntax_checked" in result.features:
            result.features["rust_syntax_passed"] = True
        if "ccs_syntax_checked" in result.features:
            result.features["ccs_syntax_passed"] = True
        result.message = (
            (f"pre-existing/side-transported error excused (every error "
             f"line the candidate shows, an INPUT already had: {msg[:80]})"
             if side_union else
             f"pre-existing error excused (the pre-conflict "
             f"file fails identically: {msg[:80]})")
            + "; deferring to whole-file check"
        )

    def _lang_label(self) -> str:
        return self.name.replace("_syntax", "")

    def set_sibling_resolutions(self, path, siblings):
        """S30-188: publish the SAME path's already-accepted unit
        resolutions (``{marker_span: resolved_text}``) so the spliced
        buffer judges the candidate against the accepted composition —
        not a world with the siblings' blocks at their current side
        (the manufactured-starvation world, S30-187). ``None`` (or an
        empty dict) clears; unread for single-unit files. On the base:
        every syntax validator that builds the composed buffer takes
        it, the C, the Rust and the Python one."""
        if not path or not siblings:
            self._sibling_resolutions = None
            return
        self._sibling_resolutions = {"path": path, "spans": dict(siblings)}


class RustSyntaxValidator(_StandaloneSyntaxValidator):
    """Per-unit Rust syntax check (CEGIS loop hardening).

    Rust syntax errors that slip past the structural validators — a malformed
    ``format!`` macro, a stray brace — never reached the per-unit CEGIS loop:
    they only surfaced in Phase B (``verify_file``), which runs AFTER all units
    resolve. A candidate with a Rust syntax error could be accepted per-unit and
    rejected only later, or (worse) rejected by the critic for an unrelated
    ``unattributed_code`` warning with the syntax error never fed back as a
    diagnostic.

    This validator splices the candidate into the worktree, BLANKS sibling
    conflict markers to comments (so the spliced file parses even in a multi-
    hunk file — the same technique ``AstPreservationValidator`` uses), and runs
    ``_compile_rust`` (``rustc --emit=metadata``). The diagnostic becomes a
    ``VerificationFailure`` that seeds the repair prompt — the model sees the
    exact compile error on the FIRST retry, not a vague unrelated warning.

    Rust-only; no-op (passes) for other languages. Skips when ``rustc``/``cargo``
    is absent or the marker span is unknown. Runs as a hard failure
    (``severity="error"``) so it's retryable like the Python syntax check.
    """

    name = "rust_syntax"
    _languages = ("rust",)
    _feature_key = "rust_syntax_checked"
    _check_braces = True

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        # Stash the unit's repo-relative path and the repo root so _compile
        # can infer the crate's edition from the nearest Cargo.toml (the
        # same stash idiom as CcsSyntaxValidator's _unit_path).
        self._unit_path = ctx.unit.path or ""
        self._repo_root = ctx.repo_root or ctx.config.repo_root or ""
        result = super().verify(ctx)
        # Evidence envelope: record WHICH edition the gate ran under. An
        # era-sensitive crate (tikv's rust-2015 ``box`` syntax) passing under
        # "2015" vs failing under "2021" is the whole story of a verdict —
        # make it attributable, like tool version and duration already are.
        if result.features.get(self._feature_key):
            result.features["rust_edition"] = getattr(
                self, "_edition_used", "")
        return result

    def _resolve_compiler(self, cfg: object) -> str | None:
        return _resolve_tool(cfg.rustc_path)

    def _compile(self, spliced: str, tool: str, cfg: object) -> tuple[bool, str]:
        # Edition precedence: explicit rust_edition override, else the crate's
        # own declaration (nearest Cargo.toml), else the inference's 2021
        # default. The edition changes what parses (2015 module paths, 2018
        # ``dyn``, 2024 ``gen`` blocks) — checking a crate under an edition it
        # doesn't declare reports errors that aren't the merge's fault. (The
        # tikv trio's ``box`` syntax is NOT this class: rustc 1.92 removed it
        # under every edition; that's the pre-existing-error excuse above.)
        # s27-67d (V2): an EMPTY root means unknown — skip the walk (the
        # documented contract), never resolve against the process CWD where
        # an unrelated Cargo.toml would silently re-edition the gate.
        _root = (getattr(self, "_repo_root", "")
                 or cfg.repo_root)
        edition = cfg.rust_edition or (
            _infer_rust_edition(
                _root, getattr(self, "_unit_path", "") or "")
            if _root else "2021")
        self._edition_used = edition
        return _compile_rust(spliced, rustc_path=tool, edition=edition)

    def _error_lines_for_excuse(
        self, ctx: VerificationContext, source: str, tool: str,
    ) -> "list[str] | None":
        # Parse-class lines only: E-coded semantic errors and resolution-
        # shaped diagnostics defer to the whole-file gate anyway, and leaving
        # them in would hold the subset test hostage to whichever crate
        # symbols the (blanked) baseline happens to reference. rustc's
        # ``error:`` summary lines carry no position, so identical text stays
        # identical even when the splice shifts line numbers.
        proc = _rustc_metadata_compile(
            source, rustc_path=tool,
            edition=getattr(self, "_edition_used", "") or "2021")
        if proc is None:
            return None
        ok, err_lines = proc
        if ok:
            return []
        return [
            ln for ln in err_lines
            if ln.startswith("error")
            and "aborting due to" not in ln
            and not _is_rust_resolution_error(ln)
        ] or None

    def _is_resolution_error(self, msg: str) -> bool:
        return _is_rust_resolution_error(msg)


class CcsSyntaxValidator(_StandaloneSyntaxValidator):
    """Per-unit C/C++ syntax check (CEGIS loop hardening).

    The C/C++ analog of ``RustSyntaxValidator``: catches parse-level syntax
    errors (a stray brace, a missing semicolon, an unterminated string) in the
    CEGIS loop so a malformed candidate is fed the exact compile error on the
    FIRST retry — not deferred vaguely to Phase B. Splices the candidate into
    the worktree, blanks sibling conflict markers to ``//`` comments (so the
    spliced TU parses even in a multi-hunk file), and runs
    ``_compile_ccs`` (``gcc``/``g++ -fsyntax-only``).

    C/C++-only (``c``/``cpp``/``c++``); no-op (passes) for other languages.
    Attempts header files too (include paths resolved — the old unconditional
    skip is retired, RR51-07); skips only when the compiler is
    absent or the marker span is unknown. Defer to Phase B when braces are
    unbalanced. Semantic errors (undeclared identifiers, type mismatches) are
    filtered via ``_is_ccs_resolution_error`` and deferred to the whole-file
    check, mirroring how Rust defers ``E0xxx`` codes to cargo.
    """

    name = "ccs_syntax"
    _languages = ("c", "cpp", "c++")
    _feature_key = "ccs_syntax_checked"
    _check_braces = True

    def _skip_before_compile(self, ctx: VerificationContext) -> VerificationCheckResult | None:
        # Headers CAN be syntax-checked with -fsyntax-only. The semantic-error
        # filter (_is_ccs_resolution_error) defers "unknown type name" etc.
        # (artifacts of standalone compilation without sibling headers) as
        # non-resolution errors. Only genuine parse errors (missing brace,
        # stray punctuation) surface as hard failures. Previously headers were
        # skipped unconditionally — now we attempt validation and rely on the
        # filter + include paths to suppress false positives.
        return None

    def _resolve_compiler(self, cfg: object) -> str | None:
        # stashed in verify from the ctx language — BEFORE super().verify,
        # which matters: the base resolves the compiler first, so a stash
        # inside _compile would read the default (C) for every unit
        _cpp_lang = self._is_cpp
        # the declared fields are read as such: a getattr fallback would
        # be a second spelling of each declaration's default
        return _resolve_tool(
            cfg.cxx_path if _cpp_lang else cfg.cc_path)

    @property
    def _is_cpp(self) -> bool:
        # Resolved per-call in verify via the language; default False (C).
        return getattr(self, "_lang_is_cpp", False)

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        # Stash whether this unit is C++ so _resolve_compiler picks g++/cpp_std.
        # RR40-10 (review): a C++ .h header classified "c" by extension
        # compiles as C++ — sniffed on the file plus the candidate.
        self._lang_is_cpp = _speaks_cpp(
            ctx.unit.language, ctx.unit.path or "",
            (ctx.unit.original_worktree_text or "") + "\n"
            + (getattr(ctx.candidate, "resolved_text", "") or ""))
        self._unit_path = ctx.unit.path or ""
        # Source-portfolio candidates copy one side verbatim. "Undeclared
        # identifier" errors in these candidates are REAL — the side's code
        # references variables that don't exist in the merged context (the
        # surrounding code is from the base/common ancestor, not the side's
        # branch). Don't filter them as standalone-compilation false positives.
        self._strict_semantic = (
            getattr(ctx.candidate, "model_name", "") == "source_portfolio"
        )
        result = super().verify(ctx)
        # S30-174 STAGE 2 — real-TU semantics, run only when stage 1 (the
        # cheap no-includes -fsyntax-only) RAN and did not hard-fail: the
        # ~15ms pass cannot see the cross-line API class (duckdb-0099: two
        # candidates "passed" in 13-21ms — missing project headers all hit
        # the defer list — that fail the real TU with
        # ``no match for 'operator='``). When compile_commands offers a
        # route (the file's own entry, or the unity TU that includes it),
        # an error attributed to the candidate's own file FAILS the unit
        # candidate with the real gcc message (so unit retries see it);
        # no route / other-path errors / include-resolution death keep the
        # stage-1 verdict byte-identically.
        repo_root = ctx.repo_root or ctx.config.repo_root or ""
        # The excuse doctrine outranks stage 2: an EXCUSED failure (every
        # error line the blanked baseline already had — sqlite-0039's lemon
        # templates, tikv's era syntax) is the file's pre-existing shape,
        # not the candidate's; re-litigating it with real semantics would
        # hard-fail every candidate on such files (the errors ARE in our
        # file's pristine region).
        if (repo_root
                and result.features.get(self._feature_key) is True
                and getattr(result, "passed", True)
                and not result.features.get(
                    "syntax_excused_preexisting")):
            spliced = getattr(self, "_last_spliced", "")
            try:
                stage2 = _real_semantics_check(
                    repo_root, self._unit_path, spliced,
                    ctx.unit.language)
            except Exception:  # noqa: BLE001 — never crash the unit gate
                stage2 = None
            if stage2 is not None:
                route, failed, message, err_line = stage2
                if failed:
                    # S30-188b: the LINE-SCOPED own-file verdict — an
                    # error whose line falls OUTSIDE the candidate's
                    # composed region (fixed context starving off a
                    # sibling's accepted text, duckdb-0137's ln-291
                    # owned_tokens) is the composition's deficiency,
                    # not the candidate's semantics. Blaming the
                    # candidate manufactured an unpassable check (no
                    # unit-1 text can fix unit 0); deferring lets the
                    # file gate + composed-range attribution + the
                    # context-merge own the real fix site.
                    # S30-195 Fix 3: the window is EXACT (no margin) —
                    # the ±2 slop swallowed duckdb-0002's live shape:
                    # the drift at fixed-context line 94 with the
                    # candidate's range starting at 95 -> no deferral,
                    # the adjacent-region candidate rejected for a line
                    # its text does not contain. Boundary lines are the
                    # file gate's.
                    _rng = getattr(self, "_last_candidate_range", None)
                    if (_rng is not None and err_line is not None
                            and not (_rng[0] <= err_line - 1 <= _rng[1])):
                        # RR19-51's followup: err_line is gcc's 1-BASED
                        # line; the composed range is 0-based — the old
                        # range's trailing-newline inflation (+1 per hunk)
                        # masked the base mismatch; the corrected range
                        # exposed it (the candidate's OWN error line read
                        # out-of-region and the unit gate deferred on the
                        # candidate's own semantics).
                        return replace(
                            result, features={
                                **result.features,
                                "ccs_real_semantics": route,
                                "ccs_real_error": "out_of_region",
                            })
                    return VerificationCheckResult(
                        name=self.name,
                        passed=False,
                        severity="error",
                        message=(
                            f"real-TU semantics ({route}): {message}"),
                        detail={"diagnostic": message,
                                "ccs_real_semantics": route},
                        features={
                            **result.features,
                            "ccs_real_semantics": route,
                            "ccs_real_error": True,
                        },
                    )
                return replace(
                    result, features={
                        **result.features,
                        "ccs_real_semantics": route,
                        "ccs_real_error": False,
                    })
        return result

    def _ccs_compile_flags(self, cfg: object) -> tuple[str, str, float]:
        """(std, suffix, timeout) the unit compiles under — shared by the
        gate (``_compile``) and the excuse's baseline compile so both run
        the exact same tool invocation."""
        _cpp_lang = self._is_cpp
        std = cfg.cpp_std if _cpp_lang else cfg.c_std
        # Use the header suffix when the unit is a header file — gcc infers
        # the language from the suffix, and header suffixes produce more
        # accurate diagnostics than .c/.cpp for header content.
        _path = getattr(self, "_unit_path", "") or ""
        _is_header = is_header_path(_path)
        if _is_header:
            suffix = ".hpp" if _cpp_lang else ".h"
            # S30-240: unbounded — a heavy template TU legitimately
            # takes longer than any fixed cap
            timeout = None
        else:
            suffix = ".cpp" if _cpp_lang else ".c"
            timeout = None
        return std, suffix, timeout

    def _compile(self, spliced: str, tool: str, cfg: object) -> tuple[bool, str]:
        std, suffix, timeout = self._ccs_compile_flags(cfg)
        # Stage 1 is deliberately include-less (fast, parse-level): headers
        # compile without project include paths and every semantic pattern
        # hits the _is_resolution_error defer list. The REAL semantics live
        # in stage 2 (verify's _real_semantics_check) — repo_root IS
        # available per-unit via VerificationContext (S30-174 corrected the
        # stale claim that it wasn't); when compile_commands offers a route,
        # stage 2 sees the cross-line API class this pass cannot.
        return _compile_ccs(
            spliced, cc_path=tool, std=std, suffix=suffix,
            timeout=timeout,
        )

    def _error_lines_for_excuse(
        self, ctx: VerificationContext, source: str, tool: str,
    ) -> "list[str] | None":
        # The Rust set-form doctrine (s27-44): excuse only when the candidate
        # introduces no error line the blanked baseline lacks. gcc lines are
        # reduced to the MESSAGE (the ``file:line:col:`` prefix stripped —
        # every compile runs in its own temp file, and a splice that shifts
        # the pristine region must not void the excuse); multiplicity is the
        # multiset's business in the base class, so a same-message error the
        # candidate ADDS still counts as new. Resolution-class lines defer
        # to the whole-file gate and are excluded, same as the gate's filter.
        std, suffix, timeout = self._ccs_compile_flags(ctx.config)
        proc = _ccs_syntax_compile(
            source, cc_path=tool, std=std, suffix=suffix, timeout=timeout)
        if proc is None:
            return None
        ok, err_lines = proc
        if ok:
            return []
        out = []
        for ln in err_lines:
            if (" error:" in ln or ln.startswith("error")) and not (
                    self._is_resolution_error(ln)):
                out.append(_CC_DIAG_POSITION_RE.sub("", ln).strip())
        return out or None

    def _is_resolution_error(self, msg: str) -> bool:
        if getattr(self, "_strict_semantic", False):
            # Source-portfolio strict mode: only filter errors that are
            # genuine standalone-compilation false positives (missing
            # project headers, unknown project-internal types). DO filter
            # these so a valid portfolio candidate isn't rejected just
            # because standalone gcc can't see sibling headers. The
            # subset is named beside the master semantic table it belongs
            # to, so the two cannot drift apart silently.
            for pattern in _CCS_STANDALONE_ARTIFACT_PATTERNS:
                if pattern in msg:
                    return True
            # "undeclared identifier", "was not declared", "has not been
            # declared", "cannot convert", "is not a member of", "no member
            # named" → DON'T filter. For source_portfolio these are real
            # errors (the side's code doesn't fit the merged context).
            return False
        return _is_ccs_resolution_error(msg)


def python_fragment_parses(text: str) -> bool:
    """The region-local sanity guard (M12-1: S30-18/19b; S30-21 reuse).

    py_compile reports ONE error per run, and the skeleton's
    pre-existing error MASKS anything later — a candidate with its own
    defect would be excused sight-unseen. The region text must parse
    standalone in one of the locally-sane shapes (S30-19b: BOTH seam
    directions and BOTH quote styles):
      direct      — the fragment is a valid module;
      wrapped     — a valid body (one-indent under a probe def);
      prepend(q)  — a docstring CONTINUATION (the opener lives in a
                    SIBLING region; a synthetic q prepended forgives
                    exactly the missing opener);
      append(q)   — a docstring OPENER fragment (the closer lives in a
                    LATER region; the synthetic closer appended
                    forgives exactly it).
    String content is arbitrary — nothing inside the synthetic quotes
    can be laundered; an own defect OUTSIDE them (after a
    continuation's closer, before an opener's text, or in the code
    around either) still fails every form. S30-21: the MODEL TYPED-PLAN
    rung reuses this as the OWN-DEFECT verdict — a stalled candidate
    whose text parses under ANY probe form is NOT own-defective (the
    stall's cause is the skeleton, the assembly-pass rescue's
    territory); one that fails EVERY form carries a defect in its own
    bytes (the typed plan's target)."""
    import ast as _ast_fg
    if not text.strip():
        return True
    _tdq = chr(34) * 3
    _tsq = chr(39) * 3
    _wrapped = ("def _probe():\n" + "\n".join(
        "    " + ln for ln in text.split("\n")))
    probes = [text, _wrapped]
    for _q in (_tdq, _tsq):
        probes.append(_q + "\n" + text)     # continuation
        probes.append(text + _q)             # opener fragment
        probes.append(_wrapped + _q)         # indented opener
    for probe in probes:
        try:
            _ast_fg.parse(probe)
            return True
        except SyntaxError:
            continue
    return False


class PythonSyntaxValidator(_StandaloneSyntaxValidator):
    """Per-unit Python syntax check (CEGIS loop hardening).

    Python syntax errors (an unclosed bracket, a bad indent) would otherwise be
    invisible to the per-unit CEGIS loop — they only surfaced in Phase B
    (``verify_file``), which runs AFTER all units resolve. A candidate with a
    Python syntax error could be accepted per-unit and rejected only later,
    with the model never seeing the diagnostic as targeted repair feedback.

    This validator splices the candidate into the worktree, BLANKS sibling
    conflict markers to comments (multi-unit-safe, same technique as
    ``AstPreservationValidator``), and runs ``_compile_python`` (``py_compile``).
    Python has no separate type-resolution phase, so a fragment compiles cleanly
    in isolation when it's syntactically valid — no crate-context problem, and
    no resolution-error filter is needed (unlike Rust/C). The diagnostic becomes
    a ``VerificationFailure`` that seeds PROMPT_REPAIR.

    Python-only; no-op (passes) for other languages. Skips when the marker span
    is unknown or resolved_text is empty. Runs as a hard failure
    (``severity="error"``) so it's retryable.
    """

    name = "python_syntax"
    _languages = ("python",)
    _feature_key = "python_syntax_checked"

    def _resolve_compiler(self, cfg: object) -> str | None:
        # py_compile is always available (stdlib); return a sentinel so the base
        # class's "tool not available" skip never fires.
        return "python3"

    def _compile(self, spliced: str, tool: str, cfg: object) -> tuple[bool, str]:
        return _compile_python(spliced)

    def _error_lines_for_excuse(
        self, ctx: VerificationContext, source: str, tool: str,
    ) -> "list[str] | None":
        """M12-1 (S30-18): the SET form for python — kind-normalized.

        The legacy single-line compare kept LINE NUMBERS, and a splice
        SHIFTS them (sklearn-0005's journal: the bracket error wandered
        1936->1938 across draws as candidates changed the splice
        length) — the pre-existing-error excuse never fired for exactly
        the class it exists for: a skeleton broken by CONSTRUCTION (a
        conflict boundary cutting a docstring; the oracle and both
        sides parse fine). The set form normalizes the position out
        (the message KIND is the identity; multiplicity is py_compile's
        one-error-per-run, with the whole-file gate re-judging).
        """
        ok, msg = _compile_python(source)
        if ok:
            return []

        def _fragment_parses(text: str) -> bool:
            return python_fragment_parses(text)

        _frag = getattr(ctx.candidate, "resolved_text", "") or ""
        _side_texts = tuple(
            (getattr(s, "text", "") or "")
            for s in (ctx.unit.current, ctx.unit.replayed))
        if not _fragment_parses(_frag) and not any(
                _frag == s or (s and s.strip() and _frag.strip()
                               in s.strip()) for s in _side_texts):
            # the candidate's own text is not locally sane AND is not a
            # verbatim transport of an input side — not this excuse's
            # territory (its defect surfaces behind the skeleton's
            # first error; the whole-file gate or the retry loop owns
            # it, never a blind defer). A verbatim side transport IS
            # the union's case: the input's defect, provably carried.
            return None
        return [re.sub(r"at line \d+", "at line <N>", msg)]


class AstPreservationValidator:
    """Prove that AST nodes OUTSIDE the conflict span survive the splice.

    The line-level ``ExactSpliceScopeValidator`` only guards that splicing
    doesn't touch lines beyond the marker block. But a model can still rewrite
    unchanged code *within* the visible window (e.g. collapse two statements,
    delete a comment) as long as the line count matches — a regression
    invisible to line checks. This validator parses the original and the
    spliced-resolved file with the abstract parser, computes the node-type fingerprint
    of every node OUTSIDE the conflict span, and rejects the candidate if they
    differ.

    Inert when the structural parser is unavailable, or when the
    extractor did not record a base fingerprint (structural context disabled).
    """

    name = "ast_preservation"

    def verify(self, ctx: VerificationContext) -> VerificationCheckResult:
        unit = ctx.unit
        lang = unit.language
        if lang is None or unit.marker_span is None:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                message="ast preservation skipped (no language or span)",
                features={"ast_checked": False},
            )
        base_outside = (unit.structural_metadata or {}).get(
            "ast_fingerprint_base_outside")
        if not base_outside:
            # Structural context was off or the grammar was unavailable when the
            # unit was extracted. Nothing to compare against — pass silently.
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                message="ast preservation skipped (no base fingerprint)",
                features={"ast_checked": False},
            )
        try:
            from capybase.adapters import structural
        except Exception:  # noqa: BLE001
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                message="ast preservation skipped (parser unavailable)",
                features={"ast_checked": False},
            )
        if not structural.is_available(lang):
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                message=f"ast preservation skipped (no {lang} grammar)",
                features={"ast_checked": False},
            )
        # Splice the candidate into the original and re-fingerprint the outside.
        # CRITICAL: for multi-hunk files, the worktree still has sibling conflict
        # marker blocks. Those raw markers corrupt the abstract parse and
        # produce a false AST-preservation failure. Blank them to comments first
        # (same approach as the LSP baseline) so the parse reflects real structure.
        #
        # The composed text AND its span come from the SPLICE'S own model —
        # splice_all_resolutions_with_ranges — never from arithmetic of this
        # validator's. The original marker_span is offsets into the PRE-splice
        # worktree; after splicing, the line count shifts (a 5-line marker
        # block resolved to 1 line shifts every subsequent line up by 4), and
        # reusing it classified the wrong lines as inside/outside (r41: a
        # sibling node OUTSIDE the original span fell INSIDE the stale one and
        # left the outside fingerprint — a false FAIL). The count was then
        # taken through the splice's line model (RR17-11: the raw split("\n")
        # counted the trailing terminator as a line) but the span's END was
        # still derived here, clamped at zero — where the splice's contract
        # says an empty resolution occupies an INVERTED span that contains
        # nothing. The clamp gave a whole-block delete one line: the first
        # line after the deleted block, whose `def` was classed as straddling
        # and demoted in the outside fingerprint (a correct deletion failed).
        from capybase.adapters.parsers import splice_all_resolutions_with_ranges
        spliced, _entries = splice_all_resolutions_with_ranges(
            unit.original_worktree_text,
            [(unit.marker_span, ctx.candidate.resolved_text)])
        spliced = _blank_markers(spliced, lang)
        _marker_span, spliced_span = _entries[0]
        after_outside, _ = structural.fingerprint_region(
            spliced, lang, spliced_span
        )
        if after_outside is None:
            return VerificationCheckResult(
                name=self.name,
                passed=True,
                message="ast preservation skipped (post-splice parse failed)",
                features={"ast_checked": False},
            )
        preserved = after_outside == base_outside
        # Complementary injection guard: the outside fingerprint (line-range
        # partitioned with the recomputed span) catches edits to sibling nodes,
        # but a resolution that INJECTS a new top-level entity within its own
        # line range lands "inside" the span and is excluded from the outside
        # digest. Compare the full top-level identity sequence (kind:name) of
        # the blanked worktree vs the spliced result so an injected top-level
        # def/class/struct is caught regardless of where its lines fall.
        # RR-N-42 — THE TWO-ORIENTATION ALLOWANCE: the blanked baseline keeps
        # only the FIRST side (current) live, so exact sequence equality
        # hard-rejected any resolution adopting the REPLAYED side's top-level
        # entity, dropping current's, or merging both — legitimate choices all
        # (a side must be judged in place: parsed standalone, a body-level
        # side fragment is an IndentationError). The allowance is the OTHER
        # orientation of the same file — the replayed side spliced into the
        # span — with the allowed count per identity the elementwise MAX of
        # the two orientations: outside and sibling-block entities count
        # identically in both, in-block identities are allowed up to
        # max(cur copies, rep copies). An INJECTED identity (in neither
        # orientation) or a DUPLICATE beyond the max is still caught; when
        # the replayed orientation does not parse, the old exact-equality
        # check stands (the loosening only applies when it can be judged).
        if preserved:
            base_ids = _top_level_identities(
                _blank_markers(unit.original_worktree_text, lang), lang
            )
            after_ids = _top_level_identities(spliced, lang)
            if base_ids is not None and after_ids is not None:
                alt_ids = _top_level_identities(
                    _blank_markers(
                        splice_resolution(
                            unit.original_worktree_text, unit.marker_span,
                            unit.replayed.text),
                        lang),
                    lang,
                )
                if alt_ids is None:
                    if base_ids != after_ids:
                        preserved = False
                else:
                    from collections import Counter
                    base_counts = Counter(base_ids.split())
                    alt_counts = Counter(alt_ids.split())
                    after_counts = Counter(after_ids.split())
                    if any(n > max(base_counts[t], alt_counts[t])
                           for t, n in after_counts.items()):
                        preserved = False
        return VerificationCheckResult(
            name=self.name,
            passed=preserved,
            severity="error",
            message=(
                "AST structure outside the conflict block changed after splice"
                if not preserved
                else "AST structure outside the conflict block preserved"
            ),
            detail={"base_outside": base_outside, "after_outside": after_outside},
            features={
                "ast_checked": True,
                "ast_preserved": preserved,
            },
        )


def _has_whole_file_span(
    resolutions: list[tuple[tuple[int, int] | None, str]]
) -> bool:
    """True iff ``resolutions`` carries a whole-file unit (``marker_span`` None).

    A modify/delete unit has no marker span — its resolved text IS the file.
    ``splice_all_resolutions`` cannot represent that (it unpacks each span),
    so the caller routes whole-file units around splicing and uses the
    resolved text directly. A single such unit is the only supported shape;
    mixing it with marker spans would be ambiguous and is treated as
    whole-file here (the first resolution wins).
    """
    return any(span is None for span, _ in resolutions)


def _py_compile_run(source: str) -> subprocess.CompletedProcess | None:
    """Write ``source`` to a temp file and run ``python3 -m py_compile`` on it.

    The ONE subprocess shape behind both Python compile views (EXTEND-94
    merged the duplicated temp-file twins): the temp file is always removed,
    with the directory that holds it. A source that compiles makes
    py_compile write its bytecode into a cache directory beside the file it
    read — neither ``-B`` nor ``PYTHONDONTWRITEBYTECODE`` stops that write —
    which is why removing the file alone used to leave one cached file per
    probe in the scratch root.
    Uses ``_CARGO_HARD_CEILING_S`` as the never-infinite ceiling; returns None
    on expiry (undecidable, never a failure).
    """
    from capybase.adapters.lsp import _CARGO_HARD_CEILING_S
    from capybase.process_hygiene import scratch_dir
    tmp_dir = tempfile.mkdtemp(dir=scratch_dir())
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8",
            errors="surrogateescape", dir=tmp_dir,
        ) as tf:
            tf.write(source)
            tmp_path = tf.name
        try:
            return subprocess.run(
                ["python3", "-m", "py_compile", tmp_path],
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=_CARGO_HARD_CEILING_S,
                # a path or a source line python echoes raw need not be
                # UTF-8: a strict decode raised out of the probe, past
                # the one outcome it maps to undecidable
                errors="replace",
            )
        except subprocess.TimeoutExpired:
            return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


#: The timed-out oracle's message — the one signal that the run never
#: finished (a caller that accepts on the boolean alone would read it
#: as "no error"; the rust face sniffs its own message the same way).
_PY_COMPILE_UNDECIDABLE = "py_compile timed out (undecidable)"


def _compile_python(source: str) -> tuple[bool, str]:
    proc = _py_compile_run(source)
    if proc is None:
        return True, _PY_COMPILE_UNDECIDABLE
    if proc.returncode == 0:
        return True, "py_compile ok"
    # S28-329(a): carry the diagnostic's line number into the message —
    # classes like `unmatched ')'` name no position on their own line,
    # and the deterministic closer (and any analysis) needs it.
    tail = (proc.stderr.strip() or "py_compile failed").splitlines()[-1]
    if "line " not in tail:
        m = re.search(r'File "[^"]+", line (\d+)', proc.stderr or "")
        if m:
            tail = f"{tail} (at line {m.group(1)})"
    return False, tail


def _py_compile_clean(source: str) -> bool:
    """True when py_compile RAN and passed. ``_compile_python`` answers
    ``(True, _PY_COMPILE_UNDECIDABLE)`` when the run never finishes — a
    boolean read takes that for a pass — so the repair seats that gate a
    candidate on a clean compile route through here and decline on an
    undecidable probe instead (the gate's own `_py_compile_errors`-None
    abstention, at the boolean readers)."""
    _ok, _msg = _compile_python(source)
    return _ok and _msg != _PY_COMPILE_UNDECIDABLE


def _py_compile_errors(source: str) -> list[str] | None:
    """The list of py_compile error messages (one per diagnostic line).

    Unlike :func:`_compile_python` (which returns only the LAST error line for
    the syntax floor), this returns every ``<file>:<line>: <msg>`` line so a
    diagnostic DELTA (#7) can distinguish a NEW error from a pre-existing one.
    Empty when the source compiles. Used by the no-worse-than-before delta for
    Python: the merge is rejected only when it introduces a syntax error the
    blanked baseline didn't have, not for a pre-existing one in the conflict.
    None when the run never finished (undecidable — never "no error").
    """
    proc = _py_compile_run(source)
    if proc is None:
        return None
    if proc.returncode == 0:
        return []
    # py_compile emits '  File "<path>", line N' + 'SyntaxError: ...'. Keep the
    # diagnostic-bearing lines (Error/Warning) for the delta key — the File/
    # caret lines carry temp paths and shift between runs. (The old inline
    # copy's ``startswith(tmp_path)`` never matched the stripped 'File "..."'
    # lines, so only Error/Warning lines were ever kept — preserved verbatim.)
    errs: list[str] = []
    for ln in (proc.stderr or "").splitlines():
        s = ln.strip()
        if s and ("Error" in s or "Warning" in s):
            errs.append(s)
    return errs or [(proc.stderr or "py_compile failed").strip()]


#: Rust error codes whose message text DRIFTS between a marker-blanked baseline
#: and a spliced candidate (the splice shifts line numbers / paths, so the same
#: crate-path resolution error renders with a slightly different message). For
#: these codes only, the diagnostic delta keys on the CODE alone (not the
#: message) so a pre-existing E0432 in baseline suppresses an E0432 in the
#: candidate. Other codes (E0425 'cannot find value', E0308 'mismatched types')
#: are NOT drift-tolerant — a candidate E0425 for a different symbol than the
#: baseline's is genuinely new and must NOT be suppressed.
_DRIFT_TOLERANT_CODES = frozenset({"E0432", "E0433"})


def compute_diagnostic_delta(
    baseline_errors, after_errors, *, suppress_codes: set[str] | None = None,
    full_crate_context: bool = False,
) -> list[str]:
    """The errors in ``after`` that were NOT in ``baseline`` (#7).

    The shared no-worse-than-before primitive: every diagnostic check that can
    delta-compare (LSP, cargo, py_compile) reduces to a message-set difference —
    "what errors does the candidate introduce that the blanked-baseline didn't
    already have?". This centralizes that set-difference so the four independent
    helpers stop re-implementing it and a unified ``introduced_diagnostics``
    feature can be derived consistently.

    Args:
        baseline_errors / after_errors: either ``list[str]`` (message strings,
            the legacy form) or ``list[Diagnostic]`` (the structured form). When
            Diagnostics are passed AND carry a ``.code``, the delta keys on the
            CODE so a pre-existing error class (e.g. E0432 "unresolved import")
            suppresses a candidate error of the SAME code even if the message
            text drifted (e.g. a slightly different unresolved path introduced by
            the splice). This prevents a near-correct Rust merge from being
            rejected for crate-path errors that need the full dependency tree
            (a recurring false-positive class for fragment-level rustc).
        suppress_codes: optional set of error codes to drop ENTIRELY from the
            result, even if they're genuinely new. Used for the standalone-rustc
            / no-full-crate context where E0432/E0433 (crate-path resolution)
            are undecidable — the live config sets ``rust_suppress_codes =
            ["E0432", "E0433"]`` to tolerate them.

    Returns the new error messages (order preserved, deduplicated).
    """
    suppress_codes = suppress_codes or set()

    def _key_and_msg(item):
        """Return (dedup_key, display_message, code) for a str or Diagnostic.

        The key is message-based by default (a merge that moves a pre-existing
        error to a new line is not 'new', but a genuinely new message is). For
        codes in ``_DRIFT_TOLERANT_CODES`` (crate-path resolution errors whose
        message text drifts between baseline and candidate because the splice
        shifts line numbers / paths), the key is the CODE alone — so an E0432 in
        baseline suppresses an E0432 in the candidate even if the message text
        differs. This is narrowly scoped: other codes (E0425 'cannot find value',
        E0308 'mismatched types', etc.) are NOT drift-tolerant — a candidate
        E0425 for a DIFFERENT symbol than the baseline's E0425 is genuinely new.
        """
        # Diagnostic-shaped: has .message and .code attributes.
        msg = getattr(item, "message", None)
        if msg is not None:
            code = (getattr(item, "code", "") or "").strip()
            msg_s = str(msg).strip()
            # Drift-tolerant codes: key on code alone (crate-path
            # resolution) — ONLY without full crate context. RR29-49:
            # the cargo fire-site's phase-scoping contract says a
            # genuinely-new E0433 from cargo "MUST be a hard failure"
            # (cargo can resolve crate paths); code-only keying there
            # suppressed a NEW-symbol import error into the baseline
            # on any repo already carrying an E0432/E0433.
            if code in _DRIFT_TOLERANT_CODES and not full_crate_context:
                return code, msg_s, code
            # All others: key on message (the existing behavior).
            # FU-RR45R-b': the LINE rides the msg (never the key) —
            # the whole-file fault attribution reads it back out of
            # the failure's new_errors detail; without it a cargo
            # error ("expected item, found keyword `let`") is
            # lineless, attribution returns -1, and the legacy
            # last-unit fallback re-asks a UNIT with a COMPOSITION-
            # 0-based .line; 0 also means "no span" (the cargo runner's
            # default), so only >0 carries a real location — a genuine
            # line-1 error is the conservative miss.
            _ln = getattr(item, "line", None)
            if isinstance(_ln, int) and _ln > 0:
                return msg_s, f"{msg_s} (line {_ln + 1})", code
            return msg_s, msg_s, code
        # Bare string.
        msg_s = str(item).strip()
        return msg_s, msg_s, ""

    baseline_keys: set = set()
    for item in baseline_errors:
        k, _m, _c = _key_and_msg(item)
        if k:
            baseline_keys.add(k)
    seen: set[str] = set()
    new_errors: list[str] = []
    for item in after_errors:
        k, msg, code = _key_and_msg(item)
        if not k:
            continue
        if code in suppress_codes:
            continue  # config-suppressed code (e.g. E0432 standalone)
        if k in baseline_keys or k in seen:
            continue
        seen.add(k)
        new_errors.append(msg)
    return new_errors


def reduce_cascade_errors(errors: list[str], *, max_root_causes: int = 3) -> list[str]:
    """Reduce a list of compiler errors to root causes by suppressing cascades.

    When a candidate has one root error (e.g. a missing import), the compiler
    produces many cascaded errors (every use of the missing symbol). Sending
    all of them to a weak model overwhelms it with noise. This function groups
    errors by their error code prefix (e.g. ``E0432``, ``E0599``) and keeps
    only the first error per code — the root cause. Additional distinct codes
    are kept up to ``max_root_causes``.

    This is a lightweight heuristic: it assumes errors with the same code in
    the same compilation are likely cascades from the same root cause. This is
    correct for most Rust compilation failures (a missing import cascades to
    E0425/E0433 for every use; a type mismatch cascades to E0308 for every
    call site).
    """
    if len(errors) <= max_root_causes:
        return errors
    # Extract error codes from the error messages (e.g. "E0432: ...").
    code_re = re.compile(r"\b(E\d{4})\b")
    seen_codes: set[str] = set()
    root_causes: list[str] = []
    other: list[str] = []
    for err in errors:
        m = code_re.search(err)
        code = m.group(1) if m else None
        if code and code not in seen_codes:
            seen_codes.add(code)
            root_causes.append(err)
        elif not code:
            # No error code — keep it (might be a distinct root cause).
            other.append(err)
        # else: same code as an already-seen root cause → cascade, skip.
    # Combine: root causes first (one per code), then unclassified errors.
    result = root_causes + other
    return result[:max_root_causes] if len(result) > max_root_causes else result


def _append_diagnostic_failure(
    new_errors: list[str],
    hard: list[VerificationFailure],
    config: "ValidationConfig",
    *,
    validator: str,
    message_prefix: str,
    tool: str,
    extra_detail: dict | None = None,
    require_gate: bool = True,
) -> None:
    """Build a ``VerificationFailure`` from a diagnostic delta and append it.

    Consolidates the three formerly-duplicated blocks in
    ``_run_cargo_syntax_check`` / ``_run_cargo_manifest_check`` /
    ``_run_lsp_diagnostics`` that each: reduced the cascade, truncated to 3
    messages for the summary, and built the same ``detail`` shape. Computes
    ``reduce_cascade_errors`` ONCE (the originals recomputed it twice).

    No-op when ``new_errors`` is empty, or (when ``require_gate``) when
    ``config.require_syntax_if_supported`` is False — matching the per-call-site
    guards. NOT used by ``_run_clippy_check`` (which diverges structurally:
    dynamic severity, ``findings`` detail key, routes through
    ``VerificationCheckResult``).
    """
    if not new_errors:
        return
    if require_gate and not config.require_syntax_if_supported:
        return
    reduced = reduce_cascade_errors(new_errors)
    msg = "; ".join(m[:80] for m in reduced[:3])
    detail: dict = {"new_errors": reduced[:5], "tool": tool}
    if extra_detail:
        detail.update(extra_detail)
    hard.append(
        VerificationFailure(
            validator=validator,
            severity="error",
            message=f"{message_prefix}: {len(new_errors)} new error(s): {msg}",
            detail=detail,
        )
    )


# ---------------------------------------------------------------------------
# Whole-file semantic checks (Python, stdlib ast): duplicate definitions and
# unreachable code. These are the two "looks plausible, passes line/token
# validators" failure shapes a small model produces (concatenate both sides'
# blocks → duplicate class; stack two returns → unreachable). Tree-sitter
# (structural.duplicate_definitions) covers Rust; stdlib ast covers Python AND
# catches bare module-level assignments (``FEATURE_FLAGS = ...``) that
# enumerate_entities intentionally skips. Both degrade to [] on any parse error
# (a syntax failure is the syntax check's job to report, not theirs).
# ---------------------------------------------------------------------------

# Coarse node-type → kind label, mirroring structural._KIND_BY_NODE_TYPE so the
# message vocabulary ("class"/"function"/"variable") is consistent across
# Python and Rust findings.
_PY_DEF_KIND = {
    ast.ClassDef: "class",
    ast.FunctionDef: "function",
    ast.AsyncFunctionDef: "function",
}


def _c_rawline_dupes(text: str):
    """RR29-11: the C raw-line duplicate scan, ONE helper for the
    merged whole AND the baseline. Allman-aware (the brace may sit on
    the next non-blank line — the old same-line regex never counted
    exactly the era-mixed C that degrades the parser) and
    #ifdef-aware (points inside preprocessor conditionals drop:
    same-named structs in mutually-exclusive #if/#else branches are
    legitimate C). Returns None when nothing duplicates."""
    mask = _mask_strings_and_comments(text, "c")
    lines = mask.split("\n")

    def _scrub_annotations(text: str) -> str:
        # RR31-27: RR30-46's '(' exclusion made annotated aggregate
        # definitions INVISIBLE to both branches — the name group
        # caught '__attribute__' and the parameter-list guard died on
        # the following '('. Scrub GCC/MSVC annotation spans (one
        # BALANCED paren group each) before matching: the tag name
        # surfaces, and a real parameter list still excludes.
        # RR32-24: the scan runs over the WHOLE masked text with the
        # paren balance carried ACROSS lines — a multi-line
        # __attribute__((.., span never balances on its first line
        # and the per-line scrub left it intact, hiding the
        # aggregate again. Newlines inside a scrubbed span stay
        # newlines (length AND line structure preserved).
        out = []
        i = 0
        n = len(text)
        while i < n:
            rest = text[i:]
            hit = -1
            kw = ""
            for w in ("__attribute__", "__declspec"):
                j = rest.find(w)
                if j >= 0 and (hit < 0 or j < hit):
                    hit, kw = j, w
            if hit < 0:
                out.append(rest)
                break
            out.append(rest[:hit])
            o = rest.find("(", hit)
            if o < 0:
                out.append(" " * len(kw))
                i += hit + len(kw)
                continue
            d = 0
            end = -1
            for p in range(o, len(rest)):
                if rest[p] == "(":
                    d += 1
                elif rest[p] == ")":
                    d -= 1
                    if d == 0:
                        end = p
                        break
            if end < 0:
                # unbalanced to EOF: scrub the keyword only
                out.append(" " * len(kw))
                i += hit + len(kw)
                continue
            _nl = chr(10)
            out.append("".join(
                _nl if ch == _nl else " "
                for ch in rest[hit:end + 1]))
            i += end + 1
        return "".join(out)
    counts: dict[str, list[int]] = {}
    _slines = _scrub_annotations(mask).split("\n")
    for _i, _ln in enumerate(_slines, start=1):
        # RR30-46: the header pattern excludes '(' — a parameter list
        # names a FUNCTION whose return type is the tag
        # (struct Config *config_new(void): the name group caught
        # 'Config' and [^;{]* ate '*config_new(void)', counting the
        # factory as a type definition on both the same-line and the
        # Allman branch — a merge adding a second factory hard-failed
        # duplicate_definition on perfectly valid C).
        # RR32-24: a multi-line annotation SPLITS the header across
        # the scrubbed newline (the keyword on one line, the name and
        # brace on the next) — try the line JOINED with its
        # continuation; the recorded line number stays the header's
        # own (the join only fires when the solo line cannot match,
        # so two adjacent complete headers are unaffected).
        _nxt = _slines[_i].lstrip() if _i < len(_slines) else ""
        _j = (_ln + " " + _nxt) if _nxt else _ln
        _m = re.match(
            r"\s*(?:typedef\s+)?(?:struct|union|enum)\s+"
            r"([A-Za-z_]\w*)\s*[^(;{]*\{", _ln) or (
            re.match(
                r"\s*(?:typedef\s+)?(?:struct|union|enum)\s+"
                r"([A-Za-z_]\w*)\s*[^(;{]*\{", _j))
        if _m is None:
            # Allman: header line with no brace, '{' on a following
            # non-blank line, nothing between
            _h = re.match(
                r"\s*(?:typedef\s+)?(?:struct|union|enum)\s+"
                r"([A-Za-z_]\w*)\s*[^(;{]*$", _ln)
            if _h is not None and _i < len(lines):
                for _nxt in lines[_i:_i + 3]:
                    _ns = _nxt.strip()
                    if not _ns:
                        continue
                    if _ns.startswith("{"):
                        _m = _h
                    break
        if _m is not None:
            counts.setdefault(_m.group(1), []).append(_i)
    if not counts:
        return None
    # RR30-47: the guard amnesty is EXCLUSIVITY-AWARE, not depth-only.
    # The old depth drop (the splitter's _drop_pp, right for ITS law)
    # dropped EVERY row inside any conditional: orthogonal guards
    # (#ifdef HAVE_SSL / #ifdef ENABLE_TRACE both defining one struct —
    # co-active under dual macros, a genuine redefinition), a merge
    # duplicating an already-guarded struct inside its own #ifdef, and
    # a depth-0 original plus a guarded copy all sailed. The stated
    # justification covers only STRUCTURAL exclusivity: same-named
    # rows drop when EVERY pair sits in different alternatives of the
    # SAME condition chain (never active together).
    sigs = _pp_condition_signatures(mask)

    def _pair_exclusive(a: int, b: int) -> bool:
        da, db = dict(sigs[a - 1]), dict(sigs[b - 1])
        return any(da[c] != db[c] for c in da.keys() & db.keys())

    out = []
    for _n, _rows in counts.items():
        _keep = [r for r in _rows
                 if not all(_pair_exclusive(r, o)
                            for o in _rows if o != r)]
        if len(_keep) >= 2:
            out.append(("struct", _n, _keep))
    return out or None


def _pp_condition_signatures(masked_text: str) -> list[list[tuple[int, int]]]:
    """RR30-47: per-line preprocessor condition signatures over the
    MASKED text — the active (chain-id, branch-token) stack. Each
    #if/#ifdef/#ifndef mints a chain with token 0; #else/#elif
    advances the token (a new alternative of the SAME chain);
    #endif retires the chain. Two rows are structurally exclusive iff
    they share a chain with DIFFERENT tokens."""
    sigs: list[list[tuple[int, int]]] = []
    stack: list[tuple[int, int]] = []
    _next = 0
    for raw in masked_text.split("\n"):
        stripped = raw.strip()
        if stripped.startswith("#"):
            d = (stripped[1:].lstrip().split(None, 1)[0]
                 if stripped[1:].lstrip() else "")
            if d in ("if", "ifdef", "ifndef"):
                sigs.append(list(stack))   # the directive line: outer
                _next += 1
                stack.append((_next, 0))
                continue
            # C23/C++23's #elifdef/#elifndef ride the else arm — the
            # balance's own law (_PP_ELSE_RE, RR21-58); without them the
            # token never advances and alternative-arm definitions read
            # as co-active.
            if d in _PP_ELSE_ARMS:
                if stack:
                    _c, _t = stack[-1]
                    stack[-1] = (_c, _t + 1)
                sigs.append(list(stack))
                continue
            if d == "endif":
                if stack:
                    stack.pop()
                sigs.append(list(stack))
                continue
        sigs.append(list(stack))
    return sigs


def _py_duplicate_definitions(source: str) -> list[tuple[str, str, list[int]]] | None:
    """Per-scope duplicate definitions in a Python module (stdlib ast).

    Returns ``(kind, name, line_numbers)`` tuples — one per name defined more
    than once within the SAME scope (module, class body, or function body).
    ``ClassDef``/``FunctionDef``/``AsyncFunctionDef`` collide on their kind;
    bare-name assignments (``X = ...``, ``X: T = ...``) collide as ``variable``
    at module and class level only — so a duplicated
    ``FEATURE_FLAGS = {...}`` is caught (the abstract parser's
    enumerate_entities misses these) while reassignment inside a function
    body (``args = parse(); args = enrich(args)``) stays legal, being
    idiomatic Python rather than a splice artifact. A function shadowed by a same-named class is NOT a collision
    (different kind) — that's a legitimate (if odd) redefinition.

    Returns ``None`` on SyntaxError/ValueError so the caller can record
    ``checked=False`` (couldn't analyze) — distinct from ``[]`` (parsed fine,
    no duplicates). The syntax check owns reporting the parse failure itself.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None

    findings: list[tuple[str, str, list[int]]] = []

    def _names_assigned(stmt: ast.stmt) -> list[str]:
        """Bare ``Name`` targets of an Assign/AnnAssign (module/class-level)."""
        targets: list[ast.expr] = []
        if isinstance(stmt, ast.Assign):
            targets = list(stmt.targets)
        elif isinstance(stmt, ast.AnnAssign) and stmt.target is not None:
            targets = [stmt.target]
        out = []
        for t in targets:
            if isinstance(t, ast.Name):
                out.append(t.id)
            # Tuple/multi-target unpacking (``a = b = 1`` or ``a, b = ...``) is
            # rare for top-level config; skip rather than over-match.
        return out

    def _scan_scope(body: list[ast.stmt],
                    is_function_scope: bool = False):
        seen: dict[tuple[str, str], list[int]] = {}
        for stmt in body:
            kind = _PY_DEF_KIND.get(type(stmt))
            name = getattr(stmt, "name", None)
            if kind and name:
                # RR21-55: each def opens its OWN scope — a class body
                # (even one nested in a function) tracks its variables
                # again; a function body does not (local reassignment
                # is idiomatic, not a splice artifact).
                inner = kind == "function"
                # RR15-43: accessor and overload decorators make
                # same-named defs LEGAL — @x.setter/@x.deleter carry the
                # getter's name by design, and @overload stubs repeat
                # the implementation's name. Only the undecorated def
                # (the getter, the implementation) is recorded.
                decs = [
                    d.attr if isinstance(d, ast.Attribute)
                    else getattr(d, "id", "")
                    for d in getattr(stmt, "decorator_list", [])
                ]
                # RR40-07: @register (functools.singledispatch) is
                # the same legal repeat class — the dispatcher and
                # every typed overload carry one name by design; and
                # a function named '_' is the throwaway convention,
                # not a duplicate.
                if name == "_" or any(
                        dec in ("setter", "deleter", "overload",
                                "register")
                        for dec in decs):
                    _scan_scope(getattr(stmt, "body", []),
                                is_function_scope=inner)
                    continue
                seen.setdefault((kind, name), []).append(stmt.lineno)
                # Recurse into the def's own body (methods, nested classes).
                _scan_scope(getattr(stmt, "body", []),
                            is_function_scope=inner)
                continue
            # Bare assignment: record as "variable" in THIS scope —
            # module and class bodies only. Function-body reassignment
            # (RR21-55: ``args = parse(); args = enrich(args)``) is
            # standard Python, not a duplicate definition.
            if not is_function_scope and \
                    isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                for nm in _names_assigned(stmt):
                    if nm == "_":
                        continue  # RR40-07: the throwaway binding
                    seen.setdefault(("variable", nm), []).append(stmt.lineno)
            # Function/class bodies are only entered via the def branches above;
            # control-flow blocks (if/for/with) introduce a new scope in Python
            # only for comprehensions, not for ``if`` bodies — but a duplicate
            # inside an ``if`` is conditional, so we don't recurse there.
        for key, rows in seen.items():
            if len(rows) > 1:
                findings.append((key[0], key[1], sorted(rows)))

    _scan_scope(tree.body)
    return findings


# Statement nodes that unconditionally terminate control flow at their scope.
_PY_TERMINATORS = (ast.Return, ast.Raise, ast.Break, ast.Continue)
# Trailing statements after a terminator that carry no executable weight —
# a Pass, a bare docstring expression, or an ellipsis — must NOT trip the check.
_PY_TRIVIAL_AFTER_TERMINATOR = (ast.Pass,)


def _py_unreachable_spans(
    source: str,
) -> list[tuple[str, str, int, int]] | None:
    """The spans core behind :func:`_py_unreachable_code`.

    Returns ``(funcname, terminator_kind, start_line, end_line)`` — 1-based
    INCLUSIVE line spans, one per non-trivial statement that follows a
    ``return``/``raise``/``break``/``continue`` at the same block level
    inside a function/method body. The end line lets a repair delete the
    WHOLE statement (multi-line calls/expressions included) instead of
    leaving dangling fragments. Module-level code is not scanned (a
    top-level ``return`` is itself a SyntaxError). Recurses into nested
    functions and the bodies of compound statements (if/for/while/with/try)
    so a terminator buried in a branch is still detected, but only flags
    SIBLINGS after the terminator, not the terminator's own nested block.

    Skips trivial trailing nodes (``pass``, docstrings, ``...``) to avoid
    false positives on idiomatic ``return`` then ``pass`` stubs. Returns
    ``None`` on SyntaxError/ValueError (couldn't analyze — distinct from
    ``[]``, which means no unreachable code was found).
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None

    findings: list[tuple[str, str, int, int]] = []

    def _check_body(body: list[ast.stmt], owner: str):
        terminated = False
        term_kind = ""
        for stmt in body:
            if terminated:
                if _is_trivial_after_terminator(stmt):
                    continue
                findings.append((
                    owner, term_kind,
                    stmt.lineno, getattr(stmt, "end_lineno", stmt.lineno),
                ))
                continue
            if isinstance(stmt, _PY_TERMINATORS):
                terminated = True
                term_kind = type(stmt).__name__.lower()
            # Descend into compound statements so nested terminators (and
            # unreachable code after them) are found, regardless of whether
            # THIS statement terminates.
            _descend(stmt, owner)

    def _descend(stmt: ast.stmt, owner: str):
        """Recurse into any nested function/compound body, keeping ``owner``."""
        # A nested def gets its own owner name (so the message is precise).
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _check_body(stmt.body, stmt.name)
            return
        # RR15-37: a compound body is a statement SEQUENCE with its own
        # sibling-after-terminator structure — it must be CHECKED
        # (_check_body), not merely descended statement-by-statement.
        # The old per-item _descend never set ``terminated`` inside a
        # branch, so unreachable code after return/raise in ANY
        # compound body was invisible. (The old "handlers" loop was
        # doubly dead: ExceptHandler is not an ast.stmt, so the
        # isinstance filter dropped every handler before this fix.)
        for attr in ("body", "orelse", "finalbody"):
            val = getattr(stmt, attr, None)
            if isinstance(val, list):
                _check_body(val, owner)
        if isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            for h in stmt.handlers:
                _check_body(h.body, owner)
        # RR15-37 review pass: Match has NO 'body' attr (subject + cases),
        # so match/case bodies were the same doubly-dead shape the except
        # handlers were — dead code after return/raise inside any case
        # was invisible (probe: [] on a case-body print-after-return).
        _match_t = getattr(ast, "Match", None)
        if _match_t is not None and isinstance(stmt, _match_t):
            for case in stmt.cases:
                _check_body(case.body, owner)

    def _is_trivial_after_terminator(stmt: ast.stmt) -> bool:
        if isinstance(stmt, _PY_TRIVIAL_AFTER_TERMINATOR):
            return True
        # A bare docstring or ``...`` expression-statement.
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant):
            return True
        return False

    # RR15-37: the module scan must enter ClassDef bodies — the old
    # top-level-only loop left every class method unanalyzed.
    def _scan_top(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                _check_body(node.body, node.name)
            elif isinstance(node, ast.ClassDef):
                _scan_top(node.body)

    _scan_top(tree.body)
    return findings


def _py_unreachable_code(source: str) -> list[tuple[str, str, int]] | None:
    """Statements unreachable due to an earlier unconditional terminator.

    Returns ``(funcname, terminator_kind, line)`` triples (the spans core's
    start lines) — the shape the unreachable_code validator consumes.
    """
    spans = _py_unreachable_spans(source)
    if spans is None:
        return None
    return [(funcname, kind, line) for funcname, kind, line, _end in spans]


def _rustc_metadata_compile(
    source: str, *, rustc_path: str = "rustc", edition: str = "2021"
) -> "tuple[bool, list[str]] | None":
    """Run the standalone ``rustc --emit=metadata`` compile; full diagnostics.

    The core behind :func:`_compile_rust`: writes the source to a temp ``.rs``
    file and asks ``rustc`` for metadata only (parse + expansion + resolution,
    no object file, no Cargo.toml), compiled ``--crate-type lib``. Returns
    ``(ok, stderr_lines)`` — the COMPLETE error text, so callers that need a
    diagnostic SET (the pre-existing-error delta) aren't limited to the first
    line. ``None`` when the compile is undecidable from a temp copy
    (include_str!/include_bytes! resolve relative to the original file's
    directory) — callers map that to "not checked", never a failure.
    ``FileNotFoundError`` propagates (callers gate on ``_resolve`` first).
    """
    # E2 (sprint-23): include_str!/include_bytes! resolve relative to the
    # ORIGINAL file's directory; this temp-copy compile cannot see them
    # (axum-0005/0033: include_str'd docs read as /tmp/../docs/... — a false
    # syntax failure from EVERY caller: unit validator, whole-file gate,
    # repair loops). Undecidable at this location.
    if re.search(  # RR39-21: whitespace between the name and `!`
                      # (`include_str !(…)`) is valid Rust tokenization
                      r"include_(?:str|bytes)\s*!\s*\(", source):
        return None
    from capybase.process_hygiene import scratch_dir
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".rs", delete=False, encoding="utf-8",
        errors="surrogateescape", dir=scratch_dir(),
    ) as tf:
        tf.write(source)
        tmp_path = tf.name
    # Emit metadata to a temp path alongside the source (rustc needs write
    # access to the output dir; a throwaway path in the same tempdir is safe).
    out_path = tmp_path + ".rmeta"
    try:
        # RR7-38 disposition: no WORKING cap — S30-240's documented
        # doctrine (see _ccs_compile_flags): heavy macro expansion
        # legitimately exceeds any fixed cap. RR40-18 (review): the
        # never-infinite ceiling RR39-09 gave the cargo seat for the
        # same doctrine — high enough that no honest compile touches
        # it, finite so a degenerate candidate (runaway macro
        # recursion) cannot park the engine forever; a hit reads as
        # undecidable (None), never a failure.
        from capybase.adapters.lsp import _CARGO_HARD_CEILING_S
        proc = subprocess.run(
            [
                rustc_path,
                "--edition",
                edition,
                "--emit=metadata",
                "--crate-type",
                "lib",
                tmp_path,
                "-o",
                out_path,
            ],
            capture_output=True,
            text=True,
            # RR40-18: stdin isolated
            stdin=subprocess.DEVNULL,
            timeout=_CARGO_HARD_CEILING_S,
            # rustc echoes a source line raw: the same law as the gcc
            # probe's — a byte that is not UTF-8 must not raise out of
            # the probe and take the compiler's answer with it
            errors="replace",
        )
        err_lines = (proc.stderr or "").strip().splitlines()
        return (proc.returncode == 0, err_lines)
    except FileNotFoundError:
        # rustc absent — caller treats this as "not checked", not a failure.
        raise
    except subprocess.TimeoutExpired:
        return None  # the ceiling: undecidable, never a failure
    finally:
        Path(tmp_path).unlink(missing_ok=True)
        Path(out_path).unlink(missing_ok=True)


def _compile_rust(
    source: str, *, rustc_path: str = "rustc", edition: str = "2021"
) -> tuple[bool, str]:
    """Syntax/parse-check Rust source via ``rustc --emit=metadata``.

    The ``py_compile`` analog for Rust (see :func:`_rustc_metadata_compile`
    for the compile's semantics). Returns ``(True, "rustc ok")`` on success or
    ``(False, first_error_line)`` on failure — the first ``error``-prefixed
    line of stderr is the actionable diagnostic the CEGIS repair loop wants,
    more useful than rustc's trailing "aborting due to N previous errors".

    Any invocation failure (missing binary, crash) maps to
    ``(False, message)``; the caller gates hard-rejection on the tool actually
    being available (``_resolve``), so a missing ``rustc`` is reported as
    "not checked" rather than a false syntax failure.
    """
    proc = _rustc_metadata_compile(
        source, rustc_path=rustc_path, edition=edition)
    if proc is None:
        return True, ("rustc temp-copy: include_str/include_bytes "
                      "undecidable from this location; not checked")
    ok, err_lines = proc
    if ok:
        return True, "rustc ok"
    if not err_lines:
        return False, "rustc failed"
    # Prefer the first real diagnostic line (starts with "error"); it names
    # the actual problem. Fall back to the last non-empty line.
    # RR21-41: rustc keeps the COORDINATES on the NEXT line
    # ('--> file:line:col') — the bare error line is lineless to
    # parse_failure_line, fault attribution fell to the file-midpoint
    # window, and the repair prompt centered on unrelated code. The
    # coordinate line rides along in parentheses.
    for idx, line in enumerate(err_lines):
        if line.startswith("error"):
            if (idx + 1 < len(err_lines)
                    and err_lines[idx + 1].strip().startswith("-->")):
                return False, f"{line} ({err_lines[idx + 1].strip()})"
            return False, line
    return False, err_lines[-1]


def _ccs_syntax_compile(
    source: str, *, cc_path: str = "gcc", std: str = "c11", suffix: str = ".c",
    timeout: float | None = None,
    include_paths: list[str] | None = None,
) -> "tuple[bool, list[str]] | None":
    """Run the standalone ``gcc``/``clang -fsyntax-only`` compile; full stderr.

    The core behind :func:`_compile_ccs` (see there for the compile's
    semantics and the include-path rationale). Returns ``(ok, stderr_lines)``
    — the COMPLETE diagnostic text, so callers that need a diagnostic SET
    (the pre-existing-error delta) aren't limited to the first line.
    ``None`` on timeout (undecidable); ``FileNotFoundError`` propagates
    (callers gate on ``_resolve`` first).
    """
    from capybase.process_hygiene import scratch_dir
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=suffix, delete=False, encoding="utf-8",
        errors="surrogateescape", dir=scratch_dir(),
    ) as tf:
        tf.write(source)
        tmp_path = tf.name
    try:
        cmd = [cc_path, "-fsyntax-only", f"-std={std}"]
        # Add include search paths so header files can resolve sibling includes
        # (e.g. #include "sqliteInt.h" defining u8, BtCursor). Each path becomes
        # a -I flag. Paths that don't exist are silently skipped by gcc, so no
        # validation needed here.
        if include_paths:
            for ip in include_paths:
                cmd.append(f"-I{ip}")
        cmd.append(tmp_path)
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,  # RR40-18
            env={**os.environ, "LC_ALL": "C"},
            # RR43-37 (RF-881): gcc echoes include paths RAW — a
            # non-UTF-8 byte in one raised UnicodeDecodeError out of
            # subprocess.run, violating the contract below ("any
            # invocation failure maps to (False, message)") that
            # RR42-29 fixed at the rust twin.
            errors="replace",
        )
        err_lines = (proc.stderr or "").strip().splitlines()
        return (proc.returncode == 0, err_lines)
    except FileNotFoundError:
        # compiler absent — caller treats this as "not checked", not a failure.
        raise
    except subprocess.TimeoutExpired:
        return None
    finally:
        Path(tmp_path).unlink(missing_ok=True)


# RR40-10: C++ spellings that never parse as C — a ``.h`` header maps
# to "c" by extension, but C++ projects (ClickHouse, DuckDB, LLVM)
# use .h freely. Trade-offs (the sniff is preprocessor-blind): a C
# header carrying C++ only under `#ifdef __cplusplus` compiles as C++,
# and the unit gate sniffs both sides' text, so a losing side's marker
# flips the winner's compile — both baseline-relative under the excuse
# doctrine (the pristine region fails identically and is excused).
_CPP_HEADER_MARKERS = re.compile(
    r"\btemplate\s*<|\bnamespace\b|\bconstexpr\b|\bstd\s*::"
    r"|\bclass\s+[A-Za-z_]\w*\s*(?:[:{;]|final\b)")


def _speaks_cpp(language: str | None, path: str, text: str) -> bool:
    """RR40-10: whether a C-family compile must run as C++ — the
    language says so, or a ``.h``/``.H`` header (classified "c" by
    extension) whose MASKED text speaks C++. Every standalone compile
    seat asks this one question; a ``.c`` file is C by contract."""
    if is_cpp(language):
        return True
    return bool(str(path).lower().endswith(".h")
                and _CPP_HEADER_MARKERS.search(
                    _mask_strings_and_comments(text or "", "c")))


def _cc_fallback_profile(
    language: str | None, path: str, text: str, config: object,
) -> tuple[str, str, str]:
    """(compiler, std, suffix) for the standalone syntax-only parse.

    RR40-10: a ``.h`` header classified "c" whose text speaks C++
    compiles as C++ — ``gcc -std=c11`` rejected ``template<...>``,
    ``namespace``, and ``std::`` on sight, failing PASSING C++
    candidates at the syntax gate (see :func:`_speaks_cpp`)."""
    cpp = _speaks_cpp(language, path, text)
    if cpp:
        return (config.cxx_path, config.cpp_std, ".cpp")
    return (config.cc_path, config.c_std, ".c")


def _compile_ccs(
    source: str, *, cc_path: str = "gcc", std: str = "c11", suffix: str = ".c",
    timeout: float | None = None,
    include_paths: list[str] | None = None,
) -> tuple[bool, str]:
    """Syntax/parse-check C/C++ source via ``gcc``/``clang`` ``-fsyntax-only``.

    The ``_compile_rust`` analog for C/C++: writes the source to a temp file and
    asks the compiler to run parsing + semantic analysis WITHOUT producing an
    object file (``-fsyntax-only`` runs the front end only, no codegen, no link).
    ``-std=`` selects the language standard. Returns ``(True, "cc ok")`` on
    success or ``(False, first_error_line)`` on failure.

    ``include_paths`` (when provided) adds ``-I`` flags so gcc can resolve
    project-internal headers (``sqliteInt.h``, ``server.h``) that define the
    types a header file under resolution references. Without these, standalone
    gcc reports "unknown type name 'u8'" for any project-internal typedef —
    a false positive that escalates correct header merges (research §5:
    anchored local context). Only adds search paths; never removes the ability
    to detect real errors.

    Unlike ``rustc`` (whose error lines start with ``error``), gcc/clang prefix
    diagnostics with ``file:line:col:``, so the first line CONTAINING
    ``" error:"`` is the actionable diagnostic the CEGIS repair loop wants.

    Compiles run UNBOUNDED (S30-240 doctrine: heavy macro/template
    expansion legitimately exceeds any fixed cap; every in-tree caller
    passes ``timeout=None``, and the rust twin runs the same doctrine).
    A caller that passes a finite ``timeout`` maps a hit to
    ``(False, "cc compile did not complete")`` — undecidable, never a
    syntax failure. Any invocation failure (missing binary, crash) maps
    to ``(False, message)``; ``FileNotFoundError`` is re-raised so the
    caller can gate hard-rejection on the tool actually being available
    (``_resolve``), keeping a missing compiler a "not checked"
    non-failure rather than a false syntax failure.

    Headers (``.h``/``.hpp``) compile standalone under ``-fsyntax-only``
    (declarations-only are valid translation units), so no ``.c`` driver wrapper
    is needed.
    """
    proc = _ccs_syntax_compile(
        source, cc_path=cc_path, std=std, suffix=suffix, timeout=timeout,
        include_paths=include_paths)
    if proc is None:
        return False, "cc compile did not complete"
    ok, err_lines = proc
    if ok:
        return True, "cc ok"
    if not err_lines:
        return False, "cc failed"
    # gcc/clang format: ``file:line:col: error: msg``. Find the first line
    # carrying a real ``error:`` (a ``warning:`` or caret line isn't it).
    # Fall back to the first non-empty line (e.g. ``gcc: error: ...`` for a
    # bad flag, which has no file prefix).
    for line in err_lines:
        if " error:" in line or line.startswith("error"):
            return False, line
    return False, err_lines[0]


# ---------------------------------------------------------------------------
# ccache: transparent compiler cache for C/C++ builds
# ---------------------------------------------------------------------------

_ccache_available: bool | None = None


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Session build state (sprint-19 P3 / D1). RR43-15 (RF-893): the
# conditional-retry classifier (_classify_build_failure_kind and its
# _RECOVERABLE_BUILD_KINDS table) was removed with S30-240's state
# machine and had ZERO production callers — the vestigial seat and its
# docstring (promising "ONE retry at double the cap") are deleted; the
# tracker below is the live machinery.
# ---------------------------------------------------------------------------


class _InFlightBuild:
    """One shared build outcome for the S28-168 single-flight registry."""

    __slots__ = ("event", "ok", "output", "timed_out", "published", "owner")

    def __init__(self, owner_thread: int) -> None:
        import threading as _th
        self.event = _th.Event()
        self.ok = False
        self.output = ""
        self.timed_out = False
        self.published = False
        self.owner = owner_thread


class BuildStateTracker:
    """Session-scoped build economics.

    S30-240: the build-timeout state machine is REMOVED — no
    project-independent cap can know whether a tree needs seconds or
    tens of minutes, and a timed-out near-oracle resolution read as
    GATE_UNAVAILABLE (trial-3: duckdb-0039 at sim 0.99, redis-0003 at
    sim 1.00, both with correct resolutions the sandbox could not
    confirm). Builds run UNBOUNDED; the first build of a tree warms
    the shared ccache and later builds are incremental. Probes are
    journaled through the attached event sink (``build_probe``).

    S28-168 single-flight: the harvest census showed the slow duckdb
    PASSes spend 87-98% of their wall in builds, and the dominant shape
    is a CONCURRENT double build at acceptance — two identical
    ``cmake --build`` invocations starting within ~100ms (each capped,
    each doomed on a cold tree). The registry lets the second caller of
    an identical build (same command, same target content) adopt the
    first caller's outcome instead of racing it. Sharing is one-shot
    and keyed on command+content: correctness is unchanged because the
    adopted outcome is what the caller's own build would have produced
    on the same inputs; any anomaly (owner vanished, wait expired) fails
    open to today's behavior.
    """

    def __init__(self, event_sink=None, single_flight: bool = True) -> None:
        import threading as _th
        self._event_sink = event_sink
        self.single_flight = single_flight
        self._inflight: dict[str, _InFlightBuild] = {}
        self._inflight_lock = _th.Lock()
        # TRIAL-R85 (duckdb-0483): the FLAP LEDGER — the last verdict
        # per (cmd, content) key, for contradiction detection. Advisory
        # telemetry + a failure-message stamp; never a verdict.
        self._flap_ledger: dict[str, bool] = {}

    # -- S28-168 single-flight registry ---------------------------------

    def build_key(self, cmd: str, content: str | None) -> str | None:
        """Share key: build command + hash of the target content (the
        tree state a validation build observes is dominated by the file
        text under validation). None when sharing is off.

        Both parts hash through ``carrier_key``. A file decoded with
        surrogateescape carries each raw non-UTF-8 byte as a lone
        surrogate, and the ``replace`` encode mapped every one of them
        to U+FFFD: two candidates differing in one such byte then
        shared a key, and the second adopted the build outcome of bytes
        it never contained. Carrier keys are the same bytes for clean
        text, so the key of an ordinary build does not move."""
        if not self.single_flight or not cmd:
            return None
        import hashlib as _hl
        return _hl.sha1(
            carrier_key(cmd) + b"\x00" + carrier_key(content or "")
        ).hexdigest()[:16]

    def flap_key(self, cmd: str, content: "str | None") -> "str | None":
        """TRIAL-R85: the flap ledger's key — cmd + content hash,
        UNCONDITIONAL (single_flight off must not silence flap
        detection the way build_key's None return would). Same injective
        encoding as build_key: two contents folded onto one key would
        read as a verdict flip of one content."""
        if not cmd:
            return None
        import hashlib as _hl
        return _hl.sha1(
            carrier_key(cmd) + b"\x00" + carrier_key(content or "")
        ).hexdigest()[:16]

    def note_build_outcome(self, key: "str | None", ok: bool) -> bool:
        """TRIAL-R85 (duckdb-0483): record a verdict in the flap ledger.

        Returns True when THIS outcome CONTRADICTS the previous one for
        the same key: the same command over the same content flipping
        verdicts is an environment flap (the live evidence: fail/pass
        pairs on identical enum_util.cpp content within the same
        second — 23:15:42, 23:15:48→49, 23:17:06→08), never a content
        signal. Benign race: a concurrent overwrite at worst leaves a
        flap undetected (the ledger is advisory, never a verdict)."""
        if key is None:
            return False
        prev = self._flap_ledger.get(key)
        self._flap_ledger[key] = bool(ok)
        return prev is not None and prev != bool(ok)

    def build_acquire(self, key: str | None, wait_s: float):
        """Claim the right to run a build for ``key``.

        (True, None) — you own it: run the build and call
        ``build_publish`` on EVERY exit path. (False, (ok, output,
        timed_out)) — an identical build was in flight from another
        thread and finished while you waited: adopt its outcome.
        Same-thread reentry never shares (a waiter that is also the
        runner would deadlock); any anomaly fails open to ownership.
        """
        if key is None:
            return True, None
        import threading as _th
        me = _th.get_ident()
        entry: _InFlightBuild | None
        with self._inflight_lock:
            entry = self._inflight.get(key)
            if entry is None:
                self._inflight[key] = _InFlightBuild(me)
                return True, None
            if entry.owner == me:
                return True, None
        if not entry.event.wait(wait_s):
            return True, None
        with self._inflight_lock:
            if not entry.published:
                return True, None
        return False, (entry.ok, entry.output, entry.timed_out)

    def build_publish(self, key: str | None, ok: bool, output: str,
                      timed_out: bool = False) -> None:
        """Publish this thread's build outcome to any waiter and release
        the key (one-shot sharing — the next acquire runs its own
        build; sequential repeats are the memo's business, not the
        registry's). No-op when this thread does not own the key."""
        if key is None:
            return
        import threading as _th
        me = _th.get_ident()
        with self._inflight_lock:
            entry = self._inflight.pop(key, None)
            if entry is None or entry.owner != me:
                return
            entry.ok = ok
            entry.output = output or ""
            entry.timed_out = timed_out
            entry.published = True
            entry.event.set()

    def emit(self, event: str, payload: dict) -> None:
        if self._event_sink is None:
            return
        try:
            self._event_sink(event, payload)
        except Exception:  # noqa: BLE001 — journaling must never break builds
            pass

    def record_probe(self, cmd: str, duration_s: float, outcome: str,
                     **extra) -> None:
        # None-valued extras (e.g. no stderr captured on a passing probe)
        # are dropped so the payload stays clean.
        extra = {k: v for k, v in extra.items() if v is not None}
        self.emit("build_probe", {
            "cmd": (cmd or "")[:200],
            "duration_s": round(duration_s, 1),
            "outcome": outcome,
            **extra,
        })



def _ccache_enabled() -> bool:
    """True when ccache is installed and should be used.

    Cached after first check. ccache speeds up repeated builds by serving
    unchanged translation units from cache — critical for the CEGIS repair
    loop where verify_file recompiles the same tree with a one-line change.
    """
    global _ccache_available
    if _ccache_available is None:
        _ccache_available = shutil.which("ccache") is not None
    return _ccache_available


def _ccache_env(shim_dir: Path | None = None) -> dict[str, str]:
    """Build an environment dict with ccache wired in, or the base env if absent.

    A PATH shim (gcc/g++ -> ``ccache <absolute-compiler>``) routes both
    $(CC)-style and hardcoded compiler calls through the cache. The shim
    MUST reference the compiler by absolute path: ccache resolves a bare
    name through PATH, finds its own shim, marks the call uncacheable,
    then "falls back" to executing that shim — re-entering ccache in an
    infinite loop (observed live: 995/995 uncacheable calls and compile
    trees spinning for hours inside deleted worktrees). CC/CXX are
    deliberately NOT set to ``ccache gcc``/``ccache g++``: the double
    wrap re-triggers the same loop, and the PATH shim alone already
    covers every invocation style.

    Cross-worktree hits: the eval re-materializes a fresh
    ``/var/tmp/capy-rw-*`` worktree per case and per majority repeat,
    and ccache's default hash includes the compilation directory — so
    identical content in two worktrees would MISS (verified live).
    ``CCACHE_NOHASHDIR`` removes the directory from the hash (verified:
    cross-worktree hit) and ``CCACHE_BASEDIR`` rewrites the few absolute
    paths that do appear. Temp files go to disk, not the 6G
    ``/run/user/<uid>`` tmpfs a dozen parallel big-TU preprocessings can
    exhaust. All via setdefault — an explicit env always wins.
    """
    env = os.environ.copy()
    if not _ccache_enabled():
        return env
    env.setdefault("CCACHE_DIR", "/var/tmp/capybase-ccache")
    env.setdefault("CCACHE_NOHASHDIR", "1")
    env.setdefault("CCACHE_BASEDIR", "/var/tmp")
    env.setdefault("CCACHE_TEMPDIR", "/var/tmp/capybase-ccache-tmp")
    env.setdefault("CCACHE_MAXSIZE", "20G")
    try:
        Path(env["CCACHE_TEMPDIR"]).mkdir(parents=True, exist_ok=True)
    except OSError:
        pass  # fall back to ccache's default temp dir
    if shim_dir is None:
        shim_dir = Path("/var/tmp/capybase-ccache-shim")
    # Resolve the real compilers with the shim dir stripped from PATH so a
    # stale self-referential shim can't resolve to itself.
    _clean_path = env.get("PATH", "")
    _shim_prefix = f"{shim_dir}:"
    if _clean_path.startswith(_shim_prefix):
        _clean_path = _clean_path[len(_shim_prefix):]
    try:
        shim_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return env  # unwritable shim dir -> plain uncached compilers
    for _tool in ("gcc", "g++"):
        _real = shutil.which(_tool, path=_clean_path)
        if _real is None:
            continue
        _shim = shim_dir / _tool
        _content = f'#!/bin/sh\nexec ccache "{_real}" "$@"\n'
        try:
            _current = _shim.read_text()
        except OSError:
            _current = None  # missing (or unreadable) -> create fresh
        if _current != _content:
            try:
                _shim.write_text(_content)
                _shim.chmod(0o755)
            except OSError:
                continue
    if str(shim_dir) not in env.get("PATH", ""):
        env["PATH"] = f"{shim_dir}:{env.get('PATH', '')}"
    return env


def capped_communicate(proc, cmd, timeout, deadline):
    """R34-F1/F1b (R35-shared): byte-level, capture-capped, deadline-
    correct read of BOTH pipes (the law text lives at the reader).

    ONE reader: the implementation moved beside the bounded runner it
    serves (process_hygiene.capped_communicate — the 12-07 refactor
    put the runner there); this module name stays for its importers
    (the test runner's seats) and for _run_shell_tree, which reads
    through it unchanged."""
    from capybase.process_hygiene import capped_communicate as _capped
    return _capped(proc, cmd, timeout, deadline)


#: R34-F1: per-stream capture ceiling for _run_shell_tree (bytes) —
#: ONE definition, beside the capped reader (process_hygiene); the
#: module name stays for the cap tests' imports.
from capybase.process_hygiene import _CAPTURE_CAP_BYTES  # noqa: E402


def _run_shell_tree(
    cmd: str,
    cwd: str,
    timeout: float,
    env: dict[str, str] | None = None,
    lift_as_limit: bool = False,
) -> subprocess.CompletedProcess:
    """Run a shell build command, reaping the WHOLE process tree on timeout.

    ``subprocess.run(shell=True, timeout=...)`` kills only the direct child
    (the shell); make/libtool/ccache descendants survive, get reparented to
    the session reaper, and keep compiling in worktrees the harness later
    deletes — observed as multi-hour spinning orphan trees pinning the box
    at load ~90. Running the child in its own session and SIGKILLing the
    process group on timeout reaps every descendant at once. On timeout,
    raises ``subprocess.TimeoutExpired`` with the partial output attached,
    preserving ``subprocess.run``'s contract for existing callers.

    ``lift_as_limit``: the child raises RLIMIT_AS's soft limit to its hard
    limit before it runs — a registered suite under a case child's session
    ceiling, which carries the suite's own ceiling (none, by default) as its
    hard limit. Where the two limits are equal (no ceiling, a single-case
    run) it changes nothing.

    A command that finishes on its own is reaped the same way once it has
    been waited for. It can leave children in the group: a suite's runner
    stops the shell it started a hung test with, not the test. Nothing
    timed out there, so nothing reaped them, and they outlived the
    worktree they ran from (php-history-0084, 2026-12-16: six processes of
    one hung test, two and a half hours old, holding the trial's scope
    open). The exit code and the output are the command's own and are read
    before the group goes.
    """
    import os as _rst_os
    import signal
    import selectors
    import time as _rst_time
    # RR39-09 carry (the review pass): the candidate-build shell tree
    # executes the CANDIDATE's own configure/Makefile — a build script
    # reading stdin parked the unbounded build on the terminal
    # forever (the exact mechanism the round walled at the four LSP
    # runners, one module over). Every subprocess this module spawns
    # reads from nowhere.
    preexec = None
    if lift_as_limit:
        import resource as _rst_res
        _get, _set, _RLIMIT_AS = (_rst_res.getrlimit, _rst_res.setrlimit,
                                  _rst_res.RLIMIT_AS)

        def preexec():  # between fork and exec: what is bound above, nothing else
            soft, hard = _get(_RLIMIT_AS)
            if soft != hard:
                _set(_RLIMIT_AS, (hard, hard))

    proc = subprocess.Popen(
        cmd, shell=True, cwd=cwd, env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False,
        start_new_session=True, preexec_fn=preexec,
    )

    try:
        _deadline = None if timeout is None else (
            _rst_time.monotonic() + timeout)
        out, err = capped_communicate(proc, cmd, timeout,
                                      _deadline)
        proc.wait()
        try:
            # pid == pgid (own session); the group is empty when the command
            # left nothing, and that is the common case
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        return subprocess.CompletedProcess(
            cmd, proc.returncode, stdout=out, stderr=err)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(proc.pid, signal.SIGKILL)  # pid == pgid (own session)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        # RR28-21: the pre-kill HEAD (attached at the raise) and the
        # post-kill drain are the same pipes in temporal order —
        # append, never replace; and a drain that itself times out
        # keeps the head (the old code nulled both).
        _head_out, _head_err = exc.stdout, exc.stderr
        try:
            _d_out, _d_err = capped_communicate(
                proc, cmd, timeout, _rst_time.monotonic() + 10)
            exc.stdout = ((_head_out or "") + (_d_out or "")) or None
            exc.stderr = ((_head_err or "") + (_d_err or "")) or None
        except subprocess.TimeoutExpired:
            if _head_out is None and _head_err is None:
                exc.stdout = exc.stderr = None
        raise


# ccache can fail on some repos (incompatible flags, corrupted cache, version
# mismatch). When it does, the error is distinct from normal compile errors.
_CCACHE_FAILURE_PATTERNS = (
    "ccache: error:",
    "ccache: internal error",
    "FAILED: ccache",
)


def _is_ccache_failure(stderr: str) -> bool:
    """True when the build failure is caused by ccache itself, not the code."""
    return any(p in stderr for p in _CCACHE_FAILURE_PATTERNS)


#: The C build tables' header suffixes — the compile-command readers and
#: the build-narrowing set share the members, so a suffix one table
#: compiles as a header the other never narrows as a source (`.inl` and
#: `.tcc` were headers to the first and sources to the second). A per-file
#: build template compiles one source's translation unit; a header is not
#: compiled to an object, so the gate never narrows a header to the
#: template — it needs the full build command or a compile database entry.
_CC_HEADER_SUFFIXES = frozenset({".h", ".hh", ".hpp", ".hxx", ".inl", ".tcc"})


def _is_compile_table_header(path: str) -> bool:
    """Whether ``path`` carries one of the compile tables' header
    suffixes — a file no build compiles to an object of its own. The
    suffix folds before the test, as the catalog's keys do: ``Foo.HPP``
    is a header to the language map and to the build-narrowing here."""
    return Path(path).suffix.lower() in _CC_HEADER_SUFFIXES

# Compile_commands.json cache: parsed once per repo, keyed by repo_root path.
# Values map lookup key (relative path, plus basename when UNAMBIGUOUS
# across the database — RR21-60) -> (command, directory).
_COMPILE_COMMANDS_CACHE: dict[str, dict[str, tuple[str, str]]] = {}


def _compile_db_candidates(root: Path) -> list[Path]:
    """Where a tree keeps its compile database, in the order it is read:
    the repo root and the common build-dir layouts (cmake single-config
    at ``build/``, multi-config at ``build/<config>/``). One spelling for
    both loaders — the direct route and the unity map — so a database the
    one answers from is a database the other sees."""
    candidates = [
        root / "compile_commands.json",
        root / "build" / "compile_commands.json",
    ]
    if (root / "build").is_dir():
        candidates.extend(
            sorted((root / "build").glob("*/compile_commands.json")))
    return candidates


def _load_compile_commands(repo_root: str) -> dict[str, tuple[str, str]] | None:
    """Load and cache compile_commands.json from the repo root or build dirs.

    Returns a dict mapping file path → ``(command, directory)`` — the
    ``command``/``arguments`` field plus the entry's ``directory`` (the cwd
    the command was generated to run from, typically the build dir; cmake
    emits relative ``-I`` flags that only resolve from there). Returns None
    when no compile_commands.json is found or parsing fails.
    """
    if repo_root in _COMPILE_COMMANDS_CACHE:
        return _COMPILE_COMMANDS_CACHE[repo_root] or None
    import json as _json_cc
    root = Path(repo_root)
    candidates = _compile_db_candidates(root)
    for cc_path in candidates:
        if not cc_path.exists():
            continue
        try:
            import shlex as _shlex_cc
            entries = _json_cc.loads(cc_path.read_text(encoding="utf-8"))
            mapping: dict[str, tuple[str, str]] = {}
            # RR21-60: basename fuzzy entries only when UNAMBIGUOUS —
            # two TUs sharing a basename (duckdb's two matcher.cpp)
            # used to last-writer-win, compiling one TU under the
            # OTHER's flags and directory (cross-TU contamination); an
            # ambiguous basename now simply has no fuzzy entry and the
            # consumer's miss falls to the build gate (the honest
            # unavailable, never the wrong TU).
            basename_rel: dict[str, str] = {}
            ambiguous: set[str] = set()
            for entry in entries:
                f = entry.get("file", "")
                cmd = entry.get("command") or entry.get("arguments")
                if isinstance(cmd, list):
                    # RR21-60: join with shell quoting — the bare
                    # " ".join flattened tokens carrying internal
                    # whitespace (-DVERSION="1.0 beta"), which
                    # _cc_run_adapted's shlex.split then tore apart
                    # into a stray-input false failure.
                    cmd = " ".join(
                        _shlex_cc.quote(str(c)) for c in cmd)
                directory = entry.get("directory", "") or str(repo_root)
                if f and cmd:
                    # Normalize to relative path for lookup
                    try:
                        rel = str(Path(f).relative_to(repo_root)) if Path(f).is_absolute() else f
                    except ValueError:
                        rel = f  # file outside repo_root (worktree mismatch)
                    mapping[rel] = (cmd, directory)
                    bn = Path(f).name
                    if bn in basename_rel:
                        if basename_rel[bn] != rel:
                            ambiguous.add(bn)
                    else:
                        basename_rel[bn] = rel
            for bn, rel in basename_rel.items():
                if bn not in ambiguous and bn not in mapping:
                    mapping[bn] = mapping[rel]
            _COMPILE_COMMANDS_CACHE[repo_root] = mapping
            return mapping if mapping else None
        except Exception:  # noqa: BLE001
            continue
    _COMPILE_COMMANDS_CACHE[repo_root] = {}
    return None


def _cc_include_resolution_failure(stderr: str) -> bool:
    """True when a compile-commands compile died on #include resolution.

    ``fatal error: foo.h: No such file or directory`` means the adapted
    flags didn't resolve includes (wrong cwd/relative -I) — the check
    mis-ran, not the code failed. Callers treat this as
    "check unavailable" (fall through to the build branch) — EXCEPT
    the merge-introduced subset (RR39-04): a header whose name the
    candidate's own diff added cannot be a mis-adaptation artifact,
    and that shape IS a syntax verdict; otherwise a mis-adapted
    database becomes a new
    poisoned-failure source.
    """
    return "fatal error:" in (stderr or "") and (
        "No such file or directory" in (stderr or "")
    )


def _cc_run_adapted(
    cmd: str, directory: str, source_text: str, suffix: str,
    repo_root: str, *, timeout: int | None = None,
    tmp_dir: str | None = None,
):
    """Run a compile_commands entry's command against REPLACEMENT source
    text: the entry's source argument becomes a tmp file holding
    ``source_text``, ``-o`` products are dropped, ``-fsyntax-only`` is
    appended, relative include flags are absolutized against the entry's
    ``directory``, and the run uses that directory as cwd.

    ``tmp_dir`` places the replacement file in a SIBLING directory of the
    original source (the unity route: a substituted TU's OTHER relative
    ``#include "../../../../src/..."`` lines only resolve from the TU's own
    directory — a /tmp placement kills them as include-resolution failures).

    Returns ``(returncode, stderr, tmp_path)`` or None when the command
    could not be adapted. The tmp file is removed on exit (the path is
    returned so callers can attribute diagnostics to OUR replacement file
    — errors from OTHER paths are not the candidate's). Shared by the
    whole-file fast path (``_try_compile_commands``) and the per-unit
    real-semantics stage (S30-174) so the two never drift on flag
    adaptation.
    """
    import shlex as _shlex_cc
    import subprocess as _sp_cc
    import tempfile as _tf_cc
    try:
        parts = _shlex_cc.split(cmd)
        if not parts:
            return None
        with _tf_cc.NamedTemporaryFile(
                suffix=suffix, delete=False, mode="w",
                dir=tmp_dir) as tmp:
            tmp.write(source_text)
            tmp_path = tmp.name
        try:
            # Build new command: compiler + flags (minus old source) + -fsyntax-only + tmp
            old_source = None
            for p in parts[1:]:
                if p.endswith((".c", ".cpp", ".cc", ".cxx", ".C", ".mm")):
                    old_source = p
                    break
            flags = [p for p in parts[1:] if p != old_source]
            # Replace -o output.o with nothing (syntax-only doesn't produce
            # output). S30-174 fix: the -o ARGUMENT is dropped outright —
            # the pair-handling below used to absolutize-and-KEEP it (the
            # -I <rel> branch's shape), re-adding the .o as a bare input;
            # with -fsyntax-only that dies as "linker input file not found"
            # (duckdb's relative -o pairs) and false-fails clean candidates.
            clean_flags = []
            drop_next = False
            skip_next = False
            abs_dir = Path(directory).resolve()
            for f in flags:
                if drop_next:
                    drop_next = False
                    continue
                if skip_next:
                    skip_next = False
                    # -I <rel> / -isystem <rel> (separate-argument form):
                    # absolutize against the entry directory.
                    clean_flags.append(_cc_abs_path(f, abs_dir))
                    continue
                if f == "-o":
                    drop_next = True
                    continue
                if f.startswith("-o"):
                    continue
                if f == "-I" or f == "-isystem":
                    clean_flags.append(f)
                    skip_next = True
                    continue
                if f.startswith("-I") and len(f) > 2 and not os.path.isabs(f[2:]):
                    clean_flags.append("-I" + str(_cc_abs_path(f[2:], abs_dir)))
                    continue
                if f.startswith("-isystem") and len(f) > 8 and not os.path.isabs(f[8:]):
                    clean_flags.append("-isystem" + str(_cc_abs_path(f[8:], abs_dir)))
                    continue
                clean_flags.append(f)
            new_cmd = [parts[0]] + clean_flags + ["-fsyntax-only", tmp_path]
            proc = _sp_cc.run(
                new_cmd, capture_output=True, text=True, timeout=timeout,
                cwd=directory if Path(directory).is_dir() else str(repo_root),
            )
            return proc.returncode, (proc.stderr or ""), tmp_path
        finally:
            Path(tmp_path).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        return None


def _try_compile_commands(
    repo_root: str, path: str, source_text: str, language: str | None,
    *, original_text: str | None = None,
) -> tuple[bool, str] | None:
    """Try to compile a single file using the compile_commands.json entry.

    Returns ``(True/False, message)`` if the compile ran, or ``None`` if no
    compile_commands.json entry was found — or the adapted command couldn't
    resolve its includes (check-unavailable — unless the candidate's
    own diff introduced the header: RR39-04 treats that as a verdict).

    Replaces the source path in the compile command with a temp file
    containing ``source_text``, runs with ``-fsyntax-only`` (skip linking).
    The original flags (``-I``, ``-D``, ``-std``) are preserved; the command
    runs with the ENTRY's ``directory`` as cwd (cmake's per-entry base —
    relative ``-I`` flags only resolve from there), and relative include
    paths are additionally absolutized against it so cwd variance can't
    break includes.
    """
    entry = _compile_db_entry(repo_root, path)
    if entry is None:
        # TRIAL-R43 IC6a: a source with no entry of its own may still be
        # COMPILED — inside a generated unity TU (duckdb-0127's
        # autocomplete_core.cpp: no entry, judged only by the full build's
        # sibling excusal — broken C++ shipped). Borrow the TU's flags and
        # compile the file ALONE: its own errors, no TU noise (the
        # per-unit twin _real_semantics_check keeps its substitute-in-TU
        # route and its attribution). The tmp file sits BESIDE the real
        # source so its own quoted includes resolve.
        unity = _unity_compile_command(repo_root, path)
        if unity is None:
            return None
        cmd, directory = unity
        _unity_tmp_dir = str((Path(repo_root) / path).parent)
        try:
            _unity_tmp_dir = str(
                (Path(repo_root) / path).resolve().parent)
        except OSError:
            pass
    else:
        cmd, directory = entry
        _unity_tmp_dir = None
    # the temp suffix picks the gcc driver's language (RR40-10) — an
    # entry's own `-x <lang>` flag still overrides it (rare: headers
    # seldom carry their own compile_commands entries)
    suffix = ".cpp" if _speaks_cpp(language, path, source_text) else ".c"
    ran = _cc_run_adapted(cmd, directory, source_text, suffix, repo_root,
                          tmp_dir=_unity_tmp_dir)
    if ran is None:
        return None
    rc, stderr, _tmp_path = ran
    if rc == 0:
        return True, "compile_commands.json: syntax OK"
    err = stderr.strip()
    if _cc_include_resolution_failure(err):
        # RR39-04: the None hole is a verdict LAUNDERING seat when the
        # missing include is the MERGE'S OWN. A None ("check mis-ran")
        # used to unfence a standalone compile, whose out-of-context
        # tolerance list excused the identical "fatal error: ...: No such
        # file" class wholesale — and with no build command configured the
        # candidate-introduced broken include shipped
        # passed: True / syntax_passed: True while the pre-merge text
        # carried the header the flags resolve fine. The include's
        # NAME is the evidence: present in the pre-merge text (either
        # side's body carries the include line) = the adapted flags
        # genuinely cannot resolve it (a real mis-run: None, today's
        # behavior); ABSENT from the pre-merge text = the merge
        # introduced the include line itself (a typo'd or renamed
        # header) — a REAL verdict, never a mis-run. TRIAL-R43 IC3: and
        # only when the fatal error SITS IN the merged buffer — a missing
        # header inside another file's include chain (protobuf-0020:
        # stubs/logging.h:34 -> absl/status/status.h, the submodule
        # absent) names nothing the merge wrote, and the old
        # location-blind read failed the HUMAN's own file on it.
        _m = re.search(
            r"^(\S+?):\d+:\d+:\s*fatal error:\s*(\S+?):\s*No such file",
            err, re.M)
        _in_buffer = bool(_m) and os.path.realpath(
            os.path.join(directory or "", _m.group(1))
        ) == os.path.realpath(_tmp_path)
        if (_in_buffer and original_text is not None
                and _m.group(2) not in original_text):
            return False, (
                _first_error_line(err)
                or err.split("\n")[0] or "missing include")
        # The adapted flags couldn't resolve includes — the check
        # mis-ran. Fall through to the build branch rather than
        # reporting a false syntax failure.
        return None
    # RR-N-02: the FIRST ERROR LINE, not stderr's line 0 — gcc/clang
    # open with "In file included from ..." / "In member function ..."
    # context and the actual diagnostic rides later; the repair rungs
    # and prompts key on the error itself.
    return False, (
        _first_error_line(err)
        or (err.split("\n")[0] if err
            else "compile_commands.json: failed"))


def _compile_db_entry(repo_root: str, path: str) -> tuple[str, str] | None:
    """The compile database's own ``(command, directory)`` for ``path``:
    the exact-path entry, else the basename when it is unambiguous across
    the database. ``None`` when no entry answers."""
    cc = _load_compile_commands(repo_root)
    if not cc:
        return None
    return cc.get(path) or cc.get(Path(path).name)


def _unity_compile_command(repo_root: str, path: str) -> tuple[str, str] | None:
    """The ``(command, directory)`` of the generated unity TU that compiles
    ``path`` — for a source with no entry of its own. ``None`` when none."""
    unity = _load_unity_map(repo_root).get(path)
    return None if unity is None else (unity[0], unity[1])


def _compile_command_for(repo_root: str, path: str) -> tuple[str, str] | None:
    """The compile database's command for ``path``, or ``None``.

    The database's entry, else the unity TU's command. One lookup for the
    whole-file gate and the rebase preflight's compile-command check, so
    the two cannot disagree on which files a database covers.
    """
    return (_compile_db_entry(repo_root, path)
            or _unity_compile_command(repo_root, path))


def _stray_from_message(message: str) -> "tuple[int, str] | None":
    """The compiler line a ``stray '…' in program`` diagnostic names and
    the token it calls stray, or None when the message is not that
    diagnostic or names no line. The one parse for the deterministic
    repair rung and the header-cap ladder's helper: the quote
    normalization, the token and the line were spelled in both, and the
    line half drifted once."""
    norm = (message or "").replace("\u2018", "'").replace("\u2019", "'")
    _m = re.search(r"stray '(.+?)' in program", norm)
    if not _m:
        return None
    line_no = _parse_cc_error_line(norm)
    if not line_no:
        return None
    return line_no, _m.group(1)



def _remove_stray_cell(line: str, raw: str) -> "str | None":
    """``line`` without the first thing a compiler's ``stray '…'`` token
    names, or None when the token names nothing the line carries.

    The token is a character, or an octal escape for a byte the compiler
    does not print. A character names itself. An ASCII byte is its
    character's own code point. Above 177 the buffer — read through
    surrogateescape — holds another thing: the multi-byte character the
    byte belongs to (a non-breaking space is C2 A0; gcc in C mode names
    it by that byte, older builds by each of its bytes), or a lone
    byte's surrogate cell.
    The byte is found by the cell it stands in, and the whole character
    goes when it is a multi-byte one — that is the thing the compiler
    read as stray. The first one on the line is the one that goes: the
    column the diagnostic prints is not read, its unit being the
    compiler's to choose. One rule for the deterministic repair rung and
    the header-cap ladder's helper."""
    _octal = re.fullmatch(r"\\([0-7]{3})", raw)
    if _octal is None:
        pos = line.find(raw) if len(raw) == 1 else -1
    else:
        value = int(_octal.group(1), 8)
        if value > 0xFF:                      # three octal digits reach 511
            return None
        if value < 0x80:
            pos = line.find(chr(value))
        else:
            pos = next((i for i, ch in enumerate(line)
                        if _carries_byte(ch, value)), -1)
    if pos < 0:
        return None
    return line[:pos] + line[pos + 1:]


def _carries_byte(ch: str, byte: int) -> bool:
    """Whether ``ch`` — a character, or a lone byte's surrogate cell — is
    a place ``byte`` stands in a buffer read through surrogateescape."""
    code = ord(ch)
    if 0xDC80 <= code <= 0xDCFF:
        return code - 0xDC00 == byte
    if 0xD800 <= code <= 0xDFFF:
        return False
    return byte in ch.encode("utf-8")


def _template_build_command(template: str, path: str) -> "str | None":
    """The per-file build command ``template`` gives ``path``, or None
    when no template stands for the file: none is configured, the file
    is a header (the gate never narrows a header to a target — a header
    is not compiled to an object), or the template does not format with
    the file's stem. One derivation for the whole-file gate's narrowing,
    the rebase preflight's coverage check and the run's per-file build:
    a rule spelled at one seat could pass a run another refuses."""
    if not template or _is_compile_table_header(path):
        return None
    try:
        return template.format(stem=Path(path).stem)
    # an attribute-access field (``{stem.o}`` for ``{stem}.o``) raises
    # AttributeError, as a placeholder the gate never supplies raises
    # KeyError: a typo is a template that does not format, not a crash
    except (KeyError, IndexError, ValueError, AttributeError):
        return None


def _cc_abs_path(p: str, base: Path) -> str:
    """Resolve ``p`` against ``base`` unless already absolute or a flag."""
    if os.path.isabs(p) or p.startswith("-"):
        return p
    return str((base / p).resolve())


_UNITY_MAP_CACHE: dict[str, dict[str, tuple[str, str, str, str]]] = {}
_CC_REAL_CACHE: dict[tuple[str, str, str], tuple[bool, str, int | None]] = {}


def _load_unity_map(repo_root: str) -> dict[str, tuple[str, str, str, str]]:
    """Map source files that have NO compile_commands entry of their own to
    the generated UNITY TU that includes them (S30-174).

    Unity builds (duckdb's ``ub_duckdb_*.cpp``) compile many sources inside
    one TU; the source never appears as a compile_commands ``file``. For
    each generated TU under the build dir, read it and index every
    ``#include "...<source>"`` line by its repo-relative resolved target:
    ``rel_source -> (command, directory, include_line, tu_abs_path)``. A
    source claimed by two different TUs is dropped (ambiguous — never
    guess). Lookup is by EXACT path (basename fuzziness collides across
    dirs — duckdb has two matcher.cpp).

    Cached per repo_root. Empty dict when nothing mapped (no compile db,
    no unity TUs, or read errors — all fall back to the legacy defer).
    """
    if repo_root in _UNITY_MAP_CACHE:
        return _UNITY_MAP_CACHE[repo_root]
    mapping: dict[str, tuple[str, str, str, str]] = {}
    ambiguous: set[str] = set()
    try:
        import json as _json_unity
        root = Path(repo_root).resolve()
        cc_path = next((cand for cand in _compile_db_candidates(root)
                        if cand.exists()), None)
        if cc_path is None:
            _UNITY_MAP_CACHE[repo_root] = {}
            return {}
        entries = _json_unity.loads(cc_path.read_text(encoding="utf-8"))
        for entry in entries:
            f = entry.get("file", "") or ""
            cmd = entry.get("command") or entry.get("arguments")
            if isinstance(cmd, list):
                # RR21-60's law (review pass): the unity route feeds
                # the same _cc_run_adapted shlex.split — join quoted.
                import shlex as _shlex_unity
                cmd = " ".join(
                    _shlex_unity.quote(str(c)) for c in cmd)
            if not f or not cmd:
                continue
            # Only generated TUs under the build dir unity-include sources.
            f_path = Path(f)
            f_abs = f_path if f_path.is_absolute() else (root / f_path)
            try:
                f_abs = f_abs.resolve()
                rel_tu = str(f_abs.relative_to(root))
            except (ValueError, OSError):
                continue
            if not rel_tu.startswith("build/"):
                continue
            if f_abs.suffix not in (".cpp", ".cxx", ".cc", ".C"):
                continue
            try:
                tu_text = f_abs.read_text(
                    encoding="utf-8", errors="replace")
            except OSError:
                continue
            directory = entry.get("directory", "") or str(repo_root)
            for line in tu_text.split("\n"):
                stripped = line.strip()
                if not (stripped.startswith("#include") and '"' in stripped):
                    continue
                target = stripped.split('"')[1]
                if not target.endswith((".c", ".cpp", ".cc", ".cxx", ".C")):
                    continue  # unity includes SOURCES, not headers
                inc_abs = Path(target) if os.path.isabs(target) else (
                    f_abs.parent / target)
                try:
                    rel_src = str(
                        inc_abs.resolve().relative_to(root))
                except (ValueError, OSError):
                    continue
                # TRIAL-R43 IC6a: duckdb's ub TUs include sources by BARE
                # name ("autocomplete_core.cpp"), which resolves beside
                # the GENERATED TU — a nonexistent build/-prefixed path.
                # The source is mirrored at the TU's build-relative spot
                # (build/src/parser/peg/ub_x.cpp -> src/parser/peg/).
                if not (root / rel_src).is_file():
                    _parts = Path(rel_tu).parts
                    if len(_parts) > 2:
                        _mirror = root.joinpath(*_parts[1:-1], target)
                        try:
                            if _mirror.is_file():
                                rel_src = str(
                                    _mirror.resolve().relative_to(root))
                        except (ValueError, OSError):
                            pass
                if rel_src == rel_tu:
                    continue
                if rel_src in mapping and mapping[rel_src][0] != cmd:
                    ambiguous.add(rel_src)  # two TUs claim it — decline
                    continue
                mapping[rel_src] = (cmd, directory, line, str(f_abs))
        for k in ambiguous:
            mapping.pop(k, None)
    except Exception:  # noqa: BLE001
        mapping = {}
    _UNITY_MAP_CACHE[repo_root] = mapping
    return mapping


def _unity_include_line_index(tu_text: str,
                              include_line: str) -> int | None:
    """The index of the TU's LIVE include line — the UNIQUE line-equal
    occurrence (0-based, split("\\n") space). None when absent or
    duplicated: a commented-out copy above the live include
    (``// #include "src/foo.cpp" (moved up)`` CONTAINS the include
    line as a substring) must not capture the splice, and a duplicated
    include leaves the live copy unknowable — both decline and the
    caller keeps the legacy verdict (RR28-10)."""
    hits = [i for i, ln in enumerate(tu_text.split("\n"))
            if ln == include_line]
    return hits[0] if len(hits) == 1 else None


def _unity_tu_substitute(tu_text: str, include_line: str,
                         candidate_text: str) -> str | None:
    """The unity TU with ``include_line``'s ``#include "...src"`` replaced by
    the candidate text INLINED — a TU that compiles the candidate under the
    TU's exact flags. None when the line is absent or not the unique
    line-equal occurrence (RR28-10: the splice lands on the LIVE include,
    never on a substring occurrence inside a comment)."""
    idx = _unity_include_line_index(tu_text, include_line)
    if idx is None:
        return None
    lines = tu_text.split("\n")
    lines[idx] = candidate_text
    return "\n".join(lines)


def _cc_own_file_verdict(
    rc: int, stderr: str, tmp_path: str | None = None
) -> tuple[bool, str, int | None] | None:
    """``(failed, first_own_error, own_line)`` from an adapted run — failed
    only when a diagnostic is attributed to our replacement file (the candidate's
    own semantics). ``tmp_path`` (the replacement file's actual location —
    /tmp for the direct route, the TU's build dir for the unity route)
    is used when provided; otherwise the /tmp heuristic recovers it from
    the diagnostics. Errors in other paths (headers, sibling code) and
    include-resolution death are not the candidate's fault → None."""
    if rc == 0:
        return (False, "", None)
    err = (stderr or "").strip()
    if _cc_include_resolution_failure(err):
        return None  # check unavailable
    own = None
    for line in err.split("\n"):
        m = re.match(r"^(\S+):(\d+):\d+:\s*(?:fatal )?error:", line)
        if not m:
            continue
        f = m.group(1)
        if tmp_path is not None:
            if os.path.abspath(f) == os.path.abspath(tmp_path):
                own = line
                break
            continue
        if f.startswith(os.sep) and "tmp" in f.split(os.sep)[:3]:
            own = line
            break
    if own is None:
        return None
    message = own.split("error:", 1)[-1].strip() or own.strip()
    # TRIAL-R43 IC9: the compiler's OWN fix hint rides the message —
    # gcc answers "no matching function" with `note: candidate` lines
    # that name the viable signatures ("expects 1 argument, 2
    # provided"). The feedback kept only the headline, and duckdb-0130's
    # model retried blind through three draws while the fix sat in the
    # notes. Bounded: the notes that follow OUR error line, mention
    # "candidate", at most two, each truncated.
    _notes: list[str] = []
    _seen_own = False
    for line in err.split("\n"):
        if line == own:
            _seen_own = True
            continue
        if not _seen_own:
            continue
        # RR43-06: gcc-with-carets renders each `note: candidate:`
        # followed by the source-context line ("   40 |     void
        # visit(F&& f) { f(); }") — the context line fails the anchor
        # and BROKE the block, so only the FIRST candidate rode (the
        # commit promises at most two). SKIP the context lines (the
        # caret grid carries `|`), keep scanning the note block.
        if re.match(r"^\s*\d+\s*\|", line) or (
                "|" in line and not re.match(r"^\S+:\d+:\d+:", line)):
            continue
        if not re.match(r"^\S+:\d+:\d+:\s*note:", line):
            break       # the note block ended (next diagnostic or blank)
        if "candidate" in line and len(_notes) < 2:
            _notes.append(line.split("note:", 1)[-1].strip()[:160])
    if _notes:
        message = f"{message}; candidates: {'; '.join(_notes)}"
    # S30-188b: the error's line (for the line-scoped own-file verdict)
    _lm = re.match(r"^(?:\S+)?:(\d+):\d+:", own)
    own_line = int(_lm.group(1)) if _lm else None
    return (True, message, own_line)


def _real_semantics_check(
    repo_root: str, path: str, spliced_text: str, language: str | None,
) -> tuple[str, bool, str, int | None] | None:
    """S30-174: real-TU semantics for a per-unit C/C++ candidate.

    Stage 2 of the unit gate, run after the cheap standalone pass: the
    ~15ms no-includes ``-fsyntax-only`` cannot see the cross-line API class
    (duckdb-0099: two candidates "passed" in 13-21ms that fail the real TU
    with ``no match for 'operator='``).

    Routes: ``direct`` (the file's own compile_commands entry) or ``unity``
    (a generated unity TU includes it — the TU's command runs on a tmp
    copy with the include line inlined to the candidate text). Lookups are
    by exact repo-relative path (basename fuzziness collides across dirs).

    Returns ``(route, failed, error_message, own_line)`` or None (no route
    available — the caller keeps its legacy verdict byte-identically).
    ``failed`` is True ONLY when an error is attributed to our replacement file.
    """
    if not repo_root or not spliced_text:
        return None
    cc = _load_compile_commands(repo_root)
    if not cc:
        return None
    import hashlib as _hash_cc
    text_hash = _hash_cc.sha256(
        # R66-IC1 class: total on any text — spliced content includes
        # the surrounding FILE, and RR17-46's read path legitimately
        # carries non-UTF-8 bytes as lone surrogates.
        spliced_text.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    suffix = ".cpp" if _speaks_cpp(language, path, spliced_text) else ".c"
    # Route 1: the file's own entry.
    entry = cc.get(path)
    if entry is not None:
        cmd, directory = entry
        key = ("direct", path, text_hash)
        if key in _CC_REAL_CACHE:
            cached = _CC_REAL_CACHE[key]
            return ("direct", cached[0], cached[1], cached[2])
        ran = _cc_run_adapted(cmd, directory, spliced_text, suffix, repo_root)
        if ran is None:
            return None
        verdict = _cc_own_file_verdict(ran[0], ran[1], ran[2])
        if verdict is None:
            return None
        _CC_REAL_CACHE[key] = verdict
        return ("direct", verdict[0], verdict[1], verdict[2])
    # Route 2: a unity TU includes the file.
    unity = _load_unity_map(repo_root)
    hit = unity.get(path)
    if hit is None:
        return None
    cmd, directory, include_line, tu_path = hit
    key = ("unity", path, text_hash)
    if key in _CC_REAL_CACHE:
        cached = _CC_REAL_CACHE[key]
        return ("unity", cached[0], cached[1], cached[2])
    try:
        tu_text = Path(tu_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    substituted = _unity_tu_substitute(tu_text, include_line, spliced_text)
    if substituted is None:
        return None
    # The substituted TU is placed IN the real TU's directory: its other
    # relative #include lines only resolve from there (a /tmp placement
    # dies on the first sibling include — include-resolution failure).
    ran = _cc_run_adapted(
        cmd, directory, substituted, ".cpp", repo_root, timeout=None,
        tmp_dir=str(Path(tu_path).parent))
    if ran is None:
        return None
    rc, stderr, tmp_tu = ran
    err = (stderr or "").strip()
    if rc != 0 and _cc_include_resolution_failure(err):
        return None  # check unavailable — keep the legacy verdict
    # Only errors attributed to OUR tmp TU count: the substituted candidate
    # text is inlined in it, while sibling #includes' diagnostics point at
    # THEIR paths — a pre-existing sibling error is not the candidate's.
    verdict = _cc_own_file_verdict(rc, stderr, tmp_tu)
    if verdict is None:
        # rc != 0 but nothing attributed to our TU (sibling pre-existing
        # error) — not the candidate's; record the not-failed verdict.
        _CC_REAL_CACHE[key] = (False, "", None)
        return ("unity", False, "", None)
    # RR19-51 review catch: the verdict's line is TU-ABSOLUTE — the
    # candidate was inlined AT the include line's position, so buffer
    # line k carries TU line include_ln + k - 1. The region comparison
    # downstream is in BUFFER coordinates; untranslated, every deep-
    # include unity TU (the include below line 1) read its own
    # candidate errors as out-of-region and deferred them (probe:
    # include at TU line 5, candidate error on buffer line 2 ->
    # err_line 6). A TU-preamble/tail error lands outside the buffer
    # after translation and defers — correct (it is not the
    # candidate's). Line-1 TUs are unchanged (offset 0).
    # RR28-10: include_ln derives from the SAME unique line-equal
    # index the substitute spliced at (the old substring index named
    # the commented copy's line, shifting every own_line translation).
    _inc_idx = _unity_include_line_index(tu_text, include_line)
    include_ln = (_inc_idx + 1) if _inc_idx is not None else 1
    failed, message, own_line = verdict
    if own_line is not None:
        own_line = own_line - include_ln + 1
    verdict = (failed, message, own_line)
    _CC_REAL_CACHE[key] = verdict
    return ("unity", verdict[0], verdict[1], verdict[2])


_CC_ERROR_LINE_RE = re.compile(r":(\d+):\d+:\s*(?:error|warning):")

# Captures the file path BEFORE the ``:line:col:`` position. gcc/clang emit
# ``file:line:col: error: msg`` where ``file`` is a relative or absolute path
# (e.g. ``src/delete.c``, ``tool/lemon.c``, ``/tmp/tmpXXX.c``). This regex
# captures the file component so the build gate can determine whether an error
# is in the conflict file or a sibling file the merge didn't touch.
# S31T4-IMPROVE β1 (the jsonc-0004 family's find): the severity token
# is OPTIONAL — the harness's diagnostic extraction can strip it
# (``json_object.c:450:26: 'struct json_object' has no member...``),
# and a severity-less line parsed to NOTHING starved micro-CEGIS's
# stages and both forks' attribution. Warnings were already accepted;
# this only adds the no-severity shape, and the callers feed
# diagnostic lines only.
_CC_ERROR_FILE_RE = re.compile(r"([^\s:][^\s:]*?)\.([chp]+)(?:\+\+)?:\d+:\d+:(?:(?:\s*(?:fatal\s+)?(?:error|warning))?:|\s)", re.IGNORECASE)

# Detects gcc/clang -Werror warning promotions: ``error: ... [-Werror=category]``
# and ``error: ... [-Wcategory]`` — under plain -Werror, gcc 15 renders the
# plain warning tag on the promoted line (redis-0048: ``error: passing
# argument 3 of 'intsetGet' ... [-Wincompatible-pointer-types]``).
#
# The tag ALONE cannot distinguish promotions from real errors: gcc also
# tags STRUCTURAL syntax errors (``error: expected ';' before '}' token
# [-Wtemplate-body]`` — the cc-conflict catalog's cpp_template_body).
# Excused: explicit -Werror=/-Werror+ tags (promotions by construction)
# and plain -W tags in the KNOWN warning categories (semantic warnings).
# Structural categories stay errors: they fire on broken code regardless
# of strictness flags.
#: Evidence-envelope deepening (s27-extend-42): tool versions are cached
#: per-process (resolved-path keyed) so per-check capture is free after the
#: first call.
_TOOL_VERSION_CACHE: dict[str, str] = {}


def _tool_version(tool_path: str) -> str:
    """The tool's first --version line, cached (evidence fingerprints)."""
    if tool_path in _TOOL_VERSION_CACHE:
        return _TOOL_VERSION_CACHE[tool_path]
    try:
        out = subprocess.run(
            [tool_path, "--version"], capture_output=True, text=True,
            timeout=10)
        v = (out.stdout or out.stderr or "").strip().splitlines()
        v = v[0][:80] if v else "unknown"
    except Exception:  # noqa: BLE001 — version is best-effort evidence
        v = "unknown"
    _TOOL_VERSION_CACHE[tool_path] = v
    return v


_CC_WERROR_TAG_RE = re.compile(r"\[-W(error[=+,])?([^\]]+)\]")

#: Every warning-to-error switch on a compile line:
#: ``-Werror`` (bare: all), ``-Werror=CAT`` / ``-Werror+CAT`` (one),
#: ``-Wno-error`` (bare: none), ``-Wno-error=CAT`` (one, turned back off).
_CC_WERROR_SWITCH_RE = re.compile(
    r"(?:^|\s)-W(no-)?error(?:[=+]([^\s]+))?")


#: A compile command as a build echoes it: the compiler (or a driver ending
#: in its name) invoked on arguments.
_CC_COMPILE_LINE_RE = re.compile(
    r"(?:^|[\s&|;])(?:\./)?(?:[\w.+-]*(?:g?cc|clang[\w.+-]*|icc|icx)"
    r"|cc|c\+\+|cxx)(?:-[0-9.]+)?\s"
)


def _cc_diag_file(msg: str) -> str:
    """The source file a compiler diagnostic names, as the diagnostic
    spells it (``src/foo.c`` of ``src/foo.c:12:5: error: ...``). Empty when
    it names none."""
    fp, _line = _parse_cc_error_path(msg)
    return fp or ""


def _file_compile_output(build_output: str | None, diag_file: str) -> str | None:
    """The compile lines in ``build_output`` that name ``diag_file``.

    A verbose build echoes many compile commands, and each line's switches
    are its own target's: a ``-Werror`` on another target's line, on a
    configure probe or on a libtool wrapper must not promote a category for
    a file compiled without one. That is the php-history-0037 wrong-accept,
    open again for every build with per-target flags. So the rule reads the
    diagnostic's own compile line. None when the output holds no compile
    line for the file: the caller then has no evidence, and assumes none."""
    if not build_output or not diag_file:
        return None
    base = Path(diag_file).name
    if not base:
        return None
    kept: list[str] = []
    for ln in build_output.splitlines():
        if not _CC_COMPILE_LINE_RE.search(ln):
            continue
        # the line must name THIS file: as the diagnostic spells it, or by
        # basename when the two spell it differently (a libtool line prints
        # a path relative to the tree, the driver an absolute one)
        toks = ln.replace("'", " ").replace('"', " ").split()
        if any(t == diag_file or Path(t).name == base for t in toks):
            kept.append(ln)
    return "\n".join(kept) if kept else None


def _cmd_promotes_warnings(build_output: str | None,
                           category: str = "",
                           diag_file: str = "") -> bool:
    """Does the build's own compile line turn ``category`` into an error?

    gcc 14 made several warnings hard errors by DEFAULT and tags them with
    the option's plain name — ``error: … [-Wincompatible-pointer-types]`` —
    in exactly the shape a ``-Werror`` promotion wears, with or without any
    ``-Werror`` on the line (php-history-0037: a wrong pointer type in the
    merged file was classified environmental and a tree that could not
    build was committed). The tag cannot tell the two apart; the compile
    line can.

    The switches apply in order and the last one wins for the category:
    bare ``-Werror`` promotes every category, ``-Werror=CAT`` only CAT,
    bare ``-Wno-error`` promotes none, ``-Wno-error=CAT`` turns CAT back
    off. The php compile line carries ``-Werror=implicit-fallthrough=1`` —
    ONE category — which must not excuse an unrelated
    ``-Wincompatible-pointer-types`` error. No ``-Werror`` anywhere:
    nothing is promoted.

    ``diag_file`` narrows the scan to the compile lines naming that file
    (:func:`_file_compile_output`). Without it the whole output is scanned,
    which is right only for a caller that holds one target's output.
    """
    if not build_output:
        return False
    if diag_file:
        build_output = _file_compile_output(build_output, diag_file)
        if not build_output:
            return False
    promoted = False
    for m in _CC_WERROR_SWITCH_RE.finditer(build_output):
        off = m.group(1) is not None
        cats = m.group(2) or ""
        if not cats:                      # bare -Werror / -Wno-error
            promoted = not off
            continue
        names = {c.strip().rstrip("=0123456789") for c in cats.split(",")}
        if category:
            if category in names:
                promoted = not off
        elif not off:
            promoted = True
    return promoted


#: Structural diagnostics gcc tags with a ``-W…`` name although they are
#: not warnings a build can promote — never read as promotions.
_NON_PROMOTABLE_W_CATEGORIES = frozenset({
    "template-body", "return-type", "invalid-noreturn", "attributes",
})


def _is_cc_werror_warning(msg: str, build_output: str | None = None) -> bool:
    """True when a gcc error line is a -Werror warning promotion.

    An explicit ``[-Werror=…]`` tag is a promotion by construction. A plain
    ``[-W…]`` tag is NOT evidence on its own: gcc 14+ emits hard errors by
    default in that exact shape (``[-Wincompatible-pointer-types]`` with no
    ``-Werror`` anywhere — php-history-0037, a tree that could not build was
    committed). The promotion is read from the build's own compile line
    (``build_output``): when that line turns the tag's category into an
    error, and the category is a warning, the line is a promotion; when the
    line does not, or no build output is at hand, the line is a real error.
    Callers that hold the build output pass it; nothing is assumed.
    """
    if msg.lstrip().startswith(("warning:", "note:")):
        return False
    m = _CC_WERROR_TAG_RE.search(msg)
    if m is None:
        return False
    # -Werror= / -Werror+ form, or clang's combined [-Werror,-Wcat]: a
    # promotion by construction. clang lists the flag's components comma-
    # separated, and "error" among them says the same thing gcc's
    # -Werror=cat says.
    if m.group(1):
        return True
    if m.group(2) in _NON_PROMOTABLE_W_CATEGORIES:
        return False
    return _cmd_promotes_warnings(build_output, m.group(2), _cc_diag_file(msg))


def _parse_cc_error_line(msg: str) -> int | None:
    """Extract the 1-based line number from a gcc/clang error message.

    gcc format: ``file:line:col: error: msg`` → returns ``line`` as int.
    Returns None when the message doesn't match (e.g. ``cc failed`` with no
    position info). Used by the deterministic repair beam to target fixes.
    """
    if not msg:
        return None
    m = _CC_ERROR_LINE_RE.search(msg)
    if m:
        return int(m.group(1))
    # R69-IC1: rustc carries the location AFTER an arrow ("error:
    # expected `;`, found keyword `use` (--> /tmp/x.rs:10:20)") —
    # no gcc-style prefix, no trailing ": error".
    m3 = re.search(r"-->\s*\S+?:(\d+):(\d+)", msg)
    if m3:
        return int(m3.group(1))
    # Fallback: "line N" pattern (used by the brace-coherence gate's message)
    m2 = re.search(r"line\s+(\d+)", msg)
    if m2:
        return int(m2.group(1))
    return None


#: Autotools machinery files — the build-system's own inputs. A conflict
#: IN one of these can itself break the machinery (a malformed
#: configure.ac kills autoreconf whatever the environment), so an infra
#: signature in their presence is NOT declinable evidence: the matcher
#: returns None and the normal attribution path runs.
_AUTOTOOLS_MACHINERY_FILES = frozenset({
    "configure.ac", "configure.in", "aclocal.m4", "acinclude.m4",
    "configure", "config.h.in", "config.h.in~",
    "ltmain.sh", "libtool.m4", "ltoptions.m4", "ltsugar.m4",
    "ltversion.m4", "lt~obsolete.m4", "Makefile.am", "Makefile.in",
})

#: Infrastructure-failure signatures (S30-4a): build output whose failure
#: is definitionally the MACHINERY, not any source file — the gate could
#: not run, so it abstains rather than attribute. Named entries, matched
#: as lowercased substrings; the table is OPEN (a gate's real reason
#: rides verbatim into the journal, never laundered). The founding class
#: is php-src's six s29 ESCALATEs: an era-pinned in-tree libtool
#: (build/ltmain.sh VERSION=1.5.26) under a 2026 host autotools stack —
#: ``libtool: Version mismatch error`` for ANY resolution content.
_BUILD_INFRA_SIGNATURES: dict[str, tuple[str, ...]] = {
    "libtool_version_mismatch": (
        # libtool: Version mismatch error.  This is libtool 2.5.4, but
        # the definition of this LT_INIT comes from an older release...
        "version mismatch error.  this is libtool",
        "version mismatch error. this is libtool",
        "but the definition of this lt_init comes from",
    ),
    "autotools_tool_missing": (
        # automake's `missing` script, the maintainer-mode era drift:
        # WARNING: 'aclocal-1.16' is missing on your system.
        "' is missing on your system",
    ),
    "autoreconf_failure": (
        "autoreconf: error",
        "autoreconf: failed with exit status",
        "autoreconf: cannot find",
    ),
    "aclocal_failure": (
        "aclocal: error",
        "aclocal: couldn't open",
    ),
    "automake_failure": (
        "automake: error:",
    ),
    "ltmain_missing": (
        "cannot find ltmain.sh",
        "missing ltmain.sh",
        "ltmain.sh: no such file",
    ),
}


def _match_build_infra_signature(
        output: str, path: str) -> "tuple[str, str] | None":
    """The (signature, verbatim-evidence) pair in build output, or None.

    The whole-file gate's abstention classifier (S30-4a): an output whose
    failure is the build MACHINERY itself — the era-pinned-libtool class
    and its autotools siblings — carries no evidence about the merged
    file, so the gate abstains (falls to the standalone parse) instead of
    manufacturing a merge-attributed failure. ``path`` is the conflict
    file: when it IS an autotools machinery file the machinery failure
    can be the merge's own doing, and the matcher declines (None) so
    attribution runs normally. The evidence is the first output line
    matching the signature, VERBATIM (truncated) — a gate's real reason
    is never laundered.
    """
    if Path(path).name in _AUTOTOOLS_MACHINERY_FILES:
        return None
    lines = (output or "").splitlines()
    for sig, patterns in _BUILD_INFRA_SIGNATURES.items():
        for ln in lines:
            if any(p in ln.lower() for p in patterns):
                return sig, ln.strip()[:200]
    return None


def _is_build_infra_error_line(line: str, path: str = "") -> bool:
    """True when ONE output line carries a build-infra signature.

    The line-level form of ``_match_build_infra_signature`` for the
    classifiers that walk error lines (``_classify_build_error_lines``
    and its callers) — same table, same machinery-file guard (``path``
    is the conflict file; a machinery file's own conflict keeps the
    line merge-relevant so attribution runs normally).
    """
    if path and Path(path).name in _AUTOTOOLS_MACHINERY_FILES:
        return False
    low = (line or "").lower()
    return any(
        p in low
        for patterns in _BUILD_INFRA_SIGNATURES.values()
        for p in patterns)


def _is_build_driver_noise_line(line: str) -> bool:
    """Build-driver summary or OOM-kill lines that carry 'error' but are
    never compiler diagnostics on a conflict file."""
    s = (line or "").strip()
    low = s.lower()
    return (
        s.startswith(("make[", "make:", "ninja:", "*** "))
        or "CMake Error" in s
        or "Error 1" in s
        or "Error 2" in s
        or "Waiting for unfinished jobs" in s
        or "fatal error: killed" in low
        or "killed signal terminated program" in low
    )


_MAKE_IDLE_NOTICE_RE = re.compile(
    r"^make(?:\[\d+\])?: (?:Nothing to be done for ['`].+['`]"
    r"|['`].+['`] is up to date)\.$")
_MAKE_DIRECTORY_NOTICE_RE = re.compile(
    r"^make(?:\[\d+\])?: (?:Entering|Leaving) directory '.+'$")
#: cmake's Makefile generator closes a target's rule with "Built target",
#: whether or not that target did work in this build; the work prints its
#: own line first ("[ 50%] Building CXX object ..."). A target asked for
#: by name is closed without the percentage.
_CMAKE_BUILT_TARGET_RE = re.compile(
    r"^(?:\[\s*\d+%\] )?Built target \S.*$")
#: ninja's own notice; its work is numbered ("[1/2] Building ...").
_NINJA_IDLE_NOTICE_RE = re.compile(r"^ninja: no work to do\.$")
_BUILD_IDLE_LINE_RES = (
    _MAKE_IDLE_NOTICE_RE, _CMAKE_BUILT_TARGET_RE, _NINJA_IDLE_NOTICE_RE)
#: The commands whose silence is their own word for "nothing to do": a
#: build-system driver that cannot run a recipe silently — cmake prints
#: its progress, ninja numbers its work. Bare make is not among them: its
#: own line is the per-recipe echo, and a recipe prefixed ``@`` runs
#: without it. A compiler named as the build command prints nothing when
#: it succeeds, so its silence says the opposite, and a command the gate
#: does not recognize is never read through its silence.
_BUILD_DRIVER_RE = re.compile(
    r"^(?:\S*/)?(?:cmake|ninja)(?:\s|$)")


def _build_ran_no_recipe(stdout: str, stderr: str, build_cmd: str = "") -> bool:
    """Whether a passing build's whole output is the build tool's own word
    that there was nothing to do. No recipe ran — one that ran prints its
    own line: make echoes its command, cmake prints its progress line,
    ninja numbers it — so the exit 0 is no word on any source file.
    sqlite-history-0053: no rule builds the resolved file, the gate's
    fallback was the project's default target, up to date, and the idle
    pass was recorded as the file's syntax pass.

    An output with no line at all is the tool's word too, when the command
    is cmake or ninja: the gate had just written the resolved file, so a
    rule that read it would have run and said so. nlohmann-json-history-0030's
    build tree — a header-only library, its tests off — is configured by
    cmake and prints nothing, and that idle pass was read as the compiler's
    verdict on a file the suite could not compile. The shapes were measured
    the same day on a synthetic tree under cmake's Makefile generator and
    under ninja: idle builds print only the notices matched here, a touched
    header brings the Building and Linking lines before them. Any other
    line — a command, a progress line of work, a recipe's own output, a
    line the gate does not know — says a recipe ran: a build is idle only
    when the whole of its output is the tool's own word for it. Silence
    from any other command is not marked: a compiler succeeds silently,
    and the gate cannot know what such a build did. Bare make is among
    those. Its own line is the per-recipe echo, and a recipe prefixed
    ``@`` — or spelled ``$(Q)``, the kbuild style — runs without it, so a
    make that compiled the file prints nothing. A make silenced at the
    tool level (``make -s``, ``.SILENT``) that ran nothing is then taken
    for a pass too; that is the residual, in place of marking every tree
    whose recipes are silenced.
    """
    lines = [ln.strip()
             for ln in ((stdout or "").splitlines()
                        + (stderr or "").splitlines())]
    lines = [ln for ln in lines
             if ln and not _MAKE_DIRECTORY_NOTICE_RE.match(ln)]
    if not lines:
        return bool(_BUILD_DRIVER_RE.match((build_cmd or "").strip()))
    return all(
        any(rx.match(ln) for rx in _BUILD_IDLE_LINE_RES)
        for ln in lines)


def _phase2_error_lines(build_output: str, path: str) -> list[str]:
    """Phase-2's error-line pre-filter: the (capped) lines that reach
    the build-error classifier.

    An ``error`` line rides through when it names a C-family source
    (the ``.c`` substring) OR carries a build-infra signature
    (:func:`_is_build_infra_error_line`). A LINKER line rides through too:
    it carries neither the word nor a source (``/usr/bin/ld: main.o: in
    function 'main': undefined reference to 'helper'``), and a merge that
    removed a definition while the other side kept its call fails only
    there. When none of those appear, build-driver summary and OOM-kill
    lines (:func:`_is_build_driver_noise_line`) are admitted so the
    downstream classifier marks summary-only failures environmental instead
    of falling through to a bare ``build failed``.
    """
    primary: list[str] = []
    driver: list[str] = []
    for ln in (build_output or "").splitlines():
        low = ln.lower()
        if linker_undefined_symbols(ln):
            primary.append(ln)
            if len(primary) >= 5:
                break
            continue
        if "error" not in low:
            continue
        if (".c" in low or ".h:" in low or ".hh:" in low
                or ".hpp:" in low or ".hxx:" in low
                or _is_build_infra_error_line(ln, path)):
            primary.append(ln)
            if len(primary) >= 5:
                break
        elif _is_build_driver_noise_line(ln):
            if len(driver) < 5:
                driver.append(ln)
    return primary if primary else driver


_NO_RULE_TARGET_RE = re.compile(
    r"No rule to make target ['\"]([^'\"]+)['\"]"
)


def _missing_make_target(err_lines: list[str]) -> str | None:
    """The file named by make's missing-rule failure, or None.

    ``make[2]: *** No rule to make target 'X.cc', needed by 'X.lo'.  Stop.``
    carries no ``error`` substring and no file:line:col location, so the
    build gate's error-classification loop skips it entirely and the
    conservative fallback promotes the ``make[1]: *** [...] Error 1`` driver
    line to a hard failure. protobuf-0051: upstream's own merge_sha deleted
    field_access_listener.cc while leaving it in src/Makefile.am — the gate
    was unpassable for ANY conflict-file content. The named target lets the
    gate classify it like any other file-scoped failure: outside the conflict
    file = pre-existing build-system inconsistency (infra), inside = defect.
    """
    for ln in err_lines:
        m = _NO_RULE_TARGET_RE.search(ln)
        if m:
            return m.group(1)
    return None


#: RR-N-72: the GENERAL diagnostic-location grammar — any-source extensions,
#: three coordinate dialects. Alternative 1 (p1/l1): Python's
#: ``File "app/main.py", line 42`` traceback form. Alternative 2 (p2/l2/c2):
#: the colon dialect ``path.ext:line:col`` / ``path.ext:line`` — gcc/clang
#: (``tool/lemon.c:753:6: error:``), rustc (``src/lib.rs:42:15: error[E0425]``
#: and cargo's ``--> src/util.rs:7:9`` pointer), go (``pkg/server.go:88:2:
#: undefined: X``), mypy (``app/main.py:42: error:``). Alternative 3
#: (p2/l3/c3): the paren dialect ``src/index.ts(12,5): error TS2304`` —
#: tsc/MSVC. The legacy ``_CC_ERROR_FILE_RE`` stays as a FALLBACK below for
#: any C shape the general grammar misses.
_DIAG_LOC_RE = re.compile(
    r"(?:File\s+[\"'](?P<p1>[^\"']+?)[\"'],\s+line\s+(?P<l1>\d+)|"
    r"(?P<p2>[^\s:()]+?\.[a-zA-Z0-9_]+)"
    r"(?::(?P<l2>\d+)(?::(?P<c2>\d+))?|\((?P<l3>\d+)(?:,\s*(?P<c3>\d+))?\)))",
    re.IGNORECASE)


def _parse_cc_error_location(msg: str) -> tuple[str | None, int | None]:
    """Extract ``(file_stem, line)`` from a compiler/interpreter diagnostic.

    The general grammar (RR-N-72) parses ANY source extension across the
    coordinate dialects — gcc/clang's ``file:line:col: error:``, rustc/cargo's
    ``src/lib.rs:42:15: error[E0425]`` and ``--> src/util.rs:7:9``, go's
    ``pkg/server.go:88:2: undefined:``, mypy's ``app/main.py:42: error:``,
    tsc/MSVC's ``src/index.ts(12,5): error TS2304``, and Python's
    ``File "app/main.py", line 42`` — with the legacy C-family
    ``_CC_ERROR_FILE_RE`` as a fallback. The extension whitelist used to
    strand every non-C language: the micro-CEGIS stages and the multi-file
    stall attribution parsed ``None`` for rust/python/go/typescript errors,
    permanently disabling targeted stall recovery and the deterministic
    micro repairs for them.

    Returns the file's stem (the basename without extension, e.g.
    ``"lemon"`` from ``tool/lemon.c:753:...``) so callers can compare it
    against the conflict file's stem. Returns ``(None, None)`` when the
    message has no parseable location.

    Used by the build gate's error localization: a gcc error in ``tool/lemon.c``
    while resolving ``src/delete.c`` is a sibling-file issue, not a merge defect.
    """
    if not msg:
        return (None, None)
    fp, line = _parse_cc_error_path(msg)
    if fp is None:
        return (None, None)
    return (Path(fp).stem, line)


def _parse_cc_error_path(msg: str) -> tuple[str | None, int | None]:
    """The raw FILE PATH + line of a diagnostic (RR29-19's split of
    _parse_cc_error_location — the stem wrapper stays for every
    existing caller; the build gate needs the DIRECTORY to tell
    same-stem siblings (tools/net.c vs src/net.c) apart)."""
    if not msg:
        return (None, None)
    m = _DIAG_LOC_RE.search(msg)
    if m and (m.group("p1") or m.group("p2")):
        file_path = m.group("p1") or m.group("p2")
        lineno = m.group("l1") or m.group("l2") or m.group("l3")
        return (file_path, int(lineno) if lineno else None)
    m = _CC_ERROR_FILE_RE.search(msg)
    if m:
        file_path = m.group(1) + "." + m.group(2)
        line_m = re.search(r":(\d+):\d+:", msg[m.start():])
        line = int(line_m.group(1)) if line_m else None
        return (file_path, line)
    return (None, None)


def _cc_parent_parts(p: Path, *, _resolve: bool = False) -> tuple:
    """RR30-44: the parent's normalized component tail — absolute
    roots, drive letters, '.' and leading '..' legs dropped, so a
    suffix comparison sees through CMake/out-of-tree ABSOLUTE
    spellings (/repo/src vs src) and subdir-build ../-relative ones
    (../src vs src). RR31-29: the tail is also CASE-FOLDED and the
    parent runs through realpath FIRST (exists-tolerant — resolves
    the symlinked build-tree prefixes that exist, textual otherwise):
    a diagnostic printed through `Src/net.c` while the conflict path
    is `src/net.c`, or through a symlinked parent, defeated the
    byte-equal suffix comparison and read as "sibling" — excusing
    the merge's own error, the wrong-accept class this law closed.
    The fold errs strict: a false "conflict" is a false alarm, the
    lesser evil (the fix's own claim)."""
    import os.path as _op
    _parent = str(p.parent)
    if _resolve:
        try:
            _parent = _op.realpath(_parent)
        except Exception:  # noqa: BLE001 — textual on resolution fault
            pass
    parts = (_op.normpath(_parent).replace("\\", "/").lower()
             .split("/"))
    tail: list[str] = []
    for comp in parts:
        if comp in ("/", "", "."):
            continue
        if comp == "..":
            tail = []  # a leading walk-up leg carries no identity
            continue
        tail.append(comp)
    return tuple(tail)


def _cc_same_directory(a: Path, b: Path) -> bool:
    """RR30-44: same directory under SPELLING normalization — one
    parent's component tail is a suffix of the other's. String
    parent equality excused genuine conflict-file errors printed in a
    non-canonical spelling (/repo/src/net.c vs src/net.c -> 'sibling'
    -> syntax_ok=True); the suffix law keeps the strict direction —
    a normalized match with equal stems is the conflict file (a false
    'conflict' is a false alarm, the lesser evil next to excusing the
    error the gate exists to catch)."""
    def _suffix(x: tuple, y: tuple) -> bool:
        if x == y:
            return True
        shorter, longer = sorted((x, y), key=len)
        return longer[len(longer) - len(shorter):] == shorter if shorter \
            else True
    # spelling tails first (RR30-44's law, case-folded); the
    # realpath-resolved tails are the SYMLINK alternative (RR31-29) —
    # resolution is CWD-relative for relative spellings, so it only
    # ever WIDENS acceptance when both sides resolve to one directory
    return (_suffix(_cc_parent_parts(a), _cc_parent_parts(b))
            or _suffix(_cc_parent_parts(a, _resolve=True),
                       _cc_parent_parts(b, _resolve=True)))


#: TRIAL-R94 M (the blame screen): identifier shapes a compiler
#: diagnostic NAMES — the merge-power set. Quoted gcc/clang forms
#: ('X' was not declared, no member named 'Y', 'class Z' has no
#: member, did you mean 'W'), the qualified head of
#: no-declaration-matches lines, and the linker's undefined-reference
#: spelling. BOTH quote styles — clang prints UNICODE SMART QUOTES
#: (‘class duckdb::FunctionExpression’, the 0495 specimen), gcc and
#: the linker ASCII. Everything outside these shapes is treated as
#: unparseable (the screen declines on zero symbols — never skips on
#: a parse gap).
_BLAME_QO = "[‘']"      # clang's opener and the ASCII apostrophe
_BLAME_QC = "[’']"      # clang's closer and the ASCII apostrophe
#: TRIAL-R96-a: the tag-quoted type form, pulled out of the tuple —
#: on a member-form line the tag-quoted ‘struct X’ is the CONTAINING
#: class by construction, and the R95-a law says the class never
#: counts (an older-era name legitimately present in the parents
#: would wrongly decline the screen on the era-gap shapes it exists
#: to skip). The law held for clang's spelling only because clang
#: quotes the class BARE; R96's 0274 specimen (gcc) quotes it with
#: the tag and the tuple form caught it.
_BLAME_TAGGED_TYPE_RE = re.compile(
    _BLAME_QO + r"(?:class|struct|union|function) "
    r"([A-Za-z_][A-Za-z0-9_:]*)" + _BLAME_QC)

#: TRIAL-R96-a: the member-form detector (both spellings — gcc's
#: "has no member named", clang's "is not a member of").
_BLAME_MEMBER_FORM_RE = re.compile(
    r"has no member named|is not a member of")

_BLAME_SYMBOL_RES = (
    re.compile(_BLAME_QO + r"([A-Za-z_][A-Za-z0-9_]*)" + _BLAME_QC
               + r" was not declared"),
    # The other two spellings of a missing identifier: gcc's in C ("'x'
    # undeclared", not "was not declared") and clang's. Without them such
    # a line's only parsed name could be the compiler's "did you mean"
    # suggestion, and the absence law would be asked about the wrong
    # symbol — a parent carried the missing one, and the screen skipped.
    re.compile(_BLAME_QO + r"([A-Za-z_][A-Za-z0-9_]*)" + _BLAME_QC
               + r" undeclared"),
    re.compile(r"use of undeclared identifier " + _BLAME_QO
               + r"([A-Za-z_][A-Za-z0-9_]*)" + _BLAME_QC),
    re.compile(r"no member named " + _BLAME_QO
               + r"([A-Za-z_][A-Za-z0-9_]*)" + _BLAME_QC),
    # TRIAL-R95-a: clang's member form (0204's live specimen) — the
    # MISSING MEMBER only, never the containing class: the class is
    # often a legitimate older-era name present in the parents, and
    # counting it would wrongly decline the screen on exactly the
    # era-gap shapes it exists to skip.
    re.compile(_BLAME_QO + r"([A-Za-z_][A-Za-z0-9_]*)" + _BLAME_QC
               + r" is not a member of"),
    _BLAME_TAGGED_TYPE_RE,
    re.compile(r"did you mean " + _BLAME_QO
               + r"([A-Za-z_][A-Za-z0-9_:]*)" + _BLAME_QC),
    re.compile(r"no declaration matches " + _BLAME_QO + "[^‘’']*?"
               r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(|" + _BLAME_QC + r"|$)"),
)


def parse_blame_symbols(diag_lines) -> dict:
    """TRIAL-R94 M: per-diagnostic symbols + their file paths.

    Returns ``{"files": {path: [symbols...]}, "symbols": set(),
    "paths": set()}`` — ``files`` keys are the parsed locations of
    SYMBOL-BEARING lines (raw, as printed), values the identifiers
    each line names; a symbol-bearing line that parses no location —
    the linker's line is the shape — feeds ``symbols`` only, so it
    cannot key the screen's unparsed decline ahead of the absence
    proof; ``symbols`` the union (for the word-boundary
    presence check); ``paths`` EVERY parsed error location,
    symbol-bearing or not (TRIAL-R94-a: the template-instantiation
    chain class — stl_construct-rooted backtraces — parses a location
    but no quoted identifier; its files are still outside the merged
    paths, and D must be allowed to judge the raw lines). Lines with
    no parseable symbol and no parseable location contribute
    nothing."""
    files: dict[str, list[str]] = {}
    symbols: set = set()
    paths: set = set()
    for msg in diag_lines or []:
        if not isinstance(msg, str):
            continue
        fp, _ln = _parse_cc_error_path(msg)
        # the linker's lines ride the shared wording
        # (linker_undefined_symbols — the one wording every
        # build-output seat reads): the tuple's own binutils-only
        # regex parsed no lld line ('undefined symbol: <name>'), and
        # the screen found no undefined symbol on an lld-linked tree
        # where the same line is attributed to the merge above
        linker_syms = linker_undefined_symbols(msg)
        # TRIAL-R96-a: admit a line by its POSITION first. The
        # causal-authority arm's seam input is render_diagnostic()'s
        # NORMALIZED form — `path:line:col: MESSAGE` — whose message
        # lost the literal `error:` the old keyword test keyed on;
        # both R96 duckdb flights starved at no_parseable_error_files
        # with parseable positions in hand (0274 seq 204, 0311 seq
        # 401). A line that parses a cc location is never make/banner
        # noise (the location grammar has no driver-summary shape);
        # the keyword branch stays for bare positionless forms
        # (gcc: error: ...) — and a line the shared linker wording
        # answers on is admitted too: a linker line carries neither
        # the word `error` nor a file:line:col location, so the
        # two-property filter dropped it before the wording ever ran.
        if (fp is None and "error" not in msg and not linker_syms):
            continue  # make/banner noise names nothing
        member_form = _BLAME_MEMBER_FORM_RE.search(msg) is not None
        line_syms: list[str] = []
        for rx in _BLAME_SYMBOL_RES:
            if member_form and rx is _BLAME_TAGGED_TYPE_RE:
                continue  # the tag-quoted name here IS the class
            for m in rx.finditer(msg):
                line_syms.append(m.group(1))
        line_syms.extend(linker_syms)
        if fp:
            paths.add(fp)
        if not line_syms:
            continue
        symbols.update(line_syms)
        # A linker-symbol line parses no location: keying it under
        # "(unparsed)" declined the whole screen before the absence
        # proof, so the screen answered unparsed_error_location
        # whatever the symbols said. It feeds `symbols` only. A
        # positionless COMPILER line still keys under "(unparsed)" —
        # its file may be a merged one the screen cannot rule out.
        if fp:
            files.setdefault(fp, []).extend(line_syms)
        elif not linker_syms:
            files.setdefault("(unparsed)", []).extend(line_syms)
    return {"files": files, "symbols": symbols, "paths": paths}


def _blame_path_matches(err_path: str, merged_path: str) -> bool:
    """TRIAL-R94 M: is the FAILING FILE one this step merged —
    full-basename equality (extension-aware) under directory
    normalization. Absolute and ../-relative printings of the merged
    file itself match (the directory law); a same-stem sibling
    (.cpp error while the merge touched the .h) does NOT."""
    from pathlib import Path as _P
    try:
        a, b = _P(err_path), _P(merged_path)
    except (OSError, ValueError):
        return False
    if a.name.lower() != b.name.lower():
        return False
    return _cc_same_directory(a, b)


def _symbol_present(sym: str, text: str) -> bool:
    """Case-sensitive word-boundary presence, qualified-name aware:
    ``ns::Cls`` is present if the full spelling OR its last component
    appears — the WIDER read (more declines, the strict direction;
    C++ is case-sensitive and 'children' is not 'Children')."""
    for probe in {sym, sym.rsplit("::", 1)[-1]}:
        rx = re.compile(
            r"(?<![A-Za-z0-9_])" + re.escape(probe)
            + r"(?![A-Za-z0-9_])")
        if rx.search(text):
            return True
    return False


def blame_screen_verdict(diag_lines, merged_paths, authored_texts,
                         parent_texts) -> dict:
    """TRIAL-R94 M — the deterministic ladder-skip screen (VERDICT-
    NEUTRAL: the case escalates either way; the screen only stops the
    repair rungs from grinding on a failure they cannot touch).

    Fires (``skip=True``) iff ALL hold:
      1. every diagnostic line's file is OUTSIDE the merged paths
         (directory-aware, via ``_cc_attribution`` — the rungs' edit
         surface is merged files only: micro-CEGIS patches conflict
         files, causal repairs merged clusters, the context-fault
         round's surface is the composed file and fires only on
         composed-coordinate (attributed) errors, the stall fork
         takes conflict-path frames);
      2. at least one symbol parsed from the diagnostics;
      3. at least one authored or parent text exists (evidence —
         vacuous absence over NO texts never skips);
      4. every parsed symbol is ABSENT from every authored text and
         both parents' texts — no merged-file edit the rungs could
         make defines, restores, or renames any of them.

    The 0495 law: ``'children'`` (the sibling's era spelling) vs
    ``Children`` (the authored spelling) are different symbols — the
    merge's power is over the tokens it authors, and a rename neither
    parent carries is outside it. The 0127 law is the mirror: the
    error names a symbol a parent's region carries and the merge
    dropped — present, decline, the ladder may restore it.

    Returns a dict for the journal and the pins: ``skip``, ``why``,
    ``files``, ``symbols``."""
    merged = [p for p in (merged_paths or []) if p]
    ev = parse_blame_symbols(diag_lines)
    syms = ev["symbols"]
    out = {"skip": False, "why": "", "files": sorted(ev["files"]),
           "paths": sorted(ev["paths"]), "symbols": sorted(syms)}
    if not merged:
        out["why"] = "no_merged_paths"
        return out
    if not ev["paths"]:
        out["why"] = "no_parseable_error_files"
        return out
    if "(unparsed)" in ev["files"]:
        out["why"] = "unparsed_error_location"
        return out
    # The file match is BASENAME-AWARE (RR5-29's doctrine), not
    # stem-family: _cc_attribution's stem law deliberately collides a
    # sibling impl with its header (function_expression.cpp vs the
    # merged .h — the excuse machinery's strict direction), which
    # would strand the whole .h/.cpp class before D. M's question is
    # exact: is the FAILING FILE one this step merged? TRIAL-R94-a:
    # the check rides EVERY parsed error path, symbol-bearing or not
    # — a symbol-less template chain naming the merged file is the
    # ladder's own territory just the same.
    for fp in sorted(ev["paths"]):
        for mp in merged:
            if _blame_path_matches(fp, mp):
                out["why"] = f"error_file_is_merged:{mp}"
                return out
    texts = [t for t in (list(authored_texts or [])
                         + list(parent_texts or [])) if t]
    if not texts:
        out["why"] = "no_authored_or_parent_text"
        return out
    if not syms:
        # TRIAL-R94-a: the template-chain class — files provably
        # outside the merged paths, but no quoted identifier parsed
        # to power M's absence proof. Not M's to skip; D's to judge
        # (the raw lines ride the question verbatim).
        out["why"] = "files_outside_no_symbols"
        return out
    joined = "\n".join(texts)
    for sym in syms:
        if _symbol_present(sym, joined):
            out["why"] = f"symbol_in_merge_power:{sym}"
            return out
    out["skip"] = True
    out["why"] = "symbols_absent_files_outside_merge_power"
    return out


_CC_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^">]+)[">]', re.MULTILINE)
_CC_INCLUDED_FROM_RE = re.compile(
    r"(?:In file included from|\bfrom)\s+([^\s:,]+):\d+",
)
_CC_INCLUDE_SCAN_MAX_BYTES = 2 * 1024 * 1024

#: The compiler's scope line, printed before the first diagnostic of a scope
#: and naming the file whose code is being compiled: ``src/f.c: In function
#: 'load':``, ``src/f.cc: In member function 'void A::g()'``,
#: ``src/f.c: At top level:``. Quoted in either style (a UTF-8 locale gives
#: the C compiler smart quotes). The include-chain line ("In file included
#: from") is the other context line: its subject is a header's own code.
_CC_SCOPE_LINE_RE = re.compile(
    r"^(?P<file>\S.*?): (?P<scope>In [a-z ]+[\u2018'][^\u2019']*[\u2019']"
    r"|In [a-z ]+|At (?:top level|global scope)):$")
#: A diagnostic or note at its location.
_CC_LOCATED_LINE_RE = re.compile(
    r"^\S.*?:\d+(?::\d+)?: (?:fatal error|error|warning|note): ")
#: A located instantiation line (C++): ``src/f.cc:4:19:   required from here``.
_CC_REQUIRED_FROM_RE = re.compile(r"^\S.*?:\d+(?::\d+)?:\s+required from\b")
#: The source and caret lines the compiler prints under a diagnostic.
_CC_CARET_LINE_RE = re.compile(r"^\s*(?:\d+|\+{3})?\s*\|")


def _resolve_cc_error_file(fp: str, repo_root: str | Path | None) -> Path | None:
    """Resolve a compiler diagnostic's file path to an existing file on disk."""
    p = Path(fp)
    if p.is_absolute():
        return p if p.is_file() else None
    if repo_root is None:
        return None
    rr = Path(repo_root)
    cand = rr / p
    if cand.is_file():
        return cand
    parts = list(p.parts)
    while parts and parts[0] in (".", ".."):
        parts.pop(0)
    if parts:
        cand = rr.joinpath(*parts)
        if cand.is_file():
            return cand
    return None


def _include_path_matches_header(
    inc: str,
    conflict_path: str,
    *,
    includer_dir: Path | None = None,
    repo_root: Path | None = None,
    quoted: bool = True,
) -> bool:
    """True when ``#include`` target ``inc`` resolves to ``conflict_path``."""
    inc_norm = inc.replace("\\", "/").strip()
    if not inc_norm:
        return False
    inc_p = Path(inc_norm)
    hdr_p = Path(conflict_path)
    if inc_p.name.lower() != hdr_p.name.lower():
        return False
    if quoted and includer_dir is not None and repo_root is not None:
        local = includer_dir / inc_norm
        if local.is_file():
            try:
                return local.resolve() == (repo_root / hdr_p).resolve()
            except OSError:
                return False
    inc_parts = tuple(
        part.lower() for part in inc_p.parent.parts
        if part not in ("", ".", "..")
    )
    hdr_parts = tuple(
        part.lower() for part in hdr_p.parent.parts
        if part not in ("", ".", "..")
    )
    if inc_parts:
        return (len(hdr_parts) >= len(inc_parts)
                and hdr_parts[-len(inc_parts):] == inc_parts)
    return True


def _include_chain_names_header(
    msg: str, conflict_path: str, build_output: str | None,
) -> bool:
    """True when ``build_output`` has a contiguous ``In file included from``
    chain immediately preceding ``msg`` that names ``conflict_path``."""
    if not build_output:
        return False
    lines = build_output.splitlines()
    target = msg.strip()
    hdr = Path(conflict_path)
    hdr_name = hdr.name.lower()
    for idx, line in enumerate(lines):
        if line.strip() != target:
            continue
        j = idx - 1
        while j >= 0:
            prev = lines[j].strip()
            if not prev:
                j -= 1
                continue
            m = _CC_INCLUDED_FROM_RE.search(lines[j])
            if not m:
                break
            inc_fp = Path(m.group(1))
            if inc_fp.name.lower() == hdr_name:
                if (str(inc_fp.parent) in ("", ".")
                        or str(hdr.parent) in ("", ".")
                        or _cc_same_directory(inc_fp, hdr)):
                    return True
            j -= 1
    return False


def _file_includes_header(
    src_file: Path,
    conflict_path: str,
    repo_root: Path | None,
    *,
    depth: int = 1,
) -> bool:
    """True when ``src_file`` (or a same-directory quoted header it includes,
    up to ``depth`` hops) includes ``conflict_path``."""
    try:
        if src_file.stat().st_size > _CC_INCLUDE_SCAN_MAX_BYTES:
            return False
        text = src_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    local_headers: list[Path] = []
    for m in _CC_INCLUDE_RE.finditer(text):
        delim, inc = m.group(1), m.group(2)
        quoted = delim == '"'
        if _include_path_matches_header(
            inc, conflict_path,
            includer_dir=src_file.parent, repo_root=repo_root, quoted=quoted,
        ):
            return True
        if depth > 0 and quoted and len(local_headers) < 24:
            hop = src_file.parent / inc.replace("\\", "/").strip()
            if hop.is_file() and hop != src_file:
                local_headers.append(hop)
    for hop in local_headers:
        if _file_includes_header(hop, conflict_path, repo_root, depth=depth - 1):
            return True
    return False


def _cc_error_includes_header(
    msg: str,
    fp: str,
    conflict_path: str,
    *,
    repo_root: str | Path | None = None,
    build_output: str | None = None,
) -> bool:
    """True when a diagnostic in ``fp`` belongs to a conflicted C/C++ header
    ``conflict_path`` because ``fp`` includes it (or GCC's include chain names
    it). Closes the header-conflict blind spot where ``ext/session/session.c``
    failing on a dropped field in ``ext/session/php_session.h`` was excused as
    ``sibling_only`` because their stems differ (php-history-0055)."""
    if not _is_compile_table_header(conflict_path):
        return False
    if _include_chain_names_header(msg, conflict_path, build_output):
        return True
    rr = Path(repo_root) if repo_root is not None else None
    src = _resolve_cc_error_file(fp, rr)
    if src is None:
        return False
    return _file_includes_header(src, conflict_path, rr, depth=1)


def _attribute_to_merged_header(
    msg: str,
    merged_paths: list[str] | set[str] | tuple[str, ...],
    repo_root: str | Path | None = None,
    build_output: str | None = None,
) -> str | None:
    """Return the unique merged C/C++ header that ``msg``'s failing file
    includes, or None if zero or multiple merged headers match."""
    matches = [
        mp for mp in merged_paths
        if _is_compile_table_header(mp)
        and _cc_attribution(
            msg, mp, repo_root=repo_root, build_output=build_output
        ) == "conflict"
    ]
    return matches[0] if len(matches) == 1 else None


def _cc_names_file(spelled: str, conflict_path: str) -> bool:
    """Whether the file a line names IS ``conflict_path`` under the build
    gate's law: equal stems in the same directory under spelling
    normalization, or a bare name on either side, where no directory can
    be compared.

    RR32-26: the stems fold like the directory tails (RR31-29 folded one
    axis and left the other) — a case-differing FILE spelling passed the
    folded directory check and failed the byte-sensitive stem check ->
    'sibling', excusing the conflict file's own error. False 'conflict' is
    the false-alarm side, the lesser evil."""
    a, b = Path(spelled), Path(conflict_path)
    if a.stem.lower() != b.stem.lower():
        return False
    if str(a.parent) in ("", ".") or str(b.parent) in ("", "."):
        return True
    return _cc_same_directory(a, b)


def _cc_context_names_file(
    msg: str,
    conflict_path: str,
    build_output: str | None,
) -> bool:
    """True when the compiler's own context ties a diagnostic located in a
    header to ``conflict_path``'s code.

    The diagnostic sits where the offending token is WRITTEN — a macro's
    definition, a template's body — which the resolution never touched.
    The compiler says whose code failed around it: in the scope line above
    the diagnostic (``src/f.c: In function 'load':`` — a macro expanded in
    that function's code), and in the instantiation lines a template error
    was "required from" (``src/f.cc:4:19:   required from here``).

    php-history-0028: a repaired call passed a pointer where a macro
    dereferences a value. The error sat in a header's macro body under the
    resolved file's own function; the gate read the location alone,
    recorded a pass on the "sibling" excuse, and the repair landed a buffer
    the tree's build rejected on the same line a second later.

    Only the diagnostic's own scope is walked: located diagnostics and
    notes, the caret lines under them and blank lines, up to the nearest
    line that is none of these. A context line is printed only as the
    prefix of the diagnostic it governs, so that line is this diagnostic's
    context. An include chain ends the walk: its subject is a header's own
    code. The tie is read for diagnostics located in a header only — a
    diagnostic in another translation unit's own source is printed with no
    context when it is that unit's first, and the scope line above it
    would be the previous unit's."""
    if not build_output:
        return False
    lines = build_output.splitlines()
    target = msg.strip()
    for idx, line in enumerate(lines):
        if line.strip() != target:
            continue
        required_from = False
        scope_file = None
        for above in reversed(lines[:idx]):
            if _CC_CARET_LINE_RE.match(above) or not above.strip():
                continue
            if _CC_LOCATED_LINE_RE.match(above):
                continue
            if _CC_REQUIRED_FROM_RE.match(above):
                req, _ = _parse_cc_error_path(above)
                if req is not None and _cc_names_file(req, conflict_path):
                    required_from = True
                continue
            scope = _CC_SCOPE_LINE_RE.match(above)
            if scope is not None:
                scope_file = scope.group("file")
            break       # the scope line, an include chain, a driver line
        if required_from or (
                scope_file is not None
                and _cc_names_file(scope_file, conflict_path)):
            return True
    return False


def _cc_attribution(
    msg: str,
    conflict_path: str,
    *,
    repo_root: str | Path | None = None,
    build_output: str | None = None,
) -> str | None:
    """RR29-19: 'conflict' | 'sibling' | None (unparseable) —
    DIRECTORY-AWARE. The old stem-only comparison classified a
    pre-existing error in a same-stem different-directory sibling
    (tools/net.c while resolving src/net.c — common in real trees) as a
    genuine in-conflict-file error: a hard failure on infrastructure
    the merge never touched, skipping the sibling-excuse path. Stem-only
    stands when either side's path carries no directory (bare names,
    some toolchain printings). RR30-44: the directory comparison is
    SPELLING-NORMALIZED (see _cc_same_directory) — absolute and
    ../-relative printings of the conflict file itself no longer
    excuse its own errors. When ``conflict_path`` is a C/C++ header and
    the failing TU includes it (or GCC's include chain names it), the
    error is attributed to ``conflict`` rather than excused as ``sibling``.
    A diagnostic located in a header is also ``conflict`` when the
    compiler's context ties it to ``conflict_path``'s code
    (:func:`_cc_context_names_file`): its location is the macro's or the
    template's home, not whose code failed."""
    fp, _line = _parse_cc_error_path(msg)
    if fp is None:
        return None
    if _cc_names_file(fp, conflict_path):
        return "conflict"
    if _cc_error_includes_header(
            msg, fp, conflict_path, repo_root=repo_root, build_output=build_output
    ):
        return "conflict"
    if (_is_compile_table_header(fp)
            and _cc_context_names_file(msg, conflict_path, build_output)):
        return "conflict"
    return "sibling"


# FU-PH15-1b: amalgamation section markers. sqlite's mksqlite3c.tcl emits
# `/************** Begin file vdbe.c ***...***/` before each source and
# `/************** End of vdbe.c ***...***/` after it — and CRITICALLY,
# it INLINES #included headers at the include site (`Include hwtime.h in
# the middle of vdbe.c`), emitting the header's own Begin INSIDE the
# includer's section and an `End of hwtime.h` when the header's text
# ends, after which the includer's code CONTINUES.
_AMALGAMATION_SECTION_RE = re.compile(r"/\*+\s*Begin file\s+(\S+?)\s*\*+\s*/")
_AMALGAMATION_END_RE = re.compile(r"/\*+\s*End of\s+(\S+?)\s*\*+\s*/")

# Bound the scan: nothing legitimately parsed on a gate path exceeds this
# (sqlite3.c today is ~10MB); the bound is a pathological-input guard.
_AMALGAMATION_MAX_BYTES = 40 * 1024 * 1024


def amalgamation_sections(file_path) -> "list[tuple[int, str]] | None":
    """FU-PH15-1b (stack semantics, revised after the PH15R rerun): the
    ``(line_number, owner_stem)`` transition series of a generated
    amalgamation, or None when the file is absent/unreadable or carries
    no markers (not an amalgamation).

    sqlite-history's build gate regenerates ``sqlite3.c`` from
    ``src/*.c`` (vdbe-compress.tcl + mksqlite3c.tcl) and compiles the
    amalgamation, so every compile error names ``sqlite3.c`` — the
    pre-continue gate's stem-keyed attribution matched nothing, four
    errors positively naming dropped both-sides lines read as
    unattributable baseline noise, and the advisory-tolerance doctrine
    shipped the buffer (sqlite-0117: the gate CAUGHT the defect and the
    continue shipped it anyway).

    The scan maintains an INCLUSION STACK: a diagnostic's owning source
    is the stack top at its line. A flat last-Begin-wins lookup is WRONG
    past the first inlined header — the first live rerun caught exactly
    that (vdbe.c's own errors ~3k lines into its section read as
    ``hwtime``, the last header inlined into vdbe.c, because vdbe.c's
    code continues after the nested ``End of hwtime.h``). An unmatched
    ``End of`` pops nothing; the EOF sentinel makes past-end lines name
    no section.
    """
    try:
        if (not file_path.is_file()
                or file_path.stat().st_size > _AMALGAMATION_MAX_BYTES):
            return None
        transitions: list[tuple[int, str]] = []
        stack: list[str] = []
        lineno = 0
        with open(file_path, "r", encoding="utf-8", errors="replace") as fh:
            for lineno, ln in enumerate(fh, 1):
                m = _AMALGAMATION_SECTION_RE.search(ln)
                if m:
                    stack.append(Path(m.group(1)).stem)
                    transitions.append((lineno, stack[-1]))
                    continue
                e = _AMALGAMATION_END_RE.search(ln)
                if e:
                    # RR29-18: pop ONLY on a name match — the pop never
                    # compared to the stack top (though the push stores
                    # exactly that stem), so a prose '/* End of test */'
                    # inside an inlined body re-parented every later
                    # diagnostic to the wrong section (the FU-PH15-1b
                    # misattribution class). An unmatched End pops
                    # nothing (the docstring's own law).
                    if stack and Path(e.group(1)).stem == stack[-1]:
                        stack.pop()
                    transitions.append(
                        (lineno, stack[-1] if stack else None))
        if not transitions:
            return None
        # EOF sentinel: a diagnostic past the file's end belongs to no
        # section (without it, the last transition would own it).
        transitions.append((lineno + 1, None))
        return transitions
    except OSError:
        return None


def amalgamation_section_stem(sections, line_no: int) -> "str | None":
    """The source stem whose amalgamation section OWNS ``line_no``
    (last transition at or before it — the stack top after that event).

    None when ``line_no`` precedes the first marker (the amalgamation's
    own preamble), falls past the EOF sentinel, or after the outermost
    ``End of`` closed every section.
    """
    cur = None
    for start, name in sections:
        if start > line_no:
            break
        cur = name
    return cur


# The Rust editions rustc accepts for ``--edition``. 2024 stabilized in Rust
# 1.85 (Feb 2025) and is the default for ``cargo new`` since, so real crates
# now commonly carry ``edition = "2024"``. Kept as a constant so inference and
# any validation share one source of truth.
_RUST_EDITIONS = ("2015", "2018", "2021", "2024")


def _infer_rust_edition(repo_root: str, path: str) -> str:
    """Infer the Rust edition from the nearest ``Cargo.toml``.

    Walks upward from ``path`` toward ``repo_root`` looking for a
    ``Cargo.toml`` with an ``edition = "X"`` field (the conventional place a
    crate declares its edition). Returns the edition string ("2015"/"2018"/
    "2021"/"2024") when found, else "2021" for a loose ``.rs`` file with no
    Cargo.toml. This matters because edition changes parsing rules (e.g. 2015
    vs 2018 module paths, ``async``, ``dyn``, 2024's ``gen`` blocks and
    tightened lints); checking with the wrong edition can produce spurious
    errors. Pure TOML-field grep — no dependency on a TOML parser, tolerant of
    comments/whitespace. Note the cargo path (the default in a cargo project)
    doesn't use this — cargo passes the correct ``--edition`` itself; this
    inference feeds only the loose-file standalone-rustc fallback. A
    relative ``path`` is anchored at ``repo_root`` (never the process CWD —
    callers pass repo-relative unit paths).

    The walk is strictly bounded by ``repo_root``: it never consults a
    manifest above the project root, so an outer workspace's edition can't
    leak in. If ``path`` is not itself under ``repo_root`` (a misconfigured
    root), no walk happens and the default edition is returned.
    """
    root = Path(repo_root).resolve()
    # A repo-relative path (the orchestrator's unit paths are repo-relative)
    # must be anchored at the root: resolving it against the process CWD
    # silently walks the wrong tree — the live harness runs from the
    # workspace, not the worktree, so every inference would miss the Cargo.toml
    # and fall to the 2021 default without ever looking wrong.
    p = Path(path)
    if not p.is_absolute():
        p = root / p
    start = p.resolve()
    # Only walk when path is under (or equal to) repo_root. A path outside the
    # root means the root is misconfigured; defaulting is the safe choice.
    try:
        start.relative_to(root)
    except ValueError:
        return "2021"
    # Walk from the file's directory up through repo_root, consulting each
    # directory's Cargo.toml. Innermost (nearest) manifest wins.
    chain: list[Path] = []
    cur = start.parent if start.is_file() else start
    while cur not in chain:
        chain.append(cur)
        if cur == root:
            break
        cur = cur.parent
        if cur in chain:
            break
    for d in chain:
        manifest = d / "Cargo.toml"
        if not manifest.is_file():
            continue
        try:
            for line in manifest.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                # "edition = \"2021\"" or edition='2018'; ignore commented lines.
                if stripped.startswith("#"):
                    continue
                if stripped.startswith("edition"):
                    _, _, rest = stripped.partition("=")
                    # RR29-15: split off an inline comment before
                    # trimming — 'edition = "2018" # pinned' left the
                    # tail glued to the quote-trim, failed the table,
                    # and the standalone-rustc fallback compiled a
                    # 2018 crate under 2021 parsing rules, MANUFACTURING
                    # spurious errors attributed to the merge.
                    rest = rest.split("#", 1)[0]
                    val = rest.strip().strip("'\"")
                    if val in _RUST_EDITIONS:
                        return val
        except OSError:
            continue
    # Loose .rs (no Cargo.toml) or no edition field: 2021 is the safest default
    # for standalone files. 2024 tightened some lints (e.g. unsafe_op_in_unsafe_fn
    # is now deny-by-default) that could spuriously fail older code checked in
    # isolation. The cargo path (the default in a cargo project) doesn't use
    # this inference at all — cargo passes the correct --edition itself.
    return "2021"


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


#: TRIAL-R41 fix 6: cargo failures that stop BEFORE a single line compiles
#: (resolution, fetch, manifest, cache state) — the harness's
#: _PROBE_ENVIRONMENTAL_PATTERNS vocabulary minus the over-broad "network"
_CARGO_PRECOMPILE_FATAL_MARKERS = (
    "failed to get ", "failed to fetch", "no matching package named",
    "registry error", "does not have a lock file", "failed to download",
    "failed to select a version", "failed to parse manifest",
    "failed to load source for dependency", "failed to verify the checksum",
    "unable to get packages", "needs to be updated but --offline",
)


def _cargo_precompile_fatals(diags) -> "set[str] | None":
    """The error messages when EVERY error is a pre-compile fatal (cargo
    never reached rustc), else None."""
    msgs = [str(getattr(d, "message", "") or "").splitlines()[0]
            for d in (getattr(diags, "errors", None) or [])
            if str(getattr(d, "message", "") or "").strip()]
    if not msgs or not all(any(m in msg for m in
                               _CARGO_PRECOMPILE_FATAL_MARKERS)
                           for msg in msgs):
        return None
    return set(msgs)


def _rust_parse_floor(source: str, repo_root: str,
                      path: str) -> "tuple[bool | None, str]":
    """TRIAL-R41 fix 6: a dependency-free PARSE of a Rust file when cargo
    cannot compile (tikv-0015 shipped a match arm spliced inside a struct
    while both cargo runs died fetching a yanked crate). rustfmt on stdin
    parses without following ``mod x;`` children or resolving a single
    name; it runs from a neutral directory (a repo's rustfmt.toml must not
    fail valid code). The declared edition first, then the others — any
    edition parsing passes (``try!`` dies under 2018+, ``async fn`` under
    2015: edition rules are compile concerns, the floor catches garbage).
    ``(None, why)`` when rustfmt is unavailable or did not run."""
    try:
        from capybase.adapters.lsp import _resolve
        rustfmt = _resolve("rustfmt")
    except Exception:  # noqa: BLE001
        rustfmt = shutil.which("rustfmt")
    if not rustfmt:
        return None, "rustfmt not available"
    declared = _infer_rust_edition(repo_root, path)
    editions = [declared] + [e for e in ("2015", "2018", "2021")
                             if e != declared]
    # RR42-29 (RF-881, the subprocess law's INPUT half): house text
    # carries lone surrogates for non-UTF-8 bytes (RR17-46) — text=True
    # encoded `input` STRICTLY and UnicodeEncodeError (a ValueError)
    # escaped the "(None, why) when rustfmt did not run" contract,
    # crashing the file gate on fix 6's own target population. CALIBRATED
    # on the live probe: rustfmt refuses non-UTF-8 input outright ("stream
    # did not contain valid UTF-8") — an ENCODING verdict, not a parse
    # one, and a parse floor that cannot read the bytes cannot certify
    # or refute their syntax: undecidable input reads (None, why).
    try:
        payload = (source or "").encode("utf-8")
    except UnicodeEncodeError:
        return None, ("rustfmt did not run: the text carries non-UTF-8 "
                      "bytes (an encoding question, not a parse verdict)")
    from capybase.process_hygiene import scratch_dir
    _rf_cwd = scratch_dir()
    first = ""
    for ed in editions:
        try:
            r = subprocess.run(
                [rustfmt, "--emit", "stdout", "--edition", ed],
                input=payload, capture_output=True, timeout=120,
                cwd=_rf_cwd)
        except Exception:  # noqa: BLE001 — the did-not-run contract
            return None, "rustfmt did not run"
        if r.returncode == 0:
            return True, ""
        if not first:
            stderr = (r.stderr or b"").decode("utf-8", "replace")
            first = next((ln for ln in stderr.splitlines()
                          if ln.startswith("error")),
                         stderr.strip()[:200])
    return False, first[:200]


class VerificationEngine:
    def __init__(self, validators: list[Validator], config: ValidationConfig) -> None:
        self.validators = validators
        self.config = config
        # The reader of a file's pristine side texts for the validators
        # that need it (BraceDepthValidator). Attached by the orchestrator
        # (the merge index is its to read); None leaves them silent.
        self.pristine_sides_of: "Callable[[str], list[str] | None] | None" = None
        # Sprint-19 P3: session build economics. Attached at construction
        # (optionally re-attached by the orchestrator with a journaling
        # event sink); verify_file consults it before running full builds.
        self.build_state = BuildStateTracker()

    def _probe_journal(self, event: str, payload: dict) -> None:
        """Where the verification probes' own failures are said: the
        build state's sink, which the orchestrator wires to the journal.
        An engine built without build state says nothing."""
        _bs = getattr(self, "build_state", None)
        if _bs is not None:
            _bs.emit(event, payload)

    @classmethod
    def default(
        cls,
        config: ValidationConfig,
        extra_validators: list[Validator] | None = None,
    ) -> "VerificationEngine":
        # Phase A: per-unit validators. Each validates the candidate in
        # isolation against the unit's marker span. The whole-file checks
        # (no_markers, syntax) used to live here too, but they spliced into
        # ``unit.original_worktree_text`` — which still holds the *other*
        # units' raw marker blocks — so they were unsatisfiable for any
        # non-last unit and could never catch cross-unit errors. They now run
        # in Phase B (``verify_file``) against the fully-spliced file.
        validators: list[Validator] = [
            NonEmptyResolutionValidator(),
            NoConflictMarkersValidator(),
            ExactSpliceScopeValidator(),
            BraceDepthValidator(),
            AstPreservationValidator(),
            PreservationHeuristicValidator(),
            BothSidesRepresentedValidator(),
            IntentCoverageValidator(),
            UnattributedCodeValidator(),
            ObligationValidator(),
            NeedsHumanValidator(),
        ]
        # Per-unit syntax checks (CEGIS loop hardening): surface a code syntax
        # error (malformed format!, unclosed bracket, bad indent) as a hard
        # failure that seeds PROMPT_REPAIR, so the model sees the compile error
        # and the broken candidate on the first retry. Distinct from
        # require_syntax_if_supported (which gates the Phase B whole-file check):
        # the per-unit check is OPT-OUT via enable_per_unit_syntax_check so the
        # hermetic suite (whose fake clients produce partial snippets) can
        # disable it without disabling Phase B.
        if config.enable_per_unit_syntax_check:
            validators.append(PythonSyntaxValidator())
            validators.append(RustSyntaxValidator())
            validators.append(CcsSyntaxValidator())
        # Extra validators (e.g. the opt-in VerifierModelValidator) are appended
        # so they run last — after the cheap structural checks. This keeps the
        # rank-order validation loop cheap for structurally-invalid candidates
        # and only pays the LLM critic call for candidates worth judging.
        if extra_validators:
            validators.extend(extra_validators)
        # The VeriGuard policy gate is deterministic and dependency-free (stdlib
        # ast, no client), so the engine's own factory wires it when the config
        # enables it — unlike the VerifierModelValidator, which needs an LLM
        # client and is therefore registered by the orchestrator. No rules → the
        # gate is a no-op even when enabled, so registering it is harmless.
        if config.enable_policy_gate and config.policy_rules:
            validators.append(PolicyGateValidator())
        # LLM code-smell checks: same shape as the policy gate —
        # deterministic, dependency-free (stdlib ast), so the factory wires it
        # when enabled. A cheap pre-test quality filter.
        if config.enable_code_smell_checks:
            validators.append(CodeSmellValidator())
        return cls(validators, config)

    def register(self, validator: Validator) -> None:
        """Append a validator at the end of the chain (runs last)."""
        self.validators.append(validator)

    def verify(
        self, unit: ConflictUnit, candidate: CandidateResolution, *,
        fast_verify: bool = False,
    ) -> VerificationResult:
        ctx = VerificationContext(
            unit=unit, candidate=candidate, config=self.config,
            repo_root=self.config.repo_root or "",
            pristine_sides_of=self.pristine_sides_of,
        )
        hard: list[VerificationFailure] = []
        warnings: list[VerificationWarning] = []
        features: dict[str, float | int | str | bool] = {}
        # Conflict feature spine: seed the aggregated features
        # with the pre-resolution characteristics recorded at extraction. This is
        # the unified input vector for the calibration flywheel / any learned
        # router — stable across validators and present even when all validators
        # pass (so accepted merges are still labeled with their inputs). Validator
        # features are merged on top and never overwrite these conflict-level keys.
        cf = (unit.structural_metadata or {}).get("conflict_features")
        if isinstance(cf, dict):
            for k, val in cf.items():
                features[k] = val
        # fast_verify: skip expensive validators (AST parser, gcc subprocess,
        # LLM critic) for deterministic-rule candidates. These validators exist
        # to catch LLM defects (hallucinated entities, syntax errors). A
        # deterministic rule provably preserves structure — the full gauntlet is
        # redundant. The whole-file Phase 2 build gate still validates the final
        # output. On large files (25K lines), this cuts per-unit verify from
        # ~20s to ~0.1s. Only the cheap O(n) validators run.
        _fast_skip = frozenset({
            "ast_preservation", "preservation_heuristic", "both_sides_represented",
            "intent_coverage", "unattributed_code", "obligation",
            "needs_human", "verifier_model",
            "future_obligation", "rust_syntax", "ccs_syntax", "python_syntax",
        })
        for v in self.validators:
            if fast_verify and (
                v.name in _fast_skip
                or v.name.startswith("verifier_model")
            ):
                continue
            res = v.verify(ctx)
            for k, val in res.features.items():
                # Conflict-level spine keys (seeded above) take precedence so a
                # validator can't clobber the stable input vector.
                if k not in features:
                    features[k] = val
            if res.passed:
                continue
            # severity gating: only some validators are enabled by config.
            if not _enabled_for(self.config, v.name):
                continue
            sev = res.severity
            if sev == "error":
                hard.append(
                    VerificationFailure(
                        validator=res.name,
                        severity="error",
                        message=res.message,
                        detail=res.detail,
                    )
                )
            else:
                warnings.append(
                    VerificationWarning(
                        validator=res.name, message=res.message, detail=res.detail
                    )
                )
        # Categorize the one-side-copy heuristic severity per config.
        passed = len(hard) == 0
        features["hard_failure_count"] = len(hard)
        features["warning_count"] = len(warnings)
        return VerificationResult(
            candidate_id=candidate.candidate_id,
            unit_id=unit.unit_id,
            passed=passed,
            hard_failures=hard,
            warnings=warnings,
            features=features,
        )

    # ------------------------------------------------------------------
    # Phase B: whole-file validation against the fully-spliced file.
    # ------------------------------------------------------------------

    def verify_file(
        self,
        path: str,
        language: str | None,
        original: str,
        resolutions: list[tuple[tuple[int, int], str]],
        *,
        repo_root: str = ".",
        whole_text: str | None = None,
        pristine_side_texts: list[str] | None = None,
        whole_is_pristine_side: bool = False,
    ) -> VerificationResult:
        """Validate the file after *all* units in it have been resolved.

        Splices every resolution into ``original`` (offset-correctly, in
        reverse line order) and runs the checks that only make sense on a
        complete file: no leftover conflict markers anywhere, and — for
        supported languages — a compile/syntax check on the real final text.

        This is the only place that can catch cross-unit errors (e.g. two
        hunks both defining the same symbol, or a syntax error that only
        appears when two resolutions are adjacent). The per-unit Phase A
        validators structurally cannot, because each only ever sees one
        block spliced into a file whose other blocks are still raw markers.

        When LSP diagnostics are enabled, this also runs pyright/rust-analyzer
        on the fully-spliced file and rejects candidates that introduce NEW
        type/compile errors (errors absent from the pre-conflict baseline).
        ``repo_root`` is the cwd for the tool (needed for cargo projects and
        locating shadow test files).

        ``whole_text`` (when provided) overrides the splice: the caller has
        already produced the final file text (e.g. after ``file_linker``
        import dedup) and wants THAT text validated — not a re-splice from
        ``resolutions``. Mirrors the whole-file-span branch below. Without
        it, a caller that dedups the spliced buffer would see its dedup
        silently discarded (verify_file re-splices the un-deduped spans).

        ``whole_is_pristine_side`` states that ``whole_text`` is one of the
        file's pristine sides, verbatim, or a side-derived whole — the
        side's own text plus content taken verbatim from the file's other
        side (the F1 tier-2 micro-repair's patched side). Nothing in such
        a text is merge-introduced, so it is its own baseline for the
        duplicate-definition and unreachable-code checks whatever
        ``original`` holds — the probe seats hand the marker-bearing
        original so the diagnostic delta can compare against the
        pre-conflict file, and that original is the base with its conflict
        regions blanked, which carries fewer rows of every name the regions
        repeat. A ``whole_text`` that is itself one of
        ``pristine_side_texts`` needs no separate statement. This keyword
        feeds those two checks and the two diagnostics checks beside them
        (LSP, clippy) alone: ``pristine_side_texts`` also feeds the brace
        doctrine and the repair rungs that borrow from a side.
        To the duplicate-definition check the sides are a baseline too: a
        name a side's own file already carries in several rows is not
        introduced by the merge. To the two diagnostics checks likewise —
        LSP, clippy: an error a side's own file already carried is not
        introduced by the merge (each side is one more run of the tool).

        Returns the same ``VerificationResult`` shape so ``RiskEngine.decide``
        and the orchestrator consume it unchanged. ``unit_id``/``candidate_id``
        are file-scoped (``<path>:file``) since this result is not tied to one
        candidate.
        """
        file_id = f"{path}:file"
        hard: list[VerificationFailure] = []
        features: dict[str, float | int | str | bool] = {}

        if whole_text is not None:
            # Caller-provided final text (e.g. post file_linker dedup). Bypass
            # the splice so the validated text matches what gets written to
            # disk. See orchestrator's file_linker dedup call sites.
            whole = whole_text
        elif not resolutions:
            whole = original
        elif _has_whole_file_span(resolutions):
            # A whole-file unit (modify/delete) has marker_span=None: the
            # resolved text IS the file, there is nothing to splice. An empty
            # text means the resolution accepts the deletion (the file goes
            # away); a non-empty text is the keeper's full content. Splicing
            # would crash on the None span, so use the resolved text directly.
            whole = resolutions[0][1]
        else:
            whole = splice_all_resolutions(original, resolutions)

        # S30-151a: THE PRE-REPAIR SNAPSHOT. The coherence repairs below
        # mutate ``whole`` in place on their own balance metrics, never
        # compiler-verified; when a mutation DAMAGES a compiling buffer
        # (duckdb-0139: the delimiter repair removed a line to fix a "()"
        # imbalance, leaving a reference uninitialized at 90:91) the damage
        # rides the syntax stage's failure and the repaired text out via
        # resolved_text. This snapshot anchors every mutation site for the
        # revert adjudication at the R1 guard — one copy, taken before any
        # repair can touch the buffer.
        _pre_repair_whole = whole

        # Whole-file marker check — now meaningful: no sibling blocks remain.
        leaked = contains_markers(whole)
        features["whole_file_markers_remaining"] = int(leaked)
        if leaked and self.config.require_no_markers:
            hard.append(
                VerificationFailure(
                    validator="whole_file_markers",
                    severity="error",
                    message="whole file still contains conflict markers after splice",
                    detail={},
                )
            )

        # Post-splice brace-balance gate (Fix #2a — multi-hunk coherence): a
        # cheap structural check that catches the common cross-unit failure where
        # individually-valid resolutions, when spliced together, produce an extra
        # or missing brace (e.g. a candidate closes a block the original already
        # closes). This runs BEFORE the expensive cargo/py_compile cycle, so a
        # brace mismatch is caught in milliseconds instead of 3× 30s cargo runs.
        # The divergence line is recorded in detail for attribution + feedback.
        # Reported under the "syntax" validator name (it IS a syntax error) so
        # the existing test assertions and the risk/retry path treat it uniformly.
        # F2b-ordered (s27-extend): the pristine exemption must precede ANY
        # repair mutation. Previously the repairs ran first and the exemption
        # only cleared the failure — but `whole` was already corrupted, so
        # the syntax check ran on repaired-garbage and failed (axum-0019:
        # the literal repair appended a stray quote to a PRISTINE side,
        # "coherence repair applied without compiler verification", and the
        # whole-side probes declined a compiling side).
        _pristine_imbalanced = bool(pristine_side_texts) and any(
            _brace_imbalance_line(t, language) is not None
            for t in pristine_side_texts)
        if (language in DUPLICATE_CHECK_LANGUAGES
                and self.config.require_syntax_if_supported
                and not _pristine_imbalanced):
            imbalance_line = _brace_imbalance_line(whole, language)
            if imbalance_line is not None:
                # Sprint-21 coherence-repair rung: before failing, attempt the
                # DETERMINISTIC repair ladder on the spliced buffer (the
                # perfect-buffer class — 0034/0049 stray '}', 0014 missing '}'
                # at sim 0.999 — dies here). The repair functions are the same
                # ones the unit-level fallback uses; re-validate after.
                _repaired = _try_balance_braces(whole, language)
                if _repaired is None:
                    _repaired = _try_balance_braces_iterated(
                        whole, language)
                if _repaired is not None and _brace_imbalance_line(
                        _repaired, language) is None:
                    whole = _repaired
                    imbalance_line = None
                    features["coherence_repair_applied"] = True
            # Sprint-22 pre-eval item 2: unterminated string/char literal
            # (0034's exposed defect — 'missing terminating ' character').
            # Runs after (and independently of) the brace repair: a
            # quote-parity fix doesn't affect brace balance.
            _lit_repaired = _try_repair_string_literal(whole, language)
            if _lit_repaired is not None and _lit_repaired != whole:
                whole = _lit_repaired
                features["coherence_repair_applied"] = True
                # re-check braces after the literal fix (content changed)
                imbalance_line = _brace_imbalance_line(whole, language)
                if imbalance_line is not None:
                    _repaired = _try_balance_braces(whole, language)
                    if _repaired is not None:
                        whole = _repaired
                        imbalance_line = None
            # s23 mixed-delimiter repair: parens/brackets get the same
            # rung treatment braces do (zenodo-0085: unmatched ')' got zero
            # repair attempts — the brace rung's remit is {} only).
            if imbalance_line is None and _delimiter_imbalance_line(whole, language) is not None:
                _del_repaired = _try_repair_delimiter(whole, language)
                if (_del_repaired is not None
                        and _delimiter_imbalance_line(_del_repaired, language) is None
                        and _brace_imbalance_line(_del_repaired, language) is None):
                    whole = _del_repaired
                    features["coherence_repair_applied"] = True
            if imbalance_line is not None and pristine_side_texts:
                # F2 (s27): the oracle-shares doctrine at the coherence gate.
                # The brace counter is preprocessor-blind — select.c's braces
                # inside #if branches read as imbalance while gcc compiles
                # clean. When a PRISTINE side text fails the same counter,
                # the file's brace count is intrinsically unreliable and the
                # check cannot attribute anything to the merge: downgrade to
                # a feature and let the real build gate decide.
                if any(_brace_imbalance_line(t, language) is not None
                       for t in pristine_side_texts):
                    features["coherence_check_inconclusive"] = True
                    imbalance_line = None
            if imbalance_line is not None:
                # Fix #1 — enrich the message with the brace delta so the model
                # knows WHICH kind of imbalance it is (extra `}` vs unclosed `{`),
                # not just "unbalanced". The classification matches
                # _try_balance_braces: walk the cleaned depth to see whether it
                # goes negative (extra close) or ends positive (unclosed open).
                cleaned_for_msg = _strip_strings_comments(whole, language)
                _d = 0
                _went_neg = False
                for _cl in cleaned_for_msg:
                    for _ch in _cl:
                        if _ch == "{":
                            _d += 1
                        elif _ch == "}":
                            _d -= 1
                            if _d < 0:
                                _went_neg = True
                if _went_neg:
                    _delta_desc = f"extra closing brace — depth went negative (remove a stray '}}' near line {imbalance_line + 1})"
                elif _d > 0:
                    _delta_desc = f"missing closing brace — {_d} unclosed '{{' (add {_d} '}}' before line {imbalance_line + 1})"
                else:
                    _delta_desc = "brace mismatch"
                hard.append(
                    VerificationFailure(
                        validator="syntax",
                        severity="error",
                        message=(
                            f"splice coherence: unbalanced braces at line "
                            f"{imbalance_line + 1} ({_delta_desc})"
                        ),
                        detail={"brace_imbalance_line": imbalance_line + 1},
                    )
                )
                # Skip the expensive cargo/py_compile cycle — the brace mismatch
                # already explains the failure; the repair feedback is richer when
                # it points at the divergence line directly.
                features["syntax_checked"] = True
                features["syntax_passed"] = False
                features["hard_failure_count"] = len(hard)
                features["warning_count"] = 0
                return VerificationResult(
                    candidate_id=file_id, unit_id=file_id, passed=False,
                    hard_failures=hard, features=features,
                )

        # Preprocessor balance check for C/C++: catches missing #endif, broken
        # #ifdef guards, and #else without matching #if. Build-pass can't detect
        # these when the region is platform-guarded (e.g. #ifdef SQLITE_MUTEX_W32
        # stripped on Linux, hiding conflict markers inside the region).
        if is_c_family(language) and self.config.require_syntax_if_supported:
            pp_line = _preprocessor_imbalance_line(whole)
            if pp_line is not None:
                # Sprint-21 coherence-repair rung (preprocessor arm —
                # sqlite-0040's #endif class).
                _pp_decline: list = []
                _repaired_pp = _try_balance_preprocessor(
                    whole, decline=_pp_decline)
                if _repaired_pp is not None and _preprocessor_imbalance_line(
                        _repaired_pp) is None:
                    whole = _repaired_pp
                    pp_line = None
                    features["coherence_repair_applied"] = True
                _pp_decline_reason = (_pp_decline[-1] if _pp_decline else None)
            if pp_line is not None:
                hard.append(
                    VerificationFailure(
                        validator="syntax",
                        severity="error",
                        message=(
                            f"splice coherence: unbalanced preprocessor directives "
                            f"at line {pp_line + 1} (missing #endif or extra #endif)"
                        ),
                        detail={
                            "preprocessor_imbalance_line": pp_line + 1,
                            # S28-141: the single-edit balancer DECLINED this
                            # shape (truncated-slice guard, shared-line
                            # directive, multiple imbalances). Recorded so
                            # the census can count repair-eligible vs
                            # genuinely-ambiguous imbalance failures.
                            "preprocessor_repair_declined": True,
                            # S28-262: WHICH guard declined — the classified
                            # shape the extension targets (php-0005's
                            # whack-a-mole moved the imbalance and declined
                            # with no reason recorded; now every decline
                            # names its guard).
                            "preprocessor_repair_decline_reason": (
                                _pp_decline_reason),
                        },
                    )
                )
                features["syntax_checked"] = True
                features["syntax_passed"] = False
                features["hard_failure_count"] = len(hard)
                features["warning_count"] = 0
                return VerificationResult(
                    candidate_id=file_id, unit_id=file_id, passed=False,
                    hard_failures=hard, features=features,
                )

        # R2 (sprint-22): exact-duplicate `use` dedup (rust) — union-merged
        # re-export lists carrying the same use line twice die on "defined
        # multiple times". Runs before the syntax stage so the compiler
        # validates the deduped text; rides the coherence_repair_applied
        # feature so R1's propagation + fail-closed guard cover it.
        if language == "rust" and self.config.require_syntax_if_supported:
            _deduped = _dedup_rust_use_statements(whole)
            if _deduped is not None:
                whole = _deduped
                features["coherence_repair_applied"] = True
                # IC3: a DELETION that changes name resolution — never
                # certifiable by a parse (see the R1 guard).
                features["coherence_repair_semantic"] = True

        # Syntax check on the real, fully-spliced file.
        syntax_checked = False
        syntax_ok = True
        # RR39-22: initialized for EVERY language path — the s27-71
        # setdefault below reads it, and a c-family-only binding
        # NameError'd every other branch. The flag itself is the
        # s27-72 UNKNOWN contract: a vanished oracle is neither a
        # pass nor a fail.
        _cc_syntax_unknown = False
        _rs_syntax_unknown = False   # RR39-22: the rust face
        if language == "python":
            after_errs = _py_compile_errors(whole)
            baseline_errs = (
                _py_compile_errors(_blank_markers(original, "python"))
                if contains_markers(original) else []
            )
            if after_errs is None or baseline_errs is None:
                # UNKNOWN is not pass (the rust face's answer to the same
                # shape): the oracle never finished, and mapping that to
                # "no error" stamped a pass nothing produced — a repair
                # seat accepting on the boolean would take an edit on an
                # oracle that never ran. Abstain from the delta.
                syntax_checked = False
                features.pop("syntax_passed", None)
                features["syntax_outcome"] = "unknown"
            else:
                syntax_checked = True
                # No-worse-than-before delta (#7): compare the candidate's
                # py_compile errors against the blanked-baseline's, so a merge
                # is rejected only for a syntax error IT introduces — not a
                # pre-existing one outside the conflict region. The delta is
                # ONLY trusted when the baseline compiles cleanly: if the
                # blanked conflict itself has errors (e.g. two top-level
                # ``return`` statements from juxtaposed sides — the
                # cross-unit case), we can't tell pre-existing from
                # merge-introduced, so we fall back to the strict floor (any
                # candidate error fails).
                if baseline_errs:
                    # Baseline itself is broken → can't delta safely → strict floor.
                    new_errs = after_errs
                else:
                    new_errs = compute_diagnostic_delta(baseline_errs, after_errs)
                syntax_ok = not new_errs
                features["syntax_new_error_count"] = len(new_errs)
                if new_errs and self.config.require_syntax_if_supported:
                    hard.append(
                        VerificationFailure(
                            validator="syntax",
                            severity="error",
                            message=f"py_compile: {len(new_errs)} new error(s): "
                            + "; ".join(new_errs[:3]),
                            detail={"new_errors": new_errs[:5]},
                        )
                    )
        elif language == "rust":
            # Rust verification is crate-aware, not file-isolated. Standalone
            # ``rustc`` on a single file can't resolve ``crate::`` / ``super::``
            # paths, so it FALSE-POSITIVES on virtually every non-crate-root
            # file (any leaf that does ``use crate::config::Config`` fails with
            # E0432 even when the merge is correct). The only correct check is
            # against the whole crate via ``cargo check``, which the existing
            # RustAnalyzerRunner._check_cargo already does (writes the resolved
            # source to the real path, runs cargo, parses JSON diagnostics).
            #
            # Strategy: prefer cargo (default-on, no flag needed) for any Rust
            # file inside a Cargo project. Only fall back to standalone rustc
            # for a loose ``.rs`` with no Cargo.toml (single-file scripts, the
            # rust-uu fixture). A missing tool → "not checked" (never a false
            # failure). This mirrors Python's always-on py_compile but uses the
            # crate context Rust requires.
            from capybase.adapters.lsp import (
                _has_cargo_manifest,
                _resolve,
                nearest_cargo_manifest_dir,
            )

            # A Rust file is "in a cargo project" when EITHER the repo root has a
            # manifest (single-crate layout) OR the file sits under a member
            # crate's manifest (workspace layout, where each crate lives in a
            # subdir). The latter is the common case `_has_cargo_manifest` alone
            # misses — without it, a workspace leaf (``di-core/src/.../foo.rs``
            # doing ``use crate::tools::...``) falls back to standalone rustc,
            # which false-positives on ``crate::`` paths (E0433) and triggers a
            # phantom repair loop on a correct merge.
            used_cargo = False
            cargo_repaired = None
            in_cargo = (
                _has_cargo_manifest(repo_root)
                or nearest_cargo_manifest_dir(repo_root, path) is not None
            )
            cargo_attempted = bool(in_cargo and _resolve(self.config.cargo_path))
            if cargo_attempted:
                used_cargo, cargo_repaired = self._run_cargo_syntax_check(
                    path, original, whole, repo_root, hard, features
                )
            if used_cargo:
                if cargo_repaired is not None:
                    # S30-115: the use rung's validated repair rides
                    # out as the file's text (R1's law — the caller
                    # writes what was actually validated; resolved_text
                    # carries it via coherence_repair_applied).
                    whole = cargo_repaired
                syntax_checked = features.get("syntax_checked", False)
                syntax_ok = features.get("syntax_passed", True)
            elif not cargo_attempted:
                # Loose .rs (no Cargo.toml) or cargo absent: standalone rustc is
                # the only option and is correct here (no crate paths to resolve).
                rustc = _resolve(self.config.rustc_path)
                _rs_syntax_unknown = False
                rust_compile_ms = None
                if rustc is not None:
                    syntax_checked = True
                    edition = self.config.rust_edition or _infer_rust_edition(
                        repo_root, path
                    )
                    import time as _ev_time
                    _ev_t0 = _ev_time.perf_counter()
                    try:
                        ok, msg = _compile_rust(
                            whole, rustc_path=rustc, edition=edition
                        )
                    except FileNotFoundError:
                        ok = True  # tool vanished between resolve & run → skip
                        msg = "rustc not available; syntax not checked"
                        _rs_syntax_unknown = True  # UNKNOWN is not pass (P3-slice)
                    finally:
                        rust_compile_ms = int(
                            (_ev_time.perf_counter() - _ev_t0) * 1000)
                    if "not checked" in (msg or ""):
                            # _compile_rust's own undecidable-location
                            # paths — UNKNOWN is not pass.
                            _rs_syntax_unknown = True
                    # E2 (sprint-23): include_str!/include_bytes! resolve
                    # relative to the ORIGINAL file's directory; a temp-copy
                    # compile cannot see them (axum-0005/0033: include_str'd
                    # docs read as /tmp/../docs/... — a false gate failure).
                    # Undecidable at this location: never a failure here.
                    if re.search(  # RR39-21: whitespace between the name and `!`
                      # (`include_str !(…)`) is valid Rust tokenization
                      r"include_(?:str|bytes)\s*!\s*\(", whole):
                        ok = True
                        msg = ("rustc standalone: include_str/include_bytes "
                               "undecidable from a temp copy; not checked")
                        _rs_syntax_unknown = True  # location-undecidable
                    # Standalone rustc on a loose .rs can't resolve crate::
                    # / super:: paths (no Cargo.toml context), so it FALSE-
                    # POSITIVES on E0432/E0433 for any correct file that does
                    # ``use crate::...``. These are exactly the codes
                    # rust_suppress_codes is meant to drop (undecidable
                    # standalone); suppress them here so a correct merge isn't
                    # rejected + cycled on a phantom crate-path error. The
                    # cargo path (when a real crate is available) already
                    # suppresses them via compute_diagnostic_delta.
                    if not ok:
                        suppress = set(self.config.rust_suppress_codes or [])
                        if suppress and any(
                            f"[{code}]" in msg for code in suppress
                        ):
                            ok = True  # suppressed: undecidable standalone
                            msg = (
                                f"rustc standalone: suppressed crate-path "
                                f"error(s) per rust_suppress_codes (undecidable "
                                f"without a crate context): {msg[:80]}"
                            )
                    syntax_ok = ok
                    if not ok and self.config.require_syntax_if_supported:
                        hard.append(
                            VerificationFailure(
                                validator="syntax",
                                severity="error",
                                message=msg,
                                detail={"edition": edition},
                            )
                        )
                features["syntax_checked"] = syntax_checked
                # s27-72 (sixth pass): the tool-absent paths leave the local
                # syntax_ok=True init — record the UNKNOWN contract, not a pass
                # no oracle produced (the explicit unknown arms below still
                # override for their shapes).
                if syntax_checked:
                    features["syntax_passed"] = syntax_ok
                else:
                    features.pop("syntax_passed", None)
                    features.setdefault("syntax_outcome", "unknown")
                features["syntax_scope"] = "file"
                if rustc is not None:
                    features["syntax_tool"] = _tool_version(rustc)
                if rust_compile_ms is not None:
                    features["syntax_duration_ms"] = rust_compile_ms
                if _rs_syntax_unknown:
                    # UNKNOWN is not pass: the oracle never produced a
                    # verdict. syntax_passed is ABSENT (not True) — consumers
                    # withhold credit; risk adds the unknown bump explicitly.
                    features.pop("syntax_passed", None)
                    features["syntax_outcome"] = "unknown"
            else:
                # Cargo was attempted and gave no verdict: a run that timed
                # out, a declined write, a runner that could not be built. The
                # abstention stands — an undecidable delta abstains, never
                # fails. The standalone re-judge this arm used to fall into
                # cannot resolve crate paths: it hard-fails a correct leaf on
                # E0432/E0433 and starts a phantom repair loop on it, or with
                # those codes suppressed it passes a broken import.
                syntax_checked = False
                features["syntax_checked"] = False
                features.pop("syntax_passed", None)
                features["syntax_outcome"] = "unknown"
                features["syntax_scope"] = "file"
        elif is_c_family(language):
            # UNKNOWN is not pass (P3-slice): the vanished-tool path marks it
            # (the init itself moved to the dispatch head — RR39-22).
            # S30-4a: the infra-signature abstention state (None when the
            # build gate never abstained) — the probe census reads it at
            # the branch tail.
            _build_infra_abstain: str | None = None
            # C/C++ whole-file verification. One oracle: a compile command
            # the project itself defines —
            #
            # 1. the compile database's entry for the file (``-fsyntax-only``
            #    under the project's own flags), when there is one; else
            # 2. the user-supplied build command (``cc_build_command``): write
            #    the resolved file to its real path in the repo and run the
            #    build (make/cmake) there — the authentic whole-tree oracle,
            #    which resolves sibling ``#include`` headers the way the
            #    project does. Mirrors the cargo/clippy save-write-restore
            #    dance.
            #
            # With neither, the file is REFUSED (the arm below): a single
            # file compiled alone is a syntax check at best and was never
            # able to answer whether the file builds in its project. The
            # only single-file compile left in this arm is the syntax
            # pre-check ahead of a full build — a parse failure there saves
            # the build, and its pass decides nothing.
            #
            # No semantic filter on the verdicts: the whole file has full
            # translation-unit context, so an undeclared identifier IS a real
            # defect (mirrors how the cargo path doesn't suppress E0432).
            #
            # A failing build is the file's failure whatever it failed on.
            # A tree whose build system is not there is a misconfigured
            # project — the build's own words go back as the verdict, and
            # nothing reads the output to excuse the failure. Whether the
            # build command reaches this file at all is the project's
            # responsibility; the gate can only report what it exits with.
            build_cmd = self.config.cc_build_command or ""
            # Build-target narrowing: if a target template is configured,
            # compile ONLY the conflict file's translation unit instead of
            # the full project build. This cuts build verification from ~54s
            # (full make) to ~2-5s (single object), critical for sqlite
            # cases where the full build blows the case timeout. Falls back
            # to the full build if the target rule doesn't exist. The
            # narrowing is the template derivation's (_template_build_command):
            # a header is never narrowed, and a template that does not
            # format leaves the full command standing.
            target_tmpl = getattr(self.config, "cc_build_target_template", "") or ""
            _narrowed = _template_build_command(target_tmpl, path)
            if _narrowed is not None:
                build_cmd = _narrowed
            # Compile_commands.json fast path: if the repo has a
            # compile_commands.json (generated by cmake with
            # -DCMAKE_EXPORT_COMPILE_COMMANDS=ON), look up the exact compile
            # command for this file and run it with -fsyntax-only. This gives
            # the correct -I paths, -D defines, and -std flags without running
            # the full build (75s → 2-5s). Falls back to the build command if
            # the file isn't in compile_commands.json or the compile fails.
            _cc_result = _try_compile_commands(
                repo_root, path, whole, language, original_text=original)
            _cc_skip_build = False
            # A compile_commands VERDICT (either way) is the file's
            # oracle: the project's own flags decided. The cc-FAIL →
            # full-build fallthrough stays (deliberate: better
            # diagnostics from the build).
            _cc_done = _cc_result is not None
            if _cc_result is not None:
                _cc_ok, _cc_msg = _cc_result
                syntax_checked = True
                syntax_ok = _cc_ok
                # The tool stamp names the oracle that decided. The
                # build branch re-stamps over it when it runs (it then
                # owns the final verdict).
                features["syntax_tool"] = "compile_commands"
                if _cc_ok:
                    features["syntax_checked"] = True
                    features["syntax_passed"] = True
                    _cc_skip_build = True  # skip the full build
                elif not build_cmd:
                    # With no build to supersede it, the cc failure IS
                    # the verdict: append it as a hard failure.
                    features["syntax_checked"] = True
                    if self.config.require_syntax_if_supported:
                        hard.append(
                            VerificationFailure(
                                validator="syntax",
                                severity="error",
                                message=_cc_msg
                                or "compile_commands.json: failed",
                                detail={"source": "compile_commands"},
                            )
                        )
                # If _cc_ok is False and a build command exists, fall
                # through to the full build below (which may reveal
                # cross-file issues or better diagnostics).
            if not _cc_skip_build and build_cmd:
                import time as _bs_time

                _bs = getattr(self, "build_state", None)
                # Full build vs targeted per-file build (make {stem}.o):
                # only FULL builds degrade the session — a targeted
                # timeout says the .o has deep dependencies, not that the
                # tree can't finish under any cap we're willing to pay.
                _is_full_build = not target_tmpl
                target_path = Path(repo_root) / path
                # temp_worktree_file's RR17-13 legs, inline (this branch
                # predates the helper and is too wide to re-indent into a
                # `with`): a symlink is its own state — a broken link
                # reads as not-existing, a valid link is never written
                # through; the link is unlinked for the swap and
                # re-created on restore, its bytes never riding `saved`.
                _target_is_symlink = target_path.is_symlink()
                _symlink_dest = (
                    os.readlink(target_path) if _target_is_symlink else None)
                saved = (target_path.read_bytes()
                         if target_path.exists() and not _target_is_symlink
                         else None)
                msg = ""
                _all_real_errors: list[str] = []
                _build_env = _ccache_env()

                def _single_file_syntax_check(
                    reason: str, text: str | None = None,
                ) -> tuple[bool, bool, str]:
                    """One ``-fsyntax-only`` parse of a single file: the
                    buffer, or ``text`` when given. Returns ``(failed,
                    ran, message)``.

                    A SYNTAX CHECK, never the verdict. It compiles one
                    file with no project flags, so it owns only what a
                    parse can own: the tolerances below set aside what
                    the missing translation unit explains, and its PASS
                    is not evidence that the file builds — the caller
                    that stands behind a build lets the build decide.
                    When no compiler can be run, ``ran`` is False and
                    nothing is concluded either way.

                    Pre-existing parse errors (the sqlite-0039 lemon-
                    template class) are excused when the ORIGINAL
                    conflicted text fails identically — the merge
                    introduced nothing.
                    """
                    from capybase.adapters.lsp import _resolve as _resolve_cc_fb
                    _text = whole if text is None else text
                    _cc_name_fb, _std_fb, _suffix_fb = _cc_fallback_profile(
                        language, path, _text, self.config)
                    _cc_fb = _resolve_cc_fb(_cc_name_fb)
                    if _cc_fb is None:
                        return False, False, (
                            f"{reason}: no compiler for the syntax check")
                    _inc_fb = [str(repo_root)]
                    _fdir = (Path(repo_root) / path).parent
                    if str(_fdir) != str(repo_root):
                        _inc_fb.append(str(_fdir))
                    try:
                        ok_fb, msg_fb = _compile_ccs(
                            _text, cc_path=_cc_fb, std=_std_fb,
                            suffix=_suffix_fb, include_paths=_inc_fb,
                        )
                    except FileNotFoundError:
                        # the compiler vanished between resolve and run:
                        # the check did not run, so it concludes nothing
                        # (neither a failure nor a pass)
                        return False, False, (
                            "compiler vanished before the syntax check")
                    if not ok_fb and _CCS_SEMANTIC_RE.search(msg_fb):
                        return False, True, (
                            f"syntax check: semantic pattern skipped "
                            f"({msg_fb[:50]})")
                    # this parse adds no -Werror itself: only an
                    # explicit [-Werror=…] tag is a promotion here
                    if not ok_fb and _is_cc_werror_warning(msg_fb):
                        return False, True, (
                            f"syntax check: -Werror skipped ({msg_fb[:50]})")
                    if not ok_fb and original:
                        # sqlite-0039 (lemon-template class): the file is
                        # not valid C by construction; the ORIGINAL
                        # conflicted text fails with the same FIRST
                        # error. The merge introduced nothing.
                        try:
                            _bok, _bmsg = _compile_ccs(
                                original, cc_path=_cc_fb, std=_std_fb,
                                suffix=_suffix_fb, include_paths=_inc_fb)
                        except Exception:  # noqa: BLE001
                            _bok, _bmsg = True, ""
                        _fl = _first_error_line(msg_fb)
                        if (not _bok and _fl
                                and _first_error_line(_bmsg) == _fl):
                            return False, True, (
                                f"syntax check: pre-existing parse error "
                                f"excused ({_fl[:50]})")
                    return (not ok_fb), True, msg_fb

                def _undo_damaging_repair(evidence: str) -> None:
                    """The repair-damage revert: put the pre-repair buffer
                    back as ``whole`` and on disk at its real path.

                    A coherence repair balances a buffer on its counters,
                    and counters are blind to the preprocessor: a brace
                    inside a dead branch legitimately "unbalances" them,
                    and the repair then damages live code. When the
                    single-file syntax check fails on the repaired buffer
                    and parses the pre-repair one clean, the repair is
                    undone here. The clean parse is the REASON to look,
                    never the verdict: in the pre-check world the build
                    below judges the restored text; in the abstain world
                    nothing judges it and the outcome stays unknown.

                    Clearing coherence_repair_applied leaves resolved_text
                    None, so every write-what-was-validated caller keeps
                    the pre-repair buffer it already holds; the post-syntax
                    checks below inspect the restored buffer.
                    """
                    nonlocal whole
                    whole = _pre_repair_whole
                    replace_worktree_file(
                        target_path, whole.encode("utf-8", "surrogateescape"))
                    features["coherence_repair_reverted"] = True
                    features.pop("coherence_repair_applied", None)
                    features["syntax_revert_evidence"] = evidence

                # S30-240: the build-timeout system is REMOVED — no
                # project-independent cap can know whether a tree
                # needs 3s or 3000s, and a timed-out near-oracle
                # resolution reads as GATE_UNAVAILABLE (trial-3:
                # 0039 at sim 0.99, redis at sim 1.00). Builds run
                # UNBOUNDED; the first build warms the shared
                # ccache and every later build is incremental.
                _bs_t0 = _bs_time.monotonic()
                # set by the arm below when the build's own body raised:
                # the restore then only says its own failure
                _body_exc: BaseException | None = None
                try:
                    if _target_is_symlink:
                        target_path.unlink()
                    replace_worktree_file(
                        target_path, whole.encode("utf-8", "surrogateescape"))
                    syntax_checked = True
                    # Stamp the oracle before it runs: a build that dies
                    # leaves the journal the name of the command that was
                    # to judge the buffer. (The stamp once also fenced the
                    # tail's repair-damage revert, which re-judged the
                    # pre-repair text with a single-file compile after a
                    # build failure; that arm is gone — a C/C++ buffer's
                    # revert lives in this branch, where the build judges
                    # the restored text.)
                    features["syntax_tool"] = "cc_build_command"
                    proc = None
                    # S28-345: sequenced syntax-first arbitration — a
                    # buffer that does not PARSE will not compile; the
                    # seconds-cheap single-file syntax check runs BEFORE
                    # the first full build of this content (the ordering
                    # optimization survives the timeout removal — it
                    # saves a build, not a cap). Its pass decides
                    # nothing: the build below judges the buffer. A check
                    # that cannot run is skipped, never held against the
                    # buffer — the build decides then too.
                    if (self.config.enable_syntax_preflight
                            and not target_tmpl):
                        _pf_failed, _pf_ran, _pf_msg = (
                            _single_file_syntax_check("pre-check"))
                        _pf_ok = not _pf_failed
                        if _pf_failed and features.get("coherence_repair_applied"):
                            # The repair-damage revert, beside the only
                            # check that can see the damage. The pre-repair
                            # buffer gets the same check; when it parses
                            # clean, the repair is undone and the BUILD
                            # below judges the restored text. (The revert
                            # used to live in the tail, re-checking the
                            # pre-repair text with a single-file compile
                            # and returning passed=True on its word — the
                            # build never read the restored buffer.)
                            _pre_failed, _pre_ran, _pre_msg = (
                                _single_file_syntax_check(
                                    "pre-check", _pre_repair_whole))
                            if _pre_ran and not _pre_failed:
                                _undo_damaging_repair(
                                    "pre-repair text clean under the "
                                    "single-file syntax check; the build "
                                    "judges the restored text")
                                _pf_failed, _pf_ok = False, True
                        if _pf_ran and not _pf_ok:
                            # The check compiled the buffer from a
                            # scratch copy, so gcc names the copy's
                            # path. The failed-proc tail localizes
                            # errors by file stem — a copy's stem
                            # classifies as a SIBLING
                            # error and the verdict fails OPEN (passing a
                            # buffer that does not parse). Rewrite the
                            # location to the conflict file: the error IS
                            # in its content (S28-349, probe-proven).
                            _pf_tmp = re.search(
                                r"(?:/[^\s:]+/)?tmp[A-Za-z0-9_]+\.(?:c|cpp|cc|cxx)",
                                _pf_msg or "")
                            _pf_view = (
                                _pf_msg.replace(_pf_tmp.group(0), path)
                                if _pf_tmp else (_pf_msg or ""))
                        # RR54-02: the guard — every sibling _bs
                        # site in verify_file checks None (a
                        # subclass/harness may run without build
                        # state); this one raised AttributeError
                        # inside the try (only FileNotFoundError is
                        # caught downstream), crashing validation.
                        if _pf_ran and _bs is not None:
                            _bs.record_probe(
                                # RR29-55: the short-circuit leg never
                                # ran the build — the probe records the
                                # oracle that ACTUALLY decided, not
                                # build_cmd (a build verdict the census
                                # would misattribute).
                                ("preflight_standalone_gcc" if not _pf_ok
                                 else build_cmd), 0.0,
                                "pass" if _pf_ok else "skip_syntax_failed",
                                path=path, note="S28-345 preflight",
                                errors=None if _pf_ok else _pf_view[:300])
                        if _pf_ran and not _pf_ok:
                            syntax_ok = False
                            # RR29-55: stamp the deciding oracle
                            features["syntax_tool"] = \
                                "preflight_standalone_gcc"
                            err_lines = (_pf_view or "").splitlines()
                            msg = (f"build: preflight syntax failure "
                                   f"({_pf_view[:160]})")
                            # jump to the failure handling: emulate the
                            # failed-proc path (stderr carries the
                            # conflict-file location so the stem
                            # classifier lands it as a real error)
                            proc = subprocess.CompletedProcess(
                                build_cmd, 1, stdout="", stderr=_pf_view)
                    # S28-168 single-flight: an identical concurrent
                    # build (same cmd, same target content) adopts
                    # one execution instead of racing (the census's
                    # duckdb-0080 double 300s burn). Fail-open — any
                    # anomaly runs the build like today.
                    _share_key = (
                        _bs.build_key(build_cmd, whole)
                        if _bs is not None else None)
                    _shared_adopt = False
                    while proc is None:
                        _own, _shared = (
                            _bs.build_acquire(_share_key, None)
                            if _share_key is not None else (True, None))
                        _shared_adopt = not _own
                        if _shared_adopt:
                            _ok, _out, _timed_out = _shared
                            proc = subprocess.CompletedProcess(
                                build_cmd, 0 if _ok else 1,
                                stdout="", stderr=_out)
                        else:
                            # RR39-05: publish on EVERY owner exit
                            # path. The bare-after-run publish left
                            # the entry unpublished when the owner
                            # DIED between acquire and publish
                            # (fd-pressure OSError from
                            # _run_shell_tree, or the handled
                            # vanish below) — and with wait_s=None
                            # every waiter hung FOREVER on
                            # Event.wait(None): the anomaly path is
                            # a hang, not the docstring's "fails
                            # open to ownership". A failed publish
                            # wakes the waiters into adopting the
                            # failure (fail-open ownership returns
                            # (True, None) only when the entry is
                            # GONE — the pop inside build_publish).
                            _pub_ok, _pub_out = False, ""
                            try:
                                proc = _run_shell_tree(
                                    build_cmd, cwd=str(repo_root),
                                    timeout=None, env=_build_env,
                                )
                                _pub_ok = proc.returncode == 0
                                _pub_out = ((proc.stderr or "")
                                            + (proc.stdout or ""))
                            except BaseException as _obe:
                                _pub_out = (
                                    f"owner build raised: {_obe}")
                                raise
                            finally:
                                if _share_key is not None:
                                    _bs.build_publish(
                                        _share_key, _pub_ok, _pub_out)
                    if proc is not None:
                        # ccache fallback: if ccache itself failed (corrupted
                        # cache, version mismatch, incompatible flags), retry
                        # without ccache so the build isn't blocked by a
                        # tooling issue. This prevents ccache from introducing
                        # a new failure category.
                        if (
                            proc.returncode != 0
                            and _ccache_enabled()
                            and _is_ccache_failure((proc.stderr or "") + (proc.stdout or ""))
                        ):
                            proc = _run_shell_tree(
                                build_cmd, cwd=str(repo_root),
                                timeout=None,
                            )
                        # Targeted-build fallback: if the Makefile doesn't have
                        # a rule for this target (e.g. cmake projects), retry
                        # with the full build command.
                        _full_cmd = self.config.cc_build_command or ""
                        if (
                            proc.returncode != 0
                            and target_tmpl
                            and _full_cmd
                            and _full_cmd != build_cmd
                            and "No rule to make target" in (proc.stderr or "")
                        ):
                            proc = _run_shell_tree(
                                _full_cmd, cwd=str(repo_root),
                                timeout=None, env=_build_env,
                            )
                            build_cmd = _full_cmd  # for the journal/detail
                        # RR39-22: a full-build verdict SUPERSEDES a
                        # preflight unknown (the vanished preflight
                        # compiler flagged UNKNOWN; this oracle ran)
                        _cc_syntax_unknown = False
                        syntax_ok = proc.returncode == 0
                        # A passing build whose whole output is the tool's
                        # idle word — or a driver's silence — read no file:
                        # its pass is the tree's, not the resolved file's
                        # word. The duplicate finder reads the mark (a
                        # build that ran no recipe gave the compiler no
                        # file to judge); the coherence-repair guard
                        # still takes the pass, which is the user's
                        # question to settle.
                        if (proc.returncode == 0
                                and _build_ran_no_recipe(
                                    proc.stdout, proc.stderr, build_cmd)):
                            features["syntax_build_ran_nothing"] = True
                        if not syntax_ok:
                            stderr = (proc.stderr or "").strip()
                            err_lines = stderr.splitlines()
                            # S30-4a: the infrastructure-signature
                            # abstention comes FIRST — machinery death
                            # (era-pinned libtool × host autotools and
                            # siblings) is definitionally not about any
                            # source file, so it outranks the
                            # line-level classes below.
                            _infra = _match_build_infra_signature(
                                stderr + "\n" + (proc.stdout or ""), path)
                            if _infra is not None:
                                # The build MACHINERY died before
                                # evaluating any source — php-src's six
                                # s29 ESCALATEs were exactly this class
                                # (in-tree libtool 1.5.26 × host 2.5.4).
                                # Not evidence about the merge: ABSTAIN —
                                # no hard failure; journal gate-infra
                                # with the VERBATIM reason (never
                                # laundered), and record the abstention
                                # in features for the acceptance/census
                                # readers. The single-file syntax check
                                # runs in the build's place, as a check
                                # and nothing more: its parse failure is
                                # merge-attributable whatever the
                                # machinery did (a hard failure below);
                                # its clean parse says that one file
                                # parses alone under no project flags —
                                # not that it builds here. No verdict was
                                # reached, so none is stamped:
                                # syntax_passed is withheld and the
                                # outcome is unknown (the candidate is
                                # held for review, never accepted on the
                                # parse's word).
                                _sig, _sig_ev = _infra
                                _build_infra_abstain = _sig
                                features["build_infra_abstain"] = _sig
                                features["build_infra_evidence"] = _sig_ev
                                # (the middle slot — whether the check
                                # ran — is read below for the record's
                                # wording only; either way the outcome
                                # is the same unknown)
                                _abs_failed, _abs_ran, _infra_fb = (
                                    _single_file_syntax_check(
                                        f"build machinery failure ({_sig})"))
                                if (_abs_failed
                                        and features.get(
                                            "coherence_repair_applied")):
                                    # The repair-damage revert, the
                                    # pre-check world's twin. The repair
                                    # is undone when the pre-repair buffer
                                    # parses clean — and the clean parse
                                    # is still no verdict: the build that
                                    # would judge the restored text never
                                    # read a source line.
                                    _pre_failed, _pre_ran, _pre_msg = (
                                        _single_file_syntax_check(
                                            f"build machinery failure ({_sig})",
                                            _pre_repair_whole))
                                    if _pre_ran and not _pre_failed:
                                        _undo_damaging_repair(
                                            "pre-repair text clean under the "
                                            "single-file syntax check; the "
                                            "build abstained, so no verdict "
                                            "stands behind it")
                                        _abs_failed = False
                                syntax_ok = not _abs_failed
                                if not _abs_failed:
                                    # UNKNOWN is not pass: nothing decided
                                    # whether the file builds here. The
                                    # tail withholds syntax_passed on
                                    # this flag.
                                    _cc_syntax_unknown = True
                                # The build did not decide — nothing did.
                                # Re-stamp the tool: the pre-build stamp
                                # would read in the journal as a build
                                # verdict on a tree the build never
                                # judged.
                                features["syntax_tool"] = "standalone_gcc"
                                # the record names what did not run: the
                                # build. The parse that ran in its place
                                # is not "a check that could not run" —
                                # its failure is the file's and its
                                # output follows
                                _stood_in = (
                                    "the single-file parse below ran in "
                                    "its place and is judged on its own"
                                    if _abs_ran else
                                    "no check could take its place — "
                                    "never a merge verdict")
                                msg = (
                                    f"build: infrastructure signature "
                                    f"{_sig} — gate abstained (the build "
                                    f"did not run; {_stood_in}); "
                                    f"gcc -fsyntax-only: {_infra_fb}")
                                if _bs is not None:
                                    _bs.emit("gate_infra_abstain", {
                                        "signature": _sig,
                                        "evidence": _sig_ev,
                                        "path": path,
                                        "site": "whole_file_build",
                                        "cmd": (build_cmd or "")[:200],
                                    })
                            # Distinguish linker errors from compile errors.
                            # Linker errors (collect2, ld returned, the
                            # undefined reference/symbol wording) are
                            # infrastructure failures — the model's code
                            # compiled fine but the full-project link
                            # failed due to missing deps/sibling objects.
                            # These are NOT model defects; treat as a pass
                            # so the merge isn't rejected on a linker issue
                            # the model can't control.
                            elif any(
                                "collect2" in ln or "ld returned" in ln
                                or linker_undefined_symbols(ln)
                                for ln in err_lines
                            ):
                                # RR29-48: an undefined reference to
                                # a symbol DEFINED in either
                                # pristine side is merge-attributable
                                # — the resolution DROPPED a
                                # definition while the other side
                                # kept a call; only the merge
                                # produces it (both sides link).
                                # Never-defined symbols stay infra
                                # (the missing-deps class the arm
                                # was built for).
                                # RR31-05: the evidence bar is a
                                # DEFINITION in a pristine side —
                                # see _linker_definition_evidence
                                # (module level) for the law.
                                # The symbols come from the shared
                                # reader, not a local spelling: it
                                # accepts undefined|unresolved ×
                                # reference|symbol across four quote
                                # styles (lld and rust-lld print
                                # "undefined symbol:" — a line the
                                # binutils-only regex never saw).
                                _drop_syms = set()
                                for ln in err_lines:
                                    for _sym in linker_undefined_symbols(ln):
                                        if _linker_definition_evidence(
                                                _sym,
                                                pristine_side_texts or ()):
                                            _drop_syms.add(_sym)
                                if _drop_syms:
                                    syntax_ok = False
                                    msg = (
                                        "build: merge-attributable "
                                        "undefined reference "
                                        f"({', '.join(sorted(_drop_syms))} "
                                        "defined in a pristine side; "
                                        "the merge dropped it)")
                                else:
                                    syntax_ok = True  # compile passed; link is infra
                                    msg = "build: linker error (not a model defect; compile succeeded)"
                            else:
                                # Error localization (research §9): classify each
                                # gcc error line by WHERE it occurs. A whole-tree
                                # build (make/cmake) compiles many translation
                                # units; a pre-existing error in a SIBLING file
                                # (tool/lemon.c, deps/hiredis.c) is NOT caused by
                                # the merge and must not reject a correct resolution.
                                # Similarly, -Werror warning promotions (strict
                                # flags turning warnings into errors) are not real
                                # compile failures. Only a genuine error IN the
                                # conflict file is a model defect.
                                conflict_stem = Path(path).stem
                                real_errors = []      # in conflict file, real
                                sibling_errors = []   # in other files, infra
                                werror_lines = []     # -Werror promotions, infra
                                # C17 (sprint-26): make's missing-target
                                # failure is invisible to the loop below
                                # (no "error" substring, no file:line:col)
                                # — classify it by the NAMED target file,
                                # same doctrine as sibling compile errors.
                                # protobuf-0051: upstream's own merge_sha
                                # deleted field_access_listener.cc while
                                # leaving it in src/Makefile.am — the gate
                                # was unpassable for ANY content, and a
                                # sim-0.999 resolution died in the repair
                                # loop on the meaningless driver line.
                                _nr_target = _missing_make_target(err_lines)
                                if _nr_target is not None:
                                    if Path(_nr_target).stem == conflict_stem:
                                        real_errors.append(
                                            "missing make target "
                                            f"{_nr_target} (conflict file "
                                            "absent from the build)")
                                    else:
                                        sibling_errors.append(
                                            "missing make target "
                                            f"{_nr_target} (build-system "
                                            "inconsistency, not the "
                                            "resolved file)")
                                # make/cmake driver lines: ``make[2]: ***``,
                                # ``CMake Error``, ``ninja: error``. These are
                                # build-system summaries, not gcc diagnostics —
                                # they don't carry a file:line:col: location and
                                # shouldn't be attributed to the conflict file.
                                # The actual gcc error line(s) appear separately
                                # and ARE classified below.
                                _joined_err = (
                                    (proc.stderr or "")
                                    + "\n"
                                    + (proc.stdout or "")
                                )
                                for ln in err_lines:
                                    if "error" not in ln.lower():
                                        continue
                                    # Skip make/cmake/ninja driver summary lines
                                    # — they reference build targets, not source
                                    # files. The gcc diagnostic lines are what
                                    # carry the file:line:col: location.
                                    if _is_build_driver_noise_line(ln):
                                        continue
                                    # -Werror warning promotion? Read
                                    # from the build's own compile line
                                    # (in this output): a plain [-W…]
                                    # tag alone is a hard error on
                                    # gcc 14+ (php-history-0037).
                                    if _is_cc_werror_warning(
                                            ln, _joined_err):
                                        werror_lines.append(ln)
                                        continue
                                    _attr = _cc_attribution(
                                        ln, path,
                                        repo_root=repo_root,
                                        build_output=_joined_err)
                                    if _attr == "sibling":
                                        sibling_errors.append(ln)
                                    elif _attr == "conflict":
                                        # Positively identified as in the conflict
                                        # file → genuine defect.
                                        real_errors.append(ln)
                                    # else: file_stem is None (unparseable gcc
                                    # line) — don't classify yet; we may find a
                                    # parseable line later. If ALL error lines
                                    # are unparseable, we fall through to the
                                    # conservative fallback below.
                                # TRIAL-R41 fix 5: the build's full error
                                # count — the hard failure carries only the
                                # first error, so a repair that ADDED errors
                                # below it read as unchanged (sqlite-0080's
                                # injected prototypes)
                                features["build_error_count"] = (
                                    len(set(real_errors))
                                    + len(set(sibling_errors)))
                                if real_errors:
                                    # Genuine error in the conflict file → hard fail.
                                    msg = real_errors[0]
                                    _all_real_errors = list(
                                        dict.fromkeys(real_errors))[:5]
                                elif sibling_errors or werror_lines:
                                    # All errors are in sibling files or -Werror
                                    # promotions → the merge compiled fine; the
                                    # build failure is pre-existing infrastructure.
                                    syntax_ok = True
                                    parts = []
                                    if sibling_errors:
                                        sib = sibling_errors[0]
                                        sib_stem, _ = _parse_cc_error_location(sib)
                                        parts.append(
                                            f"sibling-file error in {sib_stem or '?'}"
                                            f" (not the resolved file {conflict_stem})"
                                        )
                                    if werror_lines:
                                        parts.append(
                                            f"{len(werror_lines)} -Werror warning(s)"
                                        )
                                    msg = (
                                        "build: infrastructure failure, not a merge "
                                        f"defect ({'; '.join(parts)})"
                                    )
                                else:
                                    # No parseable error lines at all — fall back
                                    # to the first error-containing line.
                                    msg = next(
                                        (ln for ln in err_lines if "error" in ln.lower()),
                                        err_lines[0] if err_lines else "build failed",
                                    )
                    if _bs is not None:
                        # Sprint-24 cycle-C: capture a bounded stderr tail
                        # on failing probes. The protobuf-0051 side probes
                        # failed in 0.1s with no diagnostic — whether that
                        # is "No rule to make target", a missing Makefile,
                        # or a real compile error was undeterminable from
                        # cmd/duration/outcome alone. err_lines is defined
                        # on every not-ok path (assigned right after the
                        # returncode check).
                        _probe_extra = {}
                        if not syntax_ok:
                            # Prefer the last ERROR-CONTAINING lines,
                            # EXCLUDING make/ninja driver summaries
                            # (``make[1]: *** [...] Error 1`` matches
                            # "error" but carries zero diagnostic signal —
                            # protobuf-0051's tails were all driver
                            # lines). The gcc diagnostic (which the
                            # driver line references) is the signal.
                            _probe_err_sel = [
                                ln for ln in err_lines
                                if "error" in ln.lower()
                                and not _is_build_driver_noise_line(ln)
                            ] or [
                                ln for ln in err_lines
                                if not _is_build_driver_noise_line(ln)
                            ] or err_lines
                            # S28-287 (redis-0032): HEAD-biased selection —
                            # gcc's primary diagnostic precedes its caret/
                            # source/caret render, and a tail slice can
                            # keep only the caret (the `~~~` line with no
                            # message), leaving the trigger and the model
                            # nothing to match on.
                            _probe_tail = "; ".join(_probe_err_sel[:3]) if _probe_err_sel else (msg or "")
                            _probe_tail = _probe_tail[:300]
                            if _probe_tail:
                                _probe_extra["errors"] = _probe_tail
                        # TRIAL-R85 (duckdb-0483): THE FLAP DETECTION.
                        # The ledger remembers the last verdict for this
                        # exact (command, content); a contradiction is an
                        # environment flap — the live evidence was
                        # fail/pass pairs on IDENTICAL enum_util.cpp
                        # content within the same second. Abstains carry
                        # no verdict and skip the ledger. A flap on a
                        # FAILING build stamps the failure message (the
                        # repair loop's model prompt and the blame
                        # classifiers both read it) so nobody chases the
                        # phantom error (0189's five-call burn, 0483's
                        # three); a flap on a PASS needs no defense.
                        _flap_key = (_bs.flap_key(build_cmd, whole)
                                     if not _build_infra_abstain else None)
                        # A pass of a build that ran nothing is no verdict
                        # on the content, and stays out of the ledger:
                        # taken for one, a later real failure of the same
                        # content contradicted it and was stamped
                        # environmental.
                        _flapped = (
                            False if features.get("syntax_build_ran_nothing")
                            else _bs.note_build_outcome(
                                _flap_key, bool(syntax_ok)))
                        if _flapped and not syntax_ok:
                            _probe_extra["flap"] = True
                            msg = (f"{msg}"
                                   " [gate flap: identical content passed "
                                   "this build earlier this session — the "
                                   "failure is environmental, not content]")
                        _bs.record_probe(
                            build_cmd,
                            _bs_time.monotonic() - _bs_t0,
                            ("infra_abstain" if _build_infra_abstain
                             else "pass" if syntax_ok else "fail"),
                            path=path, shared=_shared_adopt or None,
                            kind=_build_infra_abstain,
                            **_probe_extra)
                except FileNotFoundError as exc:
                    # RR29-58: INFRA DEATH, not tool absence —
                    # _run_shell_tree runs shell=True, so an
                    # absent tool exits 127 and never raises this;
                    # the real raise is a vanished repo_root/
                    # worktree (the ccache docstring's own class).
                    # UNKNOWN is not pass (s27-72): the vanished-cc
                    # sibling below already recorded it correctly
                    # via the unknown contract.
                    syntax_ok = False
                    syntax_checked = False
                    features.pop("syntax_passed", None)
                    features["syntax_outcome"] = "unknown"
                    msg = f"build branch infra failure: {exc}"
                except BaseException as _exc:
                    _body_exc = _exc
                    raise
                finally:
                    # Restore the pre-check worktree state immediately; the
                    # orchestrator writes the final buffer later iff validation
                    # passes. The legs are temp_worktree_file's own (RR17-13:
                    # the link is re-created on restore, never replaced by a
                    # stray regular file), and a restore that fails is said
                    # to the journal, never raised over the body's exception.
                    _restore_worktree_file(
                        repo_root, path, is_symlink=_target_is_symlink,
                        symlink_dest=_symlink_dest, saved=saved,
                        journal=self._probe_journal, over=_body_exc)
                # TRIAL-R43 IC12: a compile_commands FAIL is a VERDICT on
                # this exact TU under the project's own flags — the build
                # legs below it (link-only, sibling-only, -Werror, the
                # abstain fallback) judge OTHER TUs or the machinery and
                # must never turn it into a pass (duckdb-0127: the session
                # gate "passed" broken C++ whose TU the full build never
                # reached). The cc failure stands; the build may still add
                # diagnostics via msg but not flip the verdict.
                if _cc_result is not None and not _cc_result[0]:
                    # the flip precedes the ladder below, so the cc
                    # failure enters it (and its hard append) like any
                    # other standing failure
                    if syntax_ok:
                        syntax_ok = False
                        _cc_fail_msg = (_cc_result[1]
                                        or "compile_commands.json: failed")
                        msg = (f"{_cc_fail_msg} (the full build excused "
                               f"its own errors — not this TU's verdict)")
                if (not syntax_ok and syntax_checked
                        and self.config.require_syntax_if_supported):
                    # RR29-58: infra death (syntax_checked=False) never
                    # enters the repair ladder — UNKNOWN is not pass,
                    # and it is not a repairable failure either.
                    # M12-7 (S30-49): THE ERROR-DRIVEN SECOND-CHANCE
                    # LADDER — includes first (cheapest; fixes the
                    # does-not-name-a-type class), then the cross-TU
                    # member inject, then the member-end semicolon.
                    # Each rung is error-driven and/or sides-sourced,
                    # re-verified by the standalone parse, and the
                    # outer whole-tree gate re-checks the final buffer
                    # regardless.
                    def _ladder_reparse(candidate: str) -> bool:
                        """The ladder's shared re-verify (S30-49b: the
                        three rungs spoke one boilerplate — now one
                        closure): the standalone parse, R1's rule.

                        RR-F-24: compile_commands.json FIRST — the bare
                        standalone below carries only -I repo_root and
                        -I file_dir, so a rung repair that needs the
                        build system's real -I/-D flags parsed FALSE
                        and the ladder discarded its own correct
                        fixes."""
                        _cpp = _speaks_cpp(language, path, candidate)
                        _cc_res = _try_compile_commands(
                            repo_root, path, candidate, language,
                            original_text=original)
                        if _cc_res is not None:
                            return bool(_cc_res[0])
                        from capybase.adapters.lsp import (
                            _resolve as _lr_resolve,
                        )
                        _cc = _lr_resolve(
                            self.config.cxx_path if _cpp
                            else self.config.cc_path)
                        if _cc is None:
                            return False
                        try:
                            ok, _ = _compile_ccs(
                                candidate, cc_path=_cc,
                                std=(self.config.cpp_std if _cpp
                                     else self.config.c_std),
                                suffix=(".cpp" if _cpp else ".c"),
                                include_paths=(
                                    [str(repo_root), str(
                                        (Path(repo_root) / path).parent)]
                                    if repo_root else None))
                        except Exception:  # noqa: BLE001
                            return False
                        return bool(ok)

                    def _ladder_clear(text: str, feat: str) -> None:
                        nonlocal whole, syntax_ok, syntax_checked, msg
                        whole = text
                        syntax_ok = True
                        syntax_checked = True
                        features["syntax_checked"] = True
                        features["syntax_passed"] = True
                        features[feat] = True
                        features["coherence_repair_applied"] = True
                        msg = ""

                    _inc = _try_restore_side_includes(
                        whole, pristine_side_texts)
                    if _inc is not None and _ladder_reparse(_inc):
                        _ladder_clear(_inc, "side_includes_restored")
                    if not syntax_ok:
                        _mem = _try_inject_missing_member(
                            whole, msg or "", pristine_side_texts)
                        if _mem is not None and _ladder_reparse(_mem):
                            _ladder_clear(
                                _mem, "cross_tu_member_injected")
                    if not syntax_ok:
                        # M12-7 slice 4 (S30-110): THE MULTI-FILE
                        # INCLUDE RUNG — the member in NO side but
                        # IN THE REPO (the 13-case census
                        # territory): the located definition
                        # headers inserted, re-verified.
                        _xfile = _try_cross_file_includes(
                            whole, msg or "", repo_root, path)
                        if _xfile is not None \
                                and _ladder_reparse(_xfile):
                            _ladder_clear(
                                _xfile, "cross_file_includes_added")
                    if not syntax_ok:
                        # M12-7 (S30-51): THE RECEIVER-ADAPTATION RUNG —
                        # the 0126/0130 class: the member is declared
                        # nowhere (the inject declined) but a SIDE has
                        # the correct call pattern (a different
                        # receiver; the tails must match).
                        _recv = _try_adapt_member_receiver(
                            whole, msg or "", pristine_side_texts)
                        if _recv is not None and _ladder_reparse(_recv):
                            _ladder_clear(
                                _recv, "member_receiver_adapted")
                    if not syntax_ok:
                        # M12-7 (S30-50): THE REDECLARATION RUNG —
                        # gcc's 'redeclaration of X' (the interlocked
                        # merge's duplicate block; the S30-49 live
                        # specimen's invariant). The eradication is
                        # the repair family's one implementation
                        # (moved here so the flip-rescue and the
                        # ladder share the finder).
                        _dup = _try_eradicate_duplicate_definitions(
                            whole, msg or "", language)
                        if _dup is not None and _ladder_reparse(_dup):
                            _ladder_clear(
                                _dup, "duplicate_definitions_eradicated")
                    # M12-7 (S30-48): THE ERROR-DRIVEN MEMBER-END RUNG —
                    # the missing struct/class terminating semicolon (the
                    # brace balancers cannot see it: the braces balance).
                    # One deterministic insert guided by the error line,
                    # re-verified by the standalone parse; the outer
                    # whole-tree gate re-checks the final buffer anyway.
                    # RR-F-24: guarded like every sibling rung — an
                    # unguarded fire after a successful rung (msg "")
                    # could overwrite the good buffer.
                    if not syntax_ok:
                        _semi = _try_repair_struct_semicolon(
                            whole, msg or "")
                        if _semi is not None and _ladder_reparse(_semi):
                            # the coherence regime (R1): the repaired text
                            # propagates via resolved_text ONLY under the
                            # flag — syntax_passed is honestly set by the
                            # closure's re-parse, so the R1 guard passes.
                            _ladder_clear(
                                _semi, "struct_semicolon_repaired")
                    if not syntax_ok:
                        hard.append(
                            VerificationFailure(
                                validator="syntax",
                                severity="error",
                                # detail.source tags this as a whole-file BUILD
                                # failure (vs standalone parse checks) so
                                # downstream gates can treat compile-flavored
                                # failures specially (whole-side repair rung,
                                # repair attribution carve-out) without
                                # string-matching the message.
                                detail={"source": "whole_file_build",
                                        "build_cmd": build_cmd,
                                        **({"all_real_errors": _all_real_errors}
                                           if _all_real_errors else {})},
                                message=msg or "build failed",
                            )
                        )
            elif not _cc_done:
                # No compile command stands for this file: no build
                # command is configured, and the compile database gave
                # no verdict. capybase does not improvise one. A single
                # file compiled alone is a syntax check at best — its
                # undeclared names and missing headers are artifacts of
                # the missing translation unit as often as real defects
                # — so it can never answer whether the file builds in
                # its project, and the pass once stamped on it shipped
                # merges that dropped a declaration.
                features.pop("syntax_passed", None)
                features["syntax_outcome"] = "unknown"
                hard.append(
                    VerificationFailure(
                        validator="syntax",
                        severity="error",
                        message=(
                            f"no compile command for {path}: no build command "
                            f"is configured and compile_commands.json gave no "
                            f"verdict — set [tests] pre_continue to the "
                            f"repository's build command, or provide a compile "
                            f"database (a single-file compile is a syntax "
                            f"check, never the verdict)"),
                        detail={"source": "no_compile_command"},
                    )
                )
            features["syntax_checked"] = syntax_checked
            # s27-72 (sixth pass): the tool-absent paths leave the local
            # syntax_ok=True init — record the UNKNOWN contract, not a pass
            # no oracle produced (the explicit unknown arms below still
            # override for their shapes).
            if syntax_checked:
                features["syntax_passed"] = syntax_ok
            else:
                features.pop("syntax_passed", None)
                features.setdefault("syntax_outcome", "unknown")
            features["syntax_scope"] = "file"
            if _cc_syntax_unknown:
                # UNKNOWN is not pass: absent syntax_passed + explicit outcome.
                features.pop("syntax_passed", None)
                features["syntax_outcome"] = "unknown"
        elif language == "toml" and Path(path).name == "Cargo.toml":
            # A dependency/manifest conflict in Cargo.toml. ``detect_language``
            # classifies it as ``"toml"`` (not ``"rust"``), so it never reached
            # the rust branch above and was previously text-only verified. But a
            # resolved manifest can introduce real errors (an absent/ambiguous
            # version, a feature/dep mismatch, malformed TOML) that only
            # ``cargo`` catches. Run a crate-aware manifest check when this path
            # is the Cargo manifest AND cargo is available. Note we can't gate on
            # ``_has_cargo_manifest`` (a pre-existing on-disk Cargo.toml): the
            # manifest under resolution IS Cargo.toml — it exists in memory
            # (``original``/``whole``) and is written to disk only inside the
            # check. ``_run_cargo_manifest_check`` does the save/write/restore.
            from capybase.adapters.lsp import _resolve

            if _resolve(self.config.cargo_path):
                syntax_checked, syntax_ok = self._run_cargo_manifest_check(
                    path, original, whole, repo_root, hard, features
                )
            # No cargo available → text-only (a generic ``.toml`` config file or
            # a manifest conflict without a toolchain stays unverifiable).
        features["syntax_checked"] = features.get("syntax_checked", syntax_checked)
        # s27-71: when NO oracle ran for this file (a language with no
        # whole-file branch, or the tool absent), record the UNKNOWN
        # contract rather than leaking the branch-local syntax_ok=True
        # initial — "unknown is not pass", and acceptance reads this
        # feature as evidence.
        if (not features.get("syntax_checked")
                and "syntax_passed" not in features):
            features.pop("syntax_passed", None)
            if "syntax_outcome" not in features:
                features["syntax_outcome"] = "unknown"
        elif not (_cc_syntax_unknown or _rs_syntax_unknown):
            # RR39-22: the s27-72 pop above must be FINAL — this
            # setdefault re-stamped syntax_passed=True over the
            # UNKNOWN contract every vanished-oracle path had just
            # recorded (an oracle that never ran certified the parse).
            # The review pass armed the RUST face too: the loose-rustc
            # vanish/undecidable arms recorded the same UNKNOWN
            # contract through a branch-local flag this tail never
            # read — the exact fail-open shape, one branch over.
            features.setdefault("syntax_passed", syntax_ok)

        # S30-151a: THE REPAIR-DAMAGE REVERT — the R1 doctrine's missing
        # half. When a coherence repair was applied AND the real syntax
        # stage ran and FAILED on the repaired text, the pre-repair text
        # gets ONE cheap re-check with the language's own syntax tool:
        # if it compiles clean, the repair DAMAGED a good buffer (its
        # balance metrics are heuristics — preprocessor-conditional
        # delimiters legitimately "unbalance"; compilation is the ground
        # truth — the F2/F2b history, axum-0019 and duckdb-0139) and the
        # mutation is undone. Clearing coherence_repair_applied returns
        # resolved_text=None, so every write-what-was-validated caller
        # keeps the pre-repair buffer it already holds. Neither text
        # compiling keeps today's behavior exactly (the R1 note below).
        # This tail carries Python and the loose-rust arm only. The cargo
        # arm is excluded: its own repairs adopt only on a
        # compiler-verified recheck (S30-115), and standalone-rustc
        # evidence cannot adjudicate crate-path cargo failures.
        # C/C++ has no arm here. Its single-file compile is a syntax
        # check, not a tool that can vouch for a buffer, and a compile
        # database entry or a build command is the file's oracle — this
        # re-check may not second-guess either. The revert that does use
        # the syntax check lives in the build branch
        # (_undo_damaging_repair), where the build judges the restored
        # text and an abstained build leaves no verdict behind.
        # RR-N-08: the revert runs BEFORE the post-syntax validators
        # (duplicate_definition, unreachable_code, lsp_diagnostics,
        # clippy, shadow tests) so they inspect the FINAL buffer —
        # whichever text survived. The old order ran them on the
        # REPAIRED text and then wiped their verdicts on revert: in the
        # common shape the repaired text was syntax-broken, the
        # parse-based validators degraded to silent-pass, and the
        # reverted buffer shipped with ZERO inspection (a reverted
        # buffer with duplicate definitions — clean-compiling, since
        # duplicates aren't syntax errors — passed unexamined).
        if (features.get("coherence_repair_applied")
                and features.get("syntax_checked")
                # A RECORDED failure, not an absent key: the unknown
                # contracts above record a declined oracle by REMOVING
                # syntax_passed (the standalone-rust arm) — "the oracle
                # never decided" is not a failure to adjudicate.
                and features.get("syntax_passed") is False
                and features.get("syntax_tool") != "cargo"):
            _pre_ok = False
            try:
                if language == "python":
                    # The oracle's own contract: None = the run never
                    # finished, never "no error" — an undecidable
                    # re-check is no evidence for a revert either.
                    _perrs = _py_compile_errors(_pre_repair_whole)
                    _pre_ok = _perrs is not None and not _perrs
                    _revert_tool = "py_compile"
                elif language == "rust":
                    from capybase.adapters.lsp import _resolve as _resolve_rs
                    _rustc = _resolve_rs(self.config.rustc_path)
                    if _rustc is not None:
                        _edition = (self.config.rust_edition
                                    or _infer_rust_edition(repo_root, path))
                        _pre_ok, _pmsg = _compile_rust(
                            _pre_repair_whole, rustc_path=_rustc,
                            edition=_edition)
                        # The declined oracle answers (True, "… not
                        # checked"): a pass it never ran to produce is
                        # no evidence here, same as the gate's own sniff.
                        _pre_ok = _pre_ok and "not checked" not in (
                            _pmsg or "")
                    _revert_tool = "rustc"
            except Exception:  # noqa: BLE001 — the revert never blocks on infra
                _pre_ok = False
            if _pre_ok:
                whole = _pre_repair_whole
                # Withdraw only the SYNTAX verdicts — they described the
                # repaired text, and the revert's own re-check just proved
                # the restored text compiler-clean. Everything EARLIER
                # (the unit-level validators, the markers gate) ran
                # pre-mutation and stays valid; the post-syntax checks
                # run BELOW on the restored buffer and record fresh,
                # final-text verdicts. (The old whitelist kept only
                # whole_file_markers — silently discarding unit-level
                # verdicts too, RR-N-08's over-wipe.)
                hard = [f for f in hard if f.validator != "syntax"]
                features["coherence_repair_reverted"] = True
                features.pop("coherence_repair_applied", None)
                features["syntax_checked"] = True
                features["syntax_passed"] = True
                features["syntax_tool"] = _revert_tool
                features["syntax_scope"] = "file"
                features["syntax_revert_evidence"] = (
                    "pre-repair text clean under the language's syntax tool")

        # Semantic whole-file checks: duplicate definitions + unreachable code.
        # Always-on (no config knob — mirror the syntax check), degrading to a
        # silent pass when the parser/grammar is unavailable or on a parse
        # error. These catch the two "plausible but wrong" merge shapes a small
        # model produces that pass line/token validators: a duplicated block
        # (both sides present, just twice) and stacked terminators (dead code).
        _whole_is_pristine = (
            whole_is_pristine_side or bool(pristine_side_texts) and any(
                _pre_repair_whole == t for t in pristine_side_texts))
        self._run_duplicate_definition_check(
            path, language, whole, hard, features, original=original,
            whole_is_pristine=_whole_is_pristine, sides=pristine_side_texts)
        self._run_unreachable_code_check(
            path, language, whole, hard, features, original=original,
            whole_is_pristine=_whole_is_pristine, sides=pristine_side_texts)

        # LSP / type-checker diagnostics (Phase B): reject NEW errors.
        self._run_lsp_diagnostics(
            path, language, original, whole, repo_root, hard, features,
            whole_is_pristine=_whole_is_pristine, sides=pristine_side_texts
        )

        # Clippy lint check (Phase B, opt-in): flag NEW clippy findings the
        # merge introduces. Rust-only; inert otherwise and when disabled.
        if language == "rust":
            self._run_clippy_check(
                path, original, whole, repo_root, hard, features,
                whole_is_pristine=_whole_is_pristine,
                sides=pristine_side_texts,
            )

        # Shadow tests (Phase B): best-effort run of tests for this module.
        # ``whole`` (the resolved file) is threaded in so the oracle runs
        # against the RESOLVED merge, not the on-disk baseline (see
        # _run_shadow_tests).
        self._run_shadow_tests(path, whole, repo_root, hard, features)

        # R1 (s22) fail-closed guard: a candidate that needed a deterministic
        # repair rung is PROVISIONAL. The syntax/compile stage above ran on
        # the REPAIRED text, so when it executed and passed, acceptance is
        # compiler-backed. When it could NOT run (tool absent, undecidable
        # environment), coherence alone is not acceptance evidence — fail
        # honestly and let the repair loop / escalation decide. The
        # reviewers' unanimous rule: never accept a coherence-repaired
        # candidate on coherence alone.
        #
        # IC3 (TRIAL-R42, sea-orm-history-0027): the rule had no exit when
        # the project oracle is dead for INFRASTRUCTURE — cargo died
        # fetching dependencies on the baseline and the candidate alike
        # (TRIAL-R41 fix 6's precompile-fatal arm; the harness probe showed
        # the oracle and both sides dying identically) — so a correct
        # model answer whose splice needed one brace removed escalated as
        # REPAIR_FAILURE, while the same buffer UNREPAIRED would have
        # passed on fix 6's parse floor. The floor is not coherence: it is
        # an independent parser (rustfmt) run on the REPAIRED text. When
        # it passed and every applied repair is PARSE-LEVEL (brace,
        # literal, delimiter balance), the floor certifies the repair; the
        # outcome stays "unknown" (nothing was compiled) and the stamp
        # says what certified it. A SEMANTIC repair (R2's use dedup — a
        # deletion that changes name resolution) is never parse-
        # certifiable and keeps the hold, as does every world without the
        # fatal marker (tool absent, timeouts: the floor never ran).
        if (features.get("coherence_repair_applied")
                and not (features.get("syntax_checked")
                         and features.get("syntax_passed"))
                and features.get("cargo_precompile_fatal")
                and features.get("parse_floor") == "pass"
                and not features.get("syntax_checked")
                and not features.get("coherence_repair_semantic")):
            features["syntax_floor_certified"] = True
        elif (features.get("coherence_repair_applied")
                and not (features.get("syntax_checked")
                         and features.get("syntax_passed"))):
            features["coherence_repair_unverified"] = True
            # S28-281 (trial36, polars-0015): the note keeps its
            # fail-closed semantics (in `hard`, so the candidate cannot
            # pass) but moves to its own validator class — a statement
            # about the PIPELINE's provisional state, not a defect in
            # the text. The CEGIS failure signature and the repair
            # prompt exclude this class (see _hard_failure_signature /
            # build_repair_prompt): the signature flattened materially
            # different candidates into one shape, and the model was
            # prompted to fix a meta-diagnostic it cannot act on.
            hard.append(
                VerificationFailure(
                    validator="coherence",
                    severity="error",
                    message=(
                        "coherence repair applied without compiler "
                        "verification (syntax stage did not run or did not "
                        "pass on the repaired text); provisional candidate "
                        "is not accepted on coherence alone"
                    ),
                    detail={"coherence_repair_unverified": True},
                )
            )
        # RR39-03: severity is a ROUTING key, not an annotation. Phase
        # B seats mint severity="warning" failures by their own law —
        # the duplicate-definition variable demotion ("even NEW
        # variable duplicates won't block a correct merge") and the
        # shadow-tests arms ("A failure is a WARNING, not a hard
        # error") — but every one of them was appended to `hard`, and
        # `passed = len(hard) == 0` rejected exactly the documented-
        # legal shapes the demote comments declare must not block.
        # Phase A's boundary already routes by severity; Phase B's
        # boundary now does too — warnings ride for the risk engine.
        # DELIBERATE EXCEPTION (the RR39-03 calibration): the two
        # shadow-tests legs keep severity="error" — the shadow oracle
        # is the ONE acceptance consumer of its verdict; demoting it
        # would disarm the only gate on the compiling-but-wrong merge
        # (see the legs' own notes and the phase-1 control pin).
        _soft = [f for f in hard if f.severity != "error"]
        hard = [f for f in hard if f.severity == "error"]
        passed = len(hard) == 0
        features["hard_failure_count"] = len(hard)
        features["warning_count"] = len(_soft)
        # Unified no-worse-than-before rollup: the total NEW diagnostics the
        # candidate introduced across every delta-aware check (syntax/lsp/clippy).
        # Each check records its own ``<check>_new_error_count``; this is the
        # single number an auto-accept policy could gate on.
        features["introduced_diagnostics"] = (
            int(features.get("syntax_new_error_count", 0) or 0)
            + int(features.get("lsp_new_error_count", 0) or 0)
            + int(features.get("clippy_new_finding_count", 0) or 0)
        )
        return VerificationResult(
            candidate_id=file_id,
            unit_id=file_id,
            passed=passed,
            hard_failures=hard,
            warnings=[
                VerificationWarning(
                    validator=f.validator, message=f.message,
                    detail=f.detail or {})
                for f in _soft
            ],
            features=features,
            # R1 (s22): propagate the repaired text — the caller must write
            # what was actually validated (see field docstring in
            # conflict_model.py). Only set when a repair rung fired.
            resolved_text=(
                whole if features.get("coherence_repair_applied") else None
            ),
        )

    # ------------------------------------------------------------------
    # Phase B helpers: LSP diagnostics and shadow tests.
    # ------------------------------------------------------------------

    def _run_cargo_syntax_check(
        self,
        path: str,
        original: str,
        whole: str,
        repo_root: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
    ) -> tuple[bool, str | None]:
        """Run ``cargo check`` as the default Rust syntax/compile check.

        This is the correct, crate-aware verification for Rust (the only way to
        resolve ``crate::``/``super::`` paths), run via the existing
        ``RustAnalyzerRunner._check_cargo`` which writes the resolved source to
        the real file path and parses cargo's JSON diagnostics.

        Uses the same baseline/new-error logic as ``_run_lsp_diagnostics``: a
        merge fails ONLY on errors it introduces, not on pre-existing crate
        errors (a repo that already doesn't compile is the developer's problem).
        The baseline is the pre-conflict ``original`` with conflict markers
        blanked to ONE side (keeping both sides, as ``_blank_markers`` does,
        produces a spurious duplicate-definition error for an add-add conflict
        — two ``pub const DEFAULT`` / two ``fn new()`` — that then masks the
        very error a duplicate-merge would introduce). We compare error
        *messages* between baseline and the resolved file.

        Records into the ``syntax_*`` features (this IS the default syntax check
        for Rust in a cargo project) and returns ``(True, repaired_text)``
        when cargo actually ran — ``repaired_text`` carries the use rung's
        validated repair when its re-gate went clean (else None), so the
        caller can propagate it as the file's validated text. Returns
        ``(False, None)`` when the check did not run — the caller then keeps
        the abstention, and falls back to standalone rustc only for a loose
        file or an absent cargo.
        """
        try:
            from capybase.adapters import lsp as lsp_mod
        except Exception:  # noqa: BLE001
            return False, None
        runner = lsp_mod.RustAnalyzerRunner(
            cargo_path=self.config.cargo_path,
            rust_analyzer_path=self.config.rust_analyzer_path,
            # S30-240: unbounded — a cold first compile takes what
            # the tree needs; a capped baseline was worse than none
            timeout=None,
            journal=self._probe_journal,
        )
        # Baseline: the original file with conflict markers blanked to ONE side
        # so it parses as valid Rust (no duplicate-definition noise from the
        # second conflict side). See _blank_markers_one_side.
        baseline_src = _blank_markers_one_side(original, "rust")
        baseline = runner.check(baseline_src, path=path, repo_root=repo_root)
        after = runner.check(whole, path=path, repo_root=repo_root)
        if not after.checked or not baseline.checked:
            # cargo absent/failed/timed out on EITHER side → not checked. An
            # unchecked baseline carries an EMPTY error list; deltaing against
            # it counts every candidate error as "new" and rejects even the
            # oracle — tokio-0110: the baseline's cold compile blew the 120s
            # subprocess cap, and a calm-environment probe showed base,
            # current, replayed AND the oracle all carry the same two
            # pre-existing errors at merge_sha (zero new for every variant).
            # An undecidable delta must abstain, never fail.
            # s27-71: abstain records the UNKNOWN contract (no oracle ran —
            # acceptance degrades, never silently improves); the old
            # syntax_passed=True stamped a pass no tool produced.
            features["syntax_checked"] = False
            features.pop("syntax_passed", None)
            features["syntax_outcome"] = "unknown"
            return False, None
        # TRIAL-R41 fix 6: both runs died BEFORE compiling (tikv-0015:
        # "failed to download uuid v0.1.18" on baseline and candidate
        # alike) and the candidate added no fatal of its own — the
        # message delta is empty, but nothing was compiled: UNKNOWN, never
        # a pass. The parse floor still catches structural garbage.
        _fatal_after = _cargo_precompile_fatals(after)
        _fatal_base = _cargo_precompile_fatals(baseline)
        if (_fatal_after is not None and _fatal_base is not None
                and _fatal_after <= _fatal_base):
            features["syntax_checked"] = False
            features.pop("syntax_passed", None)
            features["syntax_outcome"] = "unknown"
            features["syntax_tool"] = "cargo"
            features["cargo_precompile_fatal"] = sorted(_fatal_after)[0][:160]
            _floor_ok, _floor_msg = _rust_parse_floor(whole, repo_root, path)
            features["parse_floor"] = (
                "pass" if _floor_ok else "unavailable" if _floor_ok is None
                else "fail")
            if _floor_ok is False:
                features["syntax_checked"] = True
                features["syntax_passed"] = False
                features.pop("syntax_outcome", None)
                hard.append(VerificationFailure(
                    validator="syntax", severity="error",
                    message=(f"rust parse floor (cargo could not compile: "
                             f"{features['cargo_precompile_fatal'][:80]}): "
                             f"{_floor_msg}"),
                    detail={"source": "parse_floor"}))
            return True, None
        features["syntax_checked"] = True
        # New errors = after errors absent from the baseline, via the shared
        # no-worse-than-before delta. Pass the Diagnostics (not just
        # .message) so the delta can key on .code — a pre-existing E0432 in
        # baseline suppresses an E0432 in the candidate even if the message text
        # drifted.
        #
        # IMPORTANT (E0433 phase-scoping): do NOT pass suppress_codes here. The
        # cargo path has FULL CRATE CONTEXT — crate-path errors (E0432/E0433)
        # are decidable in this phase (cargo can resolve them). A genuinely-new
        # E0433 from cargo means a broken import and MUST be a hard failure.
        # The suppress_codes are only for the standalone-rustc path (isolated
        # snippet, no crate context, where E0433 is undecidable). Conflating
        # the two would let a broken merge pass final validation.
        new_errors = compute_diagnostic_delta(
            list(baseline.errors),
            list(after.errors),
            full_crate_context=True,
        )
        # M12-7 slice 6 (S30-115): THE USE RUNG'S FIRE-SITE — the rust
        # arm reaches the cross-file rung at last (the C arm's ladder
        # seat is is_c_family-only; until now _try_cross_file_use had
        # no caller). A NEW not-found diagnostic names a symbol whose
        # ``use`` line the merge dropped; the rung locates the
        # definition, derives-and-verifies the use line, and inserts
        # it. THE OUTER CARGO GATE IS THE VERIFIER — the C rungs'
        # standalone reparse cannot work for one module file
        # (crate-relative paths don't resolve standalone), so the
        # repair is adopted ONLY when the re-run delta goes clean (the
        # C-ladder discipline: a repair that still fails is not
        # adopted — the original errors stand). Bounded to ≤3 DISTINCT
        # not-found messages per fire, with fixes ACCUMULATING between
        # fires: a merge that dropped a use GROUP needs every member
        # before any re-gate can go clean (one symbol alone would
        # leave the other's error — an unadoptable loop). A mis-derived
        # line simply keeps the delta dirty — it never escapes
        # (adoption is all-or-nothing on the clean re-gate).
        repaired_text = None
        if new_errors:
            rung_msgs = [
                m for m in dict.fromkeys(new_errors)
                if RUST_NOT_FOUND_SYM.search(m)
            ][:3]
            candidate = whole
            for rmsg in rung_msgs:
                fixed = _try_cross_file_use(
                    candidate, rmsg, repo_root, path)
                if fixed is None:
                    continue    # the rung declined this symbol
                candidate = fixed
                after2 = runner.check(
                    candidate, path=path, repo_root=repo_root)
                if not after2.checked:
                    break       # undecidable re-gate: never adopt on it
                if not compute_diagnostic_delta(
                        list(baseline.errors), list(after2.errors),
                        full_crate_context=True):
                    repaired_text = candidate
                    break
        if repaired_text is not None:
            syntax_ok = True
            features["cross_file_use_added"] = True
            features["coherence_repair_applied"] = True
        else:
            syntax_ok = len(new_errors) == 0
        features["syntax_passed"] = syntax_ok
        features["syntax_tool"] = "cargo"
        features["syntax_new_error_count"] = (
            0 if repaired_text is not None else len(new_errors))
        if repaired_text is None:
            _append_diagnostic_failure(
                new_errors, hard, self.config,
                validator="syntax", message_prefix="cargo check",
                tool="cargo",
                extra_detail={"source": "whole_file_build"},
            )
        return True, repaired_text

    def _run_cargo_manifest_check(
        self,
        path: str,
        original: str,
        whole: str,
        repo_root: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
    ) -> tuple[bool, bool]:
        """Run ``cargo check`` against a resolved ``Cargo.toml`` conflict.

        Closes the manifest-verification gap: ``Cargo.toml`` is classified
        ``"toml"`` by ``detect_language``, so it never reached the rust syntax
        branch and was previously text-only verified. A resolved manifest can
        introduce real errors (a typo'd or absent version, a feature/dep
        mismatch, an invalid table) that only ``cargo`` sees.

        Mirrors ``_run_clippy_check``'s proven save/write/restore dance:
        ``whole`` is the in-memory resolved manifest (not yet on disk —
        ``verify_file`` runs before the orchestrator writes), so we write it for
        the "after" run and the marker-blanked ``original`` for the baseline,
        restoring the saved worktree bytes each time. The baseline/new-error
        comparison is the same message-set logic as ``_run_cargo_syntax_check``:
        a merge fails ONLY on manifest errors it introduces, not pre-existing
        ones. Records into ``syntax_*`` with ``syntax_tool="cargo"``.

        Returns ``(syntax_checked, syntax_passed)``. Never a false failure: if
        cargo is absent or the check doesn't run, returns ``(False, True)`` —
        consistent with the rustc-absent path (text-only fallback).
        """
        try:
            from capybase.adapters import lsp as lsp_mod
        except Exception:  # noqa: BLE001
            return False, True
        runner = lsp_mod.RustAnalyzerRunner(
            cargo_path=self.config.cargo_path,
            rust_analyzer_path=self.config.rust_analyzer_path,
            # RR29-56: no subprocess cap (the S30-240 law) — the
            # sibling syntax check already carries timeout=None for
            # exactly this ("tokio-0110: the baseline's cold compile
            # blew the 120s subprocess cap"); the constructor default
            # silently deactivated the gate on the big trees where
            # manifest conflicts live.
            timeout=None,
            journal=self._probe_journal,
        )
        # RR29-47: resolve the NEAREST manifest directory (the sibling
        # syntax check's own resolution) — a bare repo_root run never
        # loads a nested manifest in a root-PACKAGE (non-workspace)
        # repo, and both runs failed identically ("could not find
        # Cargo.toml") so the delta-suppression stamped a cargo PASS
        # on a broken manifest.
        from capybase.adapters.lsp import nearest_cargo_manifest_dir
        try:
            _crate_dir = nearest_cargo_manifest_dir(repo_root, path)
        except Exception:  # noqa: BLE001 — resolution is advisory
            _crate_dir = None
        if _crate_dir is None:
            # unresolved (no manifest found for path — the fixture and
            # bare-repo shapes): the historical repo_root run, never
            # worse than before
            _crate_dir = repo_root
        # After state: write the resolved manifest, run cargo check.
        with temp_worktree_file(repo_root, path, whole,
                                journal=self._probe_journal):
            after = runner._check_cargo(whole, path, _crate_dir)
        if not after.checked:
            # cargo absent / failed → not checked (never a false fail).
            # s27-72: abstain records the UNKNOWN contract (s27-71 B5's
            # sibling sites), not a stamped pass.
            features["syntax_checked"] = False
            features.pop("syntax_passed", None)
            features["syntax_outcome"] = "unknown"
            return False, True
        # Baseline: marker-blanked original (one side kept so it's valid TOML),
        # cargo-checked, then restored. TOML comments use ``#``, which is the
        # default blanking prefix.
        _baseline_src = _blank_markers_one_side(original)
        with temp_worktree_file(repo_root, path, _baseline_src,
                                journal=self._probe_journal):
            baseline = runner._check_cargo(
                _baseline_src, path, _crate_dir)
        if not baseline.checked:
            # Undecidable delta (unchecked baseline = empty error list) →
            # abstain, never count every candidate error as "new".
            # s27-72: unknown contract (see above).
            features["syntax_checked"] = False
            features.pop("syntax_passed", None)
            features["syntax_outcome"] = "unknown"
            return False, True
        features["syntax_checked"] = True
        # Phase-scoped: cargo manifest check has full crate context — do NOT
        # pass suppress_codes (E0432/E0433 are decidable here, unlike the
        # isolated standalone-rustc path).
        new_errors = compute_diagnostic_delta(
            list(baseline.errors),
            list(after.errors),
            full_crate_context=True,
        )
        syntax_ok = len(new_errors) == 0
        features["syntax_passed"] = syntax_ok
        features["syntax_tool"] = "cargo"
        features["syntax_new_error_count"] = len(new_errors)
        _append_diagnostic_failure(
            new_errors, hard, self.config,
            validator="syntax", message_prefix="cargo check", tool="cargo",
            extra_detail={"manifest": True},
        )
        return True, syntax_ok

    def _run_clippy_check(
        self,
        path: str,
        original: str,
        whole: str,
        repo_root: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
        *,
        whole_is_pristine: bool = False,
        sides: list[str] | None = None,
    ) -> None:
        """Run ``cargo clippy`` and flag NEW lint findings the merge introduces.

        Clippy is a quality check (not a compile check — the cargo floor
        already proved the merge compiles). It runs against the whole crate's
        CURRENT worktree state (Phase 2 has written every resolved file), and
        uses the same baseline/new-finding comparison: a merge is flagged only
        for clippy findings NOT present in the pre-conflict ``original``
        (markers blanked), so a repo's pre-existing lint debt is ignored.

        Severity defaults to ``"warning"`` (record the finding, bias toward
        review, don't hard-reject a compiling merge); ``"error"`` blocks
        lint-introducing merges. Opt-in via ``enable_clippy``. Inert when cargo
        is absent, there's no Cargo.toml, or the language isn't Rust.

        A whole that is one of the file's pristine sides
        (``whole_is_pristine``) is its own baseline whatever ``original``
        holds: nothing in it is merge-introduced — the twin whole-file
        checks' law. The blanked original keeps the FIRST side's lines live
        and comments the SECOND side's out, so a probed second side's own
        findings would be absent from that baseline and read as
        merge-introduced.

        That law's other half is the LSP check's too (``sides``, the two
        stage sides where the seat passes them): a finding a side's own file
        already carried was there before the merge, and a merged whole is
        held to no finding the blanked original or either side carries. Each
        side is one more run of the tool, the side written to the file for
        its run as the two texts above are. A side the tool does not check
        abstains the whole check as an unchecked baseline does: deltaed
        without that side, its own findings read as new.
        """
        features.setdefault("clippy_checked", False)
        features.setdefault("clippy_new_finding_count", 0)
        if not self.config.enable_clippy:
            return
        try:
            from capybase.adapters import lsp as lsp_mod
        except Exception:  # noqa: BLE001
            return
        # Baseline: the original file with markers blanked so clippy runs on a
        # valid (if marker-laden-blanked) crate. We compare clippy findings
        # (by message) between baseline and the resolved worktree.
        # NOTE: clippy is crate-wide, so the baseline/after both reflect the
        # whole crate. ``whole`` (the resolved file) is in memory here — it is
        # NOT yet on disk (verify_file runs before the orchestrator writes) —
        # so we write it temporarily for the "after" run, then the blanked
        # original for the baseline, then restore whatever was on disk.
        # After state: write the resolved file, run clippy.
        with temp_worktree_file(repo_root, path, whole,
                                journal=self._probe_journal):
            after = lsp_mod.run_clippy(
                repo_root, cargo_path=self.config.cargo_path
            )
        if not after.checked:
            features["clippy_checked"] = False
            return
        if whole_is_pristine:
            # its own baseline: nothing in a pristine side is merge-introduced
            # (the twin whole-file checks' law). A probe of one side is not a
            # crate — the side is exempt from the crate-wide baseline run
            # below, which would only name the side's own lint as new.
            features["clippy_checked"] = True
            features["clippy_new_finding_count"] = 0
            return
        # Baseline: temporarily write the marker-blanked (one-side) original,
        # run clippy, then restore the saved worktree state.
        baseline_src = _blank_markers_one_side(original, "rust")
        with temp_worktree_file(repo_root, path, baseline_src,
                                journal=self._probe_journal):
            baseline = lsp_mod.run_clippy(
                repo_root, cargo_path=self.config.cargo_path
            )
        if not baseline.checked:
            # Undecidable delta (unchecked baseline = empty finding list) →
            # abstain, never count every candidate finding as "new".
            features["clippy_checked"] = False
            return
        features["clippy_checked"] = True
        baseline_diags = list(baseline.diagnostics)
        checked_texts = {baseline_src}
        for side in (sides or ()):
            if not side or not side.strip() or side in checked_texts:
                continue
            checked_texts.add(side)
            with temp_worktree_file(repo_root, path, side,
                                    journal=self._probe_journal):
                side_run = lsp_mod.run_clippy(
                    repo_root, cargo_path=self.config.cargo_path
                )
            if not side_run.checked:
                # the side's findings are unknown; deltaed without them its
                # own read as new, and the merge that kept them is refused
                features["clippy_checked"] = False
                return
            baseline_diags.extend(side_run.diagnostics)
        new_findings = compute_diagnostic_delta(
            baseline_diags, list(after.diagnostics),
            suppress_codes=set(self.config.rust_suppress_codes or []),
        )
        features["clippy_new_finding_count"] = len(new_findings)
        if new_findings:
            severity = self.config.clippy_severity
            msg = "; ".join(m[:80] for m in new_findings[:3])
            check = VerificationCheckResult(
                name="clippy",
                passed=severity != "error",
                severity=severity,
                message=f"clippy: {len(new_findings)} new finding(s): {msg}",
                detail={"findings": new_findings[:5]},
                features={"clippy_new_findings": True},
            )
            # Reuse the hard/warning classification: error severity → hard fail.
            if severity == "error":
                hard.append(
                    VerificationFailure(
                        validator="clippy",
                        severity="error",
                        message=check.message,
                        detail=check.detail,
                    )
                )

    def _run_duplicate_definition_check(
        self,
        path: str,
        language: str | None,
        whole: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
        *,
        original: str = "",
        whole_is_pristine: bool = False,
        sides: list[str] | None = None,
    ) -> None:
        """Reject a merge that defines the same name twice in one scope.

        The "duplicate block" failure shape a small model produces when it
        concatenates both sides' versions of a class/struct/function instead of
        merging them: both sides' content is present (so BothSidesRepresented
        and the token-set validators pass), just defined twice. This is almost
        always a wrong merge — a deliberate redefinition is rare in a conflict
        region — so severity is ``error`` and feeds the whole-file repair loop.

        WHERE THE COMPILER JUDGES THE FILE, THE COMPILER IS THE AUTHORITY ON
        REDEFINITION. In a compiled language, when the compile stage of this
        very gate ran and gave its verdict, the finding is advisory — a
        warning for the risk engine, never the file's failure and never the
        repair's prompt. rustc and the C/C++ compilers diagnose a redefinition
        themselves, and what they pass is legal: the overloads, the template
        and its specialization, the gtest ``TEST`` macro rows, the two
        constructors of one struct — each keyed here by its name alone, each
        filed against a merged file as a duplicate, beside the one real
        compiler error the repair was shown (fmt-history-0005). A verdict the
        compile stage never produced (no tool, an infrastructure abstain, a
        build that ran no recipe — its exit 0 is the tree's and is marked
        ``syntax_build_ran_nothing``; nlohmann-json-history-0030: a header no
        default target compiles, a duplicate filed as a warning over that
        pass, a file the suite could not compile) leaves the finding an
        error: the finder is then the file's only judge.
        Python has no such stage to defer to and keeps the error.

        BASELINE-AWARE: duplicates that already existed in the pre-conflict file
        (the marker-blanked ``original``) are NOT flagged — they're pre-existing
        real-world patterns (config overrides, matplotlib fig reassignment, etc.)
        that the oracle itself contains. Only duplicates the MERGE INTRODUCES
        (not in the baseline) are flagged. This follows the same no-worse-than-
        before principle as the syntax diagnostic-delta. A side's own file
        (``sides``, the two stage sides where the seat passes them) is a
        baseline in the same sense: rows of a name that side already carried
        were there before the merge, and the merge is held to no more than
        the most any one of the three texts carries.

        Python uses stdlib ``ast`` (catches classes/functions AND bare
        module-level assignments like ``FEATURE_FLAGS = {...}`` that
        the abstract parser's enumerate_entities intentionally skips). Rust reuses
        ``structural.duplicate_definitions`` (abstract parser, lazy). Other
        languages / no language: no-op. Degrades to a silent pass on any parse
        gap (a missing grammar or a syntax error — the latter is the syntax
        check's failure to report, not this one's).

        A whole that is one of the file's pristine sides (``whole_is_pristine``)
        is its own baseline whatever ``original`` holds: nothing in it is
        merge-introduced. The probe seats hand the marker-bearing original so
        the diagnostic delta can compare against the pre-conflict file; for
        this check that baseline is the base with its regions blanked, and a
        side carrying MORE rows of a name than the blanked base (a gtest
        file's TEST macros above all) read as merge-introduced duplicates —
        a side that built clean lost its takeover to this check
        (fmt-history-0005).
        """
        features.setdefault("duplicate_definition_checked", False)
        features.setdefault("duplicate_definition_count", 0)
        if language == "python":
            dupes = _py_duplicate_definitions(whole)
        elif language in ("rust", "c", "cpp", "c++"):
            try:
                from capybase.adapters import structural
            except Exception:  # noqa: BLE001
                return
            if not structural.is_available(language):
                return
            dupes = structural.duplicate_definitions(whole, language)
            # S28-283(b) (libuv-0056): when the abstract parser DEGRADES on
            # an era-mixed/branch-heavy C file, dupes come back None and the
            # check silently passes — the duplicated `struct
            # uv__cf_loop_state_s {` opener shipped exactly through that
            # hole. Raw-line C fallback: count named aggregate openers
            # outside strings; scope-blind (any 2+ definitions of the same
            # struct/union/enum name in one file is a merge defect unless
            # the baseline has it).
            _whole_from_raw = False
            if (dupes is None and language in ("c", "cpp", "c++")):
                dupes = _c_rawline_dupes(whole)
                _whole_from_raw = True
        else:
            return
        if dupes is None:
            # Parse failed (Python) or the abstract parser couldn't parse (Rust): the
            # syntax check owns reporting that. Record not-checked and stop.
            return
        features["duplicate_definition_checked"] = True
        if whole_is_pristine:
            # its own baseline: nothing in a pristine side is merge-introduced
            features["duplicate_definition_count"] = 0
            return
        # Baseline-aware: compute the duplicates in the pre-conflict text and
        # suppress any (kind, name) pair that already existed pre-conflict.
        # This prevents false-positives on real-world patterns like config
        # overrides or block-scoped C enums (sqlite's tclsqlite.c defines
        # TTYPE_enum twice inside one giant function — legal C, one per if
        # block, and the parser models the whole function body as one scope).
        # With markers, the baseline is the marker-blanked original. WITHOUT
        # markers the original is a pure side/pristine text — not a conflict,
        # so nothing is "merge-introduced": the text IS its own baseline and
        # the check must not fire (pristine-side verifications — F1 takeovers,
        # compile-clean side probes — were falsely vetoed on exactly this:
        # 29 sqlite cases carry such patterns and the ORACLE itself has one).
        # RR31-25: the suppression is OCCURRENCE-COUNTED (the
        # multiset doctrine the comment below cites) — the key-SET
        # suppressed EVERY future occurrence of a pair the baseline
        # carried (twice = forever): a baseline legally carrying two
        # block-scoped copies hid a merge-ADDED third, the "both
        # sides concatenated" shape the check exists to catch.
        baseline_counts: dict[tuple[str, str], int] = {}
        baseline_texts: list[str] = []
        if original:
            baseline_texts.append(
                _blank_markers(original, language or "python")
                if contains_markers(original) else original
            )
        # A side's own file is the base with its regions replaced by that
        # side's arms: what it carries, the merge did not introduce.
        baseline_texts.extend(
            t for t in (sides or ())
            if t and t.strip() and t not in baseline_texts)
        for baseline_text in baseline_texts:
            if language == "python":
                baseline_dupes = _py_duplicate_definitions(baseline_text)
            else:
                try:
                    baseline_dupes = structural.duplicate_definitions(baseline_text, language)
                except Exception:
                    baseline_dupes = None
                if language in ("c", "cpp", "c++") and (
                        _whole_from_raw or baseline_dupes is None):
                    # RR29-11: the fallback's own activation condition
                    # (parser degraded) emptied baseline_keys — every
                    # raw-line duplicate read as merge-introduced. The
                    # SAME fallback scans the baseline. RR30-49: the
                    # baseline scans with the SAME TOOL the whole's
                    # answer came from — a parser-HEALTHY baseline that
                    # normalizes away a raw-line duplicate the regex
                    # sees (the Allman/#ifdef shapes this subsystem
                    # teaches the parser to miss) emptied baseline_keys
                    # whenever only the WHOLE degraded, hard-failing
                    # pre-existing duplicates as merge-introduced.
                    # UNION: the parser's own findings count too.
                    _raw_b = _c_rawline_dupes(baseline_text) or []
                    baseline_dupes = (list(baseline_dupes or [])
                                      + _raw_b) or None
            for _bk, _bn, _brows in (baseline_dupes or []):
                _bkey = (_bk, _bn)
                # RR30-49's parser+raw UNION can list a key twice —
                # the count is the max rows any listing carried.
                baseline_counts[_bkey] = max(
                    baseline_counts.get(_bkey, 0), len(_brows or []))
        # Filter out pre-existing duplicates: a finding flags only
        # when the whole carries MORE occurrences than the baseline.
        new_dupes = [(k, n, r) for k, n, r in dupes
                     if len(r) > baseline_counts.get((k, n), 0)]
        features["duplicate_definition_count"] = len(new_dupes)
        # a compiled language whose file the compile stage judged: its
        # verdict stands on redefinition (checked, and not the unknown
        # contract, which takes syntax_passed away). A build that ran no
        # recipe gave the compiler no file to judge, and its exit 0 is no
        # verdict: the finder is then the file's only judge.
        compiler_judged = (
            language in ("rust", "c", "cpp", "c++")
            and features.get("syntax_checked") is True
            and "syntax_passed" in features
            and not features.get("syntax_build_ran_nothing"))
        for kind, name, rows in new_dupes:
            # The leading row is the FIRST definition; the message leads with
            # the last duplicate's line so repair attribution (which parses
            # "line N" from the message) lands on the offending (duplicate)
            # occurrence, not the legitimate original.
            loc = rows[-1]
            where = ", ".join(str(r) for r in rows)
            # Variable reassignment (``X = 1`` then ``X = 2``) is LEGAL Python —
            # it's a common real-world pattern (config overrides, matplotlib fig
            # reassignment, state updates). Only FUNCTION/CLASS redefinition is a
            # genuine merge defect (the "both sides concatenated" failure shape).
            # Demote variable duplicates to WARNING (feed the risk engine but
            # don't hard-reject + feed the repair loop), and every finding to
            # a warning where the compiler judged the file.
            sev = ("warning" if kind == "variable" or compiler_judged
                   else "error")
            hard.append(
                VerificationFailure(
                    validator="duplicate_definition",
                    severity=sev,
                    message=(
                        f"line {loc}: {kind} '{name}' defined more than once "
                        f"in the same scope (at lines {where})"
                    ),
                    detail={"kind": kind, "name": name, "lines": rows},
                )
            )

    def _run_unreachable_code_check(
        self,
        path: str,
        language: str | None,
        whole: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
        *,
        original: str = "",
        whole_is_pristine: bool = False,
        sides: list[str] | None = None,
    ) -> None:
        """Reject unreachable code after an unconditional terminator.

        Catches the "stacked return" merge where a small model emits both
        sides' return statements one after the other (``return 'hi'`` then
        ``return 'howdy'``) — syntactically valid, both sides "present", but
        the second is dead. A legitimate merge would combine the values, not
        concatenate the statements.

        Python only (stdlib ``ast``); other languages are a no-op for now
        (Rust has no single-call equivalent to this and the cargo floor plus
        clippy cover most dead-code cases there). Severity ``error``. Skips
        trivial trailing nodes (``pass``, docstrings, ``...``) so idiomatic
        stubs don't trip it. Degrades to a silent pass on a syntax error.

        A whole that is one of the file's pristine sides
        (``whole_is_pristine``) is its own baseline whatever ``original``
        holds: nothing in it is merge-introduced — the duplicate check's
        law. The probe seats hand the marker-bearing original, whose
        blanking keeps the FIRST side's lines live and comments the SECOND
        side's out, so a probed second side's own dead code is absent from
        the baseline's findings and read as merge-introduced.

        That law's other half is the twin's too (``sides``, the two stage
        sides where the seat passes them): a composition that keeps a
        side's function as it stands keeps the side's own dead line, and a
        merge is held to no more of a (function, terminator) pair than the
        most any one of the three texts carries.
        """
        features.setdefault("unreachable_code_checked", False)
        features.setdefault("unreachable_code_count", 0)
        if language != "python":
            return
        findings = _py_unreachable_code(whole)
        if findings is None:
            # Parse failed: the syntax check reports it. Don't double-report.
            return
        features["unreachable_code_checked"] = True
        if whole_is_pristine:
            # its own baseline: nothing in a pristine side is merge-introduced
            features["unreachable_code_count"] = 0
            return
        # RR29-12: BASELINE-AWARE, the sibling duplicate-definition
        # check's own law 150 lines up ("duplicates that already
        # existed in the pre-conflict file are NOT flagged") — the
        # no-worse-than-before principle. Pre-existing dead code (a
        # return followed by a legacy debug line) in a region the merge
        # never touched used to hard-fail sim-perfect resolutions and
        # drove the repair loop outside the conflict.
        # RR30-45: the suppression is OCCURRENCE-COUNTED, not shaped —
        # the old key-set drop suppressed EVERY future occurrence of a
        # (function, terminator) pair the baseline carried once: one
        # pre-existing dead line whitewashed a merge-introduced STACKED
        # return in the same function (the check's own target), and a
        # pre-existing pair in one owner whitewashed same-named owners
        # (class methods share the bare def name). The multiset
        # doctrine the duplicate validator's fingerprint_counts uses:
        # a kind is pre-existing only up to the baseline's COUNT of it.
        baseline_counts: dict[tuple[str, str], int] = {}
        baseline_lines: dict[tuple[str, str], set[int]] = {}
        baseline_texts: list[str] = []
        if original:
            baseline_texts.append(
                _blank_markers(original, language or "python")
                if contains_markers(original) else original)
        # a side's own file: what it carried, the merge did not introduce
        baseline_texts.extend(
            t for t in (sides or ())
            if t and t.strip() and t not in baseline_texts)
        for baseline_text in baseline_texts:
            baseline_findings = _py_unreachable_code(baseline_text)
            _per_key: dict[tuple[str, str], int] = {}
            for _f, _k, _l in (baseline_findings or []):
                _per_key[(_f, _k)] = _per_key.get((_f, _k), 0) + 1
                baseline_lines.setdefault((_f, _k), set()).add(_l)
            # the count is the most any one text carries (the twin's law)
            for _key, _n in _per_key.items():
                baseline_counts[_key] = max(baseline_counts.get(_key, 0), _n)
        # RR31-26: occurrence identity is the finding's OWN LINE, not
        # its file-order ordinal — the ordinal walk suppressed the
        # first baseline_count occurrences regardless of whose they
        # were: a merge-introduced stacked return PRECEDING the
        # pre-existing dead line was suppressed and the untouched
        # baseline line flagged (half fail-alarm, half fail-open).
        # Line-matching findings are pre-existing by identity; an
        # EXCESS count (whole above baseline) flags the non-matching
        # occurrences first — a pure line SHIFT (equal counts, no
        # line match) still suppresses (RR29-12's protection).
        _kept: list = []
        _per_key: dict[tuple[str, str], list] = {}
        for f in findings:
            _per_key.setdefault((f[0], f[1]), []).append(f)
        for _key, _fs in _per_key.items():
            _excess = len(_fs) - baseline_counts.get(_key, 0)
            if _excess <= 0:
                continue
            _bl = baseline_lines.get(_key, set())
            _unmatched = [f for f in _fs if f[2] not in _bl]
            _matched = [f for f in _fs if f[2] in _bl]
            _flag = (_unmatched[:_excess] if len(_unmatched) >= _excess
                     else _unmatched + _matched[:_excess - len(_unmatched)])
            _kept.extend(_flag)
        findings = _kept
        features["unreachable_code_count"] = len(findings)
        for funcname, term_kind, line in findings:
            hard.append(
                VerificationFailure(
                    validator="unreachable_code",
                    severity="error",
                    message=(
                        f"line {line}: unreachable code after {term_kind} "
                        f"in {funcname}()"
                    ),
                    detail={
                        "function": funcname,
                        "terminator": term_kind,
                        "line": line,
                    },
                )
            )

    def _run_lsp_diagnostics(
        self,
        path: str,
        language: str | None,
        original: str,
        whole: str,
        repo_root: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
        *,
        whole_is_pristine: bool = False,
        sides: list[str] | None = None,
    ) -> None:
        """Run an LSP and reject NEW errors introduced by the resolution.

        Computes a baseline by checking the pre-conflict ``original`` (with
        conflict markers — we strip them to a comment so the baseline parses),
        then checks the resolved ``whole``. Only errors NOT in the baseline are
        failures: pre-existing issues in the repo are the developer's problem,
        not the merge's. All LSP work is skipped when disabled or the tool is
        absent (``checked=False``).

        A whole that is one of the file's pristine sides
        (``whole_is_pristine``) is its own baseline whatever ``original``
        holds: nothing in it is merge-introduced — the twin whole-file
        checks' law. The blanked original keeps the FIRST side's lines live
        and comments the SECOND side's out, so a probed second side's own
        findings are absent from that baseline and read as merge-introduced.

        That law's other half is the twin's too (``sides``, the two stage
        sides where the seat passes them): an error a side's own file already
        carried was there before the merge, and a merged whole is held to no
        error message the blanked original or either side carries. Each side
        is one more run of the tool. A side the tool does not check abstains
        the whole check as an unchecked baseline does: deltaed without that
        side, its own errors read as new.

        For Rust, ``cargo check`` already runs as the DEFAULT syntax check in
        ``_run_cargo_syntax_check`` (crate-aware, no flag needed), so this LSP
        path is a no-op for Rust unless ``enable_lsp_diagnostics`` is explicitly
        on — in which case rust-analyzer runs as an additional (deeper) check on
        top of cargo. Without the flag, re-running cargo here would duplicate
        the syntax check and could produce competing results.
        """
        if not self.config.enable_lsp_diagnostics:
            features["lsp_checked"] = False
            features["lsp_error_count"] = 0
            features["lsp_new_error_count"] = 0
            return
        try:
            from capybase.adapters import lsp as lsp_mod
        except Exception:  # noqa: BLE001
            features["lsp_checked"] = False
            return
        runner = lsp_mod.runner_for(
            language,
            config=lsp_mod.LspConfig(
                pyright_path=self.config.pyright_path,
                rust_analyzer_path=self.config.rust_analyzer_path,
                cargo_path=self.config.cargo_path,
            ),
        )
        if runner is None:
            features["lsp_checked"] = False
            return
        # Baseline: the original file with conflict markers blanked to comments
        # so it parses. We only care about errors OUTSIDE the conflict regions
        # for the baseline (those pre-date the merge).
        baseline_src = _blank_markers(original, language)
        baseline = runner.check(baseline_src, path=path, repo_root=repo_root)
        after = runner.check(whole, path=path, repo_root=repo_root)
        if not after.checked or not baseline.checked:
            # Same abstain rule as the cargo syntax check: an unchecked
            # baseline has an empty error list — deltaing against it counts
            # every candidate error as "new" and rejects even the oracle.
            features["lsp_checked"] = False
            features["lsp_error_count"] = 0
            features["lsp_new_error_count"] = 0
            return
        if whole_is_pristine:
            # its own baseline: nothing in a pristine side is merge-introduced
            # (the twin whole-file checks' law) — the blanked original keeps
            # the FIRST side's lines live and comments the SECOND side's out,
            # so the side's own findings read as new against it.
            features["lsp_checked"] = True
            features["lsp_error_count"] = after.error_count
            features["lsp_new_error_count"] = 0
            return
        baseline_errors = list(baseline.errors)
        checked_texts = {baseline_src}
        for side in (sides or ()):
            if not side or not side.strip() or side in checked_texts:
                continue
            checked_texts.add(side)
            side_result = runner.check(side, path=path, repo_root=repo_root)
            if not side_result.checked:
                # the side's errors are unknown; deltaed without them its
                # own read as new, and the merge that kept them is rejected
                features["lsp_checked"] = False
                features["lsp_error_count"] = 0
                features["lsp_new_error_count"] = 0
                return
            baseline_errors.extend(side_result.errors)
        features["lsp_checked"] = True
        features["lsp_error_count"] = after.error_count
        # New errors = after errors not present in baseline, via the shared
        # no-worse-than-before delta. Pass Diagnostics so code-keyed matching
        # engages, and thread rust_suppress_codes.
        new_errors = compute_diagnostic_delta(
            baseline_errors,
            list(after.errors),
            suppress_codes=set(self.config.rust_suppress_codes or []),
        )
        features["lsp_new_error_count"] = len(new_errors)
        _append_diagnostic_failure(
            new_errors, hard, self.config,
            validator="lsp_diagnostics", message_prefix="LSP introduced",
            tool=after.tool, require_gate=False,
        )

    def _run_shadow_tests(
        self,
        path: str,
        whole: str,
        repo_root: str,
        hard: list[VerificationFailure],
        features: dict[str, float | int | str | bool],
    ) -> None:
        """Best-effort: run the file's tests for a quick sanity check.

        Dispatches by language:
        - **Python**: runs ``tests/test_<module>.py`` via pytest.
        - **Rust**: the project's registered test command where the config
          carries one (``rust_test_command``, read by ``rust_test_ok``); else
          a bare ``cargo test`` from the repository's root. A run in which
          cargo itself fails — a compile error, a dependency — is not a
          verdict about the tests and is recorded as not run.

        A failure BLOCKS (severity error — the RR39-03 calibration at
        the rust leg): this oracle is the one acceptance consumer of
        its own verdict (no reader of the ``shadow_tests_passed``
        feature exists), so a non-blocking severity disarmed the only
        gate closing the compile-floor gap — the compiling-but-wrong
        merge the rust conflict catalog pins. It also records
        ``shadow_tests_passed`` as a calibration feature. No-op when
        disabled, when no test file/target is found, or when the
        toolchain is absent.

        ``whole`` is the RESOLVED file (in memory at the ``verify_file`` level).
        The test must run against the RESOLVED content, not whatever happens
        to be on disk — verify_file runs before the orchestrator writes, so
        the worktree may hold the conflict-marked baseline (RR-N-38: the
        Python branch used to skip this, and every Phase-1 pytest shadow
        imported the marker-laden on-disk file — a SyntaxError, a false
        failure for EVERY python candidate). Both branches write ``whole``
        to the file path for the test run and restore the prior bytes after,
        via ``temp_worktree_file`` (the proven save/write/restore dance —
        exception-safe by construction). At the orchestrator level (Phase 2)
        the file is already written resolved, so the write/restore is a
        transparent no-op there.
        """
        features.setdefault("shadow_tests_run", False)
        features.setdefault("shadow_tests_passed", True)
        if not self.config.enable_shadow_tests:
            return
        located = _locate_shadow_test(path, repo_root)
        if located is None:
            return
        target, lang = located
        if lang == "rust":
            # Run against the RESOLVED file, restoring whatever was on disk.
            with temp_worktree_file(repo_root, path, whole,
                                    journal=self._probe_journal):
                ok, rc, outpath = _run_rust_shadow_test(
                    target, repo_root, cargo_path=self.config.cargo_path,
                    command=self.config.rust_test_command,
                    ok_pattern=self.config.rust_test_ok)
            if ok is None:
                return  # cargo absent / no Cargo.toml → not run
            features["shadow_tests_run"] = True
            features["shadow_tests_passed"] = ok
            if not ok:
                hard.append(
                    VerificationFailure(
                        validator="shadow_tests",
                        # RR39-03 calibration: severity is a ROUTING
                        # key at the Phase-B boundary (warning ⇒ the
                        # warnings list, never blocks) — and the
                        # shadow oracle is the ONE acceptance consumer
                        # of its verdict (no reader of the
                        # shadow_tests_passed feature exists), so a
                        # warning here DISARMED the only gate closing
                        # the compile-floor gap (the compiling-but-
                        # wrong merge the rust catalog pins). The
                        # stale "a failure is a WARNING" prose was the
                        # dead aspiration; the tested law is blocking.
                        severity="error",
                        message=f"cargo shadow tests failed: {target}",
                        detail={"test_target": target, "returncode": rc},
                    )
                )
            return
        # Python (default): pytest on the located test file.
        # RR-N-38: same law as Rust — write the resolved file for the
        # run (the test imports the module from disk), restore after.
        try:
            with temp_worktree_file(repo_root, path, whole,
                                    journal=self._probe_journal):
                # RR58-18 (RF-973): the pytest shadow runs the same
                # class of candidate code as cargo's grandchildren-
                # holding-pipes twins — route through _run_bounded
                # (start_new_session + killpg on expiry) like the
                # rust twin explicitly does.
                from capybase.process_hygiene import _run_bounded
                proc, _shadow_expired = _run_bounded(
                    ["python3", "-m", "pytest", target, "-q"],
                    timeout=120, cwd=repo_root)
                if _shadow_expired:
                    return  # the group is dead; no verdict this run
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return
        features["shadow_tests_run"] = True
        ok = proc.returncode == 0
        features["shadow_tests_passed"] = ok
        if not ok:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()
            tail_str = tail[-1][:120] if tail else "tests failed"
            hard.append(
                VerificationFailure(
                    validator="shadow_tests",
                    severity="error",  # RR39-03 calibration (the rust leg's note)
                    message=f"shadow tests failed: {tail_str}",
                    detail={"test_path": target, "returncode": proc.returncode},
                )
            )


def _enabled_for(cfg: ValidationConfig, name: str) -> bool:
    table = {
        "no_conflict_markers": cfg.require_no_markers,
        "exact_splice_scope": cfg.require_exact_splice_scope,
        "ast_preservation": cfg.require_ast_preservation,
        "preservation_heuristic": cfg.reject_if_copies_one_side,
        "both_sides_represented": cfg.reject_if_drops_a_side,
        "intent_coverage": cfg.min_preservation_ratio > 0.0,
        "unattributed_code": True,
        "obligation": cfg.reject_if_drops_obligation,
        "referenced_symbol_dropped": cfg.reject_if_drops_referenced_symbol,
        "needs_human": cfg.reject_if_model_needs_human,
        # No row for the syntax validators: their gates read
        # require_syntax_if_supported at their own rungs (the whole-file
        # gate's failures are tagged "syntax" but never route here — this
        # table is consulted with a validator's name only).
        "verifier_model": getattr(cfg, "enable_verifier_model", True),
        "policy_gate": cfg.enable_policy_gate,
        "code_smell": cfg.enable_code_smell_checks,
    }
    if name in table:
        return table[name]
    # PoLL jury members are named verifier_model_<focus>; all route through the
    # same enable_verifier_model gate (the jury is on iff the critic is on).
    if name.startswith("verifier_model_"):
        return getattr(cfg, "enable_verifier_model", True)
    return True


def _blank_markers(text: str, language: str | None = None) -> str:
    """Replace conflict-marker blocks with comments so the baseline parses.

    The pre-conflict ``original`` (the worktree with raw markers) isn't valid
    Python/Rust. For per-unit validation (syntax check, AST fingerprint, LSP
    baseline) we need it to parse so we can collect diagnostics OUTSIDE the
    conflict. This function neutralizes each conflict block by:

    - Keeping the **first** side's body lines as-is (live code).
    - **Commenting out** the second side's body lines (so they don't produce
      duplicate definitions / consecutive-expression errors).
    - Replacing marker lines (``<<<<<<<``, ``|||||||``, ``=======``,
      ``>>>>>>>``) with comments.

    Line numbers are preserved (each line maps 1:1). The comment syntax is
    language-appropriate: ``//`` for Rust (a bare ``#`` is an attribute, not
    a comment, and breaks the Rust parse), ``#`` otherwise. When ``language``
    is None, defaults to ``#``.

    **Why the second side is commented out, not just the markers**: in a
    multi-hunk file, a sibling conflict block's BOTH sides left as live code
    produces invalid syntax — e.g. two consecutive ``format!()`` expressions
    with no semicolon (Rust: ``expected ';', found 'format'``), or two
    duplicate function definitions. Commenting out the second side's body
    eliminates these false errors while keeping one valid copy of the code so
    the file parses. (Previously this function only blanked the marker LINES,
    leaving both bodies as live code — a bug that caused false-positive syntax
    rejections on correct candidates in multi-hunk files.)

    **diff3/zdiff3**: a ``|||||||`` base section is ancestor text — a third
    copy of the region between the kept first side and the commented second
    side. The base marker line is commented like the others and the base body
    joins the second side in being commented out. Before this, a diff3
    worktree (the live harness materializes asymmetric cases with
    ``git merge-file --diff3``) leaked the raw ``|||||||`` line into every
    spliced validation buffer — on zenodo-hdiff-0012, EVERY model candidate
    on five of six units failed python_syntax with bare ``invalid syntax``
    and burned the retry budget to a no-progress escalation.
    """
    from capybase.adapters.language import adapter_for
    from capybase.adapters.parsers import is_marker_line
    comment = adapter_for(language).comment_prefix
    out: list[str] = []
    state = "code"  # code | in_first_side | in_second_side
    for line in text.split("\n"):
        marker = is_marker_line(line)
        if marker == "<<<<<<<":
            # NOTE (s27-67d): no code-state guard here — a real block's
            # OPENER legitimately sits in code state (it is how blocks
            # begin); only mid-block and closing markers are
            # distinguishable as strays in code state.
            state = "in_first_side"
            out.append(f"{comment} conflict-marker")
            continue
        if marker == "|||||||":
            # diff3 base section: comment the marker and everything after it
            # (base body, then the second side) until the block's `>>>>>>>`.
            # Same content guard as '=======' below: outside an open
            # block it is content, not a marker.
            if state == "code":
                out.append(line)
                continue
            state = "in_second_side"
            out.append(f"{comment} conflict-marker")
            continue
        if marker == "=======":
            # s27-66 review: an exact-7 '=' line is also a valid RST
            # underline/overline. Outside an open block ("code" state) it is
            # CONTENT — flipping to in_second_side here would comment out
            # the rest of the file (the ghost-flip class that contains_
            # markers' S27-33 context check already handles for detection).
            if state == "code":
                out.append(line)
                continue
            state = "in_second_side"
            out.append(f"{comment} conflict-marker")
            continue
        if marker == ">>>>>>>":
            # s27-67d (V5): same content guard — a closer in code state is
            # content; replacing it breaks the 1:1 line contract.
            if state == "code":
                out.append(line)
                continue
            state = "code"
            out.append(f"{comment} conflict-marker")
            continue
        if state == "in_second_side":
            # Comment out the second side's body so it doesn't produce
            # duplicate-definition / consecutive-expression syntax errors.
            # Preserve the line (1:1 line-number mapping) as a comment.
            out.append(f"{comment} {line}" if line.strip() else line)
            continue
        out.append(line)
    return "\n".join(out)


def _restore_worktree_file(repo_root: str, path: str, *, is_symlink: bool,
                           symlink_dest: str | None, saved: bytes | None,
                           journal: Callable[[str, dict], None] | None = None,
                           over: BaseException | None = None) -> None:
    """The legs ``temp_worktree_file`` restores by, shared with the C
    build's inline branch: the link is re-created, the saved bytes go
    back by the backend's write, a file the probe created is removed.

    A restore that raises ``OSError`` leaves the file holding the probed
    text, or absent. It is said to ``journal`` (with the path), and
    with ``over`` set — an exception already leaving the body — it is
    never raised in its place: the body's own failure is the one the
    caller answers for, and the restore's is the journal's to carry."""
    try:
        target = Path(repo_root) / path
        if is_symlink and symlink_dest is not None:
            target.unlink(missing_ok=True)
            os.symlink(symlink_dest, target)
        elif saved is not None:
            replace_worktree_file(target, saved)
        elif target.exists():
            target.unlink(missing_ok=True)
    except OSError as exc:
        if journal is not None:
            journal("verify_probe_restore_failed", {
                "path": path,
                "error": f"{type(exc).__name__}: {exc}"[:160]})
        if over is None:
            raise


@contextmanager
def temp_worktree_file(repo_root: str, path: str, text: str, *,
                       journal: Callable[[str, dict], None] | None = None,
                       ) -> Iterator[Path]:
    """Temporarily write ``text`` to ``repo_root/path``, restoring the original after.

    The save/write/restore idiom for whole-file verification: the resolved file
    (``whole``) is in memory (verify_file runs before the orchestrator writes),
    so to run cargo/clippy/gcc against it we write it to the worktree, run the
    tool, then restore the pre-check bytes. Previously this 8-line try/finally
    was copy-pasted at 4+ sites (cargo manifest, clippy after+baseline, C build);
    this context manager centralizes it so the restore is never skipped on an
    exception (a missed restore would leave a corrupt file for the next case).
    One seat stays inline: the C build's branch predates the helper and is
    too wide to re-indent into a ``with``, so it writes and restores through
    the same two functions (see its own comment).

    Both the swap and the restore take the backend's write
    (``git_backend.replace_worktree_file``): a failed one leaves the file
    as it was, never truncated. ``journal`` is where a restore that raises
    ``OSError`` is said (``verify_probe_restore_failed``, with the path)
    instead of being raised over the body's exception — with no exception
    leaving the body, it raises as before.

    If the file did not exist before, it is removed on exit (we created it).
    Yields the ``Path`` of the written file.
    """
    target = Path(repo_root) / path
    # RR17-13: a SYMLINK is its own state — a broken link reads as
    # not-existing (saved=None) and the old flow replaced the link
    # with a regular file, then UNLINKED it: the tracked symlink was
    # permanently destroyed. Worse, a VALID link would have the temp
    # text written THROUGH it, mutating whatever the link points at.
    # A link is unlinked for the swap and re-created on restore; its
 # bytes never ride `saved`. (The report's PERMISSION leg is not
    # reproducible: the write preserves the mode across the replace.)
    is_symlink = target.is_symlink()
    symlink_dest = os.readlink(target) if is_symlink else None
    saved = (target.read_bytes()
             if target.exists() and not is_symlink else None)
    try:
        if is_symlink:
            target.unlink()
        replace_worktree_file(target, text.encode("utf-8", "surrogateescape"))
        yield target
    except BaseException as _body_exc:
        # the body raised: its exception is the one that leaves
        _restore_worktree_file(
            repo_root, path, is_symlink=is_symlink, symlink_dest=symlink_dest,
            saved=saved, journal=journal, over=_body_exc)
        raise
    else:
        _restore_worktree_file(
            repo_root, path, is_symlink=is_symlink, symlink_dest=symlink_dest,
            saved=saved, journal=journal)


def _top_level_identities(text: str, language: str | None) -> str | None:
    """The top-level entity identity sequence (``kind:name``) of ``text``.

    Used by the AST-preservation validator's injection guard: a resolution that
    injects a NEW top-level def/class/struct (anywhere in the file) changes the
    identity sequence, which a line-range-partitioned outside fingerprint can
    miss (the injected node lands "inside" the recomputed span). Returns None
    when the parse fails (the caller treats that as "no signal").
    """
    from capybase.adapters import structural
    ir = structural._abstract_parse(text, language)
    if ir is None:
        return None
    return " ".join(f"{u.kind}:{u.name or '<anon>'}" for u in ir.units)


def _blank_markers_one_side(text: str, language: str | None = None) -> str:
    """Blank conflict blocks to ONE side so the baseline parses as valid code.

    Historically distinct from :func:`_blank_markers` (which kept both sides'
    bodies as live code). Now that ``_blank_markers`` also comments out the
    second side's body, the two functions are identical — this is kept as a
    thin alias for backward compatibility with existing call sites.
    """
    return _blank_markers(text, language)


def _locate_shadow_test(path: str, repo_root: str) -> tuple[str, str] | None:
    """Find a test target for ``path`` by convention.

    Returns ``(target, language)`` so the caller dispatches to the right
    runner, or ``None`` when nothing test-shaped is found:

    - **Python** (``src/app.py``): ``tests/test_app.py`` (pytest).
    - **Rust** (``src/config.rs``): an empty target means "run the whole cargo
      test suite" via ``cargo test``. Rust colocates ``#[test]`` items inside
      source modules rather than a separate ``tests/`` file, and a precise
      per-module filter is unreliable (the test path depends on crate
      structure: a ``#[cfg(test)] mod tests`` in the crate-root file is just
      ``tests::``, not ``<stem>::tests::``, so a ``<stem>::`` filter silently
      filters out every test and exits 0). Since shadow tests are an advisory
      BLOCKING oracle (severity="error" legs, RR39-03; the advisory prose was the
      dead aspiration — RR51-07), running the full
      suite is the correct, robust choice — a regression anywhere is worth
      surfacing before continuing a rebase. For a Rust file the result is
      ``None`` only when the repo has no ``Cargo.toml`` (not a cargo
      project → no cargo tests); for a Python file it is ``None`` whenever
      ``tests/test_<stem>.py`` is absent.

    The Rust case never touches the filesystem for a test file (cargo resolves
    modules), so it returns a target even though no ``tests/`` entry exists.
    """

    p = Path(path)
    if p.suffix == ".py":
        candidate = Path(repo_root) / "tests" / f"test_{p.stem}.py"
        if candidate.is_file():
            return (str(candidate), "python")
        return None
    if p.suffix == ".rs":
        # Only meaningful inside a cargo project; otherwise no test runner.
        if (Path(repo_root) / "Cargo.toml").is_file():
            return ("", "rust")  # "" → run the whole cargo test suite
        return None
    return None


def _run_rust_shadow_test(
    target: str, repo_root: str, *, timeout: "int | None" = 300,
    cargo_path: str = "cargo", command: str = "", ok_pattern: str = "",
) -> tuple[bool | None, int, str]:
    """Run the project's tests and return ``(passed, returncode, target)``.

    ``command`` is the test command the project registered (the session's
    suite). Where there is one it runs from ``repo_root``, read by
    ``ok_pattern`` — the line its output must carry to prove a green run; a
    zero exit without that line has not passed the suite. Without one a bare
    ``cargo test`` runs.

    ``target`` is currently always "" (run the whole suite); the parameter is
    kept for a future per-module filter once a reliable one is available.

    ``passed`` is None when nothing ran — the tool is absent, the run times
    out — and also when the run gave no verdict about the tests: cargo itself
    failed, with a compile error or a dependency, which the compile gate
    judges against its baseline (this seat has neither). A failed test
    returns False.
    RR57-79: the cap is LIVE (the old None default left candidate
    `#[test]` code — a `loop {}` test — parking verify_file forever;
    every sibling seat is capped). RR57-78: the session-kill runner —
    cargo's test binaries are grandchildren holding the pipes.
    ``cargo_path`` is the configured toolchain (the same knob the syntax
    seats resolve) — the argv is built from the RESOLVED path, so a
    configured toolchain off PATH still runs, here where it stands.
    """
    from shutil import which

    from capybase.process_hygiene import _run_bounded
    from capybase.test_output import parse_cargo
    if command:
        argv = ["/bin/sh", "-c", command]
    else:
        cargo = which(cargo_path)
        if cargo is None:
            return (None, -1, target)
        argv = [cargo, "test", "--quiet"]
        if target:
            argv.append(target)
    try:
        proc, _timed_out = _run_bounded(argv, timeout=timeout,
                                        cwd=repo_root)
    except FileNotFoundError:
        return (None, -1, target)
    if _timed_out:
        return (None, -1, target)
    rc = proc.returncode
    out = (proc.stdout or "") + (proc.stderr or "")
    if rc == 0:
        if ok_pattern and not re.search(ok_pattern, out):
            return (None, rc, target)   # it ran; nothing says a suite passed
        return (True, rc, target)
    # The house's reader of cargo's output says whether a non-zero run
    # carried a failed test. Anything else — a compile error, a held build
    # lock — this seat has no baseline to judge; the compile gate does.
    if parse_cargo(proc.stdout or "", proc.stderr or "",
                   returncode=rc).kind == "failed":
        return (False, rc, target)      # a test failed: the seat's one verdict
    return (None, rc, target)


def find_misplaced_declaration(
    buffer: str, error_text: str,
) -> tuple[int, str] | None:
    """(0-based line, declaration text) of a function declaration declared
    INSIDE a function body — gcc's "invalid storage class for function".
    The text is the declaration through its ';' (a trailing comment
    stays with the popped line) — the callers inject THIS text and pop
    the whole line, so only a single-statement line qualifies.

    redis-0013's wf trace: the model's merge carried cliSwitchProto's
    prototype inside a function (storage-class error at round 0); two
    repair rounds passed before the buffer reached the implicit-
    declaration state C1 handles. Relocating the misplaced declaration
    (remove it; C1's derived-prototype re-places it at file scope)
    short-circuits those rounds.
    """

    m = re.search(
        r"invalid storage class for function ['‘']([A-Za-z_]\w*)[''’]",
        error_text)
    if not m:
        return None
    symbol = m.group(1)
    # RR8-39: brace depth and symbol matching read the MASKED text —
    # the old hand-rolled comment walk (a) counted braces inside
    # MULTI-LINE comments when '*/' was absent (permanent phantom
    # depth), (b) never stripped SINGLE-LINE '/* { */' comments (their
    # braces entered the depth), and (c) never masked STRING literals
    # at all. The caller DELETES the returned line — phantom depth
    # above a VALID file-scope declaration amputated it. The mask is
    # length-preserving (indices transfer); matching is word-bounded
    # ('foo' no longer matches 'foobar(').
    masked = _mask_strings_and_comments(buffer, "c")
    mlines = masked.split("\n")
    lines = buffer.split("\n")
    # RR40-11: a DECLARATION shape — a type/storage word directly
    # before the symbol (`int foo(`, `static void foo(`). The old
    # `symbol ... ( ... ;` test matched any CALL statement
    # (`foo(ctx);`), and the caller POPS the returned line: the call
    # was deleted from its body and injected at file scope. The
    # statement keywords that can lead a call never count as a type
    # (`return foo(x);`).
    decl_pat = re.compile(rf"\b([A-Za-z_]\w*)[\s*&]+{re.escape(symbol)}\s*\(")
    # the diagnostic's own position (the LAST path:line:col before the
    # message — an include-chain preamble precedes it) wins among
    # several in-body declarations
    diag_idx = None
    for _lm in re.finditer(r":(\d+):\d+:", error_text[:m.start()]):
        diag_idx = int(_lm.group(1)) - 1
    depth = 0
    first_hit = None
    for i, mline in enumerate(mlines):
        if lines[i].strip().startswith("#"):
            continue
        # the termination reads the MASKED line too — a trailing
        # comment (`int f(void);  /* note */`) hid the ';' from the
        # raw test; the returned text is the raw declaration through
        # its ';' (the mask is length-preserving), comment-free, so
        # the callers' injector accepts it
        _end = len(mline.rstrip())
        # one statement per line only: the callers pop the WHOLE line,
        # so `int a; int helper(void);` would delete the legitimate
        # `int a;` with it — such a line is declined (fail-safe)
        if (depth > 0 and mline[:_end].endswith(";")
                and mline[:_end].count(";") == 1):
            dm = decl_pat.search(mline)
            if dm is not None and dm.group(1) not in _NON_DECL_KEYWORDS:
                # A declaration of the symbol at non-file scope.
                s = lines[i][:_end].strip()
                if i == diag_idx:
                    return i, s
                if first_hit is None:
                    first_hit = (i, s)
        depth += mline.count("{") - mline.count("}")
    return first_hit


# ---------------------------------------------------------------------------
# Python string-literal balance (S28-79's python repair-ladder lever)
# ---------------------------------------------------------------------------


def _py_advance_triple_state(line: str, state: str | None) -> str | None:
    """Walk one line's characters from ``state``, return the exit state.

    RR21-56: the scan that fed the repair ladder was substring parity
    (``state in line``, ``count % 2``), which (a) saw triple delimiters
    inside ``#`` comments — a phantom opener on a VALID file that the
    ladder then "repaired" by appending a stray closer — and (b) saw
    the closer inside an escaped delimiter (a backslash before the
    closer's first quote, in a docstring body), desyncing open/closed
    for the rest of the file. A character walk honors comments,
    single-line strings, and backslash escapes — the tokenizer's own
    rules, one line deep.
    """
    j, n = 0, len(line)
    while j < n:
        if state is not None:
            if line.startswith(state, j):
                state = None
                j += 3
            elif line[j] == "\\":
                j += 2
            else:
                j += 1
            continue
        ch = line[j]
        if ch == "#":
            break  # comment: the rest of the line is invisible
        if ch in "\"'":
            if line.startswith(ch * 3, j):
                state = ch * 3
                j += 3
                continue
            # single-line string: skip to its unescaped closer (an
            # unterminated one ends at EOL — single-line strings are
            # not tracked, per the scanner's law)
            k = j + 1
            while k < n:
                if line[k] == "\\":
                    k += 2
                elif line[k] == ch:
                    break
                else:
                    k += 1
            j = k + 1 if k < n else n
            continue
        j += 1
    return state


def _py_string_imbalance(
    text: str,
) -> tuple[int, str] | None:
    """Locate an unterminated python triple-quoted string, or None.

    A line scanner that tracks triple-quote delimiter state for both
    flavors (double-quote-triple and single-quote-triple). Each line is walked
    character-wise (``_py_advance_triple_state``): ``#`` comments are
    invisible, single-line strings are skipped over, backslash escapes
    are honored, and a close-then-reopen on one line keeps its parity.
    Returns ``(opener_line_1based, delimiter)`` when the scan ends
    still inside a string — the string-literal analogue of
    ``_brace_imbalance_line``. Single-quoted strings are single-line
    by construction when they balance and are not tracked.
    """
    state = None  # None or the open delimiter
    opener_line = 0
    for i, line in enumerate(text.splitlines(), start=1):
        prev = state
        state = _py_advance_triple_state(line, state)
        if prev is None and state is not None:
            opener_line = i
    if state is None:
        return None
    return opener_line, state


def _try_close_unterminated_string(
    text: str, detected_line: int | None = None,
) -> str | None:
    """Deterministically terminate an unterminated triple-quoted string.

    Python's "detected at line N" names the EOF line (the string's last
    line), so the closer goes AFTER it: ``lines.insert(detected_line, ...)``
    (0-based). With no usable detected line the closer is appended at EOF.
    One clean edit, mirroring ``_try_balance_braces``'s conservatism;
    returns None when the scan finds no imbalance. The caller re-validates
    the result — a wrong close fails validation and the ladder moves on.
    """
    imbalance = _py_string_imbalance(text)
    if imbalance is None:
        return None
    _opener_line, delim = imbalance
    lines = text.split("\n")
    if detected_line is not None and 1 <= detected_line < len(lines):
        lines.insert(detected_line, delim)  # after the detected (EOF) line
    else:
        lines.append(delim)
    repaired = "\n".join(lines)
    if text.endswith("\n"):
        repaired += "\n"
    # Safety re-check: the scan must come back balanced.
    if _py_string_imbalance(repaired) is not None:
        return None
    return repaired
