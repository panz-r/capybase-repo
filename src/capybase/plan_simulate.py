"""M8 / RP9: THE PLAN'S LINE SPACE AND ITS APPLICATION — the two
functions every plan judge and the landing ride.

texts_from_text is the ONE line space: ``split("\\n")`` with a
conditional phantom pop, and a path absent from the source stays absent
(the created-file law). _apply_operations applies every operation to a
copy of the texts in the original coordinates; the application IS the
structural check — span fit and pairwise overlap — and a reason list is
its verdict.

The transactional simulation this module was named for — a scratch tree
carrying the plan's target, the operations applied, the stages validated
and reported, the scratch always discarded — had no caller and is gone.
"""

from __future__ import annotations


def texts_from_text(source, paths):
    """RF-706 (RR20-50/RR24-51/RR34-10): the ONE line space every
    plan judge and the landing ride — ``split("\\n")`` + conditional
    phantom pop (a POSIX-terminated blob's trailing "" cell inflated
    span arithmetic and appended spurious blanks on tail edits; a
    NOEOL blob must not gain a newline it never had). A path whose
    read is None (absent from the source, or a failed read) stays
    ABSENT from the result — the created-file law: an absent file is
    never ``[""]``. Returns ``(eol, texts)``: ``eol[path]`` is the
    write-back mirror's re-append bit (``endswith("\\n")``; the
    landing's True default for files the plan creates)."""
    eol, texts = {}, {}
    for f in paths:
        t = source(f)
        if t is None:
            continue
        eol[f] = t.endswith("\n")
        ls = t.split("\n")
        if eol[f]:
            ls.pop()          # the phantom after the final \n
        elif not t:
            # RR43-11 (RF-894): an EMPTY PRESENT file is [] — the
            # created-file law's own comment bans [""] for ABSENT
            # files while minting it for empty-present ones: one
            # phantom line, a (1,1) replace "fits", and injected
            # content lands in a file that has nothing to replace.
            ls = []
        texts[f] = ls
    return eol, texts


