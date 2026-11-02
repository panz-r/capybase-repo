

def test_rr25_34_reserved_telemetry_and_metadata_guard():
    """RR25-34 (the report's law: result.metadata unpacked AFTER
    the authoritative keys — a mechanism putting 'status':
    'declined' in its metadata made an ENGAGED takeover journal as
    declined; metadata=None crashed .items() outside the engage
    try, breaking the mechanism's own error isolation; NaN/inf
    floats admitted into the journal; and a double registration
    ran the mechanism twice per stage). The reserved slots win,
    colliding keys render under mechanism_<key>, None and
    non-finite metadata values are dropped, and duplicate
    registration refuses."""
    from types import SimpleNamespace

    import pytest

    from capybase.pipeline import (
        MechanismResult, Pipeline, Stage, StageContext)

    events = []

    class J:
        def emit(self, et, payload, **fields):
            events.append((et, payload, fields))

    class MetaMech:
        name = "meta_mech"
        stage = Stage.PRE_RESOLVE
        def engage(self, ctx):
            return MechanismResult(
                mechanism="meta_mech", action="takeover",
                metadata={"status": "declined", "stage": "sub",
                          "mechanism": "impostor",
                          "action": "noop",
                          "nan": float("nan"), "inf": float("inf"),
                          "good": "kept", "n": 3, "lst": [1]})

    ctx = StageContext(step_index=4, path="a.py", language="python")
    pipe = Pipeline(journal=J())
    pipe.register(MetaMech())
    res = pipe.execute(Stage.PRE_RESOLVE, ctx)
    assert res is not None
    et, payload, fields = events[-1]
    assert payload["status"] == "engaged"      # NOT 'declined'
    assert payload["stage"] == Stage.PRE_RESOLVE.value
    assert payload["mechanism"] == "meta_mech"
    assert payload["action"] == "takeover"     # NOT 'noop'
    # colliding keys render under their own namespace
    assert payload["mechanism_status"] == "declined"
    assert payload["mechanism_action"] == "noop"
    # non-finite floats dropped; honest scalars kept; others kept
    assert "nan" not in payload and "inf" not in payload
    assert payload["good"] == "kept" and payload["n"] == 3
    assert fields.get("step_index") == 4 and fields.get("path") == "a.py"

    # metadata=None does not crash the execute
    class NoneMeta:
        name = "none_meta"
        stage = Stage.PRE_RESOLVE
        def engage(self, ctx):
            return MechanismResult(
                mechanism="none_meta", action="takeover",
                metadata=None)
    pipe2 = Pipeline(journal=J())
    pipe2.register(NoneMeta())
    assert pipe2.execute(Stage.PRE_RESOLVE, ctx) is not None
    assert events[-1][1]["status"] == "engaged"

    # duplicate registration refuses by name
    with pytest.raises(ValueError, match="already registered"):
        pipe2.register(NoneMeta())
