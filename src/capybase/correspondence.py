"""Three-way entity correspondence across repository revisions (sprint-27).

The survey-§1 foundation, built on what capybase already has: entity-level
parsing per language + rename-stable body fingerprints. This module pairs
definitions across base / target / source revisions ACROSS FILES (moves and
renames included) and classifies each pair's relation, with explicit
ambiguity — the substrate both the def-site-race resolver and (later) the
API-adaptation slice consume.

Semantics:
- Pairing evidence is the entity's body fingerprint: whitespace- and
  comment-stable, rename-stable (header stripped), exact on body content.
  A definition whose BODY changed between revisions does NOT pair by
  fingerprint — name identity carries it instead (relation MODIFIED).
- ``AMBIGUOUS`` fires when a fingerprint maps to multiple candidates on a
  side (duplicated bodies) or when move+modify combine — surfaced, never
  silently resolved.
- Merge-commit files (``.md``/``.rst``/lockfiles) are excluded at the
  enumerator level: correspondence tracks SOURCE definitions.

Relation taxonomy (the survey's BASE kinds): UNCHANGED, MODIFIED,
RENAMED, MOVED, MOVED_AND_RENAMED, DELETED, ADDED, AMBIGUOUS — the
classifier additionally emits the composites below (DELETED_ON_TARGET/{rs},
DELETED_ON_SOURCE/{rt}, MIXED({rt}|{rs}), {label}_AND_MODIFIED); COPIED is
never emitted (RR51-08).
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from capybase.adapters.structural import _abstract_parse
from capybase.git_backend import session_git_env

_DOCS_EXTS = (".md", ".rst", ".txt", ".lock", ".json", ".yml", ".yaml", ".toml")


@dataclass(frozen=True)
class NodeRef:
    """Where an entity lives in one revision."""
    path: str
    name: str
    kind: str
    fingerprint: str
    signature: str


@dataclass(frozen=True)
class Correspondence:
    """One entity's three-way correspondence record."""
    base: NodeRef | None
    current: NodeRef | None
    replayed: NodeRef | None
    relation: str
    #: namesakes / fingerprint-mates that made this record ambiguous.
    ambiguity: tuple[str, ...] = ()


def _changed_files(clone: Path, a: str, b: str) -> list[str]:
    r = subprocess.run(["git", "-C", str(clone), "diff", "--name-only",
                         "--no-renames", a, b],
                       capture_output=True, timeout=120,
                       stdin=subprocess.DEVNULL, env=session_git_env())
    if r.returncode != 0:
        return []
    return [l for l in r.stdout.decode("utf-8", "replace").splitlines()
            if l and not l.endswith(_DOCS_EXTS)]


def _entities(clone: Path, oid: str, path: str, lang: str) -> dict[str, list]:
    """One file's entities, name -> LIST (RR25-01: same-named
    definitions across files are NAMESAKES, not overwrite victims —
    the old single-slot dict.update merge silently kept only the
    alphabetically-last file's entity per name)."""
    t = show_text(clone, oid, path)
    if t is None:
        return {}
    ir = _abstract_parse(t, lang)
    out: dict[str, list] = {}
    for u in (ir.units if ir else []):
        name = getattr(u, "name", None)
        fp = getattr(u, "fingerprint", None)
        if not name or not fp:
            continue
        out.setdefault(name, []).append(
            (path, name, getattr(u, "kind", ""), fp,
             (getattr(u, "body", "") or "").split("\n")[0].strip()))
    return out


def show_text(clone: Path, oid: str, path: str) -> str | None:
    r = subprocess.run(["git", "-C", str(clone), "show", f"{oid}:{path}"],
                       capture_output=True, timeout=30,
                       stdin=subprocess.DEVNULL, env=session_git_env())
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", "replace")


def _by_fingerprint(ents: dict) -> dict[str, list]:
    by: dict[str, list] = {}
    for name, lst in ents.items():
        for ent in lst:
            by.setdefault(ent[3], []).append(ent)
    return by


