"""R50-EXPERIMENT's three ICs (the warm/cold experiment's closure —
see PLAN-LEDGER "R50 WARM/COLD EXPERIMENT CLOSED").

The forensic basis (duckdb-0122, TRIAL-R50): the armed session's
pre-merge baseline faithfully carried a TRANSIENTLY-BROKEN upstream
parent (parser.cpp on the new API; the header member was the human
MERGE's fixup, stripped by S30-233's design) — reproduced byte-exact.
All three toolchain-probe texts (current, replayed, ORACLE) failed the
gate identically at src/parser/parser.cpp:283, yet (a) the preflight
DECLINED (its sig is conflict-file-scoped → sig=[] on sibling
failances, and _cargo_dep_source_errors read True for any failing
C-family output — gcc never emits rust's `-->`), (b) the session ran,
the causal loop churned the unowned sibling, and the row read a
resolver ESCALATE, and (c) the late oracle probe "passed" in 2.2s
through the sibling_only EXCUSE → oracle_builds=True → every
GATE_UNAVAILABLE door closed.

IC-A: the preflight's ORACLE-DEAD arm — infra-class (INFRA_LOST), the
      model never consulted. IC-B: an excused oracle pass reads None +
      cause, never True. IC-C: the dep_errors classifier speaks each
      family's own location grammar.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent

_M = None


def _harness():
    global _M
    if _M is None:
        import importlib.util
        import sys
        name = "lerw_r50exp"
        spec = importlib.util.spec_from_file_location(
            name, REPO / "scripts" / "live_eval_realworld.py")
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        try:
            spec.loader.exec_module(m)
        finally:
            sys.modules.pop(name, None)
        _M = m
    return _M


# The 0122 probe-leg output (the live row's own evidence, verbatim
# shapes): the sibling parser error with a RELATIVE gcc location, make
# driver lines, no `-->` anywhere.
_ERR_0122 = (
    "Built target duckdb_bind_tableref\n"
    "[ 20%] Building CXX object "
    "src/parser/CMakeFiles/duckdb_parser.dir/ub_duckdb_parser.cpp.o\n"
    "../../../src/parser/parser.cpp:283:40: error: \u2018struct "
    "duckdb::CompiledGrammar\u2019 has no member named \u2018GetTokenizer\u2019\n"
    "gmake[2]: *** [src/parser/CMakeFiles/duckdb_parser.dir/build.make:79:"
    " ub_duckdb_parser.cpp.o] Error 1\n"
)


def _cpp_case(**kw):
    m = _harness()
    base = {
        "id": "duckdb-history-0122",
        "path": "extension/autocomplete/autocomplete_extension.cpp",
        "language": "cpp", "base": "b\n", "current": "c\n",
        "replayed": "r\n", "expected_resolved": "o\n",
        "marker_original": "<<<<<<<\n=======\n>>>>>>>\n",
        "dataset": "duckdb-history", "merge_sha": "x",
    }
    base.update(kw)
    return m.Case(**base)


def _gate(responses):
    """A fake _run_shell_tree: one (rc, output) per call, in order."""
    def fake(cmd, **kw):
        rc, out = responses.pop(0)
        return SimpleNamespace(returncode=rc, stdout="", stderr=out)
    return fake


class TestOracleDeadArm:
    """R50-EXPERIMENT IC-A — the arm's five shapes."""

    def _drive(self, monkeypatch, case, responses, tmp_path):
        m = _harness()
        repo = tmp_path / "r"
        target = repo / case.path
        target.parent.mkdir(parents=True)
        target.write_text("<<<<<<<\nx\n=======\n>>>>>>>\\n")
        m._DETECTED_BUILD_CMD[case.id] = "cmake --build build"
        monkeypatch.setattr(m, "_run_shell_tree", _gate(list(responses)))
        return m._toolchain_era_probe(repo, case, has_crate=True)

    def test_the_0122_shape_fires(self, tmp_path, monkeypatch):
        """All three legs rc=2 with the SAME first-party sibling error
        (empty conflict-file sig): the arm fires, the strict class
        stays declined, and IC-C made the legs' dep_errors honest."""
        m = _harness()
        probe = self._drive(monkeypatch, _cpp_case(), [(2, _ERR_0122)] * 3,
                            tmp_path)
        assert probe["tree_unbuildable"] is True
        # the strict class stays declined — the conflict-file sig is
        # empty (the failure is a sibling); this arm, not that one,
        # owns the class
        assert probe["toolchain_dead"] is False
        # IC-C inside the probe: gcc's own grammar, relative in-tree
        # locations read dep_errors=False (True under the old bug)
        assert probe["probes"]["oracle"]["dep_errors"] is False
        assert probe["unbuildable_keys"] == [
            "parser.cpp|error: \u2018struct duckdb::CompiledGrammar\u2019 "
            "has no member named \u2018GetTokenizer\u2019"]
        assert probe["probes"]["oracle"]["first_party"] is True

    def test_oracle_undecidable_declines(self, tmp_path, monkeypatch):
        """0110's own probe shape: the oracle leg never completed (the
        987s phase wall) — undecidable is not dead."""
        m = _harness()
        case = _cpp_case(id="duckdb-history-0110")
        calls = {"n": 0}

        def fake(cmd, **kw):
            if calls["n"] < 2:
                calls["n"] += 1
                return SimpleNamespace(
                    returncode=2, stdout="", stderr=_ERR_0122)
            raise RuntimeError("probe phase wall exceeded")

        repo = tmp_path / "r"
        target = repo / case.path
        target.parent.mkdir(parents=True)
        target.write_text("<<<<<<<\n")
        m._DETECTED_BUILD_CMD[case.id] = "cmake --build build"
        monkeypatch.setattr(m, "_run_shell_tree", fake)
        probe = m._toolchain_era_probe(repo, case, has_crate=True)
        assert probe["tree_unbuildable"] is False

    def test_content_matters_declines(self, tmp_path, monkeypatch):
        """The oracle's failure set DIFFERS from the sides' (its text
        changes the errors): a resolution could still fix it — the
        resolver row stays (0110's header-caller class)."""
        oracle_out = ("extension/autocomplete/"
                      "autocomplete_extension.cpp:9:9: error: other\n")
        probe = self._drive(
            monkeypatch, _cpp_case(id="x-cm"),
            [(2, _ERR_0122), (2, _ERR_0122), (2, oracle_out)], tmp_path)
        assert probe["tree_unbuildable"] is False

    def test_composite_shape_fires(self, tmp_path, monkeypatch):
        """Shared sibling failure PLUS per-side conflict-file errors
        (oracle keys ⊆ the sides' intersection): the sibling failure
        exists independent of any resolution."""
        side = lambda n: (f"extension/autocomplete/"
                          f"autocomplete_extension.cpp:{n}:{n}: error: s\n")
        probe = self._drive(
            monkeypatch, _cpp_case(id="x-comp"),
            [(2, _ERR_0122 + side(1)), (2, _ERR_0122 + side(2)),
             (2, _ERR_0122)], tmp_path)
        assert probe["tree_unbuildable"] is True

    def test_rust_never_fires(self, tmp_path, monkeypatch):
        """The arm is the C-family location grammar's; rust keeps the
        strict class (which still fires for it)."""
        m = _harness()
        case = _cpp_case(
            id="tokio-history-0109", path="src/lib.rs", language="rust",
            dataset="tokio-history")
        err = "error[E0658]: x\n  --> src/lib.rs:9:5\n"
        probe = self._drive(monkeypatch, case, [(1, err)] * 3, tmp_path)
        assert probe["tree_unbuildable"] is False
        assert probe["toolchain_dead"] is True


