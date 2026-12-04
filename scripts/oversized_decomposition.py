"""M12-6 — THE OVERSIZED DECOMPOSITION INSTRUMENT (step 1: the
analysis layer): the dependency graph over a conflict's units and the
component/solvability measure that decides whether decomposition can
help a given oversized file.

THE LAWS (the registration's, enforced here):
- UNRESOLVED DEPENDENCIES KEEP UNITS TOGETHER: an edge exists when an
  entity DEFINED in one unit is MENTIONED in another unit's EITHER
  side (conservative — the union of side texts), so the components
  are the COARSEST safe split, never a guess.
- Independence is PROVEN via the evidence graph (def-use over the
  structural entities), never inferred from function names differing.
- Deterministic only; no model calls; no oracle.

Usage: python scripts/oversized_decomposition.py <case-id> [...]
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "src"))

from capybase.process_hygiene import scratch_dir  # noqa: E402
from capybase.adapters import structural  # noqa: E402
from capybase.conflict_extractor import ConflictExtractor  # noqa: E402

_TD = _ROOT / "extracted-testdata" / "realworld"

#: a mention must be a whole identifier (word boundary), and the name
#: must be long enough to be a real symbol (skip i/n/x noise)
_MIN_NAME = 3


class _Git:
    def __init__(self, repo):
        self.repo = repo

    def read_worktree_file(self, path):
        return (Path(self.repo) / path).read_bytes()


def _git(repo, *a):
    subprocess.run(["git", "-C", str(repo), *a], check=True,
                   capture_output=True,
                   stdin=subprocess.DEVNULL, timeout=120,   # RR46-78
                   errors="replace")


def _case_units(cid: str, _cache={}):
    # RR46-78: memoized — the caller ran this TWICE per case (two full
    # git repos + extractions for one result)
    if cid in _cache:
        return _cache[cid]
    d = json.loads((_TD / f"{cid}.json").read_text())
    cp = d.get("conflict_path") or "x.cpp"
    import shutil
    repo = Path(tempfile.mkdtemp(dir=scratch_dir(), prefix=f"decomp-{cid}-"))
    try:  # RR46-78: the rmtree rides a finally — any git/extractor
        # raise used to leak the decomp-* worktree (the comment cited
        # the hygiene law from OUTSIDE the try)
        _git(repo, "init", "-q", "-b", "main")
        (repo / cp).parent.mkdir(parents=True, exist_ok=True)
        (repo / cp).write_text(d["marker_original"])
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "m")
        units = ConflictExtractor(_Git(repo)).extract_file_units(
            cp, 1, "s")
    finally:
        shutil.rmtree(repo, ignore_errors=True)
    _cache[cid] = (d, units)
    return d, units


def _side_text(u):
    """The union of a unit's side texts — the conservative mention
    surface (an edge in either side keeps the units together)."""
    return "\n".join(filter(None, (
        getattr(getattr(u, "current", None), "text", "") or "",
        getattr(getattr(u, "replayed", None), "text", "") or "")))


def unit_dependency_graph(units, language):
    """Nodes: the units. Edges: shared entities — DEF in one unit's
    side text, MENTIONED (word-boundary, either side) in another's.
    Returns {unit_index: {entity_name: [other indices]}} plus the
    per-unit entity tables for the report."""
    ents_per = []
    for u in units:
        text = _side_text(u)
        ents = structural.enumerate_entities(text, language) or []
        ents_per.append({e.name for e in ents
                         if len(e.name) >= _MIN_NAME})
    mentions_per = []
    for u in units:
        mentions_per.append(set(re.findall(
            r"\b[A-Za-z_][A-Za-z0-9_]{%d,}\b" % (_MIN_NAME - 1),
            _side_text(u))))
    graph: dict[int, dict[str, list[int]]] = {i: {} for i in range(len(units))}
    for i, defs in enumerate(ents_per):
        for name in defs:
            for j, mentions in enumerate(mentions_per):
                if j == i or name not in mentions:
                    continue
                graph[i].setdefault(name, []).append(j)
    return graph, ents_per


def components(n: int, graph) -> list[list[int]]:
    """Connected components over the undirected def-use edges."""
    adj = {i: set() for i in range(n)}
    for i, edges in graph.items():
        for _name, js in edges.items():
            for j in js:
                adj[i].add(j)
                adj[j].add(i)
    seen, comps = set(), []
    for i in range(n):
        if i in seen:
            continue
        stack, comp = [i], []
        seen.add(i)
        while stack:
            k = stack.pop()
            comp.append(k)
            for j in adj[k]:
                if j not in seen:
                    seen.add(j)
                    stack.append(j)
        comps.append(sorted(comp))
    return comps


def entity_level_components(text: str, language: str) -> dict:
    """The WITHIN-unit granularity: the entities of one unit's side
    text as nodes, def-use edges among them (an entity's name
    mentioned in another entity's BODY). The registered
    'correspondence + symbol boundaries' layer — where a large
    unit's own interior may decompose."""
    ents = structural.enumerate_entities(text, language) or []
    ents = [e for e in ents if len(e.name) >= _MIN_NAME]
    # the text is the UNION of the unit's side texts, so every entity
    # appears TWICE (once per side) — keep the LONGER body per name
    # (the conservative max; last-wins would silently measure one
    # side's body and miss the first duplicate's edges — S30-45b)
    by_name: dict = {}
    for e in ents:
        k = (e.kind, e.name)
        if k not in by_name or len(getattr(e, "body", "") or "") > \
                len(getattr(by_name[k], "body", "") or ""):
            by_name[k] = e
    ents = list(by_name.values())
    # RR47-19 (RR46-78's unclaimed leg): the (kind,name) dedup above
    # deliberately keeps same-name-different-kind entities — and the
    # old name-only index then collapsed them anyway (the last one
    # silently won every mention, and component sizes double-counted
    # the loser across components). A bare mention cannot disambiguate
    # an ambiguous name: it contributes NO edge (conservative), never
    # a wrong one; components carry their indexes so sizes count each
    # entity exactly once, in its own component.
    from collections import Counter
    _names = Counter(e.name for e in ents)
    idx = {e.name: i for i, e in enumerate(ents)
           if _names[e.name] == 1}
    adj = {i: set() for i in range(len(ents))}
    for i, e in enumerate(ents):
        body = getattr(e, "body", "") or ""
        for m in re.findall(
                r"\b[A-Za-z_][A-Za-z0-9_]{%d,}\b" % (_MIN_NAME - 1), body):
            j = idx.get(m)
            if j is not None and j != i:
                adj[i].add(j)
                adj[j].add(i)
    seen, comps, comp_idxs = set(), [], []
    for i in range(len(ents)):
        if i in seen:
            continue
        stack, comp, cidx = [i], [], []
        seen.add(i)
        while stack:
            k = stack.pop()
            comp.append(ents[k].name)
            cidx.append(k)
            for j in adj[k]:
                if j not in seen:
                    seen.add(j)
                    stack.append(j)
        comps.append(sorted(comp))
        comp_idxs.append(cidx)
    sizes = [sum(len(getattr(ents[k], "body", "") or "")
                 for k in cidx) for cidx in comp_idxs]
    return {"entities": len(ents), "components": len(comps),
            "component_entities": comps, "component_bytes": sizes}


def anatomy(cid: str) -> dict:
    d, units = _case_units(cid)
    language = d.get("language") or "cpp"
    graph, ents = unit_dependency_graph(units, language)
    comps = components(len(units), graph)
    out = {
        "case": cid,
        "units": len(units),
        "unit_side_bytes": [len(_side_text(u)) for u in units],
        "entities_per_unit": [len(e) for e in ents],
        "components": [
            {"units": c,
             "side_bytes": sum(len(_side_text(units[i])) for i in c)}
            for c in comps],
        "binding_entities": {
            str(i): {name: js for name, js in edges.items()}
            for i, edges in graph.items() if edges},
    }
    return out


def main() -> None:
    for cid in sys.argv[1:]:
        r = anatomy(cid)
        d, units = _case_units(cid)
        language = d.get("language") or "cpp"
        print(f"===== {r['case']}: {r['units']} units, "
              f"{len(r['components'])} component(s)")
        print(f"  unit side-bytes: {r['unit_side_bytes']}")
        for c in r["components"]:
            print(f"  component units={c['units']} "
                  f"side-bytes={c['side_bytes']}")
        for i, edges in r["binding_entities"].items():
            top = sorted(edges.items(), key=lambda kv: -len(kv[1]))[:5]
            print(f"  unit {i} binds via: "
                  + ", ".join(f"{n}→{js}" for n, js in top))
        # the within-unit granularity on the largest units
        for i, u in enumerate(units):
            st = _side_text(u)
            if len(st) < 8000:
                continue
            ec = entity_level_components(st, language)
            print(f"  unit {i} ({len(st)}B) INTERIOR: "
                  f"{ec['entities']} entities -> "
                  f"{ec['components']} components, sizes "
                  f"{sorted(ec['component_bytes'], reverse=True)[:6]}")


if __name__ == "__main__":
    main()
