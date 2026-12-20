"""M13-11 (S30-62): THE SeriesCounterexample — the registration's
laws pinned: THE AVAILABILITY LAW (the COMPLETE-WHEN: C4's failure
traced to C1 is available when C1 is reconsidered, and not for
unrelated items), THE MAY/MAY-NEVER LAW structural (every record
carries the generated dead-end statement; the dataclass has NO
validity field and the fabric's public surface has NO
invalidate/satisfy/override vocabulary), THE BOUNDED VIEWS (five
closed purposes with per-purpose witness bounds; model context
truncates hardest and says so; unknown purposes refuse), the
UNTRACED refusal, and the content-addressed idempotent id."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.attribution import _backward_path
from capybase.series_counterexample import (
    CEGIS,
    DEAD_END_STATEMENT,
    MODEL_CONTEXT,
    RANKING,
    REPAIR,
    REPLAY_PLANNING,
    CounterexampleFabric,
    SeriesCounterexample,
)
from capybase.series_plan import DEPENDENT, build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _series(tmp_path):
    """seed -> C1 (a.py: foo) -> C2 (b.txt, unrelated) -> C3 (calls
    foo) -> C4 (edits a.py/foo — the failure item, traced to C1
    through C3)."""
    repo = Path(tempfile.mkdtemp(prefix="m13-scx-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = {}

    def commit(msg, files):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
        shas[msg] = _git(repo, "rev-parse", "HEAD").stdout.strip()

    commit("C1 add foo", {"a.py": "def foo():\n    return 1\n"})
    commit("C2 unrelated", {"b.txt": "hello\n"})
    commit("C3 call foo", {
        "c.py": "from a import foo\n\n\ndef baz():\n"
                "    return foo() + 1\n"})
    commit("C4 edit foo", {"a.py": "def foo():\n    return 2\n"})
    return build_series_plan(repo, base, "HEAD"), shas


def _cx_at_c4(plan, shas, witness="SyntaxError: closing paren"):
    path = _backward_path(
        plan, shas["C4 edit foo"], shas["C1 add foo"], {DEPENDENT})
    assert path, "the fixture must trace C4 to C1"
    return SeriesCounterexample(
        originating_commit=shas["C4 edit foo"],
        failure_family="residual",
        witness=witness,
        dependency_path=[(l, e, list(ev)) for l, e, ev in path],
        implicated_regions=["file:a.py", "sym:a.py::foo"],
        implicated_symbols=["foo"],
        fingerprints={"origin_tree": "oid-c4"})


def test_the_availability_law(tmp_path):
    """THE COMPLETE-WHEN: C4's failure traces to C1, and the SAME
    counterexample is available when C1 is reconsidered — while the
    unrelated C2 sees nothing."""
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    ce = fabric.record(_cx_at_c4(plan, shas))
    got = fabric.for_reconsideration(shas["C1 add foo"])
    assert len(got) == 1 and got[0] is ce
    assert fabric.for_reconsideration(shas["C2 unrelated"]) == ()
    # C3 is on the path only if the trace says so — the direct
    # C4->C1 edge means C3 is NOT implicated (the path is the truth)
    assert fabric.for_reconsideration(shas["C3 call foo"]) == ()


def test_the_may_may_never_law_is_structural(tmp_path):
    """The MAY: every record carries the generated dead-end
    statement (locally valid + dead end + observed path). The
    MAY-NEVER: the dataclass carries no validity field, and the
    fabric's public surface has no invalidate/satisfy/override
    vocabulary — the retroactive powers do not exist."""
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    ce = fabric.record(_cx_at_c4(plan, shas))
    assert ce.statement == DEAD_END_STATEMENT
    assert "locally valid" in ce.statement
    assert "dead end" in ce.statement
    banned_field_words = ("verdict", "invalidat", "satisf",
                          "override", "veto", "reject")
    for f in ce.__dataclass_fields__:
        for w in banned_field_words:
            assert w not in f.lower(), f
    banned_api_words = ("invalidate", "satisfy", "override", "veto",
                        "reject", "mark_invalid")
    public = [n for n in dir(fabric) if not n.startswith("_")]
    for n in public:
        for w in banned_api_words:
            assert w not in n.lower(), n


def test_the_bounded_views(tmp_path):
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    ce = fabric.record(_cx_at_c4(
        plan, shas, witness="x" * 3000))
    rank = fabric.view(ce, RANKING)
    assert "witness" not in rank and rank["path_length"] >= 1
    replay = fabric.view(ce, REPLAY_PLANNING)
    assert replay["fingerprints"] == {"origin_tree": "oid-c4"}
    assert all(len(h) == 2 for h in replay["dependency_path"])
    repair = fabric.view(ce, REPAIR)
    assert len(repair["witness"]) == 2000
    cegis = fabric.view(ce, CEGIS)
    assert cegis["implicated_symbols"] == ["foo"]
    ctx = fabric.view(ce, MODEL_CONTEXT)
    assert len(ctx["witness"]) == 400 and ctx["truncated"] is True
    try:
        fabric.view(ce, "LEARNING")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown purpose accepted")


def test_the_view_docstring_names_the_one_product_consumer():
    """The docstrings named five registered purposes and no consumer:
    four of the five projections have test callers only, and the model
    context view is the one a product seat reads."""
    from pathlib import Path

    import capybase.series_counterexample as sc

    module_doc = " ".join(sc.__doc__.split())
    assert ("Model context is the one purpose a product seat reads"
            in module_doc)
    assert "the other four projections have test callers only" in module_doc
    view_doc = " ".join(sc.CounterexampleFabric.view.__doc__.split())
    assert "the other four have test callers only" in view_doc
    # the census the sentences state: one product module calls view
    callers = sorted(
        p.name for p in Path(sc.__file__).parent.glob("*.py")
        if ".view(" in p.read_text().replace("def view(", ""))
    assert callers == ["backward_feed.py"]


def test_an_untraced_counterexample_refuses(tmp_path):
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    bare = SeriesCounterexample(
        originating_commit=shas["C4 edit foo"],
        failure_family="residual", witness="w")
    try:
        fabric.record(bare)
    except ValueError as e:
        assert "untraced" in str(e)
    else:
        raise AssertionError("untraced counterexample recorded")
    assert fabric.all() == ()


def test_the_id_is_content_addressed_and_idempotent(tmp_path):
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    first = fabric.record(_cx_at_c4(plan, shas))
    again = fabric.record(_cx_at_c4(plan, shas))
    assert again is first
    assert len(fabric.all()) == 1
    different = fabric.record(_cx_at_c4(
        plan, shas, witness="a different root cause"))
    assert different.counterexample_id != first.counterexample_id
    assert len(fabric.all()) == 2
    assert len(fabric.for_reconsideration(shas["C1 add foo"])) == 2


def test_generated_fields_refuse_caller_supply(tmp_path):
    """The id and the statement are GENERATED: a caller-composed
    statement could violate the may-law, and a spoofed id could
    silently collide — both refuse at record time."""
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    spoiled = _cx_at_c4(plan, shas)
    spoiled.statement = "C1's realization was INVALID"
    try:
        fabric.record(spoiled)
    except ValueError as e:
        # RR26-13 evolution: the refusal's words changed — a
        # genuine pre-finalized id re-derives and records
        # (rehydration); the spoof still refuses
        assert "does not match its content" in str(e)
    else:
        raise AssertionError("a caller-composed statement accepted")
    spoofed = _cx_at_c4(plan, shas)
    spoofed.counterexample_id = "deadbeefdeadbeef"
    try:
        fabric.record(spoofed)
    except ValueError:
        pass
    else:
        raise AssertionError("a caller-supplied id accepted")


def test_the_store_is_insulated_from_caller_mutation(tmp_path):
    """The store keeps a defensive copy: mutating the caller's
    object after recording (the path, the regions, the statement)
    cannot desynchronize the index or corrupt what reconsideration
    returns."""
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    mine = _cx_at_c4(plan, shas)
    stored = fabric.record(mine)
    assert stored is not mine            # the defensive copy
    # poison the caller's object every way available
    mine.dependency_path.clear()
    mine.implicated_regions.append("file:poison.py")
    mine.statement = "rewritten by the caller"
    got = fabric.for_reconsideration(shas["C1 add foo"])
    assert len(got) == 1 and got[0] is stored
    assert got[0].dependency_path          # the stored path survives
    assert "poison" not in ",".join(got[0].implicated_regions)
    assert got[0].statement == DEAD_END_STATEMENT


def test_fingerprints_are_id_content(tmp_path):
    """Freshness state is CONTENT: identical counterexamples with
    different fingerprints are distinct records — the fresher
    observation is never silently swallowed by an id collision."""
    plan, shas = _series(tmp_path)
    fabric = CounterexampleFabric()
    a = fabric.record(_cx_at_c4(plan, shas))
    fresh = _cx_at_c4(plan, shas)
    fresh.fingerprints = {"origin_tree": "oid-c4-NEW"}
    b = fabric.record(fresh)
    assert b.counterexample_id != a.counterexample_id
    assert len(fabric.for_reconsideration(shas["C1 add foo"])) == 2
    ctx = fabric.view(b, REPLAY_PLANNING)
    assert ctx["fingerprints"] == {"origin_tree": "oid-c4-NEW"}


def test_rr6_34_one_entry_per_implicated_sha():
    """RR6-34 (fails pre-fix): a dependency path implicating the SAME
    earlier commit through several edges appended the counterexample
    once PER EDGE — for_reconsideration returned duplicates, inflating
    decision-prompt context and penalty weighting for one fact."""
    from capybase.series_counterexample import (
        CounterexampleFabric, SeriesCounterexample)
    ce = SeriesCounterexample(
        originating_commit="C9", failure_family="residual",
        witness="w",
        dependency_path=[("edge", "C1", []), ("edge", "C2", []),
                         ("edge", "C1", [])],
        implicated_regions=[], implicated_symbols=[],
        fingerprints={})
    fabric = CounterexampleFabric()
    stored = fabric.record(ce)
    got = fabric.for_reconsideration("C1")
    assert len(got) == 1 and got[0] is stored
    assert len(fabric.for_reconsideration("C2")) == 1


def test_rr14_26_string_evidence_not_shredded():
    """RR14-26 (fails pre-fix): the fabric's defensive copy ran
    list(ev) on every dependency-path evidence — the orchestrator's
    evidence is a single formatted STRING ("dependent"), and the
    cast shredded it into characters (['d','e','p',...]) for every
    downstream prompt and serialization. A string wraps as a
    one-element list; real iterables copy as before."""
    from capybase.series_counterexample import (
        SeriesCounterexample, CounterexampleFabric)
    ce = SeriesCounterexample(
        originating_commit="c1", failure_family="dep", witness="w",
        dependency_path=[("a", "b", "dependent"),
                         ("b", "c", ("e1", "e2"))],
        implicated_regions=[], implicated_symbols=[], fingerprints={})
    stored = CounterexampleFabric().record(ce)
    assert stored.dependency_path[0][2] == ["dependent"]
    assert stored.dependency_path[1][2] == ["e1", "e2"]