class TestOracleDeadRow:
    """The arm's row shape and its consumption wiring."""

    def test_mark_tree_unbuildable_shape(self):
        m = _harness()
        import time
        res = m.CaseResult(id="x", language="cpp", dataset="duckdb-history")
        out = m._mark_tree_unbuildable(
            res, {"gate": "cmake --build build",
                  "unbuildable_keys": ["parser.cpp|error: no member"]},
            time.time() - 3.0)
        # the RR43-22 shape every infra-aware consumer keys on:
        # verdict-path ESCALATE + terminal_reason INFRA_LOST, never a
        # verdict-as-terminal
        assert out.escalated is True
        assert out.terminal_reason == "INFRA_LOST"
        # the toolchain is FINE — ESCALATE_TOOLCHAIN is a different class
        assert out.toolchain_dead is False
        assert "tree unbuildable by construction" in out.reason
        assert "first-party" in out.reason
        assert "parser.cpp|error: no member" in out.reason

    def test_runner_and_classifier_wiring(self):
        """Source law: both cached-probe branches in the runner check
        tree_unbuildable (the early skip rides the same cross-repeat
        cache branch as toolchain-dead), the classifier carries the
        class beside era_dead, and the census outcome can read
        'unbuildable'."""
        src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
        # the classifier record, the probe return field, BOTH runner
        # branches (the pre-materialization cache skip + the post-probe
        # branch), and the census outcome — six seats, all present.
        # TRIAL-R89: the per-era retry's branch adds three more reads
        # (the retry's own probe-outcome census + post-retry re-check)
        # — nine seats.
        assert src.count('"tree_unbuildable"') == 9
        assert '_mark_tree_unbuildable(res, _cached_probe, t0)' in src
        # the classifier's record rides beside era_dead
        assert '"tree_unbuildable"' in src.split("rec[\"class\"] = "
                                                 "\"era_dead\"")[1][:400]
        assert '"unbuildable"' in src  # the census outcome arm


