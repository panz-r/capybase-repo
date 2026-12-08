"""THE PROBE SPEC AND THE STEP PROBE: construction validates what
from_dict validates (a garbled entry is rejected with its type named,
never coerced); the step's own conflicted file is selected by language,
an absent checker is a NAMED decline, and a missing checker never
starves a probe-able sibling.
"""

from __future__ import annotations

import json

import pytest

from capybase.semantic_probes import ProbeSpec


def _probe():
    """A hand-built spec: the store's round trip rides one."""
    return ProbeSpec(
        probe_id="pr-x", command=("python", "-c", "x"), cwd_rel="",
        focus="parse", input_value=1, input_class="constant",
        origin_kind="constant", provenance="target", region="r1",
        detail="hand-built")


def test_strict_store():
    """The P73 pattern with the standing lesson: JSON roundtrip exact,
    and garbled entries rejected with the type named — no silent
    coercion."""
    probe = _probe()
    assert ProbeSpec.from_dict(
        json.loads(json.dumps(probe.to_dict()))) == probe

    d = probe.to_dict()
    d["command"] = ["python", 7]
    with pytest.raises(ValueError, match="command"):
        ProbeSpec.from_dict(d)

    d = probe.to_dict()
    d["input_value"] = {("a",): 1}      # a tuple key is not JSON
    with pytest.raises(ValueError, match="JSON value"):
        ProbeSpec.from_dict(d)


def test_a_nan_or_infinite_value_refuses_at_intake():
    """Python's json admits NaN and Infinity by default (illegal in
    RFC 8259); a probe's value is serialized into its command, where a
    bare NaN token breaks every strict parser downstream."""
    import dataclasses
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="JSON value"):
            dataclasses.replace(_probe(), input_value=bad)


def test_an_uppercase_extension_still_probes():
    from capybase.semantic_probes import select_step_probe
    got, why = select_step_probe({"a.PY": []})
    assert got is not None and got[0] == "a.PY", why


def test_construction_and_store_gates():
    """Direct construction validates what from_dict validates (a set
    input_value never reaches the caller's json.dumps to explode
    there), and a truncated store dict is garbled, not defaulted — a
    missing input_value must not silently fabricate the null input
    under a borrowed class label."""
    with pytest.raises(ValueError, match="JSON value"):
        ProbeSpec(probe_id="pr-x",
                  command=("python", "-c", "x"), cwd_rel="",
                  focus="parse",
                  input_value={"a": {1, 2}},
                  input_class="constant",
                  origin_kind="constant", provenance="",
                  region="", detail="")
    full = {"probe_id": "pr-x",
            "command": ["python", "-c", "x"], "focus": "parse",
            "input_value": 1, "input_class": "constant",
            "origin_kind": "constant"}
    for missing in ("probe_id", "command", "focus",
                    "input_value", "input_class",
                    "origin_kind"):
        d = dict(full)
        del d[missing]
        with pytest.raises(ValueError,
                           match="required field"):
            ProbeSpec.from_dict(d)


def test_the_language_checkers_table():
    """S29-377 (S29-376's recorded increment): the step probe's
    selection is LANGUAGE-AWARE — python unchanged (the file
    as an import-time script), c/cpp via cc/c++
    -fsyntax-only (parse-level acceptance; out-of-tree
    includes fail identically on all four versions — uniform
    errors stay honest AGREEDs), php -l capability-gated,
    rust recorded-out (single-file rustc is uniform-error
    noise — the harness's own finding)."""
    from capybase.semantic_probes import select_step_probe
    # python unchanged
    (probe, reason) = select_step_probe({"f.py": 1})
    assert probe[0] == "f.py" and probe[2] == "file_import"
    assert probe[1][1:] == ("f.py",) and reason == ""
    # c/cpp/php parse checkers, sorted-first precedence
    (probe, _) = select_step_probe({"z.py": 1, "a.c": 1})
    assert probe == ("a.c", ("cc", "-fsyntax-only", "a.c"),
                     "file_parse")
    (probe, _) = select_step_probe({"m.hpp": 1, "b.cpp": 1})
    assert probe[0] == "b.cpp" and probe[1] == (
        "c++", "-fsyntax-only", "b.cpp")
    (probe, reason) = select_step_probe({"x.php": 1})
    # php is capability-gated: the argv where php exists, the
    # NAMED decline where it does not (this box: absent)
    assert (probe is not None
            and probe[1] == ("php", "-l", "x.php")) or \
           (probe is None and "php not available" in reason)
    # rust declines by name (recorded-out)
    (probe, reason) = select_step_probe({"f.rs": 1})
    assert probe is None and "rust" in reason
    # no covered surface at all
    (probe, reason) = select_step_probe({"Cargo.toml": 1})
    assert probe is None and "no probe surface" in reason


def test_the_capability_decline_is_named(monkeypatch):
    """An absent checker binary is a NAMED decline — never a
    garbage rc-127 probe on all four versions."""
    import capybase.semantic_probes as sp
    (probe, reason) = sp.select_step_probe({"f.c": 1})
    if probe is not None:  # cc exists here; force the leg
        monkeypatch.setattr(sp._shutil, "which",
                            lambda b: None)
        (probe, reason) = sp.select_step_probe({"f.c": 1})
    # RR16-03: the decline now names the EXHAUSTION (candidates
    # were iterated; none's checker was available) rather than
    # the first candidate's binary — the message changed, the
    # named-decline contract did not
    assert probe is None and "no candidate's checker" in reason


def test_rr16_03_missing_checker_falls_through_to_next_candidate():
    """RR16-03: the old selection checked ONLY sorted(covered)[0]'s
    binary — an alphabetically-earlier file whose interpreter was
    missing (php) starved a perfectly probe-able .py sibling (probe
    pre-fix with which() monkeypatched: (None, 'php not available for
    api/client.php')). Candidates are iterated until an available
    checker is found; only genuine exhaustion declines."""
    from unittest import mock
    import capybase.semantic_probes as sp

    with mock.patch.object(
            sp._shutil, "which",
            lambda b: None if b == "php" else f"/usr/bin/{b}"):
        probe, reason = sp.select_step_probe(
            {"api/client.php": 1, "scripts/worker.py": 1})
        assert probe == ("scripts/worker.py",
                         (sp._sys.executable, "scripts/worker.py"),
                         "file_import")
        assert reason == ""
        # every candidate's checker missing -> the named exhaustion
        probe2, reason2 = sp.select_step_probe({"only.php": 1})
        assert probe2 is None and "no candidate's checker" in reason2
    # with everything present, the sorted-first candidate still wins
    probe3, _ = sp.select_step_probe({"a.php": 1, "b.py": 1})
    assert probe3[0] == "a.php"