def build_correspondence(
    clone: Path, base_oid: str, target_oid: str, source_oid: str,
    lang: str,
) -> list[Correspondence]:
    """Three-way entity correspondence over the whole changed repository.

    Enumeration: every source file changed base→target or base→source
    (union), parsed per language, entities keyed by name with their
    fingerprints. Relations per (name, fingerprint-evidence):
    UNCHANGED / MODIFIED / MOVED / RENAMED / MOVED_AND_RENAMED /
    ADDED / DELETED; ambiguity flagged rather than resolved.
    """
    changed = set(_changed_files(clone, base_oid, target_oid))
    changed |= set(_changed_files(clone, base_oid, source_oid))
    records: list[Correspondence] = []

    # Collect per-file entity sets for the three revisions —
    # namesake lists EXTEND across files (RR25-01: dict.update kept
    # only the last file's entity per bare name).
    base_e: dict[str, list] = {}
    tgt_e: dict[str, list] = {}
    src_e: dict[str, list] = {}
    for path in sorted(changed):
        for key, lst in _entities(clone, base_oid, path, lang).items():
            base_e.setdefault(key, []).extend(lst)
        for key, lst in _entities(clone, target_oid, path, lang).items():
            tgt_e.setdefault(key, []).extend(lst)
        for key, lst in _entities(clone, source_oid, path, lang).items():
            src_e.setdefault(key, []).extend(lst)

    fp_t = _by_fingerprint(tgt_e)
    fp_s = _by_fingerprint(src_e)
    names = sorted(set(base_e) | set(tgt_e) | set(src_e))
    for name in names:
        records.append(_classify(name, base_e.get(name),
                                 tgt_e.get(name), src_e.get(name),
                                 fp_t, fp_s))
    # RR25-01: a rename's NEW name also walks this loop and emitted
    # a phantom second ADDED record for the very entity another
    # record just paired as RENAMED — drop the consumed twins (the
    # pairing record owns them).
    consumed_t = {(r.current.path, r.current.name, r.current.fingerprint)
                  for r in records
                  if r.base is not None and r.current is not None
                  and r.current.name != r.base.name}
    consumed_s = {(r.replayed.path, r.replayed.name, r.replayed.fingerprint)
                  for r in records
                  if r.base is not None and r.replayed is not None
                  and r.replayed.name != r.base.name}
    return [
        r for r in records
        if not (r.base is None and r.relation == "ADDED" and (
            (r.current is not None and (
                r.current.path, r.current.name,
                r.current.fingerprint) in consumed_t)
            or (r.replayed is not None and (
                r.replayed.path, r.replayed.name,
                r.replayed.fingerprint) in consumed_s)))
    ]


def _classify(name: str, b_l, t_l, s_l, fp_t, fp_s) -> Correspondence:
    ambiguity: list[str] = []

    def pick(lst, side, base):
        """RR25-01: a namesake set resolves path-aligned first (the
        base's own file is the continuation); leftovers are flagged,
        never silently dropped."""
        if not lst:
            return None
        if len(lst) > 1:
            ambiguity.append(f"{side}: {len(lst)} namesakes")
            if base is not None:
                for ent in lst:
                    if ent[0] == base[0]:
                        return ent
        return lst[0]

    b = pick(b_l, "base", None)
    t = pick(t_l, "target", b)
    s = pick(s_l, "source", b)

    def ref(x):
        return NodeRef(path=x[0], name=x[1], kind=x[2], fingerprint=x[3],
                       signature=x[4]) if x else None
    nb, nt, ns = ref(b), ref(t), ref(s)

    if b is None:
        # Not in base: an addition on one or both sides.
        return Correspondence(nb, nt, ns, "ADDED", tuple(ambiguity))

    # Pair missing-side entities by fingerprint (moved/renamed): the def
    # exists under a different name or in a different file. RR25-01:
    # BEFORE any DELETED verdict — a dual-side rename must reach the
    # pairing (the old code returned DELETED here and never consulted
    # the fingerprints), and the paired NodeRef carries the candidate's
    # FULL identity (kind and signature were stripped to '').
    if nt is None and fp_t:
        cand = [ent for ent in fp_t.get(b[3], []) if ent[1] != name]
        if len(cand) == 1:
            nt = ref(cand[0])
        elif len(cand) > 1:
            ambiguity.append(f"target: {len(cand)} fingerprint matches")
    if ns is None and fp_s:
        cand = [ent for ent in fp_s.get(b[3], []) if ent[1] != name]
        if len(cand) == 1:
            ns = ref(cand[0])
        elif len(cand) > 1:
            ambiguity.append(f"source: {len(cand)} fingerprint matches")
    if nt is None and ns is None:
        return Correspondence(nb, None, None, "DELETED",
                              tuple(ambiguity))

    def relation(side_ref, side_fp, label):
        if side_ref is None:
            return None
        fp, path, nm = side_ref.fingerprint, side_ref.path, side_ref.name
        b_path, b_fp, b_name = b[0], b[3], b[1]
        if fp == b_fp and path == b_path and nm == b_name:
            return "UNCHANGED"
        if fp == b_fp and path != b_path and nm == b_name:
            return "MOVED"
        if fp == b_fp and path == b_path and nm != b_name:
            return "RENAMED"
        if fp == b_fp:
            return "MOVED_AND_RENAMED"
        if path != b_path and nm != b_name:
            return f"{label}_AND_MODIFIED"
        return "MODIFIED"

    rt = relation(nt, fp_t, "target")
    rs = relation(ns, fp_s, "source")
    if rt is None and rs is not None:
        relation_final = f"DELETED_ON_TARGET/{rs}"
    elif rs is None and rt is not None:
        relation_final = f"DELETED_ON_SOURCE/{rt}"
    elif rt == rs:
        relation_final = rt or "UNCHANGED"
    else:
        relation_final = f"MIXED({rt}|{rs})"
    # RR25-01: the documented AMBIGUOUS relation — ambiguity was
    # collected into the tuple and NEVER consulted (dead taxonomy);
    # a namesake or multi-match record surfaces as AMBIGUOUS, notes
    # riding the ambiguity field.
    if ambiguity:
        relation_final = "AMBIGUOUS"
    return Correspondence(nb, nt, ns, relation_final, tuple(ambiguity))



from collections import Counter  # noqa: E402
