"""P34 (S29-235's order): the EXISTING deterministic machinery over the
cluster FIRST — no new resolver, no model.

Given a RepairCluster (P33) and its graph, attempt repairs from
evidence the system already holds:

M1 diagnostic-suggested substitution — the compiler's own ``did you
   mean 'X'`` (gcc/clang) or rustc's similar-name/consider hints, GUARDED
   by the graph: the missing symbol was defined on the target side (the
   edit removed it), the suggested symbol is defined in the CANDIDATE
   (the replacement is real), and exactly one candidate exists.
M2 edit-derived rename propagation — the top attributed edit IS a
   single-identifier rename (before vs after differ by exactly the
   identifier); propagate it to the cluster's reference sites.
   M1 and M2 agreeing is the strongest signal; disagreeing declines.
M3 declaration injection (the micro-CEGIS C1 doctrine, cluster-scoped):
   an undeclared identifier whose injectable declaration exists in the
   cluster's target-side or sibling texts gets the declaration inserted.

Every application is typed (file, new_text, mechanism, evidence,
changed sites), conservative (whole-word, unambiguous, cluster files
ONLY — outside-cluster edits are the accounting verifier's rejection
class), and journaled upstream by the caller (P37's loop).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from capybase.repair_graph import RepairCluster, language_for

MECH_SUBSTITUTION = "diagnostic_suggested_substitution"
MECH_RENAME = "edit_rename_propagation"
MECH_INJECTION = "declaration_injection"

#: gcc/clang ("did you mean 'X';?") and python's runtime form
#: ("Did you mean: 'X'?") — capital, colon, optional spacing.
_DID_YOU_MEAN_RE = re.compile(
    r"[Dd]id you mean\s*:?\s*[.`'\"]*(?P<sym>[A-Za-z_]\w*)[.`'\"]?")
_RUSTC_SIMILAR_RE = re.compile(
    r"(?:a method|an? item|a variant) with a similar name exists: "
    r"[`'\"](?P<sym>[A-Za-z_]\w*)[`'\"]")
_RUSTC_CONSIDER_RE = re.compile(
    r"consider (?:using|importing|calling) [`'\"]?(?P<sym>[A-Za-z_]\w*)")
_UNDECLARED_RE = re.compile(
    r"(?:'(?P<q>[A-Za-z_]\w*)' undeclared|cannot find (?:value|function|"
    r"struct) `(?P<b>[A-Za-z_]\w*)`|undeclared identifier "
    r"'?(?P<c>[A-Za-z_]\w*)'?)")
_IDENT_LINE_RE = re.compile(r"[A-Za-z_]\w*")


def parse_suggestion(message: str) -> str | None:
    """The tool's own suggested replacement, when it names exactly one."""
    for rx in (_DID_YOU_MEAN_RE, _RUSTC_SIMILAR_RE, _RUSTC_CONSIDER_RE):
        m = rx.search(message or "")
        if m:
            return m.group("sym")
    return None


def derive_rename(edit) -> tuple[str, str] | None:
    """(old, new) when the edit IS a single-identifier rename — the
    before/after lines differ by exactly one identifier each side."""
    if edit is None:
        return None
    old_ids = set(_IDENT_LINE_RE.findall(edit.before or ""))
    new_ids = set(_IDENT_LINE_RE.findall(edit.after or ""))
    removed = old_ids - new_ids
    added = new_ids - old_ids
    if len(removed) == 1 and len(added) == 1:
        return removed.pop(), added.pop()
    return None


@dataclass(frozen=True)
class RepairApplication:
    file: str
    new_text: str
    mechanism: str
    evidence: tuple[str, ...]
    changed_lines: tuple[int, ...]      # 1-based lines touched
    # the (old, new) rewrites this application performs — the
    # obligation guard transforms an edit's after-text by them before
    # its containment check, so a CORRECT repair whose rewrite touches
    # the edit's own lines (the stale call inside the merged region)
    # is not falsely declined
    rewrites: tuple[tuple[str, str], ...] = ()


