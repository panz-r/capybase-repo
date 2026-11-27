"""Synthetic cases in the shapes tests pin, for the real cases that are no
longer in the corpus: a case registered as unable to pass on this machine
loses its file (2026-11-26). No line of these files comes from any
repository; only the shape is borrowed, and the shape is named in each
docstring."""

from __future__ import annotations


def ordinary_rename_merge() -> dict:
    """The shape of sqlite-history-0103, the specimen the similarity-proxy
    inspection (M12-5) and the scaffold floor (M12-5b) were calibrated on.

    One C-like file of about four thousand lines with eight small conflict
    regions a few hundred lines apart. In each region one side renames three
    calls and the other keeps the names and adds a flush after them; the
    resolution combines the two. Around every region the rename side makes
    six edits of its own that merge without a conflict, so they sit in the
    scaffold beside the hunks while the other side's whole file lacks them:
    that is why a legitimate side take preserves less than all of the
    relevant scaffold (0.88 of it here, 0.888 on the real case). Far from
    the regions each side inserts and deletes lines of its own, more
    insertions than deletions, as a side that adds handling does.

    Returns the keys a corpus case carries: ``base``, ``current``,
    ``replayed``, ``marker_original`` and ``expected_resolved``.
    """
    n, regions = 4000, 8
    at = [440 * (r + 1) for r in range(regions)]
    plain = [f"int v{i} = step_{i}(v{i - 1}) + {i};" for i in range(n)]
    ins_c = {a + 2 + k: f"clean_c_{a}_{k}();"
             for a in at for k in range(6)}
    gone_c = {700, 1500, 2400, 3300, 3950}
    ins_r = {100 + 6 * k: f"clean_r_{k}();" for k in range(40)}
    gone_r = {120, 1020, 1920, 2820, 3700}

    def region_of(i: int) -> "int | None":
        return next((k for k, a in enumerate(at) if a <= i <= a + 2), None)

    def side(rename: bool, flush: bool, ins: dict, gone: set) -> str:
        out = []
        for i in range(n):
            if i in gone:
                continue
            r = region_of(i)
            if r is None:
                out.append(plain[i])
            else:
                arg = ("a", "b", "c")[i - at[r]]
                out.append(f"sep_{r}({arg}_{r});" if rename
                           else f"call_old_{r}({arg}_{r});")
                if flush and i == at[r] + 2:
                    out.append(f"flush_{r}();")
            if i in ins:
                out.append(ins[i])
        return "\n".join(out) + "\n"

    def marker_text(resolved: bool) -> str:
        out = []
        i = 0
        while i < n:
            if i in gone_c or i in gone_r:
                i += 1
                continue
            r = next((k for k, a in enumerate(at) if i == a), None)
            if r is not None:
                cur = [f"sep_{r}({arg}_{r});" for arg in ("a", "b", "c")]
                rep = [f"call_old_{r}({arg}_{r});" for arg in ("a", "b", "c")]
                rep.append(f"flush_{r}();")
                if resolved:
                    out += cur + [f"flush_{r}();"]
                else:
                    out += ["<<<<<<<"] + cur + ["======="] + rep + [">>>>>>>"]
                for j in range(at[r], at[r] + 3):
                    if j in ins_c:
                        out.append(ins_c[j])
                    if j in ins_r:
                        out.append(ins_r[j])
                i = at[r] + 3
                continue
            out.append(plain[i])
            if i in ins_c:
                out.append(ins_c[i])
            if i in ins_r:
                out.append(ins_r[i])
            i += 1
        return "\n".join(out) + "\n"

    return {
        "base": side(False, False, {}, set()),
        "current": side(True, False, ins_c, gone_c),
        "replayed": side(False, True, ins_r, gone_r),
        "marker_original": marker_text(False),
        "expected_resolved": marker_text(True),
    }


def both_rewrite_merge() -> dict:
    """The shape of tokio-history-0046, the specimen the divergence-style
    study's fix premise (M12-4) was pinned on: a whole file where each side
    does work of its own and neither rewrites it.

    One Rust-like file of 286 lines. One side replaces a line and adds
    seven, for nine changed lines and a file of 293; the other deletes
    thirteen lines, for a file of 273. The churns sit near each other
    (ratio 0.3077, under the 0.90 asymmetry bar), so no side is the
    asymmetry side: a resolution that takes one side whole drops the
    other's real work.

    Returns ``base``, ``current`` and ``replayed``.
    """
    n = 286
    base = [f"let v{i} = step(v{i - 1}) + {i};" for i in range(n)]
    current = list(base)
    current[40] = "let v40 = step(v39) + 40 + margin();"
    current[200:200] = [f"let extra_{k} = fold(v{k});" for k in range(7)]
    replayed = base[:250] + base[263:]
    return {"base": "\n".join(base) + "\n",
            "current": "\n".join(current) + "\n",
            "replayed": "\n".join(replayed) + "\n"}
