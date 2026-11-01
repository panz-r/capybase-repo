

def test_rr19_65_choice_questions_carry_anchor_and_evidence():
    """RR19-65 (adopted as CONTRACT ALIGNMENT with the impact
    calibrated): anchor/evidence_lines are documented as QUESTION-LEVEL
    fields but their serialization sat inside the claim branch — a
    choice question carrying them serialized neither. CALIBRATION: no
    live choice constructor passes these fields today (every one folds
    its evidence through context=; the sole evidence_lines producer is
    the claim site), so the report's blinded-screening scenario names a
    payload that does not occur — the fix makes the dataclass's
    documented shape hold for both kinds. The claim payload is
    byte-identical (the appends run in the same order, after the
    criteria branch)."""
    from capybase.decisions import DecisionQuestion, SourceAnchor
    q = DecisionQuestion(
        text="Which candidate replaces compute()?",
        options=["compute_v2", "execute"],
        anchor=SourceAnchor(repo_path="src/calc.py", symbol="compute",
                            line=42),
        evidence_lines=["- def compute(x): return x * 2",
                        "+ def compute_v2(x): return x * 3"],
        kind="choice",
    )
    body = q.to_body(model="system-one-v1")
    state = body["state"]
    assert "origin: src/calc.py" in state, state
    assert "def compute(x): return x * 2" in state
    assert "def compute_v2(x): return x * 3" in state
