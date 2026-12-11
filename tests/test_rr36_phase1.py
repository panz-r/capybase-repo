"""REVIEW-REPORT-24 (Round 36) Phase 1 — the corruption class."""

from __future__ import annotations

from capybase.patch_map.parser import parse_patch
from capybase.patch_map.types import ChangeOp, Span

_SQL = """diff --git a/q.sql b/q.sql
index 111..222 100644
--- a/q.sql
+++ b/q.sql
@@ -1,6 +1,5 @@
 select 1;
--- sanity check
 select 2;
 select 3;
-select 4;
+select 40;
 select 5;
"""


def test_rr36_01_hunk_body_never_parses_as_a_file_header():
    """A deleted `-- sanity check` (a SQL/Lua comment) is the body line
    `--- sanity check`, which the position-blind header arm read as the
    old-path header: old_path became 'sanity check', the line vanished,
    and src_line stayed one behind — the later REPLACE anchored at line 4
    instead of 5 (live-probed pre-fix). The symmetric added `++ note`
    corrupted new_path. Header arms now run only before the first @@."""
    g = parse_patch(_SQL)[0]
    assert (g.old_path, g.new_path) == ("q.sql", "q.sql")
    dels = [c for c in g.changes if c.op is ChangeOp.DELETE]
    assert [c.deleted_lines for c in dels] == [("-- sanity check",)]
    assert dels[0].source_span == Span(2, 2)
    rep = [c for c in g.changes if c.op is ChangeOp.REPLACE][0]
    assert rep.source_span == Span(5, 5) and rep.target_span == Span(4, 4)
    add = _SQL.replace("--- sanity check", "-keep").replace(
        " select 1;", " select 1;\n+++ added note", 1).replace(
        "@@ -1,6 +1,5 @@", "@@ -1,6 +1,6 @@")
    g2 = parse_patch(add)[0]
    assert g2.new_path == "q.sql"
    ins = [c for c in g2.changes if "++ added note" in c.inserted_lines]
    assert ins and ins[0].target_span.start == 2


def test_rr36_01_headers_before_the_first_hunk_still_parse():
    """Control: real headers (paths, creation, mode lines) keep working,
    including a second file after a first file's hunks."""
    plain = _SQL.replace("--- sanity check", "-dropped")
    two = (plain + "diff --git a/n.txt b/n.txt\nnew file mode 100644\n"
           "index 000..333\n--- /dev/null\n+++ b/n.txt\n@@ -0,0 +1 @@\n+hi\n")
    g1, g2 = parse_patch(two)
    assert g1.old_path == "q.sql"
    assert (g2.old_path, g2.new_path, g2.created) == (None, "n.txt", True)
    assert g2.changes[0].inserted_lines == ("hi",)


