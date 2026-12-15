"""S30-128: THE HARVEST PREFLIGHT — the launch conditions the
ledger keeps citing, checked in ONE place before M11-8 runs (the
user's call): the scratch headroom on /var/tmp (RR51-10: the law
moved off /tmp — it is RAM; >=10G space,
and the observed failure class was 100% INODES), the corpus
manifest (fail-fast, the stamp reported), the PROVIDER
RESOLUTION (the sanctioned check — never an ad-hoc endpoint
probe), the toolchain versions (the S30-9 config pinning's
record), and the out path's writability. Zero model calls.

Any failed check is the named refusal but one: a machine under the memory
floor is recorded and the launch goes on — the run waits at each step
until the floor is met (2026-12-15, the user's direction; the floor and
the reading live in capybase.memory_floor, the one place the harness
waits by).

Usage:
  python scripts/harvest_preflight.py --provider <name>
      [--corpus-dir DIR] [--out /var/tmp/capybase-live/...json]
      [--json snapshot.json]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "src"))

from capybase.memory_floor import (  # noqa: E402
    MEM_MIN_AVAILABLE_GB,
    available_memory_gb,
    memory_floor_gb,
)

TMP_MIN_FREE_GB = 10          # RR51-10: scratch moved to /var/tmp
TMP_MIN_FREE_INODES = 100_000  # the observed failure class


def check_tmp_space(min_gb: float = TMP_MIN_FREE_GB) -> dict:
    free = shutil.disk_usage("/var/tmp").free
    gb = free / (1 << 30)
    return {"check": "tmp_space",
            "free_gb": round(gb, 1), "min_gb": min_gb,
            "pass": gb >= min_gb}


def check_tmp_inodes(
        min_free: "int | None" = None) -> dict:
    # CAPYBASE_TMP_MIN_FREE_INODES: the hermetic-seat knob — a shared
    # host's /tmp inode pressure is other tenants' state, not the
    # preflight's subject (the pass leg of the CLI seat pins it low;
    # live launches never set it and keep the observed-failure floor).
    if min_free is None:
        min_free = int(os.environ.get(
            "CAPYBASE_TMP_MIN_FREE_INODES", TMP_MIN_FREE_INODES))
    try:
        r = subprocess.run(["df", "-i", "/var/tmp"],
                           capture_output=True, text=True,
                           timeout=15)
    except subprocess.TimeoutExpired:
        return {"check": "tmp_inodes", "pass": False,
                "error": "df -i timed out"}
    try:
        free = int(r.stdout.splitlines()[1].split()[3])
    except (IndexError, ValueError):
        return {"check": "tmp_inodes", "pass": False,
                "error": "df -i unreadable"}
    return {"check": "tmp_inodes", "free": free,
            "min_free": min_free, "pass": free >= min_free}


def check_memory_available(
        min_gb: "float | None" = None,
        meminfo: str = "/proc/meminfo") -> dict:
    """MemAvailable now against the floor a step waits for. Under the floor
    the launch is not refused (``refuses`` is False): the run waits at each
    step until the floor is met. A floor or a reading that cannot be taken
    is the named refusal — there is nothing to wait by."""
    if min_gb is None:
        try:
            min_gb = memory_floor_gb()
        except ValueError as exc:
            return {"check": "memory_available", "pass": False, "refuses": True,
                    "error": f"floor unreadable: {exc}"}
    try:
        available = available_memory_gb(meminfo)
    except (OSError, StopIteration, ValueError) as exc:
        return {"check": "memory_available", "pass": False, "refuses": True,
                "error": f"meminfo unreadable: {type(exc).__name__}"}
    return {"check": "memory_available",
            "available_gb": round(available, 1), "min_gb": min_gb,
            "pass": available >= min_gb,
            "refuses": False}


def check_corpus(corpus_dir) -> dict:
    # RR47-36 + RR48-04: the import sat OUTSIDE the try, then inside
    # it against a tuple that does not admit ImportError — a fresh
    # process still died on ModuleNotFoundError as a raw traceback
    # (exactly the named-refusal contract violation RR47-36 named).
    # The provider leg's shape: except Exception (a broken install is
    # a refusal to record, never a crash).
    try:
        from corpus_manifest import (
            build_corpus_manifest, manifest_stamp)
        m = build_corpus_manifest(corpus_dir, "v2")
    except Exception as exc:  # noqa: BLE001 — the named refusal
        # S30-128b: an unreadable case file is the NAMED refusal,
        # never a traceback crash of the preflight itself
        return {"check": "corpus_manifest", "pass": False,
                "error": f"{type(exc).__name__}: "
                         f"{str(exc)[:180]}"}
    # RR48-10/22: an ABSENT corpus dir recorded a GREEN check
    # (pass: True, total: 0) — the preflight's one job is the
    # auditable record; a missing root is a named refusal.
    # RR50 (the register's empty-corpus leg): an existing-but-EMPTY
    # dir recorded green total: 0 too — the same fail-open, closed;
    # and the absent/non-directory wording split (an existing
    # non-directory path is not "absent")
    from pathlib import Path as _P
    _cd = _P(corpus_dir)
    if not _cd.exists():
        return {"check": "corpus_manifest", "pass": False,
                "error": f"corpus dir absent: {corpus_dir}"}
    if not _cd.is_dir():
        return {"check": "corpus_manifest", "pass": False,
                "error": f"corpus path exists but is not a "
                         f"directory: {corpus_dir}"}
    if not m["total"]:
        return {"check": "corpus_manifest", "pass": False,
                "error": f"corpus dir empty (no case files): "
                         f"{corpus_dir}"}
    return {"check": "corpus_manifest", "pass": True,
            "stamp": manifest_stamp(m), "total": m["total"]}


def check_provider(provider: str, config_dir=None) -> dict:
    """The SANCTIONED resolution check (resolve_provider: host,
    model, the REQUIRED calibration profile) — never an endpoint
    probe (the AGENTS law; the sprint-18 false diagnosis).
    config_dir: an explicit config root (the ambient resolution
    by default; tests sandbox it)."""
    try:
        from capybase.provider_config import resolve_provider
        rp = resolve_provider(provider=provider,
                              config_dir=config_dir)
    except Exception as exc:  # noqa: BLE001 — the named refusal
        return {"check": "provider", "pass": False,
                "provider": provider,
                "error": f"{type(exc).__name__}: "
                         f"{str(exc)[:180]}"}
    return {"check": "provider", "pass": True,
            "provider": provider,
            "model": rp.config.model,
            "profile": rp.config.profile,
            "profile_loaded": rp.profile is not None}


def check_toolchain() -> dict:
    # RR47-36 (RF-928, the named-refusal law): a genuinely ABSENT tool
    # raised FileNotFoundError — a raw traceback BEFORE any check line
    # printed, no refusal, no --json snapshot (probed with a poisoned
    # PATH; the "absent" arm was dead for the actual absent case).
    # The absent tool IS the recorded value; the timeout is named too.
    versions = {}
    for tool in ("git", "gcc", "g++", "cargo", "rustc",
                 "ccache"):
        try:
            r = subprocess.run([tool, "--version"],
                               capture_output=True, text=True,
                               timeout=15)
        except FileNotFoundError:
            versions[tool] = "absent"
            continue
        except subprocess.TimeoutExpired:
            versions[tool] = "unresponsive"
            continue
        versions[tool] = (r.stdout.splitlines()[0].strip()
                          if r.returncode == 0 and r.stdout
                          else "absent")
    return {"check": "toolchain", "pass": True,
            "versions": versions}


def check_out_writable(out_path) -> dict:
    p = Path(out_path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        probe = p.parent / ".preflight-probe"
        probe.write_text("x")
        probe.unlink()
        return {"check": "out_writable", "pass": True,
                "out": str(p)}
    except OSError as exc:
        return {"check": "out_writable", "pass": False,
                "out": str(p), "error": str(exc)[:150]}


def run_preflight(provider: str, corpus_dir, out_path,
                  config_dir=None) -> list:
    return [
        check_tmp_space(),
        check_tmp_inodes(),
        check_memory_available(),
        check_corpus(corpus_dir),
        check_provider(provider, config_dir=config_dir),
        check_toolchain(),
        check_out_writable(out_path),
    ]


def main() -> int:
    ap = argparse.ArgumentParser(
        description="the harvest preflight (M11-8's launch "
                    "conditions; zero model calls)")
    ap.add_argument("--provider", required=True,
                    help="the provider config name (the "
                         "sanctioned resolution check)")
    ap.add_argument(
        "--corpus-dir", type=Path,
        default=Path(__file__).resolve().parents[1]
        / "extracted-testdata" / "realworld")
    ap.add_argument("--out",
                    default="/var/tmp/capybase-live/"
                            "realworld-results.json")
    ap.add_argument("--json", type=Path, default=None,
                    help="write the snapshot (the run record)")
    ap.add_argument("--config-dir", type=Path, default=None,
                    help="an explicit provider config root (the "
                         "ambient resolution by default)")
    args = ap.parse_args()
    checks = run_preflight(
        args.provider, args.corpus_dir, args.out,
        config_dir=args.config_dir)
    # a check that does not refuse (the memory floor: the run waits at
    # each step instead) is recorded and printed as WAIT
    failed = [c for c in checks if not c["pass"] and c.get("refuses", True)]
    waiting = [c for c in checks if not c["pass"] and not c.get("refuses", True)]
    for c in checks:
        line = ("PASS" if c["pass"]
                else "WAIT" if not c.get("refuses", True) else "FAIL")
        detail = {k: v for k, v in c.items()
                  if k not in ("check", "pass", "refuses")}
        sys.stdout.write(
            f"[{line}] {c['check']:16} {detail}\n")
    if args.json:
        args.json.write_text(json.dumps(
            {"preflight": checks}, indent=1) + "\n")
    if failed:
        sys.stdout.write(
            f"\nPREFLIGHT REFUSED: {len(failed)} check(s) "
            f"failed: {[c['check'] for c in failed]}\n")
        return 1
    for c in waiting:
        sys.stdout.write(
            f"\n{c['check']}: {c['available_gb']} GB available, under the "
            f"{c['min_gb']:g} GB floor — the launch goes on; the run waits "
            f"at each step until the floor is met\n")
    sys.stdout.write("\nPREFLIGHT PASS — the launch conditions "
                     "hold\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
