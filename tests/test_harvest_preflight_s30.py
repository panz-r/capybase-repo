"""S30-128: THE HARVEST PREFLIGHT — M11-8's launch conditions
in one place, zero model calls: the /tmp headroom (space AND
inodes — the observed failure class was 100% inodes), the corpus
manifest (fail-fast, the stamp), the SANCTIONED provider
resolution (never an endpoint probe), the toolchain record (the
S30-9 pinning), the out path. Any failure is the named refusal but one:
a machine under the memory floor is recorded and the launch goes on — the
run waits at each step until the floor is met (2026-12-15).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]
                       / "scripts"))

import pytest  # noqa: E402

# provider-AGNOSTIC on purpose (the endpoint guard's law: a
# machine-derived provider name is a host name — never tracked;
# the pin takes whatever real provider exists, skips otherwise)
_REAL_PROVIDERS = sorted(
    (Path.home() / ".config" / "capybase" / "providers").glob(
        "*.json")) if (Path.home() / ".config" / "capybase"
                       / "providers").is_dir() else []

from harvest_preflight import (  # noqa: E402
    MEM_MIN_AVAILABLE_GB,
    check_corpus,
    check_memory_available,
    check_out_writable,
    check_provider,
    check_tmp_inodes,
    check_tmp_space,
    check_toolchain,
)


def test_the_tmp_checks_are_threshold_honest():
    # the REAL /tmp with a zero floor passes; an impossible floor
    # fails — the check reads the live value, never a guess
    zero = check_tmp_space(min_gb=0)
    assert zero["pass"] and zero["free_gb"] >= 0
    assert not check_tmp_space(min_gb=1e9)["pass"]
    inv = check_tmp_inodes(min_free=0)
    assert inv["pass"] and inv["free"] >= 0
    assert not check_tmp_inodes(min_free=10**12)["pass"]


def test_the_memory_check_is_threshold_honest(tmp_path):
    # the live value with a zero floor passes; an impossible floor fails
    zero = check_memory_available(min_gb=0)
    assert zero["pass"] and zero["available_gb"] >= 0
    assert not check_memory_available(min_gb=1e9)["pass"]
    # the check reads MemAvailable, not MemFree: file cache is reclaimable
    sample = tmp_path / "meminfo"
    sample.write_text("MemTotal:       10000000 kB\n"
                      "MemFree:          100000 kB\n"
                      "MemAvailable:    5000000 kB\n")
    read = check_memory_available(min_gb=4, meminfo=str(sample))
    assert read["pass"] and read["available_gb"] == 4.8
    under = check_memory_available(min_gb=6, meminfo=str(sample))
    assert not under["pass"]
    # under the floor is no refusal: the run waits at each step instead
    assert under["refuses"] is False
    assert check_memory_available(min_gb=4, meminfo=str(sample))["refuses"] is False
    # unreadable is a named refusal, never a silent pass
    gone = check_memory_available(meminfo=str(tmp_path / "absent"))
    assert not gone["pass"] and gone["refuses"] is True
    assert "meminfo unreadable" in gone["error"]


def test_the_memory_floor_reads_its_knob_only_when_unpassed(
        tmp_path, monkeypatch):
    # the inode floor's hermetic seat: a shared host's load is other
    # tenants' state, so the CLI seat's pass leg names a low floor; a
    # live launch sets nothing and keeps the law's
    sample = tmp_path / "meminfo"
    sample.write_text("MemAvailable:    5000000 kB\n")
    monkeypatch.setenv("CAPYBASE_MEM_MIN_AVAILABLE_GB", "4")
    low = check_memory_available(meminfo=str(sample))
    assert low["pass"] and low["min_gb"] == 4.0
    assert not check_memory_available(min_gb=6, meminfo=str(sample))["pass"]
    monkeypatch.delenv("CAPYBASE_MEM_MIN_AVAILABLE_GB")
    kept = check_memory_available(meminfo=str(sample))
    assert not kept["pass"] and kept["min_gb"] == MEM_MIN_AVAILABLE_GB
    # the law's floor (2026-12-15): 7 GB, since the cases that needed more
    # have left the corpus
    assert MEM_MIN_AVAILABLE_GB == 7.0


def test_the_run_reads_every_launch_condition(tmp_path):
    from harvest_preflight import run_preflight
    d = tmp_path / "corpus"
    d.mkdir()
    names = [c["check"] for c in run_preflight(
        "no-such-provider", d, tmp_path / "out.json")]
    assert names == ["tmp_space", "tmp_inodes", "memory_available",
                     "corpus_manifest", "provider", "toolchain",
                     "out_writable"]


def test_the_corpus_check(tmp_path):
    d = tmp_path / "corpus"
    d.mkdir()
    (d / "axum-history-0001.json").write_text("{}")
    ok = check_corpus(d)
    assert ok["pass"] and ok["stamp"].startswith("v2@")
    assert ok["total"] == 1
    (d / "axum-history-0002.json").write_text("{bad")
    bad = check_corpus(d)
    assert not bad["pass"]
    assert "axum-history-0002.json" in bad["error"]
    # RR50 (the register's empty-corpus leg): an existing-but-EMPTY
    # dir was the surviving fail-open (green total: 0); and the
    # non-directory path gets its OWN wording (not "absent")
    empty = tmp_path / "empty-corpus"
    empty.mkdir()
    e = check_corpus(empty)
    assert not e["pass"] and "empty" in e["error"], e
    afile = tmp_path / "not-a-dir"
    afile.write_text("x")
    n = check_corpus(afile)
    assert not n["pass"] and "not a directory" in n["error"], n
    # RR51-09: the ABSENT leg — un-pinned since 394a8da5 (the Phase-2
    # item delivered the empty and non-dir legs only); a path that
    # exists NOWHERE gets the absent wording, its own named refusal
    gone = check_corpus(tmp_path / "never-created-corpus")
    assert not gone["pass"] and "absent" in gone["error"], gone


def test_the_provider_check_refuses_named():
    # a nonexistent provider: the NAMED refusal with the
    # concrete error (the sanctioned resolution path — the
    # resolution error IS the check's output)
    bad = check_provider("no-such-provider")
    assert not bad["pass"]
    assert "no-such-provider" in bad["error"] \
        or bad["provider"] == "no-such-provider"


def test_the_toolchain_and_out_checks(tmp_path):
    tc = check_toolchain()
    assert tc["pass"] and "git" in tc["versions"]
    out = tmp_path / "sub" / "results.json"
    assert check_out_writable(out)["pass"]


@pytest.mark.skipif(not _REAL_PROVIDERS,
                    reason="no provider config on this machine")
def test_the_cli_refusal_and_pass(tmp_path):
    import subprocess
    script = str(Path(__file__).resolve().parents[1]
                 / "scripts" / "harvest_preflight.py")
    # a bad provider refuses (exit 1) — the named check list
    r = subprocess.run(
        [sys.executable, script, "--provider", "no-such",
         "--corpus-dir", str(tmp_path), "--out",
         str(tmp_path / "r.json")],
        capture_output=True, text=True)
    assert r.returncode == 1
    assert "PREFLIGHT REFUSED" in r.stdout
    # a clean setup passes and writes the snapshot. The provider
    # check runs against a HERMETIC config root (the REAL
    # provider + its profile copied in): the ambient resolution
    # is env-dependent — the pytest sandbox overrides HOME,
    # correctly — and a pin must not depend on ~/.config
    import json as _json
    import shutil as _sh
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "axum-history-0001.json").write_text("{}")
    cfg = tmp_path / "cfgroot"
    (cfg / "providers").mkdir(parents=True)
    real_cfg = Path.home() / ".config" / "capybase"
    prov_path = _REAL_PROVIDERS[0]
    prov_name = prov_path.stem
    _sh.copy(prov_path,
             cfg / "providers" / prov_path.name)
    prov = _json.loads(prov_path.read_text())
    _sh.copy(
        real_cfg / f"model_profile.{prov['profile']}.json",
        cfg / f"model_profile.{prov['profile']}.json")
    snap = tmp_path / "snap.json"
    # hermetic: the inode floor is a SHARED-HOST condition (other tenants'
    # /tmp pressure), not this seat's subject — pinned low so the pass leg
    # tests the CLI logic, not the host census. The memory floor is pinned
    # impossibly HIGH: a machine under it does not refuse a launch (the run
    # waits at each step), and the pass leg must say so on any host
    import os as _os
    _env = dict(_os.environ,
                CAPYBASE_TMP_MIN_FREE_INODES="0",
                CAPYBASE_MEM_MIN_AVAILABLE_GB="1000000")
    r2 = subprocess.run(
        [sys.executable, script, "--provider", prov_name,
         "--config-dir", str(cfg),
         "--corpus-dir", str(corpus), "--out",
         str(tmp_path / "r.json"), "--json", str(snap)],
        capture_output=True, text=True, env=_env)
    assert r2.returncode == 0, r2.stdout
    assert "PREFLIGHT PASS" in r2.stdout
    assert "[WAIT] memory_available" in r2.stdout and "[FAIL]" not in r2.stdout
    snap_data = _json.loads(snap.read_text())
    checks = {c["check"]: c for c in snap_data["preflight"]}
    assert checks["memory_available"]["pass"] is False
    assert checks["memory_available"]["refuses"] is False
    assert checks["provider"]["provider"] == prov_name
    assert checks["provider"]["profile_loaded"] is True


def test_the_corpus_check_names_os_errors(tmp_path):
    """S30-128b: an UNREADABLE case file (OSError, not a parse
    error) is the named refusal too — the preflight never
    crashes on the environment it is checking (the fingerprint
    read was unwrapped before)."""
    import os
    d = tmp_path / "corpus2"
    d.mkdir()
    f = d / "axum-history-0001.json"
    f.write_text("{}")
    os.chmod(f, 0o000)
    try:
        if os.access(f, os.R_OK):
            import pytest
            pytest.skip("running as root — chmod 0 is readable")
        r = check_corpus(d)
        assert not r["pass"]
        assert ("axum-history" in r["error"]
                or "PermissionError" in r["error"]
                or "OSError" in r["error"])
    finally:
        os.chmod(f, 0o644)
