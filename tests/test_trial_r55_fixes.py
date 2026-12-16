"""TRIAL-R55 fixes — the three registered ICs.

IC-GITLINK: the overlay listing dropped mode-160000 gitlink paths.
A submodule bump in the topic diff walked `git show sha:contrib/X`
per gitlink — a ~75s promisor miss each on the blob:none partial
clones (clickhouse-0011's screen burned ~35-50m on 68), and on a
clone where the commit object IS present git prints the COMMIT TEXT
with rc 0, which the walk wrote as file content (the corruption the
partial clone's fetch failure was silently preventing). The fixture
points the gitlink at a commit that EXISTS in the source repo — the
strongest arm: at the parent the corrupt file materializes; with the
fix the walk never touches the path and the regular overlay still
lands.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace


def _load():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld",
        Path(__file__).resolve().parent.parent
        / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_le = _load()


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, **kw)


def _gitlink_source(tmp_path):
    """A crate source whose TOPIC both bumps a gitlink (pointing at a
    commit that EXISTS in this repo — the corruption arm) and edits a
    regular file (the overlay that must keep working)."""
    repo = Path(tempfile.mkdtemp(prefix="r55-gl-src-",
                                 dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def commit(path, text, msg):
        (repo / path).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)

    commit("a.py", "def foo():\n    return 0\n", "base")
    base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("a.py", "def foo():\n    return 1\n", "u1")
    _git(repo, "checkout", "-q", "main")
    (repo / "other.py").write_text("x = 0\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "o0")
    _git(repo, "checkout", "-q", "-b", "topic")
    # t1/t2: the regular-file overlay + the anchored path's
    # intermediate edit (the case-equivalence FALLBACK shape — the
    # series cannot reproduce a triple whose tip isn't the only
    # anchored pick, so materialization falls through to the pre-merge
    # overlay walk this pin drives; the S30-79 intermediate
    # convention)
    commit("other.py", "x = 1\n", "t1")
    commit("a.py", "def foo():\n    return 20\n", "t1b")
    # t2: the anchored conflict (topic must touch a.py for the merge
    # to stop — the case's own conflict)
    commit("a.py", "def foo():\n    return 21\n", "t2")
    # t3: the submodule bump — a gitlink at contrib/child pointing at
    # a commit object this repo already carries. update-index ONLY (a
    # following `git add -A` would drop the entry — the dir is absent
    # from the worktree, exactly why real submodule-bump commits are
    # the shape that survives in corpus trees)
    _git(repo, "update-index", "--add",
         "--cacheinfo", f"160000,{base_sha},contrib/child")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "t3 bump submodule")
    # the corpus parent-order convention: the merge is made ON
    # upstream (merge topic into it) so merge^1 = upstream and ^2 =
    # topic — the order the harness's overlay walk splits on
    _git(repo, "checkout", "-q", "upstream")
    m = _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "merge", "--no-edit", "topic", check=False)
    assert m.returncode != 0
    (repo / "a.py").write_text("def foo():\n    return 3\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "merge resolved")
    return repo, _git(repo, "rev-parse", "HEAD").stdout.strip()


def _case(merge_sha):
    return SimpleNamespace(
        id="r55-gitlink", path="a.py", language="python",
        base="def foo():\n    return 0\n",
        current="def foo():\n    return 1\n",
        replayed="def foo():\n    return 21\n",
        expected_resolved="def foo():\n    return 3\n",
        marker_original="", dataset="d", merge_sha=merge_sha,
        conflict_path="a.py")


class _ShowSpy:
    """Wraps subprocess.run, recording every `git show <ref>:<path>`
    call so the pin can assert the walk never asks for the gitlink."""

    def __init__(self):
        import subprocess as real
        self._real = real.run
        self.shows: list[str] = []

    def __call__(self, args, *a, **kw):
        if (args and args[0] == "git" and "show" in args
                and any(str(x).startswith("-C") is False
                        and ":" in str(x) for x in args[2:])):
            for x in args[2:]:
                x = str(x)
                if ":" in x and not x.startswith("-"):
                    self.shows.append(x)
        return self._real(args, *a, **kw)


def test_gitlink_never_becomes_an_overlay_path(tmp_path, monkeypatch):
    """IC-GITLINK, end to end: the armed materialization of a topic
    that bumped a submodule writes NO file at the gitlink path (at the
    parent the commit text lands there), still applies the regular
    overlay, and stays on the pre_merge baseline."""
    import subprocess as real_subprocess
    monkeypatch.setattr(_le, "_SERIES_MATERIALIZATION", True)
    _le._MATERIALIZATION_DIAG.clear()
    src, merge_sha = _gitlink_source(tmp_path)
    spy = _ShowSpy()
    monkeypatch.setattr(real_subprocess, "run", spy)
    repo = Path(tempfile.mkdtemp(prefix="r55-gl-tgt-",
                                 dir=str(tmp_path))) / "r"
    _le._materialize_case(_case(merge_sha), repo, crate_source=src)
    monkeypatch.setattr(real_subprocess, "run", spy._real)
    # the corruption arm: no file at the gitlink path
    assert not (repo / "contrib" / "child").exists(), (
        "the gitlink path materialized as a FILE — the walk wrote git's "
        "commit-text `show` output as content (IC-GITLINK)")
    # the walk never asked for it
    assert not any(":contrib/child" in s for s in spy.shows), (
        f"the overlay walk called git show on the gitlink: "
        f"{[s for s in spy.shows if ':contrib/' in s]}")
    # the regular overlay still rides
    assert (repo / "other.py").read_text() == "x = 1\n"
    # the mode held (the exclusion never flipped the baseline)
    assert _le._MATERIALIZATION_DIAG.get(
        "r55-gitlink", {}).get("baseline") == "pre_merge"
    # and the conflict itself materialized
    assert "<<<<<<<" in (repo / "a.py").read_text()


def test_diff_overlay_paths_shapes(tmp_path):
    """IC-GITLINK at the listing seat: gitlinks dropped from either
    side of the entry, regular paths kept, git failure -> None (the
    caller's legacy fallback contract)."""
    src, merge_sha = _gitlink_source(tmp_path)
    topic = _git(src, "rev-parse", f"{merge_sha}^2").stdout.strip()
    got = _le._diff_overlay_paths(src, "main", topic, "a.py")
    assert got == ["other.py"], (
        f"the listing must carry the regular overlay and drop the "
        f"gitlink; got {got!r}")
    assert _le._diff_overlay_paths(
        src, "no-such-ref", topic, "a.py") is None
    # an empty diff (only the excluded conflict path changed) is a
    # valid EMPTY answer, not a failure
    assert _le._diff_overlay_paths(
        src, "main", "main", "a.py") == []


# ---------------------------------------------------------------------------
# IC-LINE-LOSS-GATE — both-sides lines the shipping buffer lost are
# repaired at their unique adjacent-context site (zenodo-0090's kwarg)
# ---------------------------------------------------------------------------


from capybase.orchestrator import Orchestrator  # noqa: E402


class _RecJ:
    def __init__(self):
        self.events = []

    def emit(self, et, payload=None, **k):
        self.events.append((et, payload or {}))


class _FakeGit:
    def __init__(self, files):
        self.files = dict(files)
        self.writes = []
        self.staged = []

    def read_worktree_file(self, path):
        return self.files[path]

    def write_worktree_file(self, path, data):
        self.files[path] = bytes(data)
        self.writes.append((path, bytes(data)))

    def stage_paths(self, paths):
        self.staged.extend(paths)


_CUR = (
    "def main():\n"
    "    sess = session.PlotServerSession(\n"
    '        serverloc="http://localhost:5006",\n'
    '        username="defaultuser",\n'
    '        userapikey="nokey")\n'
)
_REP = (
    "def main():\n"
    "    sess = session.PlotServerSession(\n"
    '        username="defaultuser",\n'
    '        serverloc="http://localhost:5006",\n'
    '        userapikey="nokey"\n'
    "    )\n"
)
# the composed buffer that shipped in zenodo-0090: the kwarg BOTH real
# sides carry is gone from the call
_BUF = (
    "def main():\n"
    "    sess = session.PlotServerSession(\n"
    '        serverloc="http://localhost:5006",\n'
    '        userapikey="nokey"\n'
    "    )\n"
)


def _loss_orch(files):
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecJ()
    o.step = 1
    o.git = _FakeGit(files)
    return o


def test_line_loss_check_repairs_the_zenodo_kwarg():
    """IC-LINE-LOSS-GATE: the check REPAIRS the lost both-sides line
    before the pre-continue gate — the write lands, the repair is
    journaled, and no residual loss event fires (at the parent the
    buffer ships with the kwarg gone and only the loss event rides)."""
    o = _loss_orch({"conflict.py": _BUF.encode()})
    o._both_sides_line_check(
        {"conflict.py": (_CUR.encode(), _REP.encode())})
    # the write happened and carries the line both parents kept
    assert len(o.git.writes) == 1
    path, data = o.git.writes[0]
    assert path == "conflict.py"
    assert 'username="defaultuser",' in data.decode()
    # one repair event, zero residual loss events
    kinds = [et for et, _ in o.journal.events]
    assert "both_sides_line_repair" in kinds
    rec = [p for et, p in o.journal.events
           if et == "both_sides_line_repair"][0]
    # TRIAL-R61 IC-REPAIR-STAGE: the repair is part of the resolution
    # — the path is STAGED after the write (the unstaged write left
    # the case file dirty beyond the staged resolution and wedged
    # `rebase --continue` on prusaslier-0070/0148)
    assert o.git.staged == ["conflict.py"]
    assert rec["staged"] is True
    assert rec["repaired_count"] == 1
    assert rec["inserts"][0]["line"].strip() == 'username="defaultuser",'
    assert "both_sides_line_loss" not in kinds


def test_line_loss_check_fail_open_on_ambiguity():
    """No unique adjacent site -> the line STAYS lost, the loss event
    still rides (the census keeps sizing the unrepairable class), and
    nothing is written."""
    cur = "a = 1\nm = 2\nb = 3\na = 1\nm = 2\nb = 3\n"
    rep = cur  # both sides identical; m is a both-sides line
    buf = "a = 1\nb = 3\na = 1\nb = 3\n"  # m lost — two identical sites
    o = _loss_orch({"x.py": buf.encode()})
    o._both_sides_line_check({"x.py": (cur.encode(), rep.encode())})
    assert o.git.writes == []
    kinds = [et for et, _ in o.journal.events]
    assert kinds == ["both_sides_line_loss"]
    payload = o.journal.events[0][1]
    assert payload["lost_lines"][0]["line"] == "m = 2"


def test_line_loss_write_failure_keeps_the_ship():
    """A failing write never blocks the ship: no repair event, the
    loss event still journals, nothing raises."""
    o = _loss_orch({"conflict.py": _BUF.encode()})

    def _boom(path, data):
        raise OSError("disk full")

    o.git.write_worktree_file = _boom
    o._both_sides_line_check(
        {"conflict.py": (_CUR.encode(), _REP.encode())})
    kinds = [et for et, _ in o.journal.events]
    assert "both_sides_line_repair" not in kinds
    assert kinds == ["both_sides_line_loss"]


class _GateSpy:
    """A file gate that judges a text by a mark of its own: a text that
    carries ``broken`` fails, any other passes. Every text it judged is
    recorded, in order."""

    def __init__(self, broken: str):
        self.broken = broken
        self.judged: list = []

    def verify_file(self, path, language, original, resolutions, *,
                    repo_root=".", whole_text=None, **kw):
        self.judged.append((path, whole_text))
        return type("R", (), {"passed": self.broken not in (whole_text or ""),
                              "hard_failures": []})()


def _stray_repair(cur, rep, buf, **kw):
    """A repair that puts a stray closing brace into a sound buffer."""
    fixed = buf.replace(b"    )\n", b"    )\n}\n", 1)
    return fixed, [{"line": "  }", "prev": ")", "next": "#ifdef FEATURE",
                    "via": "replayed"}]


def test_line_loss_check_refuses_a_repair_that_breaks_a_building_buffer(
        monkeypatch):
    """sqlite-history-0025: the resolution was the human's to the byte,
    and the count test still called four closing braces lost — a
    resolution may hold fewer of a common line than either parent. The
    repair was written without a gate, and the tree did not build. The
    repair is a candidate: a repaired buffer that fails the file gate the
    buffer passed is not written. The lines stay lost, the loss event
    says so, nothing is staged, and the buffer is left as it was."""
    import capybase.whole_file_sides as wfs
    monkeypatch.setattr(wfs, "_repair_lost_both_sides_lines", _stray_repair)
    o = _loss_orch({"conflict.py": _BUF.encode()})
    gate = _GateSpy(broken=")\n}\n")
    o.verification = type("V", (), {"verify_file": gate.verify_file})()
    o._both_sides_line_check(
        {"conflict.py": (_CUR.encode(), _REP.encode())})
    assert o.git.writes == [] and o.git.staged == []
    (refused,) = [p for et, p in o.journal.events
                  if et == "both_sides_line_repair_refused"]
    assert refused["path"] == "conflict.py"
    assert refused["repaired_count"] == 1
    (loss,) = [p for et, p in o.journal.events if et == "both_sides_line_loss"]
    assert loss["lost_count"] == 1          # the kwarg is still absent
    # the repaired text was judged first; the buffer only once the repair
    # had failed (the original verdict is what makes the refusal a fact)
    assert [t == _BUF for _p, t in gate.judged] == [False, True]


def test_line_loss_check_writes_a_repair_the_file_gate_passes():
    """The other verdicts write as before, and the repair event carries
    the gate's word: a repaired buffer that passes is written and staged
    on that one verdict; the buffer itself is not judged again, and no
    line stays lost."""
    o = _loss_orch({"conflict.py": _BUF.encode()})
    gate = _GateSpy(broken="never in any text")
    o.verification = type("V", (), {"verify_file": gate.verify_file})()
    o._both_sides_line_check(
        {"conflict.py": (_CUR.encode(), _REP.encode())})
    assert len(o.git.writes) == 1 and o.git.staged == ["conflict.py"]
    assert 'username="defaultuser",' in o.git.writes[0][1].decode()
    (rec,) = [p for et, p in o.journal.events
              if et == "both_sides_line_repair"]
    assert rec["gate"] == "pass"
    assert len(gate.judged) == 1
    assert 'username="defaultuser",' in gate.judged[0][1]
    assert [et for et, _p in o.journal.events] == ["both_sides_line_repair"]


def test_line_loss_check_refuses_a_repair_whose_pass_needed_coherence_repair(
        monkeypatch):
    """tokio-history-0007: verify_file's internal coherence repair
    (_try_balance_braces) can delete a stray closing brace from its own copy
    and report passed=True with coherence_repair_applied=True. That verdict
    certifies verify_file's repaired copy, not the buffer both_sides_line_check
    is about to write. line_repair_gate must treat a borrowed pass as False
    so the broken repair is refused and the clean buffer stands."""
    import capybase.whole_file_sides as wfs
    monkeypatch.setattr(wfs, "_repair_lost_both_sides_lines", _stray_repair)
    o = _loss_orch({"conflict.py": _BUF.encode()})

    judged = []

    def _borrowed_pass(path, language, original, resolutions, *,
                       repo_root=".", whole_text=None, **kw):
        judged.append(whole_text)
        needs_fix = ")\n}\n" in (whole_text or "")
        return type("R", (), {
            "passed": True,
            "hard_failures": [],
            "features": {"coherence_repair_applied": needs_fix},
        })()

    o.verification = type("V", (), {"verify_file": staticmethod(_borrowed_pass)})()
    o._both_sides_line_check(
        {"conflict.py": (_CUR.encode(), _REP.encode())})
    assert o.git.writes == [] and o.git.staged == []
    (refused,) = [p for et, p in o.journal.events
                  if et == "both_sides_line_repair_refused"]
    assert refused["path"] == "conflict.py"
    assert refused["repaired_count"] == 1
    assert [et for et, _p in o.journal.events] == [
        "both_sides_line_repair_refused", "both_sides_line_loss"]
    assert [t == _BUF for t in judged] == [False, True]


def test_line_repair_gate_rejects_stray_brace_repaired_internally_by_verify_file(
        monkeypatch):
    """Real VerificationEngine.verify_file on synthetic Rust with an extra
    closing brace: verify_file repairs the brace internally and passes, yet
    line_repair_gate must return False for the broken text and True for the
    balanced text."""
    from capybase.config import ValidationConfig
    from capybase.verification import VerificationEngine
    import capybase.verification as ver_mod

    monkeypatch.setattr(ver_mod, "_compile_rust", lambda *a, **k: (True, ""))
    o = _loss_orch({})
    o.verification = VerificationEngine(
        [], ValidationConfig(require_syntax_if_supported=True))
    balanced = (
        "fn work() {}\n"
        "fn drop_items() {\n"
        "    if true {\n"
        "        work();\n"
        "    }\n"
        "}\n"
    )
    broken = (
        "fn work() {}\n"
        "fn drop_items() {\n"
        "    if true {\n"
        "        work();\n"
        "    }\n"
        "    }\n"
        "}\n"
    )
    assert o._line_repair_gate("src/queue.rs", broken.encode()) is False
    assert o._line_repair_gate("src/queue.rs", balanced.encode()) is True


def test_line_repair_gate_still_passes_without_coherence_repair():
    """Control: a clean pass with coherence_repair_applied=False stays True."""
    o = _loss_orch({"conflict.py": _BUF.encode()})

    def _clean_pass(path, language, original, resolutions, *,
                    repo_root=".", whole_text=None, **kw):
        return type("R", (), {
            "passed": True,
            "hard_failures": [],
            "features": {"coherence_repair_applied": False},
        })()

    o.verification = type("V", (), {"verify_file": staticmethod(_clean_pass)})()
    o._both_sides_line_check(
        {"conflict.py": (_CUR.encode(), _REP.encode())})
    assert len(o.git.writes) == 1 and o.git.staged == ["conflict.py"]
    (rec,) = [p for et, p in o.journal.events
              if et == "both_sides_line_repair"]
    assert rec["gate"] == "pass"


def test_run_inner_skips_both_sides_line_check_when_step_already_continued():
    """When _resolve_step already ran git rebase --continue (e.g.
    patch_map_rescue or plan_rescue returning continued=True after passing
    the suite gate), both_sides_line_check must not mutate and stage files
    on top of the already-committed HEAD. When continued=False, it still runs."""
    from capybase.orchestrator import StepResult

    class _StopAfterCheck(Exception):
        pass

    def _run_with(continued: bool) -> list:
        o = Orchestrator.__new__(Orchestrator)
        o.step = 0
        o.journal = _RecJ()
        o._history_plan = object()
        o.git = type("G", (), {
            "rebase_in_progress": staticmethod(lambda: True),
            "head_oid": staticmethod(lambda: "abc123"),
            "_run_raw": staticmethod(lambda *a, **k: b""),
        })()
        o._preflight = lambda: (True, "")
        o._reset_step_state = lambda: None
        o._capture_both_sides_for_step = lambda: {"a.rs": (b"x\n", b"x\n")}
        o._resolve_step = lambda: StepResult(
            step_index=1, escalated=False, continued=continued)
        o._semantic_capture_r = lambda r: None
        o._accumulate_coverage_samples = lambda r: None
        o._try_partial_transport = lambda r: None
        seen = []
        o._both_sides_line_check = lambda cap: seen.append(cap)
        o._run_tests = lambda *a, **k: (_ for _ in ()).throw(_StopAfterCheck())
        try:
            o._run_inner()
        except _StopAfterCheck:
            pass
        return seen

    assert _run_with(continued=True) == []
    assert _run_with(continued=False) == [{"a.rs": (b"x\n", b"x\n")}]


def test_repair_helper_shapes():
    """RR57-08(b) truth-pass: the blank-between neighbors leg and the
    recovery of the exact RAW line with its indentation from the
    side's text. (The old first sentence claimed a multiplicity
    shape — want 2, have 1 — this body never exercises: the
    missing-next fail-open inserts nothing here.)"""
    cur = ("def f():\n"
           "    x = 1\n"
           "\n"
           "    keep = True\n"
           "\n"
           "    return x\n")
    rep = cur
    buf = ("def f():\n"
           "    x = 1\n"
           "\n"
           "\n"
           "    return x\n")  # keep lost; blanks survive around it
    from capybase.whole_file_sides import (
        _lost_both_sides_lines, _repair_lost_both_sides_lines)
    fixed, records = _repair_lost_both_sides_lines(
        cur.encode(), rep.encode(), buf.encode())
    assert records and records[0]["line"] == "    keep = True"
    assert "    keep = True" in fixed.decode()
    lost = _lost_both_sides_lines(
        cur.encode(), rep.encode(), fixed)
    assert lost == []

    # multiplicity: the closing brace one-of-two dropped
    cur2 = "if a {\n\twork();\n}\nother();\n}\n"
    rep2 = cur2
    buf2 = "if a {\n\twork();\n}\nother();\n"
    fixed2, rec2 = _repair_lost_both_sides_lines(
        cur2.encode(), rep2.encode(), buf2.encode())
    # the dropped `}`'s neighbors: prev=other(); next=<EOF none> — no
    # next neighbor, fail-open: stays lost
    assert rec2 == [] and fixed2 == buf2.encode()


def test_a_site_takes_one_line_and_no_more():
    """The (prev, next) pair stands adjacent in the buffer once, so one
    line goes back there. The old loop then took the inserted line for
    the context that justified the next: with prev equal to the line's
    own text — a closing brace beside a closing brace — one site took
    every missing copy (sqlite-history-0025: four braces in a row). The
    rest stay lost."""
    from capybase.whole_file_sides import _repair_lost_both_sides_lines
    # each parent carries four brace lines; the buffer holds two, and
    # (}, #ifdef X) stands adjacent in it once. Replayed has the brace
    # between that pair; current has a call there instead.
    rep = b"}\n  }\n#ifdef X\n  }\nend\n}\n"
    cur = b"}\n  }\n  tail();\n#ifdef X\n  }\nend\n}\n"
    buf = b"}\n#ifdef X\n  }\nend\n"
    fixed, records = _repair_lost_both_sides_lines(cur, rep, buf)
    assert fixed == b"}\n  }\n#ifdef X\n  }\nend\n"
    assert len(records) == 1


# ---------------------------------------------------------------------------
# IC-ADVISORY-ROUTE — a CONFIDENT neither on a both-rewrite take gets
# ONE bounded model merge round (armed; fail-open; the gate judges)
# ---------------------------------------------------------------------------

from capybase.conflict_model import (  # noqa: E402
    ConflictSide, ConflictUnit, VerificationResult)
from capybase.orchestrator import (  # noqa: E402
    Orchestrator)

_MERGE_SIDES_BASE = "\n".join(f"line{i} = {i}" for i in range(20)) + "\n"
# >= 5 changed lines per side (the gate's both-rewrite shape floor)
_MERGE_CUR = _MERGE_SIDES_BASE
for _i, _t in ((1, 11), (5, 55), (9, 99), (13, 131), (17, 177)):
    _MERGE_CUR = _MERGE_CUR.replace(
        f"line{_i} = {_i}", f"line{_i} = {_t}  # current's work")
_MERGE_REP = _MERGE_SIDES_BASE
for _i, _t in ((3, 33), (7, 77), (12, 121), (15, 155), (19, 199)):
    _MERGE_REP = _MERGE_REP.replace(
        f"line{_i} = {_i}", f"line{_i} = {_t}  # replayed's work")
_MERGE_BUF = _MERGE_REP  # the take: replayed verbatim
_MERGE_WOVEN = _MERGE_REP
for _i, _t in ((1, 11), (5, 55), (9, 99), (13, 131), (17, 177)):
    _MERGE_WOVEN = _MERGE_WOVEN.replace(
        f"line{_i} = {_i}", f"line{_i} = {_t}  # current's work")


# the v2 REGION protocol: a marker-bearing original with TWO marker
# blocks; each unit carries its arm texts + its block's line span
_MARKER_ORIG = (
    "header()\n"
    "<<<<<<< A\n"
    "line1 = 11  # current's work\n"
    "line5 = 55  # current's work\n"
    "=======\n"
    "line3 = 33  # replayed's work\n"
    "line7 = 77  # replayed's work\n"
    ">>>>>>> B\n"
    "middle()\n"
    "<<<<<<< A\n"
    "line9 = 99  # current's work\n"
    "=======\n"
    "line12 = 121  # replayed's work\n"
    ">>>>>>> B\n"
    "footer()\n")
_U1_ARMS = ("line1 = 0\nline3 = 0\nline5 = 0\nline7 = 0\n",
            "line1 = 11  # current's work\nline5 = 55  # current's work\n",
            "line3 = 33  # replayed's work\nline7 = 77  # replayed's work\n")
_U2_ARMS = ("line9 = 0\nline12 = 0\n",
            "line9 = 99  # current's work\n",
            "line12 = 121  # replayed's work\n")
_U1_WOVEN = ("line1 = 11  # current's work\n"
             "line3 = 33  # replayed's work\n"
             "line5 = 55  # current's work\n"
             "line7 = 77  # replayed's work\n")
_U2_WOVEN = ("line9 = 99  # current's work\n"
             "line12 = 121  # replayed's work\n")


def _wf_units():
    s = lambda label, t: ConflictSide(label=label, text=t)
    u1 = ConflictUnit(
        session_id="s", step_index=1, path="m.py", unit_id="m.py:1:0",
        language="python", base=s("BASE", _U1_ARMS[0]),
        current=s("CURRENT_UPSTREAM_SIDE", _U1_ARMS[1]),
        replayed=s("REPLAYED_COMMIT_SIDE", _U1_ARMS[2]),
        original_worktree_text=_MARKER_ORIG, marker_span=(1, 7))
    u2 = ConflictUnit(
        session_id="s", step_index=1, path="m.py", unit_id="m.py:1:1",
        language="python", base=s("BASE", _U2_ARMS[0]),
        current=s("CURRENT_UPSTREAM_SIDE", _U2_ARMS[1]),
        replayed=s("REPLAYED_COMMIT_SIDE", _U2_ARMS[2]),
        original_worktree_text=_MARKER_ORIG, marker_span=(9, 13))
    return [u1, u2]


class _VerOK:
    def verify_file(self, *a, **k):
        return VerificationResult(candidate_id="c", unit_id="m.py:1:0",
                                  passed=True)


class _EngineWeave:
    """Returns one fenced block per region text, in order (the v2
    region protocol); records every call for the spies."""

    def __init__(self, region_texts):
        self._regions = list(region_texts)
        self.config = SimpleNamespace(max_tokens=2048,
                                      context_window=8192,
                                      completion_reserve=2048)
        self.calls = []

    def raw_complete(self, prompt, **k):
        self.calls.append(prompt)
        body = "".join(
            f"```python\n{r}\n```\n" for r in self._regions)
        return SimpleNamespace(text=body)


class _GitW:
    def __init__(self):
        self.written = []
        self.repo = "/r"

    def write_worktree_file(self, path, data):
        self.written.append((path, data.decode("utf-8")))


def _route_orch(merge_text, armed=True):
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecJ()
    o.step = 1
    o.verification = _VerOK()
    o.git = _GitW()
    o.resolution_engine = _EngineWeave(merge_text)
    o.config = SimpleNamespace(
        features=SimpleNamespace(side_collapse_merge_route=armed),
        future=SimpleNamespace(enable_series_choice_points=False))
    o._current_replay_item = lambda: None
    return o


_ADJ = {"choice": "neither", "confidence": 0.95,
        "reason": "both sides functional — weave required"}


def test_region_merge_takes_and_stages():
    """IC-ADVISORY-ROUTE v2 (region protocol): one call, one fenced
    block per unit; the merged regions splice back into the marker
    text through splice_all_resolutions (offset-correct across BOTH
    spans); the verify write carries the composed file; the staging
    tuple + provenance + units list journal."""
    o = _route_orch([_U1_WOVEN, _U2_WOVEN])
    units = _wf_units()
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], "orig")
    assert out is not None and out[0] == "model_merge"
    pairs, text = out[1], out[2]
    assert pairs[0][1].provenance == "model_merge_adjudicated"
    assert pairs[0][1].prompt_version == "side-merge.v2-region"
    # the composed file: both marker blocks replaced by the weaves,
    # header/middle/footer intact (the splice-back law)
    assert text == ("header()\n" + _U1_WOVEN + "middle()\n"
                    + _U2_WOVEN + "footer()\n")
    assert "<<<<<<<" not in text
    assert o.git.written and o.git.written[0][1] == text
    kinds = [et for et, _ in o.journal.events]
    assert "side_collapse_merge_taken" in kinds
    assert "side_collapse_merge_declined" not in kinds
    taken = [pl for et, pl in o.journal.events
             if et == "side_collapse_merge_taken"][0]
    assert taken["units"] == ["m.py:1:0", "m.py:1:1"]
    # ONE bounded call (the contract)
    assert len(o.resolution_engine.calls) == 1


