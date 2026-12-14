"""P74 (S29-253's M6-F): pattern MINING + the promotion pipeline —
normalize successful plans from the experience stores, find repeated
shapes (N repairs of old($x) -> new($x, literal) => a candidate
rule), and promote through the pipeline: successful repairs ->
pattern mining -> candidate generalized rule -> historical replay ->
the deterministic rule registry.

THE LAW (verbatim): an LLM may PROPOSE generalized rules; it never
PROMOTES one. A candidate carries llm_proposed; promote() refuses
those outright — the registry only ever receives rules the
deterministic pipeline validated.

V1 HONESTY: the historical replay is SHAPE-level — a candidate
pattern must reproduce every constituent record's (old -> new)
transformation (joint anti-unification over token-aligned shapes;
the property/adversarial and shadow-execution stages need live
corpora and are the gates' work, declared in the pipeline report's
remaining_stages)."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

#: A shape needs at least this many agreeing records to become a
#: candidate rule (the draft's "15 repairs" instinct, scaled for
#: unit runs; the pipeline caller sets the real threshold).
DEFAULT_MIN_SUPPORT = 3

#: Replay consistency required for promotion (v1: every constituent
#: record must be reproduced — the shapes are the rule's own evidence).
DEFAULT_MIN_CONSISTENCY = 1.0

_TOKEN_RE = re.compile(r"\w+|\W+")


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text)


def _token_spans(text: str) -> list[tuple[str, int, int]]:
    """(token, start, end) — the spans cover the string contiguously,
    so literal positions reconstruct the EXEMPLAR's exact spacing."""
    return [(m.group(0), m.start(), m.end())
            for m in _TOKEN_RE.finditer(text)]


def normalize_group(pairs: list[tuple[str, str]]) \
        -> tuple[str, str] | None:
    """Joint anti-unification of TOKEN-ALIGNED pairs: per position, a
    side stays LITERAL when every pair agrees there (reconstructed
    from the first pair's exact bytes) and becomes $vN where it
    varies. None when the shapes are not token-aligned (v1 declines —
    cross-shape generalization is P62's structural layer's work, per
    kind)."""
    if not pairs:
        return None
    tokenized = [(_tokens(o), _tokens(n)) for o, n in pairs]
    counts = {(len(o), len(n)) for o, n in tokenized}
    if len(counts) != 1:
        return None
    (n_old, n_new), = counts
    spans_old = _token_spans(pairs[0][0])
    spans_new = _token_spans(pairs[0][1])
    out_old: list[str] = []
    out_new: list[str] = []
    # RR12-54: VALUE ALIGNMENT, never positional index — a varying
    # new-side column binds to the OLD-side column whose per-record
    # captured values match (a token inserted before a variable shifted
    # the new side's indices: $v4 bound whatever sat at old index 4,
    # silently misbinding the variable and promoting a corrupt rule;
    # an argument SWAP erased entirely — old and new patterns came out
    # IDENTICAL). A varying new-side column with NO matching old-side
    # column declines the group (content with no origin).
    var_by_col: dict[tuple[str, ...], str] = {}
    for i in range(n_old):
        col = tuple(t[i] for t, _ in tokenized)
        if len(set(col)) == 1:
            out_old.append(spans_old[i][0])
        else:
            out_old.append(var_by_col.setdefault(col, f"$v{i}"))
    for i in range(n_new):
        col = tuple(t[i] for _, t in tokenized)
        if len(set(col)) == 1:
            out_new.append(spans_new[i][0])
            continue
        vname = var_by_col.get(col)
        if vname is None:
            return None        # varying new content with no old origin
        out_new.append(vname)
    # the ANCHOR rule: a pattern with no literal position on a side
    # carries no information (any shape washes to all-variables) —
    # decline it; the group needs genuinely shared structure
    if not any(not part.startswith("$v")
               for part in out_old) or \
            not any(not part.startswith("$v")
                    for part in out_new):
        return None
    return "".join(out_old), "".join(out_new)


