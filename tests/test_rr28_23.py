"""REVIEW-REPORT-16 / RR28-23 — created-file multi-op plans apply in
ACCUMULATED (final-coordinate) order, and the RR27-05 accumulation
counts the PRIOR ops' content (the probe catch: the generator read
len(op.content) — the CURRENT op — so any replace/append after a
multi-line creation died in validation)."""


def test_rr28_23_three_op_chain_lands_at_its_declared_points():
    """RR28-23 (fails pre-fix): the report's exact 3-op chain. The
    spans are final-coordinate insertions (the classifier's law,
    classifier.py:213 — an insertion span (lo, lo-1) inserts before
    TARGET line lo), so the chain declares the final file
    [h1, b1, b2, h2] — every op at its declared point. Pre-fix the
    descending application reversed the tail ([h1, h2, b2, b1] — a
    slice start past the growing list's end clamps to append),
    matching NO coherent reading of the spans."""
    from unittest.mock import Mock
    from capybase.plan_simulate import _apply_operations

    ops = [Mock(file="new.py", span=(1, 0), content=["h1", "h2"],
                obligation_id="O1"),
           Mock(file="new.py", span=(2, 1), content=["b1"],
                obligation_id="O2"),
           Mock(file="new.py", span=(3, 2), content=["b2"],
                obligation_id="O3")]
    new_texts, reasons = _apply_operations({}, ops)
    assert reasons == []
    assert new_texts["new.py"] == ["h1", "b1", "b2", "h2"]


def test_rr28_23_sequential_append_chain_reaches_the_intended_file():
    """The report's INTENDED bytes ([h1, h2, b1, b2]) with honest
    final-coordinate spans: a 2-line header followed by two appended
    lines inserts before final lines 3 and 4. Pre-fix: descending
    order reversed the tail to [h1, h2, b2, b1]."""
    from unittest.mock import Mock
    from capybase.plan_simulate import _apply_operations

    ops = [Mock(file="new.py", span=(1, 0), content=["h1", "h2"],
                obligation_id="O1"),
           Mock(file="new.py", span=(3, 2), content=["b1"],
                obligation_id="O2"),
           Mock(file="new.py", span=(4, 3), content=["b2"],
                obligation_id="O3")]
    new_texts, reasons = _apply_operations({}, ops)
    assert reasons == []
    assert new_texts["new.py"] == ["h1", "h2", "b1", "b2"]


def test_rr28_23_accumulation_counts_prior_content_not_current():
    """The probe catch (fails pre-fix): the RR27-05 accumulation
    generator read len(op.content) — the CURRENT op, summed once per
    qualifying prior entry — so a multi-line creation followed by an
    append or a replace died in VALIDATION ("does not fit (1
    lines)"), and validation-count arithmetic only passed
    insertion-only chains by accident."""
    from unittest.mock import Mock
    from capybase.plan_simulate import _apply_operations

    # append after a 2-line creation: insertion before line 3
    ops = [Mock(file="m.py", span=(1, 0), content=["h1", "h2"],
                obligation_id="OA"),
           Mock(file="m.py", span=(3, 2), content=["b2"],
                obligation_id="OB")]
    t, r = _apply_operations({}, ops)
    assert r == [], r
    assert t["m.py"] == ["h1", "h2", "b2"]

    # replace of an accumulated line on a created file
    ops2 = [Mock(file="m.py", span=(1, 0), content=["h1", "h2"],
                 obligation_id="OA"),
            Mock(file="m.py", span=(2, 2), content=["x2"],
                 obligation_id="OB")]
    t2, r2 = _apply_operations({}, ops2)
    assert r2 == [], r2
    assert t2["m.py"] == ["h1", "x2"]


def test_rr28_23_ordinary_files_keep_the_descending_law():
    """Control: pre-existing files still apply in DESCENDING original
    coordinate order (the module's own law) — a two-op replace plan
    lands exactly as before."""
    from unittest.mock import Mock
    from capybase.plan_simulate import _apply_operations

    ops = [Mock(file="e.py", span=(1, 1), content=["A"],
                obligation_id="E1"),
           Mock(file="e.py", span=(3, 3), content=["C"],
                obligation_id="E2")]
    t, r = _apply_operations({"e.py": ["l1", "l2", "l3"]}, ops)
    assert r == []
    assert t["e.py"] == ["A", "l2", "C"]
