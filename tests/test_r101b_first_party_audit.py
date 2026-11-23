"""TRIAL-R101-b pins: the first-party decision's recorded inputs.

php-0224 (and php-0236 with the identical key): the oracle, current,
and replayed legs all fail the gate on the same zend_vm_opcodes.h
error, yet the oracle-dead arm declined — its one declining input is
the ``first_party`` boolean. Only the basename error KEYS reached the
row, so the raw gcc lines the guard judged were unrecoverable, and
three candidate fixes for the arm were each falsified for want of
them (one would have relabelled a PASS row as infrastructure).

The audit records the DECISION'S INPUTS and never changes the
decision: these pins hold both halves of that contract.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import live_eval_realworld as L  # noqa: E402

_0224 = ("Zend/zend_vm_opcodes.h:31:35: error: operator ‘==’ has no "
         "left operand")


def test_r101b_audit_names_the_relative_in_tree_form():
    a = L._cc_first_party_audit(_0224)
    assert a["locations"] and a["locations"][0]["verdict"] == "first_party"
    assert a["locations"][0]["path"] == "Zend/zend_vm_opcodes.h"
    assert a["error_lines_without_location"] == []


def test_r101b_audit_names_each_decline_reason():
    for line, why in (
        ("/var/tmp/x/r/Zend/zend_vm_opcodes.h:31:35: error: x",
         "declined:absolute_path"),
        ("third_party/v.h:1:1: error: x", "declined:vendored_root"),
        ("deps/d.h:1:1: error: x", "declined:vendored_root"),
    ):
        a = L._cc_first_party_audit(line)
        assert a["locations"][0]["verdict"] == why, line


def test_r101b_audit_records_error_lines_that_carry_no_location():
    """A key and a location share one grammar prefix (``path:line:col:``),
    so NO line yields a key without a location — the audit must still
    surface malformed error lines rather than lose them (this is the
    only way an ``error:`` can exist beside an empty location list)."""
    line = ("  zend_vm_opcodes.h:31: error: operator ‘==’ has no left "
            "operand")
    assert L._cc_error_keys(line) == []         # no col -> no key either
    assert L._cc_first_party_errors(line) is False
    a = L._cc_first_party_audit(line)
    assert a["locations"] == []
    assert len(a["error_lines_without_location"]) == 1
    assert "zend_vm_opcodes.h" in a["error_lines_without_location"][0]
    # the invariant the 0224 investigation established: wherever a key
    # is extracted, the guard DID see a location (so a False can only
    # ever come from an absolute or vendored path, never from a
    # locationless line)
    assert L._cc_error_keys(_0224)
    assert L._cc_first_party_audit(_0224)["locations"]


def test_r101b_audit_is_bounded_and_quiet_on_clean_output():
    noise = "\n".join(f"noise {i}" for i in range(50))
    assert L._cc_first_party_audit(noise) == {
        "locations": [], "error_lines_without_location": []}
    many = "\n".join(f"src/f{i}.c:1:1: error: x" for i in range(40))
    a = L._cc_first_party_audit(many)
    assert len(a["locations"]) == 6
    assert all(len(r["raw"]) <= 160 for r in a["locations"])


def test_r101b_the_guard_itself_is_unchanged():
    """The contract's other half: the boolean is exactly what it was —
    the audit is advisory and cannot have altered the verdict path."""
    assert L._cc_first_party_errors(_0224) is True
    assert L._cc_first_party_errors(
        "/usr/include/c++/15/bits/stl_construct.h:133:7: error: x") is False
    assert L._cc_first_party_errors("third_party/v.h:1:1: error: x") is False


_SRC = (Path(__file__).resolve().parents[1] / "scripts"
        / "live_eval_realworld.py").read_text(encoding="utf-8")


def test_r101b_wiring_the_oracle_leg_records_the_audit():
    """The oracle leg — the arm's only consumer — stores the audit
    beside the boolean, AFTER it (the boolean is computed first and
    never depends on the audit)."""
    i = _SRC.index('probes[name]["first_party"] = (')
    j = _SRC.index('_cc_first_party_audit(out)', i)
    assert j > i
    assert 'probes[name]["first_party_audit"]' in _SRC[i:j + 40]