@dataclass
class CandidateRule:
    """A mined, generalized transformation awaiting promotion."""

    pattern_old: str
    pattern_new: str
    mechanism: str
    support: int
    consistency: float = 0.0
    llm_proposed: bool = False
    example_keys: tuple[str, ...] = field(default_factory=tuple)
    created_at: str = field(default_factory=lambda: datetime.now(
        timezone.utc).isoformat(timespec="seconds"))
    #: M9-Z (SA20): the applicability guard — counterexample-
    #: derived refinements that CONSTRAIN where the rule may be
    #: trusted (each entry a GuardRefinement dict; the guard
    #: only ever GROWS — the flywheel strengthens, never
    #: weakens). Empty for rules no witness has constrained.
    guard: tuple = field(default_factory=tuple)

    @staticmethod
    def _side_regex(pattern_text: str):
        """The side's anchored matcher: literal segments stay literal
        (re.split keeps $vN isolated, so no re-tokenization of glued
        markers — the probe caught that), each $vN matches any text
        non-greedily.

        RR15-46: each variable is a NAMED group (first occurrence) and
        a BACKREFERENCE (repeats on the same side) — matches() then
        demands identical bindings across the two sides, so a rule
        whose exemplars scramble variable values can no longer certify
        itself consistent."""
        parts = re.split(r"(\$v\d+)", pattern_text)
        out = ["^"]
        for part in parts:
            if part.startswith("$v") and part[2:].isdigit():
                name = part[1:]
                joined = "".join(out)
                out.append(f"(?P={name})" if f"(?P<{name}>" in joined
                           else f"(?P<{name}>.*?)")
            else:
                out.append(re.escape(part))
        out.append("$")
        return re.compile("".join(out), re.DOTALL)

    def matches(self, old: str, new: str) -> bool:
        """The pattern reproduces this transformation: anchored
        literals on BOTH sides, and every variable shared by the two
        sides bound to IDENTICAL text — a rewrite that maps $v0 to a
        different value on the new side invents content, and a rule
        validated by such exemplars is corrupt (RR15-46: the old
        independent-side matcher certified scrambled bindings as 1.0
        consistency and promoted them to the permanent registry)."""
        m_old = self._side_regex(self.pattern_old).match(old)
        if not m_old:
            return False
        m_new = self._side_regex(self.pattern_new).match(new)
        if not m_new:
            return False
        d_old, d_new = m_old.groupdict(), m_new.groupdict()
        return all(d_old[v] == d_new[v]
                   for v in set(d_old) & set(d_new))


