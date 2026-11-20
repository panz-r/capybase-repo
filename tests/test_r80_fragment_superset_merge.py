"""TRIAL-R80's commissioned followup — fragment_superset_merge (the
signature-fragment union; serde-0040's unit 9).

THE LIVE MISS, root-caused: a 2-line signature fragment (A added the
``container_attrs`` param — pure insertion over base; B changed
``) -> P<ast::Expr> {`` to ``) -> Result<P<ast::Expr>, ()> {`` — a
line-count-preserving modification) routed ``rewrite_vs_edit`` by the
shape router's imbalance heuristic, which correctly skips
token_disjoint (the token splice crosses rewrite boundaries;
clickhouse-0024) but left the mechanical WHOLE-LINE union unfired —
no rule applied, the model got the fragment, and returned a
block-contract-violating 27-line body twice (the model's failure,
rustc-verified rejections; but the mechanical union should never have
cost a model call).

THE RULE: inserter = pure-insert superset over base (verbatim base
lines, only insertions); modifier = base modified with its line count
preserved → splice the inserter's runs into the modifier at their
base-relative anchors. Safe exactly where the router's skip is
warranted: no token crosses the modifier's boundary.

Pins (parent-RED: the rule did not exist — the live-metadata shape
resolved False): the REAL unit-9 texts under the live metadata fire
the rule with the oracle's exact answer; the symmetric direction
fires; the two decline shapes (inserter also modified a base line;
modifier changed the line count) fall through.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.structural_resolver import resolve_structurally

_B, _C, _R = "BASE", "CURRENT_UPSTREAM_SIDE", "REPLAYED_COMMIT_SIDE"
_LIVE_META = {
    "conflict_features": {"imbalance_ratio": 4.0,
                          "same_line_overlap": True},
    "merge_direction": {"kind": "both_modify"},
}
ORACLE_UNIT9 = ("    container_attrs: &ContainerAttrs,\n"
                ") -> Result<P<ast::Expr>, ()> {")


def _unit(base_t, cur_t, rep_t, meta=None, lang="rust"):
    return ConflictUnit(
        session_id="pin", step_index=1,
        path="serde_codegen/src/de.rs", language=lang, unit_id="u9",
        base=ConflictSide(label=_B, text=base_t),
        current=ConflictSide(label=_C, text=cur_t),
        replayed=ConflictSide(label=_R, text=rep_t),
        original_worktree_text="", marker_span=(0, 6),
        structural_metadata=meta if meta is not None else _LIVE_META)


def test_the_live_shape_now_fires_with_the_oracle_answer():
    """THE REPORT'S PIN: the real unit-9 texts under the LIVE metadata
    (the shape router says rewrite_vs_edit — what took token_disjoint
    down at trial time) — parent-RED: resolved False, 'no rule
    applied'; now the mechanical union fires with the oracle's exact
    2-line answer."""
    u = _unit(") -> P<ast::Expr> {",
              "    container_attrs: &ContainerAttrs,\n) -> P<ast::Expr> {",
              ") -> Result<P<ast::Expr>, ()> {")
    res = resolve_structurally(u)
    assert res.resolved and res.rule == "fragment_superset_merge"
    assert res.text == ORACLE_UNIT9


def test_the_symmetric_direction_fires():
    """B-inserts / A-modifies: the rule tries both directions."""
    u = _unit(") -> P<ast::Expr> {",
              ") -> Result<P<ast::Expr>, ()> {",
              "    container_attrs: &ContainerAttrs,\n) -> P<ast::Expr> {")
    res = resolve_structurally(u)
    assert res.resolved and res.rule == "fragment_superset_merge"
    assert res.text == ORACLE_UNIT9


def test_a_non_superset_inserter_falls_through():
    """The inserter ALSO modified a base line (not a verbatim
    superset) — the RULE declines (other rules may still own the
    shape at cascade level; this pins the rule's own precondition)."""
    from capybase.structural_resolver import _try_fragment_superset_merge
    assert _try_fragment_superset_merge(
        "alpha\nbeta\n",
        "alpha!\nnew line\nbeta\n",     # modified alpha AND inserted
        "alpha\nbeta2\n") is None


def test_a_line_count_changing_modifier_declines_journaled():
    """The modifier changed the line count — positional anchors lose
    the correspondence; the decline rides the census channel."""
    from capybase.structural_resolver import _try_fragment_superset_merge
    declines: list = []
    merged = _try_fragment_superset_merge(
        "alpha\nbeta\n",
        "alpha\ninserted\nbeta\n",
        "alpha\nbeta\ngamma\n",          # modifier ADDED a line
        declines=declines)
    assert merged is None
    assert any(ev == "fragment_superset_declined"
               and p.get("reason") == "modifier_changed_line_count"
               for ev, p in declines)
