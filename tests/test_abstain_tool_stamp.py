"""Pins: the infra-abstain path records the oracle that ACTUALLY
decided. The whole-file C build stamps ``syntax_tool`` before running;
when the build machinery dies and the gate abstains to the standalone
fallback, that pre-build stamp would read in the journal as a build
verdict and would exclude the abstain world from the repair-damage
revert (which skips exactly the build stamp, on the premise that the
build gate applies the identical tolerances)."""

from __future__ import annotations

import tempfile
from types import SimpleNamespace

from capybase.verification import (
    BuildStateTracker,
    ValidationConfig,
    VerificationEngine,
)

# NEVER a bare /tmp repo: git would create /tmp/.git on the host.
_ISOLATED_REPO = tempfile.mkdtemp(prefix="capybase-test-abstain-")

_CODE = "int main(void) { return 0; }\n"

# a synthetic machinery death (the autotools class: the build tooling
# itself is broken — no evidence about any source file)
_MACHINERY_DEATH = (
    "configure: error: cannot find ltmain.sh\n"
    "make: *** [Makefile:4: src/x.lo] Error 1\n")


def _engine(events) -> VerificationEngine:
    eng = VerificationEngine.default(ValidationConfig())
    eng.config.cc_build_command = "make -j4"
    eng.config.require_syntax_if_supported = True
    eng.build_state = BuildStateTracker(
        event_sink=lambda e, p: events.append((e, p)))
    return eng


def test_abstain_stamps_the_oracle_that_decided(monkeypatch):
    """On the abstain path the standalone fallback decides the verdict,
    so the deciding-oracle stamp is the fallback's — not the build
    command's. A machinery-death build whose fallback parse passes must
    not journal the build as its oracle."""
    import capybase.verification as V

    events: list = []
    eng = _engine(events)
    monkeypatch.setattr(
        V, "_run_shell_tree", lambda cmd, **kw: SimpleNamespace(
            returncode=1, stderr=_MACHINERY_DEATH, stdout=""))
    monkeypatch.setattr(
        V, "_compile_ccs", lambda whole, **kw: (True, "ok"))

    r = eng.verify_file(
        "main.c", "c", _CODE, [], repo_root=_ISOLATED_REPO,
        whole_text=_CODE)
    assert r.passed, "machinery death must never reject the merge"
    assert r.features.get("build_infra_abstain") == "ltmain_missing"
    assert r.features.get("syntax_tool") == "standalone_gcc"