def mine_patterns(records, *, min_support: int = DEFAULT_MIN_SUPPORT) \
        -> list[CandidateRule]:
    """Group the experience records by mechanism, anti-unify each
    group's rewrite pairs, and emit candidate rules for groups with
    enough support. A record contributes (mechanism, pair) units;
    records without rewrites (FREEFORM) contribute the mechanism
    census only."""
    groups: dict[tuple[str, str, str], list] = {}
    for rec in records:
        # RR29-14: support counts RECORDS, not sites — the same record
        # was appended once per operation, so ONE repair applying the
        # same transform at 3 sites read as support 3 with consistency
        # 1.0 (identical pairs trivially self-agree), clearing
        # DEFAULT_MIN_SUPPORT from a single session ("at least this
        # many agreeing records" — the store's CX2 law: support is
        # EVIDENCE, not line count). Dedup pair-keys within the record.
        _seen_keys: set[tuple[str, str, str]] = set()
        for mech, pair in zip(rec.mechanisms, rec.rewrites):
            key = (mech, pair[0], pair[1])
            if key in _seen_keys:
                continue
            _seen_keys.add(key)
            groups.setdefault(key, []).append(rec)
    # group by (mechanism, HEAD tokens) — the head is the CALLEE (the
    # word immediately before the first '('), falling back to the
    # first word token: the callee is the migration's constant (the
    # receiver may vary per site — m0.old -> m0.new and m1.old ->
    # m1.new are ONE migration shape), so repairs of one API coalesce
    # and unrelated shapes never do
    def _head(text: str) -> str:
        # RR17-35/RR17-39: a generic's angle bracket opens its
        # parameter list exactly as '(' opens the arguments — the
        # callee is the identifier a genuine opener attaches to.
        # RR58-34 (the report's probe): the OPERATOR spellings (<=,
        # <<) are mid-expression, and a '(' that opens a BALANCED
        # GROUP before any callee (a condition: if (a <= b) foo(x))
        # is not the call's opener — the old any-<-or-( break froze
        # the head on the CONDITION WORD ("if"), and same-API
        # migrations coalesced under it, never reaching min_support.
        # A group with identifiers after its close is skipped; the
        # callee is the word before the LAST group-less opener.
        toks = _tokens(text)
        head = ""
        i = 0
        n = len(toks)
        while i < n:
            tok = toks[i]
            if re.fullmatch(r"\w+", tok):
                head = tok
                i += 1
                continue
            # a generic opener: '<' not in operator spelling
            if tok.startswith("<") and not tok.startswith(
                    ("<=", "<<", "<>", "<-")):
                return head
            if "(" in tok:
                # balance the group; if identifiers follow its
                # close, it was a condition — skip and keep walking
                depth = tok.count("(") - tok.count(")")
                j = i + 1
                while j < n and depth > 0:
                    depth += toks[j].count("(") - toks[j].count(")")
                    j += 1
                if j < n and toks[j] in ("if", "else"):
                    # RR60-02: the python conditional-expression
                    # spelling — the group is a TERNARY VALUE ARM
                    # and the pre-group word is its callee: head it
                    # (`foo(x) if c else bar(y)` heads foo). The
                    # condition rule walked past the arm and landed
                    # the tail's LAST callee, so different callees
                    # under a shared ternary tail coalesced — the
                    # same-API-migration grouping disease the
                    # rewrite exists to cure, on the ternary
                    # spelling.
                    return head
                if any(re.fullmatch(r"\w+", t) for t in toks[j:]):
                    head = ""      # the pre-group word was a keyword
                    i = j
                    continue
                return head
            i += 1
        return head

    shaped: dict[tuple[str, str, str],
                 list[tuple[str, str, object]]] = {}
    for (mech, old, new), recs in groups.items():
        shaped.setdefault((mech, _head(old), _head(new)),
                          []).extend([(old, new, r) for r in recs])
    out: list[CandidateRule] = []
    for (mech, _ho, _hn), units in shaped.items():
        # RR35-18 (RF-716): support counts RECORDS, not sites — three
        # DISTINCT same-head pairs of ONE record (the multi-site
        # migration plan: m0.old->m0.new, m1.old->m1.new, ...) dedup-
        # survive the pair-key seat above and landed as three units,
        # so a single session cleared DEFAULT_MIN_SUPPORT alone and
        # promote() wrote RegistryEntry(support=3) into the DURABLE
        # registry that then autonomously rewrote future conflicts —
        # the store's CX2 law (RR29-14's own words, above) violated
        # at the shaping seat. The unit carries its record; support
        # is the distinct-record count, and a record AGREES with the
        # rule only when the rule reproduces every pair it
        # contributed (the record is the evidence unit, whole).
        by_rec: dict[int, list[tuple[str, str]]] = {}
        for o, n, r in units:
            by_rec.setdefault(id(r), []).append((o, n))
        if len(by_rec) < min_support:
            continue
        pattern = normalize_group([(o, n) for o, n, _r in units])
        if pattern is None:
            continue
        rule = CandidateRule(
            pattern_old=pattern[0], pattern_new=pattern[1],
            mechanism=mech, support=len(by_rec),
            example_keys=tuple(sorted(
                {k for _o, _n, r in units
                 for k in r.problem_keys})))
        matched = sum(
            1 for pairs in by_rec.values()
            if all(rule.matches(o, n) for o, n in pairs))
        rule.consistency = matched / len(by_rec)
        out.append(rule)
    return sorted(out, key=lambda r: (-r.support, r.mechanism,
                                      r.pattern_old))


