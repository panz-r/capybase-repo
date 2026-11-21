#!/usr/bin/env python
"""S30-233 — the WIRE-EXHIBIT RENDERER: the actual SystemOne request
bodies for real cases, from runtime-permitted states only.

Protocol (the correction the provenance audit forced): the case
worktree is materialized the way the SERIES-ARMED harness would —
materialize_series_context where the ancestry reproduces the case, the
PRE-MERGE flattened baseline otherwise (merge^1 + the topic's own
other-file changes). The human merge result is reachable by NO local
ref (asserted before rendering). The unit's sides come from the case's
marker regions; the seat runs with a RECORDING transport that answers
programmatically — the packets are byte-for-byte what would go on the
wire, but nothing is sent and no model is called.

Usage:
    .venv/bin/python scripts/render_investigation_requests.py CASE_ID... \
        [--mode pick|none] [--out DIR]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO_ROOT))
sys.path.insert(0, str(_REPO_ROOT / "tests"))

TESTDATA = _REPO_ROOT / "extracted-testdata" / "realworld"
SCRATCH = Path("/var/tmp/wire-exhibits")  # RR51-10: /tmp is RAM


class _NS:
    def __init__(self, text: str) -> None:
        self.text = text


def marker_blocks(marker_text: str):
    """(current_lines, replayed_lines, base_context, line_index) per
    conflict region — A side = current (ours), B side = replayed
    (theirs), verified against the case's own side texts."""
    lines = marker_text.split("\n")
    out, i = [], 0
    while i < len(lines):
        if lines[i].startswith("<<<<<<<"):
            # RR47-37: a truncated marker block raised bare
            # StopIteration — the named error instead
            try:
                j = next(x for x in range(i + 1, len(lines))
                         if lines[x].startswith("======="))
                k = next(x for x in range(j + 1, len(lines))
                         if lines[x].startswith(">>>>>>>"))
            except StopIteration:
                raise ValueError(
                    f"truncated marker block at line {i} — no "
                    f"=======/>>>>>>> partner") from None
            out.append((lines[i + 1:j], lines[j + 1:k],
                        lines[max(0, i - 3):i], i))
            i = k + 1
        else:
            i += 1
    return out


