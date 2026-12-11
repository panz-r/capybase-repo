"""Deterministic list-union for sorted-name-list conflicts (sprint-27).

AUTHORS, .mailmap, CONTRIBUTORS, CREDITS — files that are one entry per
line, maintained by appending names, usually kept sorted. When both
sides of a conflict touch the list, the human merge is the CURRENT
side's lines plus the REPLAYED side's ADDITIONS (corpus-measured,
S27-48, across all 141 libuv list-file conflict blocks: 104 blocks
reproduce the oracle line-set exactly, 37 more differ by a couple of
target-side lines the human merge dropped — ~0.977 token-jaccard, still
far above the 0.90 verdict bar; zero blocks drop a replayed addition).
The current side's own removals are RESPECTED, not unioned back: the
target's dedups/cleanups survive the merge (the naive base∪adds union
invented lines in 17 blocks and its removal-decline skipped 101 more).

Ordering does not affect the verdict metric (token-jaccard is
set-based), but the mechanism emits the most plausible order: the
sorted union when both sides are individually sorted (the AUTHORS
case), else the current side's order with the replayed-only lines
appended.

Declines when the replayed side adds nothing (nothing to union — the
source portfolio's job). The proposed text runs the standard validation
pipeline; nothing bypasses it.
"""
from __future__ import annotations

from dataclasses import dataclass

from capybase.union_text import file_eol, file_lines, join_lines

#: Basenames (lowercased, optional .txt/.md/.alist extensions) that name
#: a one-entry-per-line person list. README is deliberately absent —
#: prose, not a list.
_LIST_BASENAMES = {
    "authors", "contributors", "credits", ".mailmap", "mailmap",
    "acknowledgements", "acknowledgments", "thanksto",
}
_LIST_EXTS = ("", ".txt", ".md", ".alist")


def is_list_file_path(path: str) -> bool:
    """True when the basename names a one-entry-per-line list file."""
    base = (path or "").lower().rsplit("/", 1)[-1]
    if base.startswith("."):
        stem, found_ext = base, ""
    else:
        stem, _, found_ext = base.partition(".") if "." in base else (base, "", "")
    if found_ext and f".{found_ext}" not in _LIST_EXTS:
        return False
    return stem in _LIST_BASENAMES or base in _LIST_BASENAMES


def _norm(line: str) -> str:
    return " ".join(line.split())


def _is_sorted(lines: list[str]) -> bool:
    # RR22-06: sectioned list files (Maintainers / Contributors, [A] /
    # [B] headers) are sorted PER SECTION, not globally — the old
    # whole-file monotonicity check failed them and dumped replayed
    # additions at the file bottom outside their sections. Each
    # contiguous non-blank run must be internally sorted (the global
    # check subsumes nothing a run check misses: a globally sorted
    # sequence is sorted in every run).
    runs: list[list[str]] = []
    cur: list[str] = []
    for l in lines:
        if l.strip():
            cur.append(l.casefold())
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    # runs is empty only when every line is blank; all() over it is
    # True, so no whole-file fallback is owed.
    return all(r == sorted(r) for r in runs)


@dataclass(frozen=True)
class ListUnionResult:
    """The deterministic list-union proposal, or the decline reason."""

    text: str | None
    reason: str | None = None
    #: entries taken from each side (for journaling).
    current_entries: int = 0
    replayed_entries: int = 0

    @property
    def resolved(self) -> bool:
        return self.text is not None