class TestExcusedOraclePass:
    """R50-EXPERIMENT IC-B — an excused oracle pass is not evidence the
    tree builds."""

    def _drive(self, monkeypatch, excuse_after):
        m = _harness()
        case = _cpp_case()
        repo = Path(_ISOLATED_REPO) / "r50exp-icb"
        target = repo / case.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x")
        m._ORACLE_PROBE_CACHE.pop(case.id, None)
        m._ORACLE_PROBE_CAUSE.pop(case.id, None)
        m._C_BUILD_EXCUSE.pop(case.id, None)
        m._C_BUILD_TIMED_OUT.discard(case.id)

        def fake_builds(repo_, case_, timeout_s=None):
            if excuse_after:
                m._C_BUILD_EXCUSE[case_.id] = "sibling_only"
            else:
                m._C_BUILD_EXCUSE.pop(case_.id, None)
            return True

        monkeypatch.setattr(m, "_c_builds", fake_builds)
        try:
            return (m._oracle_builds(repo, case, None),
                    m._ORACLE_PROBE_CAUSE.get(case.id, ""))
        finally:
            m._ORACLE_PROBE_CACHE.pop(case.id, None)
            m._ORACLE_PROBE_CAUSE.pop(case.id, None)
            m._C_BUILD_EXCUSE.pop(case.id, None)

    def test_excused_sibling_only_reads_none(self, monkeypatch):
        """0122's shape: the oracle's gate DIED at the sibling (2.2s)
        but the sibling_only excuse passed it — oracle_builds must read
        None (undecidable) with the cause stamped, never True."""
        result, cause = self._drive(monkeypatch, excuse_after=True)
        assert result is None
        assert cause == "excused_sibling_only"

    def test_genuine_rc0_pass_still_true(self, monkeypatch):
        """0110's control: a GENUINE full pass (the 805s build; the
        rc-0 path clears the excuse marker by the "absent after an
        rc-0 build" law) keeps oracle_builds=True — its resolver
        ESCALATE and the R49 triage stand."""
        result, cause = self._drive(monkeypatch, excuse_after=False)
        assert result is True
        assert cause == ""