def test_region_merge_declines_not_a_weave_per_unit():
    """A region echoing an ARM verbatim is not a weave — declined with
    the unit named, no staging, the take stands."""
    o = _route_orch([_U1_ARMS[1], _U2_WOVEN])  # region 1 = cur arm
    units = _wf_units()
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], "orig")
    assert out is None
    kinds = [et for et, _ in o.journal.events]
    assert kinds == ["side_collapse_merge_declined"]
    assert o.journal.events[0][1]["reason"] == "not_a_weave"
    assert o.journal.events[0][1]["unit_id"] == "m.py:1:0"


def test_region_merge_size_guard_declines_before_the_call():
    """TRIAL-R56's lesson pinned: whole-file arms 11-27x the window
    must decline prompt_over_window BEFORE any HTTP round trip (the
    v1 shipped three doomed 400s). Zero engine calls."""
    big = "x = 1\n" * 9000  # ~22K tokens per arm set — far over 8192
    o = _route_orch([_U1_WOVEN, _U2_WOVEN])
    units = _wf_units()
    for u in units:  # bloat every arm past the window
        u.base.text = big
        u.current.text = big
        u.replayed.text = big
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], "orig")
    assert out is None
    assert o.resolution_engine.calls == []  # no doomed round trip
    kinds = [et for et, _ in o.journal.events]
    assert kinds == ["side_collapse_merge_declined"]
    pl = o.journal.events[0][1]
    assert pl["reason"] == "prompt_over_window"
    assert pl["window"] == 8192 and pl["units"] == 2


