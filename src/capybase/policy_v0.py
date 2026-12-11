"""M10-4 (S29-355's registration): POLICY v0 IN SHADOW — the
conservative rule-based policy computed at every mechanism
selection point while LEGACY ROUTING still controls
execution. The shadow journals ``routing_shadow``
{legacy_choice, v0_choice, agree/disagree, v0_reason, state_key}:
what the fixed pipeline is about to run, what v0 would pick
from the same state, and why. ZERO behavioral effect (the
SA21/RP16 shadow doctrine — construct, journal, never act;
the authoritative flip is M10-5's gated step).

THE RULES (conservative, evidence-gated, ordered — the
first matching evidence wins; every rule names its reason):
- a semantic counterexample against the current candidate ->
  semantic repair (the counterexample IS the error signal);
- a causal regression -> causal repair (the regression names
  its mechanism);
- API-evolution evidence -> the API-evolution repair (the
  evolution relation is the mapping);
- an empty marker-block side -> empty_side_fragment (the
  deterministic option space is side-discriminated);
- a changelog-shaped path -> docs_union (append-only logs
  union in order);
- a one-entry-per-line name list -> list_union (the
  corpus-measured union policy);
- two halves that the lines after the conflict
  complete -> framed_union (the union carries the closing
  lines between the halves);
- an addition-only conflict (empty base) -> combination_search
  (order-preserving interleaving);
- otherwise -> the deterministic fallback tier
  (source_portfolio — source compositions before the model).

THE SCOPE (honest): the first three rules' evidence (the
counterexample, the causal regression, the evolution
relation) exists only where a mechanism discovered it —
the callers read the unit's discovery metadata and pass
what was found, the cascade seam included, so the rules
fire when the evidence arrives (M10-6's re-route-after-
progress computes exactly these). The choice names for the
repair classes name the CLASS; mapping a v0 choice to a
concrete invocation in the repair universe is M10-6's wiring.
"""

from __future__ import annotations

from capybase.mechanism_attempt import sides_digest

#: v0's choice names for the repair classes (the class, not a
#: concrete invocation — M10-6 maps choices to invocations)
SEMANTIC_REPAIR = "semantic_repair"
CAUSAL_REPAIR = "causal_repair"
API_EVOLUTION_REPAIR = "api_evolution_repair"

# RR37-03: the MECHANISMS' own path gates — v0's bare basename
# substrings matched `history.py`, `changes.rs`, `news_feed.py` and
# `authorship.go` (the mechanisms decline those), so the authoritative
# dispatch journaled a false reason and spent the dispatch on a
# guaranteed decline. The gate functions are imported lazily (module
# import order: policy_v0 is imported very early).


def _is_changelog_path(path: str) -> bool:
    from capybase.docs_union import is_changelog_path
    return is_changelog_path(path)


def _is_list_path(path: str) -> bool:
    from capybase.list_union import is_list_file_path
    return is_list_file_path(path)


def _frame_completed(unit) -> bool:
    """Whether the lines after the conflict complete each of its two
    sides (capybase.framed_union reads the shape once per unit). A shape
    that cannot be read is absent: the rule then does not fire, and
    nothing else in the features changes."""
    try:
        from capybase.framed_union import framed_shape
        return framed_shape(unit)[0] is not None
    except Exception:  # noqa: BLE001 — an unreadable feature is absent
        return False


def routing_features(unit, *, causal_regressions=(),
                     semantic_counterexamples=(),
                     evolution_relations=()) -> dict:
    """The state's routing-relevant features (v0's inputs).
    The repair-universe evidence defaults absent — the
    callers that have it pass it (the cascade seam reads the
    unit's discovery metadata and passes what was found;
    M10-6's re-route points do the same)."""
    path = (getattr(unit, "path", "") or "").lower()
    # THE HUNK-LEVEL SIDES (the M10-5 debug loop's find): a
    # marker unit's base.text is the WHOLE FILE — the
    # addition-only and empty-side rules read the diff3-
    # refined hunk sides when they exist (the same view the
    # prompt builders prefer), falling back to the raw sides
    refined = getattr(unit, "refined_sides", None)
    if refined is not None:
        # RR24-84: a None element (no base hunk for a pure
        # insertion) is an EMPTY side — the raw tuple crashed
        # base.strip() with AttributeError.
        cur, base, rep = (x or "" for x in refined)
    else:
        cur = getattr(getattr(unit, "current", None), "text", "")
        rep = getattr(getattr(unit, "replayed", None), "text", "")
        base = getattr(getattr(unit, "base", None), "text", "")
    return {
        "semantic_counterexamples": tuple(
            semantic_counterexamples),
        "causal_regressions": tuple(causal_regressions),
        "evolution_relations": tuple(evolution_relations),
        "empty_side": (cur.strip() == "") != (rep.strip() == ""),
        "changelog_path": _is_changelog_path(path),
        "list_path": _is_list_path(path),
        "frame_completed": _frame_completed(unit),
        "addition_only": base.strip() == ""
                          and cur.strip() != "" and rep.strip() != "",
        "sides_digest": sides_digest(unit),
    }


def policy_v0_choose(features: dict) -> "tuple[str, str]":
    """The conservative rules, ordered — the first matching
    evidence wins, and every choice carries its reason. The
    terminal fallback tier (source_portfolio) is itself a
    choice: the shadow journals record it, and the acting gate
    defers to the legacy order BY NAME on it (M11-3 — the
    legacy order IS the tier's implementation, M10-5). The
    function never returns None; callers unpack the pair."""
    if features.get("semantic_counterexamples"):
        return (SEMANTIC_REPAIR,
                "a semantic counterexample stands against the "
                "candidate — the counterexample is the error "
                "signal; repair semantically")
    if features.get("causal_regressions"):
        return (CAUSAL_REPAIR,
                "a causal regression is observed — the "
                "regression names its repair mechanism")
    if features.get("evolution_relations"):
        return (API_EVOLUTION_REPAIR,
                "an evolution relation maps the conflict — the "
                "relation is the repair's evidence")
    if features.get("empty_side"):
        return ("empty_side_fragment",
                "exactly one marker-block side is empty — the "
                "deterministic option space is side-"
                "discriminated")
    if features.get("changelog_path"):
        return ("docs_union",
                "an append-only log — the ordered union of "
                "both sides")
    if features.get("list_path"):
        return ("list_union",
                "a one-entry-per-line name list — the "
                "corpus-measured union policy")
    if features.get("frame_completed"):
        return ("framed_union",
                "each side of the conflict is completed by the lines "
                "after it — the union carries those lines between the "
                "halves")
    if features.get("addition_only"):
        return ("combination_search",
                "an addition-only conflict — order-preserving "
                "interleaving")
    return ("source_portfolio",
            "the deterministic fallback tier — source "
            "compositions before the model")


def shadow_payload(*, legacy_choice: str,
                   v0_choice: "str | None",
                   v0_reason: str,
                   state_key: str) -> dict:
    """The routing_shadow journal payload (the registration's
    fields verbatim)."""
    agree = bool(v0_choice) and v0_choice == legacy_choice
    return {
        "legacy_choice": legacy_choice,
        "v0_choice": v0_choice,
        "agree": agree,
        "disagree": not agree,
        "v0_reason": v0_reason,
        "state_key": state_key,
    }