class TestDepErrorsFamilyGrammar:
    """R50-EXPERIMENT IC-C — the classifier speaks each family's own
    location grammar."""

    def test_c_family_relative_locations_read_false(self):
        """THE 0122 shape: gcc locates the tree's own code with
        RELATIVE paths — under the old unconditional rust grammar this
        read True (no `-->` lines), vetoing the strict class for every
        failing C/C++ probe triple."""
        m = _harness()
        assert m._cargo_dep_source_errors(_ERR_0122, "cpp") is False
        # the same output under the rust default (the old bug shape)
        assert m._cargo_dep_source_errors(_ERR_0122) is True

    def test_c_family_absolute_only_and_no_locations(self):
        m = _harness()
        assert m._cargo_dep_source_errors(
            "/usr/include/c++/12/string:99:1: error: x\n", "c") is True
        assert m._cargo_dep_source_errors(
            "gmake: *** [Makefile:136: all] Error 2\n", "cpp") is True

    def test_probe_threads_the_family(self):
        """Source law: the probe's dep_errors call passes
        case.language — the grammar is chosen per case, not defaulted."""
        src = (REPO / "scripts" / "live_eval_realworld.py").read_text()
        assert "_cargo_dep_source_errors(\n                        out, " \
               "case.language)" in src

    def test_first_party_location_class(self):
        """The arm's first-party predicate: relative in-tree paths are
        first-party; vendored roots and absolute system headers are
        not."""
        m = _harness()
        assert m._cc_first_party_errors(_ERR_0122) is True
        assert m._cc_first_party_errors(
            "third_party/re2/re2.cpp:9:9: error: x\n") is False
        assert m._cc_first_party_errors(
            "/usr/include/stdio.h:1:2: fatal error: nope\n") is False
        assert m._cc_first_party_errors("gmake: Error 1\n") is False


class TestLiveRowEvidence:
    """The evidence this fix keys on, read from the trial rows (skip
    when the scratch artifacts are gone — the facts are in the ledger).
    """

    R50 = Path("/var/tmp/m15abc/resultsR50.json")
    R49 = Path("/var/tmp/m15abc/resultsR49.json")

    def test_r50_0122_the_poisoned_row(self):
        if not self.R50.exists():
            return
        import json
        row = [r for r in json.loads(self.R50.read_text())
               if r.get("id") == "duckdb-history-0122"][0]
        tp = row.get("toolchain_probe") or {}
        probes = tp.get("probes") or {}
        # the oracle-dead evidence: all three legs failed, oracle
        # included, with the first-party sibling error
        assert all(probes[k]["rc"] == 2
                   for k in ("current", "replayed", "oracle"))
        assert any("parser.cpp" in e and "GetTokenizer" in e
                   for e in probes["oracle"].get("errors") or [])
        # the suppressed contradiction: the excuse read the failed
        # oracle gate as a pass
        assert row.get("oracle_builds") is True
        assert row.get("compiles_excused") == "sibling_only"
        # and the mode divergence that built the broken tree
        assert (row.get("materialization") or {}).get("baseline") == \
            "pre_merge"

    def test_r49_0110_the_disarm_constraint(self):
        """0110 keeps its resolver row: its probe's oracle leg never
        completed (rc None — the arm disarms), and its late oracle
        probe was a GENUINE pass (805.3s — the rc-0 path), not an
        excused one; the R49 triage's ESCALATE stands."""
        if not self.R49.exists():
            return
        import json
        row = [r for r in json.loads(self.R49.read_text())
               if r.get("id") == "duckdb-history-0110"][0]
        tp = row.get("toolchain_probe") or {}
        assert (tp.get("probes") or {}).get("oracle", {}).get("rc") is None
        oracle_probe = [e for e in row.get("harness_builds") or []
                        if e.get("site") == "oracle_probe"]
        assert oracle_probe and oracle_probe[0]["duration_s"] > 60.0
        assert oracle_probe[0]["outcome"] == "pass"


# NEVER pin a bare /tmp repo/cwd: git then creates /tmp/.git and
# pollutes the host's shared tmp ancestry for unrelated tooling.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