def test_region_merge_with_no_configured_window_is_asked():
    """A config that states no context window states no cap: arms past any
    window the guard assumed are asked — no prompt is declined over a
    window nobody named — and the reply's budget is the guard's own
    estimate or the configured maximum, whole."""
    big = "x = 1\n" * 9000
    o = _route_orch([_U1_WOVEN, _U2_WOVEN])
    o.resolution_engine.config.context_window = 0
    budgets = []
    inner = o.resolution_engine.raw_complete

    def _raw(prompt, **k):
        budgets.append(k.get("max_tokens"))
        return inner(prompt, **k)

    o.resolution_engine.raw_complete = _raw
    units = _wf_units()
    for u in units:
        u.base.text = big
        u.current.text = big
        u.replayed.text = big
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], "orig")
    assert len(o.resolution_engine.calls) == 1, o.journal.events
    assert "prompt_over_window" not in [
        p["reason"] for et, p in o.journal.events
        if et == "side_collapse_merge_declined"], o.journal.events
    # the guard's own estimate: half the arms — past any window it assumed
    assert len(budgets) == 1 and budgets[0] > 8192, budgets


def test_region_merge_declines_block_count_mismatch():
    """The model returning fewer blocks than regions is a mismatch
    decline (never a misaligned splice), named with want/got."""
    o = _route_orch([_U1_WOVEN])  # 1 block for 2 regions
    units = _wf_units()
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": "C", "replayed": "R"},
        "buffer", "replayed", _ADJ, [(u, None) for u in units], "orig")
    assert out is None
    pl = o.journal.events[0][1]
    assert pl["reason"] == "block_count_mismatch"
    assert (pl["want"], pl["got"]) == (2, 1)