@dataclass
class RegistryEntry:
    """A PROMOTED rule — part of the deterministic registry."""

    pattern_old: str
    pattern_new: str
    mechanism: str
    support: int
    consistency: float
    promoted_at: str = field(default_factory=lambda: datetime.now(
        timezone.utc).isoformat(timespec="seconds"))
    promoted_by: str = "deterministic-pipeline"
    #: M9-Z (SA20): the counterexample-derived guard rides the
    #: promotion (a legacy entry without it is an empty guard —
    #: backward compatible)
    guard: tuple = field(default_factory=tuple)

    def to_dict(self) -> dict:
        return {"pattern_old": self.pattern_old,
                "pattern_new": self.pattern_new,
                "mechanism": self.mechanism,
                "support": self.support,
                "consistency": self.consistency,
                "promoted_at": self.promoted_at,
                "promoted_by": self.promoted_by,
                "guard": [dict(g) for g in self.guard]}

    @classmethod
    def from_dict(cls, d: dict) -> "RegistryEntry | None":
        # RR25-10: a valid-JSON non-dict line (42, "x", [..]) is
        # corrupt DATA, not a crash — d.get would AttributeError
        # out of RuleRegistry.load's tolerant loop.
        if not isinstance(d, dict):
            return None
        try:
            guard_raw = d.get("guard", [])
            # RR25-10: a corrupted guard item REFUSES the entry,
            # never silently drops out of it — the guard is the
            # rule's safety rail (SA20's counterexample-witness
            # checks); filtering it away quietly would let a
            # guarded rule execute without its guard.
            if not isinstance(guard_raw, list) or any(
                    not isinstance(g, dict) for g in guard_raw):
                return None
            guard = tuple(dict(g) for g in guard_raw)
            # RR25-10: bool is an int subclass (support True -> 1,
            # one witness laundered as real) and NaN escapes every
            # range comparison — reject both by name, then bound
            # the values (support is a count >= 1; consistency is
            # a share in [0, 1]).
            raw_sup = d["support"]
            raw_con = d["consistency"]
            if isinstance(raw_sup, bool) or isinstance(raw_con, bool):
                return None
            support = int(raw_sup)
            consistency = float(raw_con)
            if (support < 1 or not math.isfinite(consistency)
                    or not 0.0 <= consistency <= 1.0):
                return None
            return cls(
                pattern_old=str(d["pattern_old"]),
                pattern_new=str(d["pattern_new"]),
                mechanism=str(d["mechanism"]),
                support=support,
                consistency=consistency,
                promoted_at=str(d.get("promoted_at") or ""),
                promoted_by=str(d.get("promoted_by")
                                or "deterministic-pipeline"),
                guard=guard)
        except (KeyError, TypeError, ValueError):
            return None


def promote(rule: CandidateRule, *,
            min_consistency: float = DEFAULT_MIN_CONSISTENCY) \
        -> tuple[RegistryEntry | None, str]:
    """(entry, reason). THE PIPELINE'S GATE: an LLM-proposed candidate
    NEVER promotes (the law); the replay consistency must clear the
    floor; the support must already be real. The entry is NOT written
    here — the caller owns the registry."""
    if rule.llm_proposed:
        return None, ("an LLM may PROPOSE generalized rules; it "
                      "never PROMOTES one")
    if rule.consistency < min_consistency:
        return None, (f"replay consistency {rule.consistency:.2f} < "
                      f"{min_consistency:.2f}")
    if rule.support < 1:
        return None, "no supporting records"
    return RegistryEntry(
        pattern_old=rule.pattern_old,
        pattern_new=rule.pattern_new,
        mechanism=rule.mechanism,
        support=rule.support,
        consistency=rule.consistency,
        guard=tuple(rule.guard)), ""