def _rewrite_identifier(text: str, old: str, new: str):
    """Whole-word replace; returns (new_text, changed 1-based lines).
    Substring occurrences inside longer identifiers are NOT touched."""
    rx = re.compile(rf"\b{re.escape(old)}\b")
    lines_out: list[str] = []
    changed: list[int] = []
    for i, ln in enumerate(text.splitlines(keepends=True), start=1):
        if rx.search(ln):
            changed.append(i)
            lines_out.append(rx.sub(new, ln))
        else:
            lines_out.append(ln)
    return "".join(lines_out), changed


def _substitution_target(cluster: RepairCluster, graph,
                         diagnostics: list, old: str, relations=()):
    """(replacement, evidence) for ``old`` from the joint evidence, or
    (None, []) — ambiguous/unsupported declines. GUARDED: the missing
    name must be GONE from the candidate (defined nowhere C-side) — a
    name that still exists in C is a member-access/signature mismatch,
    and a whole-word rewrite would corrupt its other uses (the shared-
    method-name catch); that shape belongs to the model task (P36)."""
    if graph.files_defining_in_candidate(old):
        return None, []
    # P60: a PROVEN evolution relation IS the substitution proof — its
    # retained evidence ledger rides the application whole. Ambiguity
    # (two proven relations naming different successors) declines, the
    # exactly-one doctrine; unproven shapes fall to the votes below.
    from capybase.evolution import is_proven
    proven = [rel for rel in relations
              if rel.old == old and is_proven(rel)]
    if len({rel.new for rel in proven}) > 1:
        return None, []
    if proven:
        return proven[0].new, list(proven[0].evidence)
    votes: dict[str, list[str]] = {}
    # M1: the diagnostic's own suggestion
    for d in diagnostics:
        if d.path and d.symbol == old:
            sug = parse_suggestion(d.message or "")
            if sug:
                votes.setdefault(sug, []).append(
                    f"compiler suggested '{sug}' for '{old}'")
    # M2: the edit-derived rename
    for e in cluster.edits:
        rn = derive_rename(e)
        if rn and rn[0] == old:
            votes.setdefault(rn[1], []).append(
                f"attributed edit {e.id} renamed '{rn[0]}' -> '{rn[1]}'")
    # the replacement must EXIST in the candidate (C-side definition)
    viable = {s: ev for s, ev in votes.items()
              if graph.files_defining_in_candidate(s)}
    if len(viable) != 1:
        return None, []
    sym, ev = next(iter(viable.items()))
    if graph.files_defining(old) and not \
            graph.files_defining_in_candidate(old):
        removed = (f"'{old}' was removed from the candidate by the "
                   f"attributed edit (target-side definition sites: "
                   f"{', '.join(sorted(graph.files_defining(old)))})")
    else:
        removed = f"'{old}' is not defined anywhere in the candidate"
    return sym, ev + [removed]