def test_stage_seat_accepts_the_model_merge_tag():
    """The staging seat's discriminator carries the new tag (the deep
    resolve loop is undiscoverable in a unit pin — the RR54-01 AST
    idiom): the tuple check reads ("flip", "model_merge")."""
    src = (Path(__file__).resolve().parent.parent
           / "src" / "capybase" / "orchestrator.py").read_text()
    needle = '_sc[0] in ('
    i = src.index(needle)
    window = src[i:i + 120]
    assert '"flip", "model_merge"' in window, window


def test_region_merge_uses_marker_base_over_whole_file_stage_base():
    """Marker-block units carry the whole stage-1 file on u.base.text for
    context; _both_rewrite_model_merge must read the region's own base
    (marker_base_text) rather than stuffing the whole file into the prompt
    and declining prompt_over_window."""
    whole_file_base = "".join(f"pad_{i} = {i}\n" for i in range(4000))
    o = _route_orch([_U1_WOVEN, _U2_WOVEN])
    units = _wf_units()
    for u, arms in zip(units, (_U1_ARMS, _U2_ARMS)):
        u.base = ConflictSide(label="BASE", text=whole_file_base,
                              blob_oid="a" * 40)
        u.marker_base_text = arms[0]
    out = o._both_rewrite_model_merge(
        "m.py", "python", whole_file_base,
        {"current": "C", "replayed": "R"},
        "buffer", "current", _ADJ, [(u, None) for u in units], "orig")
    assert out is not None and out[0] == "model_merge"
    assert len(o.resolution_engine.calls) == 1
    assert "pad_3999" not in o.resolution_engine.calls[0]
    assert "BASE (the region's common ancestor):" in o.resolution_engine.calls[0]


