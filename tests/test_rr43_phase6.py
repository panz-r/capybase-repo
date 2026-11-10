"""Round 43 REVIEW-REPORT-31 pins — phase 6 (P2: RR43-07/RF-890 — the
shared shell-export vocabulary). RED at HEAD (commit after P1b),
stash-verified."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load_harness():
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "lerw_rr43c", REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["lerw_rr43c"] = m
    spec.loader.exec_module(m)
    return m


def test_rr43_07_shell_exported_run_starts():
    """The documented provider flow (AGENTS.md: eval "$(capybase
    provider show X --shell)") emits INTERPOLATED export forms the
    quoted-literal scan refused — CAPYBASE_PROFILE_PATH,
    CAPYBASE_API_KEY_ENV, CAPYBASE_SYSTEMONE_API_KEY_ENV all bricked
    the run at the misspelling gate. The gate's vocabulary now unions
    the SHARED constant, the quoted literals, and the export-form scan;
    the R42 CONSUST typo class stays refused."""
    m = _load_harness()
    known = m._known_env_names()
    for name in ("CAPYBASE_PROFILE_PATH", "CAPYBASE_API_KEY_ENV",
                 "CAPYBASE_SYSTEMONE_API_KEY_ENV", "CAPYBASE_PROVIDER",
                 "CAPYBASE_BASE_URL", "CAPYBASE_SYSTEMONE_BASE_URL"):
        assert name in known, name
    # the typo class the gate exists for stays refused
    assert "CAPYBASE_INTENT_CONTRADICTION_CONSUST" not in known
    assert not [n for n in known if n.endswith("CONSUST")]


def test_rr43_07_the_constant_covers_every_emitted_export():
    """The shared-constant law: every `export CAPYBASE_X=` name cli.py's
    emitter can produce is in SHELL_EXPORT_ENV_NAMES (the emitter
    validates at emit time — a name added without the constant fails
    LOUDLY at emit instead of silently bricking the documented flow at
    the gate), and the harness's gate consumes the same tuple."""
    from capybase.provider_config import SHELL_EXPORT_ENV_NAMES
    cli_src = (REPO / "src" / "capybase" / "cli.py").read_text()
    emitted = set(re.findall(r'export (CAPYBASE_[A-Z0-9_]+)=', cli_src))
    assert emitted, "the scan must find the emitter's export lines"
    missing = emitted - set(SHELL_EXPORT_ENV_NAMES)
    assert not missing, f"emitted but not in the shared constant: {missing}"
    # the emitter validates against the constant at emit time
    assert "SHELL_EXPORT_ENV_NAMES" in cli_src
    # and the refuser consumes the same tuple
    hsrc = (REPO / "scripts" / "live_eval_realworld.py").read_text()
    assert hsrc.count("SHELL_EXPORT_ENV_NAMES") >= 1