def attempt_cluster_repairs(cluster: RepairCluster, *, graph,
                            candidate_texts: dict[str, str],
                            target_texts: dict[str, str],
                            diagnostics: list) -> list[RepairApplication]:
    """The deterministic first shot over the cluster. Returns zero or
    more applications; an empty list is an honest decline (the model
    task is P36's, only when determinism cannot)."""
    apps: list[RepairApplication] = []
    diag = next((d for i, d in enumerate(diagnostics)
                 if f"D{i}:{d.path or '?'}:{(d.symbol or '')[:40]}"
                 == cluster.diagnostic), None)
    if diag is None or not diag.symbol:
        return apps
    old = diag.symbol

    # P60: mine the evolution relations for this cluster's diagnostics
    # — a proven relation backs the substitution below with its
    # retained evidence ledger (owner, migrated call sites,
    # applicability); unproven shapes fall through to the votes.
    from capybase.evolution import mine_evolution_relations
    relations = mine_evolution_relations(
        graph, diagnostics, candidate_texts=candidate_texts,
        edits=cluster.edits)

    # --- M1/M2: the guarded substitution/rename ------------------------
    target, vote_evidence = _substitution_target(
        cluster, graph, diagnostics, old, relations=relations)
    if target is not None:
        evidence = list(vote_evidence) + [
            f"'{target}' is defined in the candidate "
            f"({', '.join(sorted(graph.files_defining_in_candidate(target)))})",
        ]
        for cf in cluster.files:
            text = candidate_texts.get(cf.path) or ""
            new_text, changed = _rewrite_identifier(text, old, target)
            if changed:
                apps.append(RepairApplication(
                    file=cf.path, new_text=new_text,
                    mechanism=(MECH_SUBSTITUTION if any(
                        "compiler suggested" in e for e in evidence)
                        else MECH_RENAME),
                    evidence=tuple(evidence),
                    changed_lines=tuple(changed),
                    rewrites=((old, target),)))
        return apps

    # --- M3: declaration injection (undeclared identifier) -------------
    m = _UNDECLARED_RE.search(diag.message or "")
    missing = (m.group("q") or m.group("b") or m.group("c")) if m else None
    if missing:
        from capybase.verification import find_symbol_declaration_lines

        for cf in cluster.files:
            if cf.path != (diag.path or ""):
                continue
            lang = language_for(cf.path)
            sources = [target_texts.get(cf.path) or ""] + [
                candidate_texts.get(p) or "" for p in
                sorted(set(candidate_texts) - {cf.path})]
            decls = find_symbol_declaration_lines(missing, lang, *sources)
            if not decls and lang == "python":
                # v1 scope covers rust/C declarations only; for python
                # the COMPLETE import line is the injectable declaration
                # (the same complete-lines-only doctrine)
                for src in sources:
                    for ln in src.splitlines():
                        s = ln.strip()
                        if s.startswith(("from ", "import ")) and \
                                re.search(rf"\b{re.escape(missing)}\b", s):
                            decls = [s]
                            break
                    if decls:
                        break
            if not decls:
                continue
            lines = (candidate_texts.get(cf.path) or "").splitlines(
                keepends=True)
            # insert after the last import/include line (top of file
            # when none) — the micro-CEGIS C1 doctrine, cluster-scoped
            insert_at = 0
            for i, ln in enumerate(lines):
                if re.match(r"^\s*(#include|import |use |from )", ln):
                    insert_at = i + 1
            decl = decls[0]
            if not decl.endswith("\n"):
                decl += "\n"
            new_text = "".join(lines[:insert_at]) + decl + \
                "".join(lines[insert_at:])
            apps.append(RepairApplication(
                file=cf.path, new_text=new_text,
                mechanism=MECH_INJECTION,
                evidence=(f"undeclared identifier '{missing}'",
                          f"injectable declaration found in the cluster's "
                          f"target/sibling texts: {decl.strip()[:60]}"),
                changed_lines=(insert_at + 1,)))

    # --- M4 (P61): the evidence-gated transformation families ----------
    # when the name still exists or no rename/injection applies, the
    # candidate's OWN edits may demonstrate the exact transformation
    # (signature change, arg shape, wrapper, ...) the stale site needs.
    if not apps and diag is not None:
        from capybase.families import (
            apply_family, apply_pattern, family_gate, mine_families,
            pattern_from_family)
        families, _conflicts = mine_families(cluster.edits)
        sug = parse_suggestion(diag.message or "")
        relevant = [f for f in families
                    if f.symbol and re.search(
                        rf"\b{re.escape(f.symbol)}\b", old or "")]
        # one app per file (the composable-writer doctrine): the first
        # PROVEN family wins; a second proven family for the same file
        # is ambiguity -> the file declines entirely
        chosen: dict[str, tuple] = {}
        for fam in relevant:
            proven, gev = family_gate(fam, graph, candidate_texts,
                                      suggestion=sug, edits=cluster.edits)
            if not proven:
                continue
            for cf in cluster.files:
                text = candidate_texts.get(cf.path) or ""
                if fam.kind != "IMPORT_UPDATE" and cf.path != diag.path:
                    continue    # shape families repair the diagnostic's
                    # own file; the import family may fix any cluster
                    # file lacking the line
                # the import family only touches files that actually
                # REFERENCE the transformed symbol — an unused import
                # injected into a bystander is not a repair
                if fam.kind == "IMPORT_UPDATE" and fam.symbol and \
                        not re.search(rf"\b{re.escape(fam.symbol)}\b",
                                      text):
                    continue
                new_text, changed, why = apply_family(text, fam)
                mech = f"family_{fam.kind.lower()}"
                pairs = ((fam.old, fam.new),)
                if new_text is None and \
                        fam.kind != "IMPORT_UPDATE":
                    # P62: the exact shape is absent at this site —
                    # the family's PROVEN pattern may still match (the
                    # site's own arguments differ from the exemplar's)
                    pat = pattern_from_family(fam)
                    if pat is not None:
                        ptext, pchanged, ppairs, _pwhy = \
                            apply_pattern(text, pat)
                        if ptext is not None:
                            new_text, changed = ptext, pchanged
                            pairs = ppairs
                            mech = f"pattern_{fam.kind.lower()}"
                if new_text is None:
                    continue
                if cf.path in chosen:
                    chosen[cf.path] = None   # ambiguity: decline the file
                    continue
                chosen[cf.path] = (mech, new_text, changed,
                                   tuple(gev) + tuple(fam.evidence),
                                   pairs)
        for path, pick in chosen.items():
            if pick is None:
                continue
            mech, new_text, changed, gev, pairs = pick
            apps.append(RepairApplication(
                file=path, new_text=new_text,
                mechanism=mech,
                evidence=tuple(gev),
                changed_lines=changed,
                rewrites=pairs))
    return apps

