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


def cross_boundary_addition() -> dict:
    """The shape of sea-orm-history-0007, the specimen the whole-side
    obligation derivation's cross-boundary test was pinned on.

    One Rust-like file with two conflict regions, plain markers (no base
    section) and eighteen untouched lines between them. One side's first
    region adds a call to a function inside an existing function's body;
    its second region adds that function's definition, beside another
    function the other side adds there. The definition and its call are
    additions of the same side, far apart, and the other side's whole file
    has neither.

    Returns ``marker`` (the conflicted file) and ``replayed`` (that other
    side's whole file, which the conflict spans).
    """
    head = [
        "use crate::common::setup::prepare_schema;",
        "",
        "pub async fn create_tables(db: &DbConn) -> Result<(), DbErr> {",
        "    prepare_schema(db).await?;",
    ]
    block_1 = [
        "<<<<<<< A",
        "    make_enum_table(db).await?;",
        "    make_log_table(db).await?;",
        "=======",
        "    make_log_table(db).await?;",
        "    make_byte_key_table(db).await?;",
        ">>>>>>> B",
    ]
    middle = [
        "    Ok(())",
        "}",
        "",
    ]
    for k in range(3):  # untouched functions between the two regions
        middle += [
            f"pub async fn list_table_{k}(db: &DbConn) -> Result<Vec<Row>, DbErr> {{",
            f"    let name = Alias::new(\"item_{k}\");",
            "    let stmt = Query::select().column(name).to_owned();",
            "    db.fetch_rows(stmt).await",
            "}",
            "",
        ]
    block_2 = [
        "<<<<<<< A",
        "pub async fn make_enum_table(db: &DbConn) -> Result<ExecResult, DbErr> {",
        "    let backend = db.get_database_backend();",
        "    let stmts = match backend {",
        "        DbBackend::MySql | DbBackend::Sqlite => vec![],",
        "        DbBackend::Postgres => vec![Type::create().as_enum(Alias::new(\"kind\"))",
        "            .values(vec![Alias::new(\"plain\"), Alias::new(\"spare\")])",
        "            .take()],",
        "    };",
        "    create_enum(db, &stmts).await",
        "}",
        "",
        "pub async fn make_byte_key_table(db: &DbConn) -> Result<ExecResult, DbErr> {",
        "    let stmt = Table::create().table(byte_key::Entity)",
        "        .col(ColumnDef::new(byte_key::Column::Id).binary().not_null())",
        "        .take();",
        "    db.execute(&stmt).await",
        "}",
        "=======",
        "pub async fn make_byte_key_table(db: &DbConn) -> Result<ExecResult, DbErr> {",
        "    let mut id = ColumnDef::new(byte_key::Column::Id);",
        "    id.binary().not_null().primary_key();",
        "    let stmt = Table::create().table(byte_key::Entity).col(&mut id)",
        "        .take();",
        "    db.execute(&stmt).await",
        "}",
        ">>>>>>> B",
    ]

    def side(keep: str) -> list[str]:
        """The file as one side has it: its own section of every block."""
        out, section = [], None
        for line in head + block_1 + middle + block_2:
            if line.startswith("<<<<<<<"):
                section = "A"
            elif line == "=======":
                section = "B"
            elif line.startswith(">>>>>>>"):
                section = None
            elif section in (None, keep):
                out.append(line)
        return out

    return {"marker": "\n".join(head + block_1 + middle + block_2) + "\n",
            "current": "\n".join(side("A")) + "\n",
            "replayed": "\n".join(side("B")) + "\n"}


def mutual_rewrite_block() -> dict:
    """The shape of polars-history-0015, the specimen the decision seats'
    measured band was pinned on: a function of sixteen lines that each side
    rewrote, one side keeping two of its lines and the other one.

    One Rust-like file with one conflict region around a function's body.
    The first side keeps the height lookup and the vector's allocation and
    writes the rest anew; the second keeps the height lookup alone. The
    retentions are 0.125 and 0.0625, both under the band's bar.

    Returns ``base`` (the file without the region) and ``marker`` (the
    file with it).
    """
    sig = "fn df_rows_to_hashes(df: &DataFrame) -> Series {"
    body = [
        "    let width = df.width();",
        "    let height = df.height();",
        "    let names = df.get_column_names();",
        "    let seed = hash_one(names);",
        "    let rows = df.iter_rows();",
        "    let salts = df.column(\"salt\").unwrap();",
        "    let salted = rows.zip(salts.iter());",
        "    let mixed = salted.map(|(row, salt)| mix(seed, row, salt));",
        "    let folded = mixed.fold(0u64, |acc, value| acc.wrapping_add(value));",
        "    let mut hashes: Vec<u64> = Vec::with_capacity(height);",
        "    hashes.extend(folded);",
        "    let series = Series::from_vec(\"hash\", hashes);",
        "    let sorted = series.sort(false);",
        "    sorted",
    ]
    tail = "}"
    current = [
        "    let height = df.height();",
        "    let groups = df.groupby_stable([\"key\"]).unwrap();",
        "    let keys = groups.keys();",
        "    let hashed = keys.hash_rows(Some(HashFn::Fx));",
        "    let mut hashes: Vec<u64> = Vec::with_capacity(height);",
        "    hashes.extend(hashed);",
        "    let named = groups.into_series().with_name(\"group\");",
        "    named.rechunk()",
    ]
    replayed = [
        "    let height = df.height();",
        "    let keys = df.clone().into_frame();",
        "    let hashed = keys.hash_rows(Some(HashFn::Fx));",
        "    let flat = hashed.rechunk();",
        "    let u64s = flat.u64().unwrap();",
        "    let out = Series::from_vec(\"hash\", u64s.values_iter().collect());",
        "    out.with_name(\"row_hash\")",
    ]
    head = ["use polars::prelude::*;", "", sig]
    return {"base": "\n".join(head + body + [tail, ""]),
            "marker": "\n".join(
                head + ["<<<<<<< A", *current, "=======", *replayed,
                        ">>>>>>> B", tail, ""])}


def tall_module_one_hunk() -> dict:
    """The shape of redis-history-0003, the specimen the windowed-scaffold
    law's bulk-invariance test was pinned on: a module of thousands of lines
    whose single conflict sits near the top, and a resolution that keeps
    every other line, so that a distant change moves the whole-file number
    and leaves the windowed one alone.

    One C-like file of 10014 lines. The hunk is the lookup of an entry by
    its key, one line of which each side writes differently; the resolution
    takes the first side whole.

    Returns ``marker_original`` and ``expected_resolved``.
    """
    def entry(i: int) -> list:
        n = f"{i:04d}"
        return [f"/* entry {n} */",
                f"static int entry_{n}(context *c)",
                "{",
                f"    return (c->flags ^ {i % 97}) & 255;",
                "}"]

    marker = ["/* a registry of small handlers */",
              '#include "handlers.h"', ""]
    resolved = list(marker)
    marker += ["<<<<<<< current",
               "static int lookup_entry(context *c, int key)",
               "{",
               "    return c->table[key & 63];",
               "}",
               "=======",
               "static int lookup_entry(context *c, int key)",
               "{",
               "    return c->table[key % 61];",
               "}",
               ">>>>>>> topic"]
    resolved += ["static int lookup_entry(context *c, int key)",
                 "{",
                 "    return c->table[key & 63];",
                 "}"]
    for i in range(2000):
        marker += entry(i)
        resolved += entry(i)
    return {"marker_original": "\n".join(marker) + "\n",
            "expected_resolved": "\n".join(resolved) + "\n"}