def test_rr36_04_transport_preserves_page_separators(tmp_path):
    """The plan grid and materialize both split on splitlines' EXTENDED
    axis and rejoined on "\\n": a form feed in the target was DESTROYED
    (became "\\n") while the preimage gate — sharing the same axis —
    passed (live-probed through the real plan + materialize: TRANSPORTABLE,
    'license\\npage two'). Now the \\r\\n|\\n axis only, end to end."""
    from tests.conftest import git
    from tests.test_patch_map_transport import _Flow, _build
    from capybase.patch_map.transport import TransportVerdict, materialize

    repo = _build(tmp_path, "ff", "header\nvalue = 0\nfooter\n",
                  "header\nvalue = 111\nfooter\n",
                  "license\x0cpage two\nheader\nvalue = 0\nfooter\ntrailer\n")
    flow = _Flow(repo)
    tree = git(repo, "rev-parse", "main^{tree}").stdout.strip()
    plan, ttexts, _ = flow.plan_against(tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE
    out = materialize(plan, ttexts,
                      {"f.py": flow.g.read_blob(tree, "f.py") or b""})
    assert out["f.py"] == ("license\x0cpage two\nheader\nvalue = 111\n"
                           "footer\ntrailer\n")


def test_rr36_04_partial_arm_preserves_page_separators(tmp_path):
    """The partial-transport arm's construction and its accounting gate
    shared the disease (construct split/rejoined on the extended axis;
    verify_accounting re-split the same way — the destruction certified
    itself). The mixed shape with a U+2028 in an untouched line."""
    from tests.conftest import git
    from tests.test_patch_map_partial import _plan_of
    from capybase.patch_map.partial import construct_partial

    repo = tmp_path / "c"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("h1\u2028h1b\nx = 1\nmid\ny = 2\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("h1\u2028h1b\nX = 10\nmid\nY = 20\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("h1\u2028h1b\nx = 1\nmid\ny = 99\ntail\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main")
    tree = git(repo, "rev-parse", "main").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    out = construct_partial(plan, tt, {("f.py", res_id): ("y = 42",)})
    assert out is not None
    assert out["f.py"] == "h1\u2028h1b\nX = 10\nmid\ny = 42\ntail\n"


def test_rr36_04_patch_text_splits_on_the_same_axis():
    """The parser fed the chain its first grid: a content line carrying
    a form feed split into two diff lines (the second read as CONTEXT
    when it began with a space — silent span drift)."""
    patch = ("diff --git a/f.c b/f.c\n--- a/f.c\n+++ b/f.c\n"
             "@@ -1,2 +1,2 @@\n-a\x0c b\n+a\x0c c\n keep\n")
    g = parse_patch(patch)[0]
    assert [(c.deleted_lines, c.inserted_lines) for c in g.changes] == [
        (("a\x0c b",), ("a\x0c c",))]


def test_rr36_07_the_join_keys_path_and_change_id():
    """RF-726's law at the join: two triples in DIFFERENT files carrying
    the same change_id both map to their own file's unit. Pre-fix the
    flat inversion kept the last writer — the other file's unit read
    'unmatched', and only the caller's completeness check (stating a
    different law) stood between that and a cross-file splice.
    CALIBRATION (probed): production change_ids are path-qualified
    (`{source_path}:{op}:{seq}` at all three classifier sites, and
    diff-tree emits each path once), so the report's 'per-file c0'
    collision is unreachable today — this is the re-key as hardening,
    the join no longer relying on the id format for its correctness."""
    from types import SimpleNamespace as NS

    from capybase.patch_map.partial import match_residual_units

    def unit(uid, path, cur, rep):
        return NS(unit_id=uid, path=path, unit_kind="text_marker_block",
                  current=NS(text=cur), replayed=NS(text=rep))

    ev = [{"path": "a.py", "change_id": "x:replace:0",
           "current": ["y = 1"], "replayed": ["y = 2"]},
          {"path": "b.py", "change_id": "x:replace:0",
           "current": ["z = 1"], "replayed": ["z = 2"]}]
    m = match_residual_units(ev, [unit("ua", "a.py", "y = 1\n", "y = 2\n"),
                                  unit("ub", "b.py", "z = 1\n", "z = 2\n")])
    assert m == {("a.py", "x:replace:0"): "ua",
                 ("b.py", "x:replace:0"): "ub"}


def test_rr36_07_construction_reads_each_files_own_resolution(tmp_path):
    """The splice leg: construct_partial looks a residual up by its
    file AND id, so a resolution keyed to another file can never land
    in this file's span (pre-fix: the bare id served whichever file's
    resolution the dict held)."""
    from tests.test_patch_map_partial import _mixed_repo, _plan_of

    from capybase.patch_map.partial import construct_partial

    repo, head, tree = _mixed_repo(tmp_path / "m")
    plan, _mpp, tt = _plan_of(repo, head, tree)
    res_id = next(ch.change_id for fp in plan.files for ch in fp.changes
                  if ch.eligibility.kind.value == "blocked")
    assert construct_partial(
        plan, tt, {("other.py", res_id): ("y = 42",)}) is None
    out = construct_partial(plan, tt, {("f.py", res_id): ("y = 42",)})
    assert out["f.py"] == "h1\nX = 10\nmid\ny = 42\ntail\n"


def test_rr36_09_alias_labels_parse_like_their_canonical_names():
    """RR26-09's law at the parser: the catalog ships aliases INSIDE the
    family map and language_for_family_member returned them verbatim, so
    every raw gate failed for the alias spelling (live-probed pre-fix):
    a "py"-labeled method was truncated at a top-level comment (comments
    became scope boundaries), and a "golang"-labeled interface lost its
    name and both methods. ONE canonicalization at parse_file."""
    from capybase.adapters import abstract_parser as ap

    py = ("class A:\n    def m(self):\n        x = 1\n# a top-level comment\n"
          "        y = 2\n        return y\n\ndef tail():\n    return 0\n")
    spans = {u.name: u.span for u in ap.all_units_flat(
        ap.parse_file(py, language="py"))}
    assert spans["m"] == (1, 5)
    go = ("package p\n\ntype Shape interface {\n\tArea() float64\n"
          "\tPerimeter() float64\n}\n\nfunc main() {\n}\n")
    got = [(u.kind, u.name) for u in ap.all_units_flat(
        ap.parse_file(go, language="golang"))]
    want = [(u.kind, u.name) for u in ap.all_units_flat(
        ap.parse_file(go, language="go"))]
    assert got == want and ("method", "Area") in got


def test_rr36_09_sibling_entries_canonicalize_too():
    """The family grep's other entry seats: the canonical lexer's walker
    (an "rs"-labeled nested block comment ended at the FIRST `*/`) and
    the LSP runner selection ("py" got no runner)."""
    from capybase.adapters import string_lexer as sl
    from capybase.adapters.lsp import runner_for

    text = "fn a() {}\n/* outer /* inner */ still */\nfn b() {}\n"
    assert sl.enumerate_comment_spans(text, "rs") == \
        sl.enumerate_comment_spans(text, "rust")
    assert type(runner_for("py")).__name__ == "PyrightRunner"


def test_rf727_language_gates_compare_canonical_spellings():
    """RF-727's family gate: a raw `language == "<name>"` gate inside
    adapters/ must sit behind an entry canonicalization (named below) or
    use an alias-aware tuple. New raw gates extend this table
    consciously."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "src" / "capybase"
    gate = re.compile(r'\b(?:language|lang)\s*(?:==|!=)\s*"[a-z+#]+"')
    canonical_entries = {
        "adapters/abstract_parser.py": "def parse_file(",
        "adapters/string_lexer.py": "def _walk_string_comment_states(",
        "adapters/lsp.py": "def runner_for(",
    }
    for path in sorted((root / "adapters").glob("*.py")):
        rel = f"adapters/{path.name}"
        src = path.read_text()
        code = "\n".join(l for l in re.sub(r'"""[\s\S]*?"""', "",
                                            src).splitlines()
                         if not l.lstrip().startswith("#"))
        if not gate.search(code):
            continue
        assert rel in canonical_entries, (
            f"{rel}: raw language equality without an entry "
            "canonicalization — compare canonical_language(...) or add "
            "the module's canonicalizing entry to this table")
        body = src.split(canonical_entries[rel], 1)[1][:2500]
        assert "canonical_language(" in body, rel
    eng = (root / "resolution_engine.py").read_text()
    # the skeleton seat: the family gate (is_c_family) and the compile
    # seat's C++ question (_speaks_cpp, is_cpp) compare canonical
    # spellings; the raw `== "c"` the seat used to spell is gone
    assert 'canonical_language(unit.language) == "c"' not in eng
    assert "is_c_family(unit.language)" in eng
    assert "_speaks_cpp(unit.language," in eng


_DECO = [
    ("python", "@decorator\ndef {n}(a):\n    total = a * 2 + compute(a)\n"
               "    return total\n"),
    ("python", "@dataclass\nclass {n}:\n    x: int = 0\n    y: int = 1\n"),
    ("python", '@app.route(\n    "/x",\n    methods=["GET"],\n)\n'
               "def {n}():\n    return render(page)\n"),
    ("rust", "#[inline]\nfn {n}(a: i32) -> i32 {{\n    let t = a * 2;\n"
             "    t + 1\n}}\n"),
    ("rust", "#[derive(Debug, Clone)]\nstruct {n} {{\n    a: i32,\n"
             "    b: String,\n}}\n"),
    ("typescript", "@Input()\n{n}(v: number): number {{\n"
                   "    const t = v * 2;\n    return t;\n}}\n"),
    ("java", "@Override\npublic int {n}(int a) {{\n    int t = a * 2;\n"
             "    return t;\n}}\n"),
    ("kotlin", "@JvmStatic\nfun {n}(a: Int): Int {{\n    val t = a * 2\n"
               "    return t\n}}\n"),
    ("csharp", "[Obsolete]\npublic int {n}(int a) {{\n    var t = a * 2;\n"
               "    return t;\n}}\n"),
]


def test_rr36_10_decorated_renames_fingerprint_equal_in_nine_languages():
    """The canonical split took lines[0] as the header, but decorated /
    attributed bodies START at the decorator: `def foo` landed in the
    'body' and every decorated rename fingerprinted differently (all nine
    rows False pre-fix, every undecorated control True). A decorator
    EDIT stays a body change (decorators ride the body, not the header)."""
    from capybase.adapters.abstract_parser import (
        detect_renames_2way, unit_body_fingerprint)

    for lang, tpl in _DECO:
        a, b = tpl.format(n="foo"), tpl.format(n="bar")
        assert unit_body_fingerprint(a, lang=lang) == \
            unit_body_fingerprint(b, lang=lang), (lang, tpl[:20])
    fp = unit_body_fingerprint
    assert fp("@a\ndef f(x):\n    return x\n") != \
        fp("@b\ndef f(x):\n    return x\n")


def _svc(deco: bool) -> str:
    d = "    @property\n" if deco else ""
    return ("class C:\n"
            f"{d}    def total(self):\n        return self.a * 2\n\n"
            "    def other(self):\n        return 5\n")


def test_rr36_10_decorated_rename_never_resurrects_or_strands_the_edit():
    """Through the public resolve_structurally, the decorated twin of a
    correctly-handled rename (probed pre-fix): rename + a sibling edit
    shipped BOTH `def total` (resurrected) and `def grand_total`;
    rename-vs-edit read the touched sets as disjoint and shipped the
    replayed edit on the DEAD `total`. Both now resolve like the
    undecorated controls."""
    from tests.test_entity_resolution import _unit

    from capybase.structural_resolver import resolve_structurally

    for deco in (False, True):
        b = _svc(deco)
        cur = (b.replace("def total(self)", "def grand_total(self)")
               + "\n    def c_new(self):\n        return 1\n")
        rep = (b.replace("return 5", "return 6")
               + "\n    def r_new(self):\n        return 2\n")
        r = resolve_structurally(_unit(b, cur, rep))
        assert r.rule == "entity_disjoint", (deco, r.rule)
        assert "def total" not in r.text and "def grand_total" in r.text
        cur2 = (b.replace("def total(self)", "def grand_total(self)")
                + "\n    def c_new(self):\n        return 1\n")
        rep2 = (b.replace("self.a * 2", "self.a * 3")
                + "\n    def r_new(self):\n        return 2\n")
        r2 = resolve_structurally(_unit(b, cur2, rep2))
        assert r2.rule == "refactoring_aware_merge", (deco, r2.rule)
        tail = r2.text.split("def grand_total(self):", 1)[1][:60]
        assert "self.a * 3" in tail and "def total" not in r2.text
        if deco:
            assert "@property\n    def grand_total" in r2.text


def test_rr36_10_both_rename_cores_pair_decorated_renames():
    """The consistency pin compared the cores to EACH OTHER (both shared
    the one split, so both were blind together): each core must PAIR a
    decorated rename the way it pairs the undecorated control — the 2-way
    core maps the rename, the 3-way core aligns a single `renamed` entity
    (pre-fix: deleted_left foo + added_left bar)."""
    from capybase.adapters import abstract_parser as ap
    from capybase.adapters.structural_diff import compute_structural_diff_3way

    for deco in ("", "    @property\n"):
        base = (f"class C:\n{deco}    def foo(self):\n"
                "        return self.a * 2 + self.b\n")
        left = base.replace("def foo", "def bar")
        d = compute_structural_diff_3way(
            base, left, base.replace("self.b", "self.c"), "python")
        methods = [(a.change_kind, a.name) for a in d.aligned
                   if a.kind == "method"]
        assert methods == [("renamed", "bar")], (deco, methods)
        b_units = ap.all_units_flat(ap.parse_file(base, language="python"))
        l_units = ap.all_units_flat(ap.parse_file(left, language="python"))
        renames, removed = ap.detect_renames_2way(
            [u for u in b_units if u.kind == "method"],
            [u for u in l_units if u.kind == "method"], lang="python")
        assert list(renames.values()) == [("method", "foo")], (deco, renames)


def _svc2(deco: bool) -> str:
    d = "    @property\n" if deco else ""
    return ("class C:\n"
            f"{d}    def name(self):\n        return 'n'\n\n"
            f"{d}    def legacy(self):\n        return 0\n\n"
            "    def keep(self):\n        return 1\n")


def test_rr36_12_decorated_agreed_deletion_stays_deleted():
    """Leg (a): the RR31-04 corroboration keyed the FIRST line — for a
    decorated deletion that is `@property`, still present wherever ANY
    other property lives, so the agreed deletion read uncorroborated and
    `legacy` RESURRECTED (probed pre-fix) while the census still claimed
    it dropped. Keyed on the declaration line now."""
    from tests.test_entity_resolution import _unit

    from capybase.structural_resolver import resolve_structurally

    for deco in (False, True):
        b = _svc2(deco)
        gone = ("    @property\n" if deco else "") + \
            "    def legacy(self):\n        return 0\n\n"
        cur = b.replace(gone, "") + "\n    def c_new(self):\n        return 7\n"
        rep = b.replace(gone, "") + "\n    def r_new(self):\n        return 8\n"
        dec: list = []
        r = resolve_structurally(_unit(b, cur, rep), declines=dec)
        assert r.rule == "entity_disjoint" and "def legacy" not in r.text
        assert dec == [("both_sides_deleted",
                        {"identity": ["method", "legacy"],
                         "rule": "entity_disjoint"})]


_MIRROR_BASE = ("class C:\n    def total(self):\n        return self.a * 2\n\n"
                "    def audit(self):\n        return 3\n")


def test_rr36_12_mirror_corroborates_and_census_is_success_only(monkeypatch):
    """Legs (b)+(c), RR31-04's own probe technique: a per-side
    enumeration quirk drops the LIVE `audit` from both side maps.
    Pre-fix the refactoring_aware_merge mirror (never given RR31-04's
    corroboration) shipped the merge WITHOUT `audit` — still present in
    both raw texts — and the census journaled a deletion under
    'entity_disjoint', which had DECLINED. Now: one helper (audit kept),
    and the census names only what the returning strategy performed."""
    from tests.test_entity_resolution import _unit

    from capybase.adapters import structural
    from capybase.structural_resolver import resolve_structurally

    cur = (_MIRROR_BASE.replace("def total(self)", "def grand_total(self)")
           + "\n    def c_new(self):\n        return 1\n")
    rep = (_MIRROR_BASE.replace("self.a * 2", "self.a * 3")
           + "\n    def r_new(self):\n        return 2\n")
    real = structural.enumerate_entities

    def quirk(text, lang, **kw):
        ents = real(text, lang, **kw)
        if ents is not None and ("c_new" in text or "r_new" in text):
            return [e for e in ents if "audit" not in e.identity] or ents
        return ents

    monkeypatch.setattr(structural, "enumerate_entities", quirk)
    dec: list = []
    r = resolve_structurally(_unit(_MIRROR_BASE, cur, rep), declines=dec)
    assert r.rule == "refactoring_aware_merge"
    assert "def audit" in r.text
    assert dec == []


# ---------------------------------------------------------------------------
# Phase 2 — the intake walls' last seats (RF-723)
# ---------------------------------------------------------------------------

def test_rr36_02_verifier_confidence_is_finite_walled(verifier_critic_enabled):
    """A "nan" string (past any strict decoder upstream) or a bare NaN
    token read NaN at the verifier's intake; risk's `NaN >= threshold` is
    False, so a budget-exhausted critic flag fell to ACCEPT instead of
    escalating (live-probed pre-fix: verifier_confidence nan for both).
    The string-encoded "0.92" still parses (RR14-13's rule untouched)."""
    from tests.test_critic_guardrail import _candidate, _unit, _verify

    from capybase.adapters.llm_openai import LLMResponse

    class _C:
        def __init__(self, t):
            self.t = t

        def complete(self, messages, **_kw):
            return LLMResponse(text=self.t)

    u = _unit(base="def f():\n    return 1\n",
              current="def f():\n    return 2\n",
              replayed="def f():\n    return 1\n\ndef g():\n    return 9\n")
    c = _candidate("def f():\n    return 2\n")
    got = {}
    for conf in ('"nan"', "NaN", '"inf"', '"0.92"'):
        r = _verify(_C('{"preserves_current": true, "preserves_replayed": '
                       'false, "reason": "drops g", "confidence": %s}'
                       % conf), u, c)
        got[conf] = r.features.get("verifier_confidence")
    assert got == {'"nan"': 0.0, "NaN": 0.0, '"inf"': 0.0, '"0.92"': 0.92}


def test_rr36_03_engine_self_report_is_finite_walled():
    """The repo's other model-JSON float(.get()) seat: NaN/inf rode into
    consensus's rank key (NaN tuple comparisons degrade the documented
    highest-confidence order to input order). Probed pre-fix: nan / inf."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.config import Config
    from capybase.conflict_model import ConflictSide, ConflictUnit
    from capybase.resolution_engine import ResolutionEngine

    cfg = Config()
    cfg.model.model = "fake"
    eng = ResolutionEngine(cfg.model, client=None)
    u = ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x = 2\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x = 3\n"),
        original_worktree_text="<<<<<<< A\nx = 2\n=======\nx = 3\n>>>>>>> B\n",
        marker_span=(0, 4))
    out = [eng._candidate_from_response(u, "v1", LLMResponse(
        text='{"resolved_text": "x = 4", "self_reported_confidence": %s}' % v)
        ).self_reported_confidence for v in ('"nan"', '"inf"', "0.8")]
    assert out == [0.0, 0.0, 0.8]


def test_rr36_02_sweep_adjudication_intakes_are_finite_walled():
    """The family sweep's finds beyond the report's two seats (its module
    filter skipped any module with an isfinite elsewhere): the
    orchestrator's ONE adjudication-confidence reader _safe_conf — a "nan"
    passed every `conf < 0.70` decline gate (NaN compares False) and the
    adjudication ACTED as confident — and the comment plan's _as_float."""
    from capybase.comment_reconciler import _as_float
    from capybase.orchestrator import _safe_conf

    for f in (_safe_conf, _as_float):
        assert [f(v) for v in ("nan", "inf", True, "", "0.85")] == \
            [0.0, 0.0, 0.0, 0.0, 0.85], f.__name__


def test_rf723_bare_float_get_intakes_are_classified():
    """RF-723's grep gate (the R33FU family form): a bare float(<x>.get(...))
    is either walled at production upstream or a FIRST-PARTY record whose
    values are finite by construction — every surviving seat is named here
    with its reason; a new model-JSON intake must ride
    numeric.finite_float (or a named finite wall), never a bare float()."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "src" / "capybase"
    pat = re.compile(r"\bfloat\(\s*[\w.\[\]\"']+\.get\(")
    classified = {
        # first-party records: the module's own to_dict/journal outputs
        # (embeddings_calibration's five SpaceStats seats LEFT this
        # table in RR38-11 — they route through finite_float now, the
        # RR35-19 loader-as-wall doctrine; the census still catches
        # any NEW bare seat)
        "composition_guard.py": 2,        # full_file_context churn counts
        "risk.py": 1,                     # the verifier's own (walled) feature
        "orchestrator.py": 1,             # policy_v1's learned snapshot
        # the family law's satisfied form: walled right below the read
        # (f1_adjudication's seat LEFT this table when its parser stopped
        # reading a boolean confidence through float())
        "materialization.py": 1,          # env wall, RR33-30 clamp form
    }
    found = {}
    for path in sorted(root.rglob("*.py")):
        if path.name == "numeric.py":
            continue
        code = "\n".join(l for l in path.read_text().splitlines()
                         if not l.lstrip().startswith("#"))
        n = len(pat.findall(code))
        if n:
            found[path.name] = n
    assert found == classified, found


def test_rr36_02_sweep_git_wall_env_is_clamped(monkeypatch):
    """The gate's own find: CAPYBASE_GIT_WALL read a bare float() — "nan"
    and "inf" crashed EVERY git call (ValueError / OverflowError from the
    run timeout; live-probed), and "0" silently removed the wall. RR33-30's
    clamp form; an EXPLICIT timeout_seconds=0 stays the escape hatch."""
    from capybase.git_backend import GitBackend

    for v in ("nan", "inf", "0", "-5", "junk"):
        monkeypatch.setenv("CAPYBASE_GIT_WALL", v)
        assert GitBackend(".", check_git=False).timeout_seconds == 300.0, v
    monkeypatch.setenv("CAPYBASE_GIT_WALL", "42")
    assert GitBackend(".", check_git=False).timeout_seconds == 42.0
    assert GitBackend(".", check_git=False,
                      timeout_seconds=0).timeout_seconds == 0


def test_rr36_06_escaped_triple_quote_never_closes_the_docstring():
    """The Family-B scanner found its closer with a bare raw.find: a
    docstring documenting `\\\"\"\"` false-closed at the escape, its body
    scanned as CODE (a phantom `fake` unit), and the REAL closer opened a
    phantom string that swallowed the rest of the file (live-probed
    pre-fix: [first(0,14), fake(3,3)] — second and third gone). The
    escape-aware closer counts the backslash run: odd = escaped."""
    from capybase.adapters import abstract_parser as ap

    src = ('def first():\n    """Docs mention \\""" escaped quotes.\n\n'
           '    def fake(): not code\n    """\n    return 1\n\n\n'
           'def second():\n    return 2\n\n\ndef third():\n    return 3\n')
    units = {u.name: u.span for u in ap.all_units_flat(
        ap.parse_file(src, language="python"))}
    assert units == {"first": (0, 5), "second": (8, 9), "third": (12, 13)}
    # an EVEN run is an escaped backslash: the closer is real
    even = ('def first():\n    """ends at \\\\""" here\n    return 1\n\n\n'
            'def second():\n    return 2\n')
    assert [u.name for u in ap.all_units_flat(
        ap.parse_file(even, language="python"))] == ["first", "second"]


# ---------------------------------------------------------------------------
# Phase 3 — ranking, the signal spine, and the hygiene seats
# ---------------------------------------------------------------------------

def test_rr36_05_imbalance_ratio_is_finite_for_an_empty_side():
    """The comment promised a finite sentinel the code never performed —
    raw inf rode the calibration flywheel's input vector (live today
    only by comparison luck at the two threshold consumers)."""
    import math

    from capybase.conflict_extractor import IMBALANCE_EMPTY_SIDE
    from tests.test_conflict_features import _unit
    from capybase.conflict_extractor import conflict_features

    r = conflict_features(_unit("x", "a\n", ""))["imbalance_ratio"]
    assert math.isfinite(r) and r == IMBALANCE_EMPTY_SIDE
    assert r > 3.0 and not r <= 2.0      # both consumers keep inf's verdict


def test_rr36_08_stats_fold_survives_torn_nested_fields(tmp_path):
    """The RR23-24 tolerant-reader guard type-checked only the event and
    payload: every nested shape below crashed the WHOLE sweep (all eight
    live-probed pre-fix — AttributeError/TypeError out of
    aggregate_session). A truthy wrong-type container is a torn event
    (one error, skipped — never inflating series_commits); label fields
    coerce (the file's own str() form); the next good line still counts."""
    import json

    from capybase.patch_map import stats as S

    torn = [
        ({"event_type": "patch_map", "payload": {"counts": "abc"}}, 1),
        ({"event_type": "patch_map", "payload": {"counts": [{"a": 1}]}}, 1),
        ({"event_type": "patch_map_conflict",
          "payload": {"commit": "c", "counts": {}, "eligibility_counts": [1]}}, 1),
        ({"event_type": "patch_map_partial",
          "payload": {"commit": "p", "obligations": {"k": 1}}}, 1),
        ({"event_type": "patch_map_partial_declined", "payload": {"reason": 42}}, 0),
        ({"event_type": "patch_map_transport_skipped",
          "payload": {"reason": ["x"]}}, 0),
        ({"event_type": "patch_map_partial",
          "payload": {"commit": "q", "applies": "3", "residuals": 1}}, 0),
        ({"event_type": "patch_map_conflict",
          "payload": {"commit": "d", "counts": {"exact": "x"}}}, 0),
    ]
    good = {"event_type": "patch_map", "payload": {"counts": {"exact": 1}}}
    for i, (ev, errors) in enumerate(torn):
        d = tmp_path / f"s{i}"
        d.mkdir()
        (d / "journal.jsonl").write_text(
            json.dumps(ev) + "\n" + json.dumps(good) + "\n")
        st = S.ShadowStats()
        S.aggregate_session(d, st)
        assert st.errors == errors, (ev, st.errors)
        assert st.series_kinds == {"exact": 1}, ev


def test_rr36_11_top_level_operator_overloads_reach_the_skeleton():
    """RR21-42 fixed the member classifier and quoted the broken call;
    the top-level classifier kept `_is_operator_name(buf_tokens, j - 1)`
    (j-1 is the SYMBOL) — every free/out-of-line overload vanished and a
    phantom global named `operator` took its place (probed pre-fix:
    functions [Vec::operator==, helper], globals [operator x3]). One
    shared helper now serves both classifiers."""
    from pathlib import Path

    from capybase.adapters.cpp_skeleton import extract_skeleton

    src = ("class Vec {\npublic:\n"
           "    bool operator==(const Vec& o) const { return x == o.x; }\n"
           "    int x;\n};\n"
           "Vec operator+(const Vec& a, const Vec& b) { return a; }\n"
           "std::ostream& operator<<(std::ostream& os, const Vec& v) "
           "{ return os; }\n"
           "bool Foo::operator<(const Foo& o) const { return true; }\n"
           "int helper(int q) { return q; }\n")
    sk = extract_skeleton(src)
    names = [f.split("(")[0] for f in sk.functions]
    assert names == ["Vec::operator==", "operator+", "operator<<",
                     "operator<", "helper"], sk.functions
    assert "operator" not in sk.globals
    code = (Path(__file__).resolve().parent.parent / "src" / "capybase"
            / "adapters" / "cpp_skeleton.py").read_text()
    assert "_is_operator_name(buf_tokens, j - 1)" not in code.replace(
        "``_is_operator_name(buf_tokens, j - 1)``", "")


def test_rf728_leg2_rename_pairing_is_order_independent():
    """RF-728 leg 2: the 2-way core made ONE greedy pass in side order, so
    with the fuzzy leg on (semantic_diff), a near-copy listed earlier
    consumed the base a later entity matched EXACTLY — the reported rename
    flipped with declaration order (probed pre-fix: foo->foo_v2 vs
    foo->bar). Exact matches now all run first; the fuzzy leg ranks the
    remaining grid best-first."""
    from capybase.adapters import abstract_parser as ap

    base = ("def foo(a):\n    x = compute(a) + offset(a) * scale(a)\n"
            "    return finish(x, a)\n")
    b = ap.all_units_flat(ap.parse_file(base, language="python"))
    v2 = ("def foo_v2(a):\n    x = compute(a) + offset(a) * scale(a)\n"
          "    return finish(x, b)\n")
    ex = ("def bar(a):\n    x = compute(a) + offset(a) * scale(a)\n"
          "    return finish(x, a)\n")
    for order in ((v2, ex), (ex, v2)):
        side = ap.all_units_flat(ap.parse_file("".join(order), language="python"))
        r, _ = ap.detect_renames_2way(b, side, fuzzy_body_threshold=0.80,
                                      lang="python")
        assert {k[1]: v[1] for k, v in r.items()} == {"bar": "foo"}
    # the fuzzy leg still pairs when no exact match exists
    side = ap.all_units_flat(ap.parse_file(v2, language="python"))
    r, _ = ap.detect_renames_2way(b, side, fuzzy_body_threshold=0.80,
                                  lang="python")
    assert {k[1]: v[1] for k, v in r.items()} == {"foo_v2": "foo"}
