"""S30-129: THE HARVEST LAUNCH WRAPPER — M11-8's one-command
call with the S30-9 launch conditions encoded in one auditable
place: the preflight FIRST (any refusal stops the launch), the
full-corpus env set deliberately and visibly (the shard-4
incident class), exec with the passthrough args. The PREFLIGHT
env seam is the pin's (a python stub); DRY_RUN prints only.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
WRAPPER = REPO / "scripts" / "harvest_launch.sh"


def _stub(tmp_path, name="stub.py"):
    p = tmp_path / name
    p.write_text(
        "import sys\n"
        "if sys.argv[-1] == 'no-such-provider':\n"
        "    print('PREFLIGHT REFUSED (stub)')\n"
        "    sys.exit(1)\n"
        "print('[PASS] stub')\n")
    return p


def test_the_wrapper_paths(tmp_path):
    stub = _stub(tmp_path)
    env = dict(os.environ, PREFLIGHT=str(stub), DRY_RUN="1")
    # the passing preflight: DRY_RUN prints the exec line
    r = subprocess.run(
        [str(WRAPPER), "prov-a", "--skip-existing"],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "CAPYBASE_SKIP_SIZE_GUARD=1" in r.stdout
    assert "--provider prov-a" in r.stdout
    assert "--skip-existing" in r.stdout
    assert "would exec" in r.stdout
    # the refusing preflight: the launch STOPS (no exec line)
    r2 = subprocess.run(
        [str(WRAPPER), "no-such-provider"],
        capture_output=True, text=True, env=env)
    assert r2.returncode == 1
    assert "would exec" not in r2.stdout
    # no arguments: the usage error
    r3 = subprocess.run(
        [str(WRAPPER)], capture_output=True, text=True,
        env=dict(os.environ, PREFLIGHT=str(stub)))
    assert r3.returncode == 2
    assert "usage" in r3.stderr


def test_the_out_forwarding(tmp_path):
    """S30-129b: the run's OWN --out forwards to the preflight
    (both argument forms) — the writability check sees where the
    run will actually write; without --out the preflight checks
    its default. The passthrough args reach the harness
    untouched (the scan works on a copy)."""
    stub = tmp_path / "echo-pf.py"
    marker = tmp_path / "argv.json"
    stub.write_text(
        "import json, sys\n"
        f"open(r'{marker}', 'w').write("
        "json.dumps(sys.argv[1:]))\n"
        "print('[PASS] stub')\n")
    env = dict(os.environ, PREFLIGHT=str(stub), DRY_RUN="1")
    import json
    # the two-form argument
    r = subprocess.run(
        [str(WRAPPER), "p", "--out", "/var/tmp/shard1.json",
         "--skip-existing"],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0
    assert json.loads(marker.read_text()) == [
        "--provider", "p", "--out", "/var/tmp/shard1.json"]
    # the equals form
    subprocess.run(
        [str(WRAPPER), "p", "--out=/var/tmp/shard2.json"],
        capture_output=True, text=True, env=env, check=True)
    assert json.loads(marker.read_text()) == [
        "--provider", "p", "--out", "/var/tmp/shard2.json"]
    # no --out: the preflight checks its default (no --out arg)
    subprocess.run(
        [str(WRAPPER), "p", "--skip-existing"],
        capture_output=True, text=True, env=env, check=True)
    assert json.loads(marker.read_text()) == ["--provider", "p"]
    # and the harness's exec line still carries the passthrough
    out = subprocess.run(
        [str(WRAPPER), "p", "--out", "/var/tmp/shard1.json",
         "--skip-existing"],
        capture_output=True, text=True, env=env, check=True)
    assert "--skip-existing" in out.stdout
    assert "--out /var/tmp/shard1.json" in out.stdout