def test_region_merge_uses_diff3_refined_base_when_marker_base_empty():
    """When two-way markers leave marker_base_text empty, diff3_refined['base']
    supplies the hunk-scoped base so large files still fit the window."""
    whole_file_base = "".join(f"pad_{i} = {i}\n" for i in range(4000))
    o = _route_orch([_U1_WOVEN, _U2_WOVEN])
    units = _wf_units()
    for u, arms in zip(units, (_U1_ARMS, _U2_ARMS)):
        u.base = ConflictSide(label="BASE", text=whole_file_base,
                              blob_oid="b" * 40)
        u.marker_base_text = ""
        u.structural_metadata["diff3_refined"] = {
            "base": arms[0], "current": arms[1], "replayed": arms[2]}
    out = o._both_rewrite_model_merge(
        "m.py", "python", whole_file_base,
        {"current": "C", "replayed": "R"},
        "buffer", "current", _ADJ, [(u, None) for u in units], "orig")
    assert out is not None and out[0] == "model_merge"
    assert len(o.resolution_engine.calls) == 1
    assert "pad_3999" not in o.resolution_engine.calls[0]
    assert arms[0].strip() in o.resolution_engine.calls[0]


def test_region_merge_derives_hunk_base_via_diff3_on_large_two_way_file():
    """php-history-0025 shape: a large file with two-way markers (empty
    marker_base_text) and no diff3_refined on the unit. Lazy diff3 on the
    stage blobs binds the hunk's own base by content, keeping the prompt
    small and keeping base-echo rejection meaningful."""
    prefix = "".join(f"head_{i} = {i}\n" for i in range(2500))
    suffix = "".join(f"tail_{i} = {i}\n" for i in range(2500))
    hunk_base = "    report(old_fmt, name)\n"
    hunk_cur = (
        "    if guard:\n"
        "        report(uninit_fmt, name)\n"
        "    else:\n"
        "        report(old_fmt, name)\n"
    )
    hunk_rep = (
        "    fmt = safe_fmt\n"
        "    report(fmt, name)\n"
    )
    woven = (
        "    if guard:\n"
        "        report(uninit_fmt, name)\n"
        "    else:\n"
        "        fmt = safe_fmt\n"
        "        report(fmt, name)\n"
    )
    stage_base = prefix + hunk_base + suffix
    stage_cur = prefix + hunk_cur + suffix
    stage_rep = prefix + hunk_rep + suffix
    marker_orig = (
        prefix
        + "<<<<<<< current\n" + hunk_cur
        + "=======\n" + hunk_rep
        + ">>>>>>> replayed\n"
        + suffix
    )
    u = ConflictUnit(
        session_id="s", step_index=1, path="m.py", unit_id="m.py:1:0",
        language="python",
        base=ConflictSide(label="BASE", text=stage_base, blob_oid="c" * 40),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=hunk_cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=hunk_rep),
        original_worktree_text=marker_orig,
        marker_span=(2500, 2500 + len(hunk_cur.splitlines())
                     + len(hunk_rep.splitlines()) + 2),
        marker_base_text="",
    )
    o = _route_orch([woven])
    out = o._both_rewrite_model_merge(
        "m.py", "python", stage_base,
        {"current": stage_cur, "replayed": stage_rep},
        stage_cur, "current", _ADJ, [(u, None)], marker_orig)
    assert out is not None and out[0] == "model_merge"
    assert len(o.resolution_engine.calls) == 1
    prompt = o.resolution_engine.calls[0]
    assert "head_0" not in prompt and "tail_2499" not in prompt
    assert "report(old_fmt, name)" in prompt
    assert "fmt = safe_fmt" in out[2] and "if guard:" in out[2]

    # Base-echo check uses the derived hunk base (not the whole stage file).
    o_echo = _route_orch([hunk_base])
    out_echo = o_echo._both_rewrite_model_merge(
        "m.py", "python", stage_base,
        {"current": stage_cur, "replayed": stage_rep},
        stage_cur, "current", _ADJ, [(u, None)], marker_orig)
    assert out_echo is None
    assert o_echo.journal.events[0][1]["reason"] == "not_a_weave"


