"""M14-1 (S30-92): SIBLING-DERIVED TRANSFORMATION EVIDENCE — the
first slice: the DATA MODEL and the SOURCE-SIDE mining (the
repeated transformation sites one commit performs).

THE FOUR-WAY LAW (the registration): the transformation learned
is S0->S1 TRANSLATED INTO T0->T1 — the topic's before/after at a
site, the evolved target's before, and the SUCCESSFUL REPLAY'S
OBSERVED realization — never merely T0->T1 (which would infer
target-local incidental changes). Slice 1 mines the S0/S1 side
(the repeated sites in ONE source edit); slice 2 correlates the
T0/T1 side over a clean replay; the M14-2 families mine the
VARYING-ARGUMENT transformation (one family with a hole, not N
unrelated pairs). The families' real venue — the runtime
trajectory's full commit diffs — is the registered follow-up.

PROVENANCE (closed): AUTHORITATIVE_CLEAN — the only tier schema
induction may learn from (never a model guess laundered into
deterministic truth); the other tiers (VERIFIED_DETERMINISTIC,
MODEL_ASSISTED, UNKNOWN) arrive with their producers.

THE SUPPORT LADDER vs THE EXAMPLES (the registration's
independence law): mechanically duplicated callsites ARE valid
EXAMPLES (the evidence rows), but they are NOT INDEPENDENT
supports — the admission ladder's >=3 INDEPENDENT positives rule
is the CONSUMER's discipline (deduplicated by the transformation
identity, not the row count). The miner reports both counts.
AMBIGUITY MEANS ABSTENTION: below the repeat threshold, nothing.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field, replace

#: the provenance tiers (closed; only the first exists yet)
AUTHORITATIVE_CLEAN = "AUTHORITATIVE_CLEAN"

#: the support-ladder thresholds (the registration's ladder)
LADDER_GENERALIZED = 3      # >= 3 INDEPENDENT positives
LADDER_EXACT_SHAPE = 2      # 2 -> narrower exact-shape only
LADDER_REUSE_ONLY = 1       # 1 -> ordinary reuse, never synthesis

#: THE MINING SIZE BOUND (lines): difflib is quadratic-ish — a
#: giant file (>48K lines in the corpus) grinds for minutes; the
#: SAME class of bound as the harness's size guard, honestly
#: counted by every caller (oversized paths are REPORTED, never
#: silently dropped). One constant since S30-96: the benchmark
#: harvest and the runtime trajectory mining share it.
MAX_LINES = 20_000


@dataclass(frozen=True)
class SiteExample:
    """One repeated transformation site — the S0/S1 side of a
    four-way SiblingExample (the T0/T1 side arrives with the
    replay correlation)."""

    s0: str                    # the site's before-lines (joined)
    s1: str                    # the site's after-lines (joined)
    repeats: int = 0           # occurrences of THIS exact pair
    first_index: int = -1      # the first site's line index in S0
    ordinal: int = -1          # WHICH occurrence this row is (the
    #                         # correlation's disambiguator — a
    #                         # repeated pair is MANY sites, and
    #                         # the ordinal indexes the target's
    #                         # matches; -1 = unset: a multi-match
    #                         # lookup then reads AMBIGUOUS)


@dataclass
class SiblingSiteReport:
    """The mining outcome over one source edit."""

    path: str = ""
    provenance: str = AUTHORITATIVE_CLEAN
    sites: list = field(default_factory=list)   # SiteExample list
    ambiguous: bool = False        # nothing concluded — abstain
    note: str = ""
    distinct_pairs: int = 0        # the row count
    independent: int = 0           # the DISTINCT transformation
    #                              # identities (the ladder's
    #                              # denominator)


def mine_repeated_sites(path: str, before_text: str,
                        after_text: str,
                        min_repeats: int = LADDER_GENERALIZED
                        ) -> SiblingSiteReport:
    """Mine the REPEATED transformation sites from one source
    edit: the diff's exact (removed-lines, added-lines) pairs
    grouped by identity; a group occurring >= min_repeats is a
    site example (AMBIGUITY MEANS ABSTENTION below the
    threshold). Pure: difflib over the texts, no git, no repo.
    The v1 site granularity is the LINE BLOCK (contiguous
    removed/added runs); richer granularities arrive with the
    families (M14-2)."""
    report = SiblingSiteReport(path=path)
    before_lines = before_text.splitlines(keepends=True)
    after_lines = after_text.splitlines(keepends=True)
    if before_lines == after_lines:
        report.ambiguous = True
        report.note = "no change — nothing to mine"
        return report
    # RR16-16: the size bound enforced at the function boundary —
    # callers honor MAX_LINES, but a direct harness call on a giant
    # file hit the quadratic SequenceMatcher unguarded (minutes of
    # CPU). Oversized is REPORTED (ambiguous), never silently dropped
    # — the module's own convention.
    if max(len(before_lines), len(after_lines)) > MAX_LINES:
        report.ambiguous = True
        report.note = f"file exceeds size bound ({MAX_LINES} lines)"
        return report
    # the diff ops; a "replace" op is a removed-run + added-run
    pairs: dict = {}
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, before_lines, after_lines,
            autojunk=False).get_opcodes():
        if op not in ("replace", "delete", "insert"):
            continue
        removed = "".join(before_lines[i1:i2])
        added = "".join(after_lines[j1:j2])
        if not removed and not added:
            continue
        key = (removed, added)
        if key not in pairs:
            pairs[key] = {"count": 0, "first_index": i1}
        pairs[key]["count"] += 1
    if not pairs:
        report.ambiguous = True
        report.note = "no mined hunks"
        return report
    sites = [SiteExample(s0=k[0], s1=k[1],
                         repeats=v["count"],
                         first_index=v["first_index"])
             for k, v in pairs.items()
             if v["count"] >= min_repeats]
    report.distinct_pairs = len(pairs)
    # the INDEPENDENT count: the distinct transformation
    # IDENTITIES among the admitted sites (an exact-pair group is
    # ONE identity regardless of its repeat count — mechanically
    # duplicated callsites are one support, not N)
    report.independent = len(sites)
    if not sites:
        report.ambiguous = True
        report.note = (f"no pair reaches {min_repeats} repeats "
                       f"({report.distinct_pairs} distinct pairs "
                       f"examined) — ABSTENTION, never a guess")
        return report
    report.sites = sorted(sites, key=lambda s: -s.repeats)
    report.note = (f"{len(sites)} repeated site(s); the ladder's "
                   f"independent supports: {report.independent}")
    return report


#: the ladder's outcomes (closed)
TIER_GENERALIZED = "generalized_schema"
TIER_EXACT_SHAPE = "exact_shape_only"
TIER_REUSE_ONLY = "reuse_only"
TIER_ABSTAIN = "abstain"


def support_tier(independent: int) -> str:
    """The admission ladder over INDEPENDENT supports (never the
    row count): >=3 generalized schema | 2 exact-shape only |
    1 ordinary reuse | 0 nothing (abstention)."""
    if independent >= LADDER_GENERALIZED:
        return TIER_GENERALIZED
    if independent == LADDER_EXACT_SHAPE:
        return TIER_EXACT_SHAPE
    if independent == LADDER_REUSE_ONLY:
        return TIER_REUSE_ONLY
    return TIER_ABSTAIN


@dataclass(frozen=True)
class FourWayExample:
    """The completed four-way SiblingExample (the registration's
    law): the transformation learned is S0->S1 TRANSLATED INTO
    T0->T1 — T1 is the clean replay's OBSERVED realization at the
    site (which may ADAPT S1 when the evolved target demands it —
    the adaptation IS the evidence)."""

    s0: str
    s1: str
    t0: str                    # the site's text in the evolved target
    t1: str                    # the OBSERVED realization (may != S1)
    correspondence: tuple = ()  # the evidence labels
    provenance: str = AUTHORITATIVE_CLEAN


#: the correlation outcomes (closed)
CORRELATED = "correlated"
SITE_ABSENT = "site_absent"          # S0 not found in T0
SITE_AMBIGUOUS = "site_ambiguous"    # multiple S0 matches — abstain
NOT_REALIZED = "not_realized"        # the replay left the site unchanged
# RR22-22: the source had `repeats` occurrences but the target has a
# DIFFERENT count — an upstream commit deleted, duplicated, or already
# applied the transformation at some occurrence, and the ordinal->
# position mapping is no longer trustworthy. The alignment is
# UNKNOWABLE from text alone: named and abstained, never guessed
# (the blueprint's proportional-ratio interpolation REJECTED — it
# manufactures exactly the false FourWayExample it claims to prevent,
# just smoothly).
SITE_DRIFT = "site_drift"
# RR30-35: an EMPTY s0 (a pure-insert site) — an empty needle matches
# every position, so nothing is ambiguous and everything would be
# fabricated (the ordinal-th line of the file read as "the site").
SITE_DEGENERATE = "site_degenerate"


@dataclass
class CorrelationReport:
    """The T0/T1 correlation over one clean replay."""

    examples: list = field(default_factory=list)  # FourWayExample
    outcomes: dict = field(default_factory=dict)  # outcome -> count


def _line_positions(haystack: list, needle: list) -> list:
    n = len(needle)
    return [i for i in range(len(haystack) - n + 1)
            if haystack[i:i + n] == needle]


def correlate_site(site, t0_whole: str, t1_whole: str, *,
                   _ops=None, _s0_count: "int | None" = None,
                   ) -> "tuple[str, FourWayExample | None]":
    """Correlate ONE mined site against a clean replay: locate
    S0's lines in the evolved target (a UNIQUE contiguous match —
    multiple matches are AMBIGUITY, absent is absent), then read
    the replay's OBSERVED realization at that site from the
    T0->T1 diff's overlapping hunk. Returns (outcome, example);
    every non-correlated outcome is named, never a guess."""
    t0_lines = t0_whole.splitlines(keepends=True)
    t1_lines = t1_whole.splitlines(keepends=True)
    s0_lines = site.s0.splitlines(keepends=True)
    # RR30-35: a pure-insert site (s0 empty — 3+ identical inserts)
    # has an empty needle: _line_positions matches EVERY index, the
    # multi-match ambiguity branch never fires, and the RR22-22 drift
    # guard degenerates to a same-line-count check — a FourWayExample
    # with s0="" would be written into the sha-stamped manifest as a
    # "unique contiguous match" that is neither unique nor a match
    # (the exact false-example class the module's RR22-22 comment
    # says interpolation was REJECTED for manufacturing). The
    # orchestrator's conflict-local twin already guards `if s1_lines:`.
    if not s0_lines:
        return SITE_DEGENERATE, None
    positions = _line_positions(t0_lines, s0_lines)
    if not positions:
        return SITE_ABSENT, None
    if site.ordinal >= 0:
        # the row's ORDINAL disambiguates the repeated pair (the
        # miner's premise is recurrence — a unique-text-match
        # locator alone would read every repeated site ambiguous)
        # RR22-22: the ordinal indexes TEXTUAL occurrences, and it is
        # only trustworthy when the target still holds the SOURCE's
        # occurrence count (threaded as _s0_count by correlate_sites
        # from the source text; the count is NOT site.repeats — that
        # counts the transformed PAIR, a different quantity). A
        # divergent count PROVES an earlier occurrence was deleted,
        # duplicated, or already transformed upstream — every later
        # position silently shifted (ordinal 1 credited with ordinal
        # 2's edit, the false-FourWayExample find). One-sided guard:
        # unequal counts decline; equal counts proceed.
        if _s0_count is not None and _s0_count != len(positions):
            return SITE_DRIFT, None
        if site.ordinal >= len(positions):
            return SITE_ABSENT, None
        i = positions[site.ordinal]
    elif len(positions) > 1:
        return SITE_AMBIGUOUS, None     # unset ordinal, many matches
    else:
        i = positions[0]
    end = i + len(s0_lines)
    # the replay's hunks overlapping the site — MERGED (the
    # S30-93b review: a site spanning a matched line between two
    # changes has TWO overlapping ops; reading only the first
    # dropped the second realization — a partial T1)
    # RR17-62: the whole-file opcodes are LOOP-INVARIANT (one
    # clean replay pair for every site) — correlate_sites computes
    # them once and threads them here; a direct caller still
    # computes its own (the keyword is private by convention)
    ops = _ops if _ops is not None else difflib.SequenceMatcher(
        None, t0_lines, t1_lines, autojunk=False).get_opcodes()
    overlaps = [
        (i1, i2, j1, j2) for op, i1, i2, j1, j2 in ops
        if op != "equal" and i2 > i and i1 < end]
    if not overlaps:
        return NOT_REALIZED, None
    t0_lo = min(o[0] for o in overlaps)
    t0_hi = max(o[1] for o in overlaps)
    t1_lo = min(o[2] for o in overlaps)
    t1_hi = max(o[3] for o in overlaps)
    t0_site = "".join(t0_lines[t0_lo:t0_hi])
    t1_site = "".join(t1_lines[t1_lo:t1_hi])
    return CORRELATED, FourWayExample(
        s0=site.s0, s1=site.s1, t0=t0_site, t1=t1_site,
        correspondence=(
            f"S0==T0-block@{i} (unique contiguous match)",
            f"S1<->T1 via the replay hunks "
            f"(t0:{t0_lo}-{t0_hi}->t1:{t1_lo}-{t1_hi}, "
            f"{len(overlaps)} hunk(s) merged)"))


def correlate_sites(report, t0_whole: str, t1_whole: str, *,
                    s0_whole: "str | None" = None,
                    ) -> CorrelationReport:
    """Correlate every mined site of a report against ONE clean
    replay — the '14 callsites: 11 clean, 2 adapt, 1 conflicts'
    census shape (the absent/ambiguous/not-realized outcomes
    counted, never silently dropped). ``s0_whole`` (the source-side
    text, RR22-22) enables the SITE_DRIFT guard: the target's
    occurrence count diverging from the source's PROVES the
    ordinal->position mapping shifted."""
    out = CorrelationReport()
    # RR17-62: ONE whole-file diff for the whole census — the old
    # per-site-per-ordinal recompute was sites x repeats identical
    # quadratic SequenceMatcher runs (the module's own docstring
    # warns 'a giant file grinds for minutes')
    _ops = difflib.SequenceMatcher(
        None, t0_whole.splitlines(keepends=True),
        t1_whole.splitlines(keepends=True),
        autojunk=False).get_opcodes()
    for site in report.sites:
        # RR22-22: the source's TEXTUAL occurrence count per site (the
        # drift guard's ground truth — unequal target counts prove
        # the ordinal mapping shifted). None leaves the historical
        # behavior (direct callers without the source text).
        _s0_count = None
        if s0_whole is not None:
            _s0_count = len(_line_positions(
                s0_whole.splitlines(keepends=True),
                site.s0.splitlines(keepends=True)))
        for ordinal in range(site.repeats):
            outcome, example = correlate_site(
                replace(site, ordinal=ordinal),
                t0_whole, t1_whole, _ops=_ops, _s0_count=_s0_count)
            out.outcomes[outcome] = (
                out.outcomes.get(outcome, 0) + 1)
            if example is not None:
                out.examples.append(example)
    return out


# --- M14-2 slice 1: the argument-carrying call-site family ---

#: a code-ish call line: INDENT CALLEE(ARGS) — the light v1
#: shape (a real parser arrives with the families' maturation).
#: RR22-17: an optional statement terminator — C/C++/Rust/Java call
#: STATEMENTS end in ';' and the shape refused every one of them
#: (the mining corpora are semicolon languages).
_CALL_SHAPE = re.compile(
    r"^(\s*)([A-Za-z_][\w.]*)\((.*)\)(?:\s*;)?\s*$")

#: statement keywords, never a family's callee (the S30-95b
#: review: `return(x)` was guarded, but assert/del/raise/yield/
#: await are equally CALL-SHAPED statements — a family keyed on
#: them would misattribute the transformation). Most members
#: (if/while/...) can never legally end a line at `)` — belt,
#: kept for uniformity against language variants
_STATEMENT_CALLEES = frozenset({
    "if", "for", "while", "switch", "return", "catch", "elif",
    "assert", "del", "raise", "yield", "await",
})


@dataclass(frozen=True)
class FamilySite:
    """One site of a structural family: the VARYING part carried
    explicitly (the arguments), the full before/after lines."""

    arguments: str             # the call's argument text (the hole)
    s0: str
    s1: str


@dataclass
class FamilyEvidence:
    """One structural transformation family: the shared key (the
    callee evolution + the argument transform), the TEMPLATE (the
    transformation with the hole), and the sites."""

    callee_before: str
    callee_after: str
    args_transform: str        # identical | append:<x> | prepend:<x>
    template_s0: str           # callee_before(HOLE<, extra>)
    template_s1: str
    sites: list = field(default_factory=list)   # FamilySite list
    independent: int = 0       # distinct ARGUMENT sets = the
    #                              # ladder's denominator

    def key(self) -> tuple:
        return (self.callee_before, self.callee_after,
                self.args_transform)


def _one_expression(args: str) -> bool:
    """True when the args text is ONE expression: every `)` is
    matched by an earlier `(` INSIDE the args. An unmatched `)`
    (depth hitting zero early) closes the CALL's own paren —
    whatever follows is a second expression, and the greedy regex
    swallowed it into the args. A chained argument `f(g(x).attr)`
    stays ONE expression (the `)` is matched); a second statement
    `f(a); g(b)` and a chained call `f(a).g(b)` do not. Unbalanced
    garbage (`f((x`) fails the same predicate — valid args are
    always balanced. RR17-63: the depth runs on the STRING-MASKED
    args — a literal paren inside an argument string is not a
    structural paren."""
    from capybase.adapters.string_lexer import blank_strings_and_comments
    depth = 0
    for ch in blank_strings_and_comments(args):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _parse_call(line: str):
    m = _CALL_SHAPE.match(line.rstrip("\n"))
    if not m:
        return None
    indent, callee, args = m.groups()
    if callee in _STATEMENT_CALLEES:
        return None            # a statement, not a call
    # a line carrying MORE THAN ONE expression parses with that
    # structure inside the args — the light v1 shape cannot
    # attribute the line to ONE call, so it ABSTAINS (a
    # textually-grouping family would be keyed on the FIRST
    # callee while the edit landed in the LAST — misattributed
    # evidence; probe-confirmed under the lifted guard)
    if not _one_expression(args):
        return None
    return indent, callee, args


def _args_transform(a0: str, a1: str) -> "tuple[str, str] | None":
    """The v1 argument transforms (closed): identical | a constant
    appended tail | a constant prepended tail. The hole a0 is
    preserved VERBATIM and the tail is the same at every site —
    one argument or several, the shape is the same evidence class
    (the S30-95b review: the docstring claimed a single token;
    the code's broader shape is the honest one, now pinned). A
    rewritten hole (both sides' args changed) and an EMPTY a0
    (guard() -> guard(cfg) — the identical-pair shape slice 1
    already owns) are out of vocabulary: ABSTENTION, never a
    guess. RR19-31: the comma is matched on the STRIPPED args —
    inner-padded call styles ('foo( arg )' -> 'foo( arg, extra )')
    attach the comma to the arg, and the literal 'a0 + ", "' probe
    never fired; a whitespace-only reformat is the identical
    transform (the hole's content is what the family keys on).
    The extracted tail is stripped so padded and plain sites of
    one style-consistent file join the SAME family."""
    s0, s1 = a0.strip(), a1.strip()
    if not s0:
        return None  # the empty hole stays out of vocabulary
    if s0 == s1:
        return "identical", ""
    # append: s1 is s0, a comma, then a constant tail
    if s1.startswith(s0) and s1[len(s0):].lstrip().startswith(","):
        return "append", s1[len(s0):].lstrip()[1:].strip()
    # prepend: s1 is a constant head, a comma, then s0
    if s1.endswith(s0):
        prefix = s1[:-len(s0)].rstrip()
        if prefix.endswith(","):
            return "prepend", prefix[:-1].strip()
    return None


def mine_call_families(path: str, before_text: str,
                       after_text: str,
                       min_repeats: int = LADDER_GENERALIZED
                       ) -> list:
    """Mine the ARGUMENT-CARRYING call-site families from one
    source edit: the diff's single-line (removed, added) pairs
    that both parse as calls; grouped by (callee evolution +
    argument transform); >= min_repeats sites admit a family —
    the varying arguments are the HOLES (this is the
    varying-argument transformation the v1 identical-pair
    granularity deferred: old_call(x/y/z) -> new_call(x/y/z, cfg)
    is ONE family with three sites, not three unrelated pairs)."""
    before_lines = before_text.splitlines(keepends=True)
    after_lines = after_text.splitlines(keepends=True)
    groups: dict = {}
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, before_lines, after_lines,
            autojunk=False).get_opcodes():
        if op != "replace" or i2 - i1 != 1 or j2 - j1 != 1:
            continue           # v1: single-line-for-single-line
        c0 = _parse_call(before_lines[i1])
        c1 = _parse_call(after_lines[j1])
        if c0 is None or c1 is None:
            continue
        _ind0, callee0, args0 = c0
        _ind1, callee1, args1 = c1
        if callee0 == callee1 and args0 == args1:
            continue           # an identical pair — slice 1's own
        tr = _args_transform(args0, args1)
        if tr is None:
            continue
        kind, extra = tr
        key = (callee0, callee1, f"{kind}:{extra}" if extra
               else kind)
        # RR30-36: the STORED arguments are STRIPPED — the family
        # key is built from _args_transform (which strips both sides:
        # foo(x) and foo( x ) join ONE family) while the RAW spelling
        # inflated the independence denominator (validate(x) /
        # validate( x ) counted as two); the multi-line miner already
        # normalizes (arguments=", ".join(norm0)) — the two miners
        # now agree on their own denominator.
        # RR31-31/RR32-30: the SINGLE-LINE identity normalizes
        # through the multi-line miner's own law — split_args (a
        # comma inside a nested group or a string never splits) with
        # empties dropped, then ", "-joined. The bare-comma split
        # kept trailing-comma empties (foo(a, b,) split the
        # denominator) and split on string-interior commas
        # (f("x,y") vs f("x, y") over-joined).
        _norm_args = split_args(args0.strip())
        _norm = (", ".join(i.strip() for i in _norm_args if i.strip())
                 if _norm_args is not None else args0.strip())
        groups.setdefault(key, []).append(FamilySite(
            arguments=_norm,
            s0=before_lines[i1], s1=after_lines[j1]))
    families = []
    for (callee0, callee1, tr_key), sites in groups.items():
        if len(sites) < min_repeats:
            continue
        kind = tr_key.split(":", 1)[0]
        extra = tr_key.split(":", 1)[1] if ":" in tr_key else ""
        hole = "«args»"
        t0 = f"{callee0}({hole})"
        t1 = (f"{callee1}({hole}, {extra})" if kind == "append"
              else f"{callee1}({extra}, {hole})"
              if kind == "prepend" else f"{callee1}({hole})")
        families.append(FamilyEvidence(
            callee_before=callee0, callee_after=callee1,
            args_transform=tr_key, template_s0=t0, template_s1=t1,
            sites=sites,
            independent=len({s.arguments for s in sites})))
    families.sort(key=lambda f: (-len(f.sites), f.key()))
    return families


# --- M14-3 (S30-101): the typed SiblingRepairPlan ---

@dataclass(frozen=True)
class SiblingSiteRow:
    """One stashed sibling site, typed — the owning commit, the
    path, the observed before/after, the instance counts (the
    conflict-rejected instances among them)."""

    commit: str
    path: str
    s0: str
    s1: str
    repeats: int
    conflict_local: int

    @property
    def applied_elsewhere(self) -> int:
        """The instances that applied around the conflict — the
        repair-informing material (the four-way law: the observed
        realizations the series performed at the OTHER sites)."""
        return self.repeats - self.conflict_local


@dataclass(frozen=True)
class SiblingFamilyRow:
    """One stashed family, typed — the hole templates and the
    independent-arguments denominator."""

    commit: str
    path: str
    callee_before: str
    callee_after: str
    args_transform: str
    template_s0: str
    template_s1: str
    sites: int
    independent: int


@dataclass
class SiblingRepairPlan:
    """M14-3 (S30-101): THE TYPED REPAIR-PLAN VIEW over the
    recovery loop's stashed sibling evidence — the consumer's
    (the scheduler's, the repair composer's) structured artifact:
    the support TIER over IDENTITIES (never rows — the
    duplication law, now typed), the MAPPABLE subset (the sites
    with surviving applied-elsewhere instances), and a
    COUNTS-ONLY summary (event-ready; text never rides an event).
    Built from the stash (from_stash); an absent or site-less
    stash reads None — the honest absent plan, never a fake
    zero-tier one."""

    stopped_item: str
    position: int = -1
    sites: list = field(default_factory=list)   # SiblingSiteRow
    families: list = field(default_factory=list)  # SiblingFamilyRow

    @property
    def site_identities(self) -> int:
        """Distinct (commit, path, s0, s1) keys — the identity
        count the fold's report.independent sum produces (the
        equivalence is pinned)."""
        return len({(s.commit, s.path, s.s0, s.s1)
                    for s in self.sites})

    @property
    def support_tier_label(self) -> str:
        return support_tier(self.site_identities)

    def family_tiers(self) -> dict:
        """label -> family count, over the families' INDEPENDENT
        arguments (the ladder per family)."""
        out: dict = {}
        for f in self.families:
            lbl = support_tier(f.independent)
            out[lbl] = out.get(lbl, 0) + 1
        return out

    def mappable_sites(self) -> list:
        """The repair-informing subset: rows with surviving
        applied-elsewhere instances."""
        return [s for s in self.sites if s.applied_elsewhere > 0]

    def summary(self) -> dict:
        """COUNTS AND LABELS ONLY — the event-ready summary (the
        journal law: text never rides an event)."""
        return {
            "stopped_item": self.stopped_item,
            "support_tier": self.support_tier_label,
            "site_identities": self.site_identities,
            "sites": sum(s.repeats for s in self.sites),
            "conflict_local_sites":
                sum(s.conflict_local for s in self.sites),
            "mappable_sites": len(self.mappable_sites()),
            "families": len(self.families),
            "family_tiers": self.family_tiers(),
        }

    @classmethod
    def from_stash(cls, stash) -> "SiblingRepairPlan | None":
        """The typed view over the orchestrator's stash dict —
        None for an absent or site-less stash (the honest absent
        plan: no tier is invented over nothing)."""
        if not stash:
            return None
        raw = stash.get("sites") or []
        fam = stash.get("families") or []
        if not raw and not fam:
            return None
        sites = [SiblingSiteRow(
            commit=str(r.get("commit") or ""),
            path=str(r.get("path") or ""),
            s0=str(r.get("s0") or ""),
            s1=str(r.get("s1") or ""),
            repeats=int(r.get("repeats") or 0),
            conflict_local=int(r.get("conflict_local") or 0))
            for r in raw]
        families = [SiblingFamilyRow(
            commit=str(r.get("commit") or ""),
            path=str(r.get("path") or ""),
            callee_before=str(r.get("callee_before") or ""),
            callee_after=str(r.get("callee_after") or ""),
            args_transform=str(r.get("args_transform") or ""),
            template_s0=str(r.get("template_s0") or ""),
            template_s1=str(r.get("template_s1") or ""),
            sites=int(r.get("sites") or 0),
            independent=int(r.get("independent") or 0))
            for r in fam]
        return cls(stopped_item=str(stash.get("commit") or ""),
                   position=int(stash.get("position") or -1),
                   sites=sites, families=families)


# --- M14-2 slice 3 (S30-104): the multi-line call family ---

#: a call BLOCK's head line: INDENT CALLEE( ... — the shape the
#: S30-96 three-venue fact says the real-world sweeps arrive in
#: (137 multi-line replaces vs 3 single-line call pairs in the
#: diagnostic sample; Rust wraps nearly every call). The whole
#: block NEVER appears as one diff op (difflib emits a head-line
#: replace plus an arg-line insert with an EQUAL interior line —
#: the S30-104 in-round find), so the blocks are found
#: STRUCTURALLY (a depth-0 state machine over lines) and the diff
#: ops only ANCHOR into them.
_CALL_BLOCK_HEAD = re.compile(r"^(\s*)([A-Za-z_][\w.]*)\(")


def _call_blocks(lines: list) -> list:
    """The MULTI-LINE call blocks of a text: [(start, end)]
    (inclusive line ranges) where a depth-0 line opens a call and
    the paren depth closes on a LATER line. Single-line calls are
    v1's own shape (mine_call_families); nested interiors ride the
    depth walk; a depth that never closes leaves the block
    unfinished (never mined)."""
    blocks = []
    depth = 0
    start = -1
    # RR17-63: the depth walk counts on STRING/COMMENT-MASKED lines
    # (length-preserving, aligned 1:1) — a literal paren inside a
    # string ('(' in a log message) used to open a phantom depth
    # that never closed, swallowing EVERY later call block of the
    # file into one unfinished block (zero families, no journaled
    # reason); a literal ')' closed a block early. The miner is
    # language-agnostic: strings mask under every language's
    # quotes; '#' comments ride the default lexer, '//' comments
    # are the documented residual.
    from capybase.adapters.string_lexer import blank_strings_and_comments
    # RR38-97: the masked view is sliced at the RAW lines' own offsets
    # (the mask is length-preserving) — re-splitting the masked text
    # on its own axis lost every break a blanked in-string separator
    # carried (U+2028, \x0c inside a literal), shifting every later
    # index: call blocks silently erased, or an IndexError out of the
    # miner when the masked view came up short. A mask that is not
    # length-preserving falls back to the raw lines (no counts shift).
    joined = "".join(lines)
    masked_text = blank_strings_and_comments(joined)
    if len(masked_text) == len(joined):
        masked, pos = [], 0
        for ln in lines:
            masked.append(masked_text[pos:pos + len(ln)])
            pos += len(ln)
    else:
        masked = list(lines)
    for idx, ln in enumerate(lines):
        if depth == 0:
            m = _CALL_BLOCK_HEAD.match(ln)
            if m and m.group(2) not in _STATEMENT_CALLEES:
                d = masked[idx].count("(") - masked[idx].count(")")
                if d > 0:
                    start = idx
                    depth = d
            continue
        depth += masked[idx].count("(") - masked[idx].count(")")
        if depth <= 0:
            if idx > start:            # multi-line only
                blocks.append((start, idx))
            depth = 0
            start = -1
    return blocks


def _parse_call_block(block: str):
    """A call BLOCK (the joined lines) as (indent, callee, args):
    the head must be INDENT CALLEE(, the tail must close at the
    matching paren, and the interior must be ONE expression (the
    paren-depth predicate reused — an early close means the block
    carries more than the call). None when the shape is not a
    call block."""
    m = _CALL_BLOCK_HEAD.match(block)
    if not m:
        return None
    callee = m.group(2)
    if callee in _STATEMENT_CALLEES:
        return None            # a statement, not a call
    rest = block[m.end():]
    # RR22-17: strip the optional statement terminator before the
    # closing-paren test — the multi-line blocks of semicolon
    # languages end ');'.
    trimmed = rest.rstrip()
    if trimmed.endswith(";"):
        trimmed = trimmed[:-1].rstrip()
    if not trimmed.endswith(")"):
        return None
    args = trimmed[:-1]
    if not _one_expression(args):
        return None
    return m.group(1), callee, args


def split_args(args: str) -> "list | None":
    """The argument text split into ITEMS at TOP-LEVEL commas (the
    paren-depth walk: a comma inside a nested group never splits).
    None when the depth breaks (belt for direct callers —
    _one_expression already guarantees balance)."""
    items: list = []
    depth = 0
    cur: list = []
    # RR17-63: depth on the STRING-MASKED args (a comma or paren
    # inside a literal never splits/opens), items collected from
    # the RAW text — the hole's arguments ride verbatim
    from capybase.adapters.string_lexer import blank_strings_and_comments
    masked = blank_strings_and_comments(args)
    for ch, mch in zip(args, masked):
        if mch == "(":
            depth += 1
        elif mch == ")":
            depth -= 1
            if depth < 0:
                return None
        if mch == "," and depth == 0:
            items.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if depth != 0:
        return None
    items.append("".join(cur))
    return items


def _items_transform(a0: "list", a1: "list"
                     ) -> "tuple[str, list] | None":
    """The item-list transform vocabulary (closed): identical |
    a constant appended tail | a constant prepended head — the
    hole's ITEMS preserved verbatim and in order; anything else
    (a rewritten item, a reorder, growth at both ends) is out of
    vocabulary (ABSTENTION, never a guess)."""
    if a0 == a1:
        return "identical", []
    if len(a1) > len(a0) and a1[:len(a0)] == a0:
        return "append", a1[len(a0):]
    if len(a1) > len(a0) and a1[-len(a0):] == a0:
        return "prepend", a1[:-len(a0)]
    return None


def mine_multiline_call_families(path: str, before_text: str,
                                 after_text: str,
                                 min_repeats: int = LADDER_GENERALIZED
                                 ) -> list:
    """Mine the MULTI-LINE call-site families from one source
    edit: the call BLOCKS (structural, depth-0) that the diff
    TOUCHES (an op anchors into both sides' blocks), paired and
    grouped by (callee evolution + the item-list transform);
    >= min_repeats sites admit a family — the SAME laws as the
    single-line miner (the hole's items preserved verbatim, the
    statement guard, the independent count over distinct argument
    tuples, the from-empty abstention, ABSTENTION outside the
    vocabulary)."""
    before_lines = before_text.splitlines(keepends=True)
    after_lines = after_text.splitlines(keepends=True)
    bblocks = _call_blocks(before_lines)
    ablocks = _call_blocks(after_lines)
    bmap = {k: i for i, (a, b) in enumerate(bblocks)
            for k in range(a, b + 1)}
    amap = {k: i for i, (a, b) in enumerate(ablocks)
            for k in range(a, b + 1)}
    groups: dict = {}
    paired = set()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, before_lines, after_lines,
            autojunk=False).get_opcodes():
        if op == "equal":
            continue
        # THE EMPTY-RANGE ANCHOR (the S30-104b review): an INSERT
        # op has NO before lines (i1 == i2) and a DELETE none on
        # the after side — the pure-insert shape (a same-callee
        # multi-line append: only an argument line added, the
        # head and closing lines EQUAL) anchored nothing and the
        # family was silently missed (probe-confirmed: 0 families
        # on the legal append:cfg shape). An empty range probes
        # the NEIGHBORING line — the insertion point's preceding
        # line lies inside the enclosing block, and a top-level
        # insertion between blocks finds no after-block anyway
        # (no false pairing)
        before_keys = range(i1, i2) if i2 > i1 else (i1 - 1,)
        after_keys = range(j1, j2) if j2 > j1 else (j1 - 1,)
        bi = next((bmap[k] for k in before_keys
                   if k in bmap), None)
        ai = next((amap[k] for k in after_keys
                   if k in amap), None)
        if bi is None or ai is None or (bi, ai) in paired:
            continue
        paired.add((bi, ai))
        s0b, e0b = bblocks[bi]
        s1b, e1b = ablocks[ai]
        if e0b - s0b < 1 or e1b - s1b < 1:
            continue           # both sides multi-line (belt)
        b0 = _parse_call_block(
            "".join(before_lines[s0b:e0b + 1]))
        b1 = _parse_call_block(
            "".join(after_lines[s1b:e1b + 1]))
        if b0 is None or b1 is None:
            continue
        _ind0, callee0, args0 = b0
        _ind1, callee1, args1 = b1
        if callee0 == callee1 and args0 == args1:
            continue           # an identical block pair — slice
            #                   # 1's exact-pair territory
        items0 = split_args(args0)
        items1 = split_args(args1)
        if items0 is None or items1 is None:
            continue
        # the item normalization: stripped, EMPTY items dropped —
        # the trailing-comma artifact (Rust style) or invalid
        # syntax, never a meaningful hole
        norm0 = [i.strip() for i in items0 if i.strip()]
        norm1 = [i.strip() for i in items1 if i.strip()]
        if not norm0:
            continue           # the from-empty boundary (v1's
            #               # law: no varying hole content)
        tr = _items_transform(norm0, norm1)
        if tr is None or tr[0] == "identical":
            continue
        kind, extra = tr
        key = (callee0, callee1,
               f"{kind}:" + ",".join(extra) if extra else kind)
        groups.setdefault(key, []).append(FamilySite(
            arguments=", ".join(norm0),
            s0="".join(before_lines[s0b:e0b + 1]),
            s1="".join(after_lines[s1b:e1b + 1])))
    families = []
    for (callee0, callee1, tr_key), sites in groups.items():
        if len(sites) < min_repeats:
            continue
        kind = tr_key.split(":", 1)[0]
        extra = tr_key.split(":", 1)[1] if ":" in tr_key else ""
        hole = "«args»"
        t0 = f"{callee0}({hole})"
        t1 = (f"{callee1}({hole}, {extra})" if kind == "append"
              else f"{callee1}({extra}, {hole})"
              if kind == "prepend" else f"{callee1}({hole})")
        families.append(FamilyEvidence(
            callee_before=callee0, callee_after=callee1,
            args_transform=tr_key, template_s0=t0, template_s1=t1,
            sites=sites,
            independent=len({s.arguments for s in sites})))
    families.sort(key=lambda f: (-len(f.sites), f.key()))
    return families
