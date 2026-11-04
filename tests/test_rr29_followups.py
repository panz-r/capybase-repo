"""REVIEW-REPORT-17 / Round 29 registered follow-ups — R29-F1
(RR29-51: the base regrouped through the splitter's own keep-mask),
R29-F2 (RR29-52: the entity re-anchor per-text), R29-F3 (RR29-68's
remaining leg: the separator-projection echo unprojected at the
propose seat)."""

from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _unit(base, cur, rep, worktree=None):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    worktree = worktree or ("<<<<<<<\n" + cur + "=======\n"
                            + rep + ">>>>>>> \n")
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:1:0",
        marker_span=(0, worktree.count("\n") - 1),
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=worktree)


def test_rr29_f1_absorbed_fragment_keeps_the_base():
    """R29-F1 (fails pre-fix): a symmetric 3-way whose tiny-merge
    absorbs one shared ≤floor fragment — the base's own point count
    (4+1) was compared to the POST-merge n_subs (3) and every
    sub-unit degraded to an empty add/add base."""
    from capybase.conflict_extractor import _split_unit_at_entities

    def big(name, n, tweak=None):
        body = "\n".join(
            f"    x{i} = {n}" for i in range(n))
        return f"def {name}():\n{body}\n"

    small = "def tiny():\n    return 2"
    text = "\n\n".join(
        [big("alpha", 10), big("beta", 10), small, big("gamma", 10)]
    ) + "\n"
    cur = text.replace("x0 = 10", "x0 = 100")
    rep = text.replace("x5 = 10", "x5 = 200")
    subs = _split_unit_at_entities(
        _unit(text, cur, rep), min_region_lines=1, min_sub_lines=8)
    assert len(subs) == 3, len(subs)
    # THE pin from the report: the first sub-unit's base is non-empty
    for u in subs:
        assert (u.base.text or "").strip(), u.unit_id
    # the bases are the REGROUPED fragments (tiny rides its
    # predecessor's base chunk), not the whole-file base
    assert all(len((u.base.text or "").splitlines()) < 40
               for u in subs)


def test_rr29_f2_anchor_is_per_text():
    """R29-F2: the re-anchor computes each side's own second-line
    span — the enc_text-derived single span never again feeds the
    refined trio's enumerations (the coordinate law)."""
    src = (REPO / "src/capybase/structural_resolver.py").read_text()
    i = src.index("R29-F2 (RR29-52)")
    seg = src[i:i + 2200]
    assert "_b_span = _inner_anchor(_base_text)" in seg
    assert "_c_span = _inner_anchor(_cur_text)" in seg
    assert "_r_span = _inner_anchor(_rep_text)" in seg
    assert "span = _inner_anchor(enc_text)" not in seg


def test_rr29_f3_projection_echo_is_unprojected():
    """R29-F3 (fails pre-fix): a weak model echoing the projected
    sides verbatim shipped exploded formatting through every gate —
    the rejoin collapses a maximal run whose newline-free join is a
    REAL raw side line, and only then."""
    from capybase.resolution_engine import _unproject_separators
    raw = "int x = compute(a, NULL);\nint y = 2;\n"
    echoed = "int x = compute(a, NULL\n)\n;\nint y = 2;\n"
    assert _unproject_separators(
        echoed, (raw, raw, raw), True) == raw
    # not projected -> unchanged (None)
    assert _unproject_separators(echoed, (raw,) * 3, False) is None
    # nothing echo-shaped -> unchanged
    assert _unproject_separators(
        "int y = 2;\n", (raw,) * 3, True) is None
    # legitimate multi-line formatting is NEVER rejoined (the join
    # is not a raw line; blank pieces are content)
    legit = "int f(int a,\n        int b) {\n    return a;\n}\n"
    assert _unproject_separators(legit, (raw,) * 3, True) is None
    # wiring: the propose seat calls it
    eng = (REPO / "src/capybase/resolution_engine.py").read_text()
    assert "_unproject_separators(" in eng
    assert "R29-F3" in eng