def test_region_merge_omits_base_when_hunk_base_unavailable():
    """If no hunk base can be derived (whole-file blob, no marker base, no
    diff3_refined, and no stage sides), omit the BASE section instead of
    feeding the whole file."""
    whole_file_base = "".join(f"pad_{i} = {i}\n" for i in range(4000))
    o = _route_orch([_U1_WOVEN, _U2_WOVEN])
    units = _wf_units()
    for u in units:
        u.base = ConflictSide(label="BASE", text=whole_file_base,
                              blob_oid="d" * 40)
        u.marker_base_text = ""
    out = o._both_rewrite_model_merge(
        "m.py", "python", "", {},
        "buffer", "current", _ADJ, [(u, None) for u in units], "orig")
    assert out is not None and out[0] == "model_merge"
    assert len(o.resolution_engine.calls) == 1
    prompt = o.resolution_engine.calls[0]
    assert "pad_3999" not in prompt
    assert "BASE (the region's common ancestor):" not in prompt



def test_line_loss_event_carries_the_path_slot():
    """The loss event carries `path` in its payload only — its two
    seat-mates (the repair and the refusal events) pass `path=path` as
    the top-level event slot, and the slot readers (the routing
    dataset's per-row path column) read the slot, so a loss event
    folded into the routing rows with an empty path."""
    class _RecSlotsJ(_RecJ):
        """Records the emit kwargs (the top-level slots) alongside."""
        def __init__(self):
            super().__init__()
            self.slots = []

        def emit(self, et, payload=None, **k):
            self.slots.append(k)
            self.events.append((et, payload or {}))

    # the ambiguity shape: the both-sides line stays lost (no unique
    # adjacent site), so the loss event fires
    cur = "a = 1\nm = 2\nb = 3\na = 1\nm = 2\nb = 3\n"
    buf = "a = 1\nb = 3\na = 1\nb = 3\n"
    o = Orchestrator.__new__(Orchestrator)
    o.journal = _RecSlotsJ()
    o.step = 1
    o.git = _FakeGit({"x.py": buf.encode()})
    o._both_sides_line_check({"x.py": (cur.encode(), cur.encode())})
    (loss_slots,) = [k for k, (et, _p)
                     in zip(o.journal.slots, o.journal.events)
                     if et == "both_sides_line_loss"]
    assert loss_slots.get("path") == "x.py"
    assert loss_slots.get("step_index") == 1