def repair_erases_edits(application, edits) -> list[str]:
    """P39(b)'s obligation guard, extracted: the edit ids whose
    INTRODUCED content the application would erase. The containment
    check applies the application's OWN rewrites to the edit's
    after-text first — a repair that correctly rewrites the old symbol
    inside the edit's lines (the stale call in the merged region) is
    legitimate; only the disappearance of content the repair cannot
    account for (the free-form revert) is an erasure."""
    import re as _re

    erased = []
    for e in edits:
        if e.file != application.file:
            continue
        after = (e.after or "").strip()
        if not after:
            continue
        expected = after
        for old, new in application.rewrites:
            # identifier-shaped pairs take the whole-word boundary;
            # call-texts (ending in non-word chars like ')') have no
            # trailing boundary — plain containment applies there
            if _re.search(rf"\b{_re.escape(old)}\b", expected):
                expected = _re.sub(rf"\b{_re.escape(old)}\b", new, expected)
            elif old in expected:
                expected = expected.replace(old, new)
        if expected not in application.new_text:
            erased.append(e.id)
    return erased


# ---------------------------------------------------------------------------
# P55 (S29-253's order): the unified RepairPlan IR — deterministic code
# and the model produce the SAME bounded representation, so their
# output is mechanically comparable. The plan verifier (P57) and the
# model protocol (P69) build on this.
# ---------------------------------------------------------------------------

MAX_PLAN_OPERATIONS = 6


@dataclass
class RepairPlan:
    """An atomic repair plan: ALL operations apply together or none.

    origin: "deterministic" | "model" — provenance, not authority
    (the same verifier judges both).
    """

    plan_id: str
    origin: str
    operations: list                 # [RepairApplication]
    evidence: tuple[str, ...]
    scope: tuple[str, ...]           # the allowed files
    expected_effect: str