class RuleRegistry:
    """The deterministic rule registry — append-only JSONL."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def append(self, entry: RegistryEntry) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            # ensure_ascii (the experience store's choice): a rule's
            # pattern is repo-derived text decoded with
            # surrogateescape — a lone surrogate raised at this
            # strict handle and the promotion lost its row; the
            # \uXXXX escape round-trips losslessly through load and
            # keeps the file pure ASCII.
            fh.write(json.dumps(entry.to_dict(), ensure_ascii=True)
                     + "\n")

    def load(self) -> list[RegistryEntry]:
        """Tolerant read (a corrupt line skips, never fails), DEDUPED
        by best: the registry is append-only and CX2's driver re-runs
        the pipeline over a GROWN corpus, re-promoting refreshed
        shapes — the load keeps ONE entry per (mechanism, pattern_old,
        pattern_new), the highest support (then the latest
        promoted_at), so a consumer consults the rule's CURRENT truth,
        never a duplicate. Strongest rules come first (the consult
        cap sees them)."""
        if not self.path.exists():
            return []
        parsed: list[RegistryEntry] = []
        try:
            text = self.path.read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            # RR25-10: the rotation race — the file vanished
            # between exists() and read_text; an empty registry is
            # the honest read of a file that is no longer there
            # (the experience store's RR22-38 precedent)
            return []
        # RR37-42: the PHYSICAL axis — ensure_ascii=False emits raw
        # U+2028/U+2029 inside strings, splitlines() tore the
        # record mid-JSON and the tolerant skip hid it
        for line in text.split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            entry = RegistryEntry.from_dict(d)
            if entry is not None:
                parsed.append(entry)
        best: dict[tuple[str, str, str], RegistryEntry] = {}
        for e in parsed:
            key = (e.mechanism, e.pattern_old, e.pattern_new)
            cur = best.get(key)
            if cur is None or (e.support, e.promoted_at) > \
                    (cur.support, cur.promoted_at):
                best[key] = e
        return sorted(best.values(),
                      key=lambda e: (-e.support, e.mechanism,
                                     e.pattern_old))


_REGISTRY_VAR_RE = re.compile(r"\$v\d+")
_ANY_VAR_RE = re.compile(r"\$([A-Za-z_]\w*)")


def entry_pattern(entry):
    """CX1: the registry entry as an EXECUTABLE P62 pattern — the
    consumer-side adapter (families.apply_pattern executes the result;
    the mining grammar's $vN variables are exactly the pattern layer's
    capture names). (pattern | None, reason).

    Rails: the entry's variables stay inside the $vN grammar (the
    pattern layer's $recv/$aN semantics belong to families, not to
    mined rules); every new-side variable needs an old-side capture
    source (a WRAPPER-shaped rule would invent content the evidence
    does not determine); each side keeps a literal anchor
    (normalize_group guarantees it for pipeline-promoted entries — a
    hand-added registry line gets the same check, never trust)."""
    from capybase.families import TransformationPattern
    po, pn = entry.pattern_old, entry.pattern_new
    for side in (po, pn):
        bad = sorted(n for n in _ANY_VAR_RE.findall(side)
                     if not re.fullmatch(r"v\d+", n))
        if bad:
            return None, (f"variable ${bad[0]} outside the mining "
                          "$vN grammar")
        # RR25-10: a whitespace-only separator is not a literal
        # anchor — split("$v0 $v1") yields ["", " ", ""] and the
        # bare truthiness of " " passed the rail, compiling an
        # unanchored wildcard rewrite; the anchor must carry
        # non-whitespace text.
        if not any(part.strip()
                   for part in _REGISTRY_VAR_RE.split(side)):
            return None, "no literal anchor on one side"
    olds = set(_REGISTRY_VAR_RE.findall(po))
    news = set(_REGISTRY_VAR_RE.findall(pn))
    if news - olds:
        v = sorted(news - olds)[0]
        return None, (f"${v} appears only on the new side — the rule "
                      "would invent content the evidence does not "
                      "determine")
    return TransformationPattern(
        kind="REGISTRY", old=po, new=pn, symbol="",
        # RR25-10: numeric order — lexicographic put v10 before v2
        variables=tuple(sorted((v[1:] for v in olds),
                               key=lambda s: int(s[1:]))),
        source=(f"promoted registry rule {po!r} -> {pn!r} "
                f"(mechanism {entry.mechanism}, support "
                f"{entry.support}, consistency "
                f"{entry.consistency:.2f})"),
        family_old=po, family_new=pn), ""


def run_pipeline(records, registry: RuleRegistry, *,
                 min_support: int = DEFAULT_MIN_SUPPORT,
                 min_consistency: float = DEFAULT_MIN_CONSISTENCY) \
        -> dict:
    """The pipeline, end to end: successful repairs -> pattern mining
    -> candidate rules -> historical replay (mining computes it) ->
    promotion into the registry. Returns the report: candidates,
    promoted entries, declined reasons, and the DECLARED remaining
    stages (property/adversarial tests, shadow execution) that need
    live corpora — the gates' work."""
    candidates = mine_patterns(records, min_support=min_support)
    promoted: list[RegistryEntry] = []
    declined: list[dict] = []
    for rule in candidates:
        entry, reason = promote(rule,
                                min_consistency=min_consistency)
        if entry is None:
            declined.append({"mechanism": rule.mechanism,
                             "pattern": rule.pattern_old,
                             "reason": reason})
            continue
        registry.append(entry)
        promoted.append(entry)
    return {"candidates": len(candidates),
            "promoted": [e.to_dict() for e in promoted],
            "declined": declined,
            "remaining_stages": ["property_tests", "adversarial_tests",
                                 "shadow_execution"]}