def materialize_pre_merge(case: dict, dst: Path) -> str:
    """The armed-mode materialization, as the harness would run it.
    Returns the mode used ('series_context' | 'pre_merge_flattened')."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "le_wire", _REPO_ROOT / "scripts" / "live_eval_realworld.py")
    le = importlib.util.module_from_spec(spec)
    sys.modules["le_wire"] = le
    spec.loader.exec_module(le)

    from corpus.rebase_scenario_loader import _GIT_HISTORY_CLONE_SUBDIR as REG
    clone = (_REPO_ROOT / "external-datasets"
             / (REG.get(case["dataset"]) or case["dataset"].replace("-history", "")))

    from capybase.materialization import materialize_series_context
    r = materialize_series_context(
        clone, case["merge_sha"], dst,
        conflict_path=case["conflict_path"],
        current_text=case["current"], replayed_text=case["replayed"])
    if r.mode == "series_context":
        return "series_context"
    # the armed fallback: the flattened builder with the pre-merge
    # baseline (the Case dataclass mirrors the JSON keys)
    # the loader's path law (live_eval_realworld: conflict_path
    # preferred over the dataset's synthetic path) — without this the
    # materialized tree writes the conflict file at conflict_NNNN.cpp
    # and every scan hit carries the synthetic name
    c = le.Case(**{k: (case.get("conflict_path")
                       or case.get("path", "")) if k == "path"
                   else case.get(k, "") for k in (
        "id", "path", "language", "base", "current",
        "replayed", "expected_resolved", "marker_original",
        "dataset", "conflict_path", "merge_sha", "source_url")})
    dst.mkdir(parents=True, exist_ok=True)
    le._materialize_conflict(c, dst, crate_source=clone,
                             pre_merge_baseline=True)
    return "pre_merge_flattened"


def assert_no_merge_ref(repo: Path, merge_sha: str) -> None:
    """No local ref may reach the human merge commit."""
    # cat-file -e is the existence check: rev-parse --verify accepts
    # any well-formed full sha WITHOUT requiring the object to exist
    r = subprocess.run(["git", "-C", str(repo), "cat-file", "-e",
                        merge_sha], capture_output=True, timeout=60)
    if r.returncode != 0:
        return  # object not even present (flattened tar extract)
    # RR47-37: `branch -a --contains` sees BRANCHES only — a TAG
    # reaching the merge passed the guard (probed by the round). The
    # canonical belt is for-each-ref --contains (every ref class);
    # both calls timeouted now.
    anc = subprocess.run(["git", "-C", str(repo), "for-each-ref",
                          "--contains", merge_sha,
                          "--format=%(refname)"],
                         capture_output=True, text=True, timeout=60)
    assert not anc.stdout.strip(), (
        f"oracle leak: refs reach the merge commit: {anc.stdout!r}")


def render(case_id: str, mode: str, out_dir: Path) -> dict:
    from capybase.config import SystemOneConfig
    from capybase.decisions import SystemOneClient
    from capybase.investigation import CentralInvestigator

    case = json.loads((TESTDATA / f"{case_id}.json").read_text())
    worktree = SCRATCH / case_id
    if worktree.exists():
        shutil.rmtree(worktree)
    mat_mode = materialize_pre_merge(case, worktree)
    assert_no_merge_ref(worktree, case["merge_sha"])

    class Recorder:
        def __init__(self):
            self.bodies: list[dict] = []
            self.n = 0

        def __call__(self, url, body, headers, timeout):
            q = json.loads(body.decode())
            self.bodies.append(q)
            self.n += 1
            q1 = q["questions"]["q"]
            if "evolved form" in q1["instructions"]:
                if mode == "none":
                    return {"choice": "NONE_OF_THE_ABOVE"}
                for o in q1["criteria"]:
                    if o != "NONE_OF_THE_ABOVE":
                        return {"choice": o}
                return {"choice": "NONE_OF_THE_ABOVE"}
            if "supported by the evidence" in q1["instructions"]:
                return {"choice": "SUPPORTED"}
            return {"choice": "STOP_INVESTIGATING"}

    result = {"case": case_id, "materialization": mat_mode,
              "blocks": []}
    for bi, (cur, rep, base_ctx, _li) in enumerate(
            marker_blocks(case["marker_original"])):

        class Unit:  # noqa: D601 — the real unit shape, real sides
            path = case["conflict_path"]
            unit_id = f"exhibit:{case_id}:{bi}"
            language = case["language"]
            enclosing_symbol = ""
            marker_span = (0, 4)   # a real conflict block (T3's anchor)
            structural_metadata: dict = {}
            replayed = _NS("\n".join(rep))
            current = _NS("\n".join(cur))
            base = _NS("\n".join(base_ctx))

        rec = Recorder()
        inv = CentralInvestigator(
            str(worktree),
            SystemOneClient(SystemOneConfig(
                base_url="http://exhibit:1/v1", model="decision",
                retry_attempts=1), transport=rec))
        brief = inv.brief_for(Unit())
        result["blocks"].append({
            "block": bi,
            "asks": rec.n,
            "brief": bool(brief),
            "replayed_head": rep[0].strip() if rep else "",
            "bodies": rec.bodies,
        })
    # RR47-37: atomic (tmp+rename) — a mid-render crash used to leave
    # the PRIOR run's exhibit on disk wearing the same name
    import os as _os_r
    _dst = out_dir / f"{case_id}-{mode}.json"
    _tmp = _dst.with_suffix(".json.tmp")
    _tmp.write_text(json.dumps(result, indent=1))
    _os_r.replace(_tmp, _dst)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cases", nargs="+")
    ap.add_argument("--mode", default="pick", choices=["pick", "none"])
    ap.add_argument("--out", default=str(SCRATCH))
    args = ap.parse_args()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    for cid in args.cases:
        r = render(cid, args.mode, out_dir)
        blocks = ", ".join(
            f"b{b['block']}: {b['asks']} asks"
            + (f", brief" if b["brief"] else ", no brief")
            for b in r["blocks"]) or "no conflict blocks"
        print(f"{cid}: materialization={r['materialization']} | {blocks}")
    print(f"\nexhibits: {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