def build_repair_plan(operations, *, origin: str, scope,
                      expected_effect: str,
                      evidence: tuple[str, ...] = ()) -> RepairPlan | None:
    """Assemble and pre-validate a plan at CONSTRUCTION time: no
    operations declines; more than MAX_PLAN_OPERATIONS declines; an
    operation outside the scope declines (the build-time half of the
    plan verifier — P57 adds the full pre-apply validation)."""
    ops = list(operations)
    if not ops:
        return None
    if len(ops) > MAX_PLAN_OPERATIONS:
        return None
    files = {o.file for o in ops}
    if not files <= set(scope):
        return None
    import hashlib

    sig = hashlib.sha256("\x00".join(
        [origin, expected_effect]
        + [f"{o.file}:{o.mechanism}:{o.changed_lines}" for o in ops]
    ).encode()).hexdigest()[:12]
    return RepairPlan(
        plan_id=f"{origin}-{sig}", origin=origin, operations=ops,
        evidence=tuple(evidence), scope=tuple(scope),
        expected_effect=expected_effect)


# ---------------------------------------------------------------------------
# P57 (S29-253's order): the PLAN VERIFIER — one pre-apply enforcement
# point. The scattered guards keep their semantics; this consolidates
# them over the RepairPlan IR and adds what was missing (span overlaps,
# budgets, forbidden/generated paths, the no-op guard S29-265
# recorded). ONE invalid operation rejects the ENTIRE plan.
# ---------------------------------------------------------------------------

#: Generated/output directories that must never be repair targets.
FORBIDDEN_PATH_RE = re.compile(
    r"(^|/)(build|dist|out|target|node_modules|\.rebase-agent|\.git)"
    r"(/|$)|(\.\./)|^/")


def verify_plan(plan, candidate_texts: dict[str, str], edits,
                *, max_changed_files: int = 6,
                max_changed_lines: int = 400) -> list[str]:
    """Validate a RepairPlan BEFORE anything is applied. Returns the
    rejection reasons (empty = valid). Every check names its
    operation; the caller rejects the whole plan on any reason
    (atomicity)."""
    reasons: list[str] = []
    seen_files: set[str] = set()
    total_lines = 0
    for op in plan.operations:
        tag = f"{op.file} ({op.mechanism})"
        # scope + path sanity
        if op.file not in plan.scope:
            reasons.append(f"{tag}: outside the plan scope")
        if FORBIDDEN_PATH_RE.search(op.file.replace("\\", "/")):
            reasons.append(f"{tag}: forbidden/generated path")
        # preimage sanity: the candidate text must exist and the
        # application must CHANGE it (the no-op guard, S29-265)
        cur = candidate_texts.get(op.file)
        if cur is None:
            reasons.append(f"{tag}: absent from the candidate texts")
            continue
        if cur == op.new_text:
            reasons.append(f"{tag}: no-op (new_text == candidate text)")
        # obligation preservation (S29-250's rewrite-aware erasure)
        erased = repair_erases_edits(op, edits)
        if erased:
            reasons.append(f"{tag}: erases attributed edit(s) "
                           f"{', '.join(erased[:2])}")
        # THE COMPOSABLE-WRITER DOCTRINE (the S29-269 review): each
        # RepairApplication carries the FULL repaired file, and the
        # applier writes it whole — a second operation for the same
        # file would silently clobber the first. One operation per
        # file per plan; a later root's same-file repair is deferred
        # at the builder and re-attempts next round (the loop's
        # self-heal), never lost.
        if op.file in seen_files:
            reasons.append(f"{tag}: multiple operations for {op.file} "
                           f"in one plan (each operation carries the "
                           f"full file; only one is composable)")
            continue
        seen_files.add(op.file)
        # the changed-line bookkeeping (the line budget)
        lines = set(op.changed_lines)
        if not lines:
            reasons.append(f"{tag}: declares no changed lines")
        total_lines += len(lines)
    if len(seen_files) > max_changed_files:
        reasons.append(f"file budget exceeded: {len(seen_files)} files "
                       f"> {max_changed_files}")
    if total_lines > max_changed_lines:
        reasons.append(f"change budget exceeded: {total_lines} lines "
                       f"> {max_changed_lines}")
    return reasons