def _apply_operations(texts, operations):
    """Apply every operation to a copy of the texts; the
    application IS the structural check — span fit and pairwise
    overlap are judged in the ORIGINAL coordinates (an earlier
    replacement mutates line numbers; validating a later span
    against the mutated file would misjudge both checks), and the
    application runs per file in DESCENDING span order so original
    coordinates stay valid. Returns (new_texts, reasons) — reasons
    empty means the application was clean."""
    reasons: list[str] = []
    per_file: dict[str, list] = {}
    # RR44-11 (RF-894's completion): the full per-file op set with
    # declared indices, for the created-chain fit check — the validator
    # must count prior deltas in the APPLY order (ascending, stable on
    # equal starts), not the declared order: an order-permuted chain
    # ((1,0)[a,b,c] + (3,3)[X] + (1,2)[q]) validated clean in declared
    # order while the applier's ascending replay shrank the file under
    # X's original-coordinate span and it landed as a clamp-append
    # (['q','c','X'] — probed).
    _all_by_file: dict[str, list] = {}
    for _i, _op in enumerate(operations):
        _all_by_file.setdefault(_op.file, []).append(
            (_i, _op.span, _op))
    # RR27-05: files a prior operation CREATED in this batch — a
    # multi-part new file (header at (1,0), body appended at (2,1))
    # read its SECOND operation as "not in the target tree" and a
    # perfectly valid plan died in simulation.
    created_files: set[str] = set()
    for i, op in enumerate(operations):
        # RR16-26: a NEW FILE is a pure insertion at line 1 of a file
        # absent from the target tree — the only shape that can create
        # one (any other span on an absent file stays structurally
        # invalid: an insertion past line 1 cannot fit 0 lines, and a
        # replacement has nothing to replace). Before this, every
        # new-file operation died as "not in the target tree" and the
        # oracle turned that creation into a MISMATCH.
        lo, hi = op.span
        _is_insertion = hi == lo - 1
        _is_new_file = op.file not in texts and _is_insertion and lo == 1
        if op.file not in texts and not _is_new_file \
                and op.file not in created_files:
            reasons.append(f"{op.obligation_id}: {op.file} is not "
                           f"in the target tree")
            continue
        # RR-F-43: the patch-map span convention — an EMPTY span
        # (end == start - 1) is a PURE INSERTION before line `start`
        # (patch_map.types.Span's documented form; the plan view copies
        # it verbatim). The application slice below (lines[lo-1:hi])
        # already implements it — only this guard rejected it, failing
        # every plan carrying a pure-insertion transport (the commonest
        # change class: added functions/imports). hi < lo - 1 stays
        # malformed; an insertion may land at end-of-file
        # (len+1, len) but never beyond.
        # RR27-05: a file CREATED earlier in this batch has as many
        # lines as its creation ops contributed — the old texts-only
        # count read 0 and the chained append then failed span fit.
        # RR28-23 probe: the generator originally read len(op.content)
        # — the CURRENT op (the enclosing loop variable), summed once
        # per qualifying prior entry — not the prior op_'s content;
        # insertion-only chains passed by arithmetic accident while
        # any replace/append after a multi-line creation died in
        # validation (probe: header(1,0)[h1,h2] + append(3,2) ->
        # "does not fit (1 lines)").
        _n_lines = len(texts.get(op.file, ()))
        if op.file in created_files:
            # RR43-12 (RF-894): ONE coordinate system — the validator
            # replays NET deltas (the applier REPLACES: a (a,b) op's
            # delta is len(content) - (b-a+1); only a pure insertion
            # (b == a-1) contributes len(content)). The old
            # insertion-only count let a mid-chain replace-past-EOF
            # validate ("reasons=[]") and then APPEND in the
            # application — a silently mis-shaped landing.
            # RR44-11: the prior set is the APPLY order (ascending,
            # stable on equal starts — the applier's created-chain
            # sort), computed from the FULL per-file set: the declared
            # order's `a <= lo` admitted a LATER-declared SMALLER-start
            # op's shrink only when it happened to sit earlier in the
            # list (the permuted sibling RR43-12 fixed).
            _n_lines += sum(
                len(op_.content) - (b - a + 1 if b >= a else 0)
                for j, (a, b), op_ in _all_by_file.get(op.file, [])
                if (a, j) < (lo, i))
        if (lo < 1 or hi > _n_lines
                or (lo > hi and not _is_insertion)
                or (_is_insertion and lo > _n_lines + 1)):
            reasons.append(f"{op.obligation_id}: span ({lo}, {hi}) "
                           f"does not fit {op.file} "
                           f"({_n_lines} lines)")
            continue
        spans = [sp for (sp, _) in per_file.get(op.file, ())]
        # RR-N-21: the canonical overlap rule (duplicate same-line
        # insertions collide; the naive test let them pass silently).
        from capybase.replay_plan import _overlaps as _rp_overlaps
        if any(_rp_overlaps(op.span, (a, b)) for a, b in spans):
            reasons.append(f"{op.obligation_id}: span ({lo}, {hi}) "
                           f"overlaps another operation in "
                           f"{op.file}")
            continue
        if _is_new_file:
            created_files.add(op.file)
        per_file.setdefault(op.file, []).append((op.span, op))
    work = {p: list(ls) for p, ls in texts.items()}
    for f, ops in per_file.items():
        # RR16-26: a new file's ops carry no texts entry — the empty
        # list IS the pre-insertion file.
        lines = work.setdefault(f, [])
        # RR28-23: a CREATED file's chained ops live in ACCUMULATED
        # coordinates — the space the RR27-05 validation law counts
        # prior ops' content in — so the descending original-coordinate
        # order is invalid for them: a ≥3-op chain's tail REVERSES (a
        # slice start past the growing list's end clamps to append).
        # Ascending, stable on equal starts (list order — the exact
        # order the validator accumulated in), replays the chain as
        # validated; ordinary files keep the descending law, where
        # original coordinates stay valid.
        if f in created_files:
            ordered = sorted(ops, key=lambda x: x[0][0])
        else:
            ordered = sorted(ops, key=lambda x: x[0], reverse=True)
        for (lo, hi), op in ordered:
            lines[lo - 1:hi] = list(op.content)
    return work, reasons