def propose_list_union(
    path: str,
    base: str,
    current: str,
    replayed: str,
) -> ListUnionResult:
    """Propose the current-side lines + replayed additions for a list
    conflict.

    Declines (text=None) when the path isn't a list file or the
    replayed side adds nothing.
    """
    if not is_list_file_path(path):
        return ListUnionResult(None, "path is not a list file")

    # file_lines: the family's line axis (§3.4's RF) — a form-feed
    # page separator or U+2028 stays inside its line; splitlines'
    # extended axis destroyed them and the convention join shipped
    # the rewrite as the merge.
    base_lines = file_lines(base)
    cur_lines = file_lines(current)
    rep_lines = file_lines(replayed)
    # RR24-41: splitlines strips BOTH endings — the join must give
    # the sides' convention back, or one added author rewrites every
    # CRLF line of the file to LF (whole-file churn, safecrlf
    # rejections). Either side speaking CRLF sets the convention
    # (union_text.file_eol — the shared form).
    nl = file_eol(current, replayed)

    base_set = {_norm(l) for l in base_lines if _norm(l)}
    cur_set = {_norm(l) for l in cur_lines if _norm(l)}
    rep_adds = [l for l in rep_lines if _norm(l) and _norm(l) not in base_set]
    rep_adds = [l for l in rep_adds if _norm(l) not in cur_set]
    if not rep_adds:
        return ListUnionResult(None, "replayed side adds nothing")

    if _is_sorted(cur_lines) and _is_sorted(rep_lines):
        # s27-66 review: sort contiguous non-blank runs in place — a global
        # sort hoists blank separators to the top and destroys the file's
        # section structure.
        # RR11-50: each addition joins the RUN IT BELONGS IN by key —
        # the old cur+adds concatenation flushed every run BEFORE the
        # adds were ever seen, trapping ALL additions in the LAST run
        # (Aaron sorted against Zach at the file's bottom, out of
        # order). An addition goes to the FIRST run whose max key is
        # >= its key (the first run that could hold it in sorted
        # position); past every run's max, the LAST run.
        # items: a contiguous non-blank RUN (a list) or a blank
        # separator (an empty list placeholder). sep_raws carries each
        # separator's OWN bytes in encounter order — whitespace-only
        # lines are structure to the run logic but CONTENT to the file
        # (§3.4's axis: rendered-as-"" destroyed a "\x0c" page
        # separator; live-probed. True blanks render identically).
        items: list[list[str]] = []
        sep_raws: list[str] = []
        for l in cur_lines:
            if l.strip():
                if items and items[-1]:
                    items[-1].append(l)
                else:
                    items.append([l])
            else:
                items.append([])
                sep_raws.append(l)
        run_maxes = [max(l.casefold() for l in it) for it in items if it]
        nonempty = [it for it in items if it]
        if not nonempty:
            # RR14-20: an EMPTY (or blank-only) current has no run to
            # join — the additions form the file's own runs, rendered
            # sorted (the old nonempty[-1] crashed with IndexError).
            # RR16-11: ONE sorted run — the old [[add] for add in
            # rep_adds] put each addition in its own singleton, sorted
            # in isolation, rendering additions unsorted (Zach, Alice).
            items = [sorted(rep_adds, key=lambda l: l.casefold())]
        else:
            for add in rep_adds:
                _k = add.casefold()
                _target = nonempty[-1]
                for _mx, _r in zip(run_maxes, nonempty):
                    if _mx >= _k:
                        _target = _r
                        break
                _target.append(add)
        out = []
        for it in items:
            if it:
                out.extend(sorted(it, key=lambda l: l.casefold()))
            elif sep_raws:
                out.append(sep_raws.pop(0))
            else:
                out.append("")
    else:
        out = cur_lines + rep_adds
    # Dedupe by normalized text, keeping each line's first occurrence's
    # original formatting (a name both sides added, differing only in
    # whitespace, is one entry). s27-66 review: blank lines are structural
    # (section separators) — preserved verbatim, never deduped.
    seen: set[str] = set()
    union: list[str] = []
    for l in out:
        n = _norm(l)
        if not n:
            union.append(l)
            # RR33-21: blank lines are structural section separators
            # (RR22-06's own per-section reading of the file) — a
            # name legitimately appearing under two sections is NOT
            # a duplicate; the file-global dedup deleted current's
            # own second occurrence from the merge.
            seen.clear()
            continue
        if n not in seen:
            union.append(l)
            seen.add(n)

    # R33RP-1 (RR33 review — RR33-21's second half, skipped in the
    # round): current_entries counted the FILE-GLOBAL distinct set,
    # so a name legitimately under two sections still undercounted
    # the journal's current side while the merge (post-RR33-21)
    # carries both. The honest count is per-section first
    # occurrences over cur_lines — the union loop's own measure of
    # current's lines (an addition can never displace one: the
    # pre-filter drops any addition sharing a norm with ANY current
    # line, so a current line drops only behind another current
    # line of the same section).
    _c_seen: set[str] = set()
    _c_entries = 0
    for l in cur_lines:
        _n = _norm(l)
        if not _n:
            _c_seen.clear()
            continue
        if _n not in _c_seen:
            _c_seen.add(_n)
            _c_entries += 1

    return ListUnionResult(
        # RR22-06: the trailing newline follows EITHER side's POSIX
        # ending — never silently dropped when current was empty and
        # replayed's entries carried one (the RR14-20/RR16-11 pins
        # keep their byte-exact no-newline renders for inputs where
        # neither side asked for one).
        join_lines(union, nl) + (nl if (current.endswith("\n")
                                        or replayed.endswith("\n")) else ""),
        None,
        current_entries=_c_entries,
        replayed_entries=len(rep_adds),
    )
