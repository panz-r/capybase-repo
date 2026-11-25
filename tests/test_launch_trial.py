"""A trial is a fresh run (2026-11-25): one results file holds one trial.

Rows of one trial were once resumed into a later one (``--skip-existing``
pointed at the earlier trial's file), and a toolchain-probe memo shared
through the home directory let a later trial classify a case from an earlier
trial's record instead of running its probe. Now every results row carries
its trial and the verdict rule it was graded under; a run never overwrites a
file that holds rows, appends only to its own trial's file under the same
rule, shares a flights directory only with its own trial, and keeps its probe
memo beside its results. ``scripts/launch_trial.sh`` gives every trial a
directory of its own and replays a trial's recorded launch on resume.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = REPO / "scripts" / "launch_trial.sh"


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load("live_eval_realworld_launch", "scripts/live_eval_realworld.py")

LAW = _M.VERDICT_LAW


def _row(trial="t1", law=LAW, id="synth-0001"):
    return {"id": id, "trial_id": trial, "verdict_law": law}


def _results(path: Path, rows) -> Path:
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def _stamp(flights: Path, trial, out, law=LAW):
    (flights / "trial.json").write_text(json.dumps({
        "trial_id": trial, "verdict_law": law, "out": str(out)}),
        encoding="utf-8")


# ---------------------------------------------------------------------------
# the launch is admitted to one results file, one trial, one rule
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("held", [None, "", "[]"])
def test_a_fresh_run_may_start_on_an_unused_results_file(tmp_path, held):
    out = tmp_path / "results.json"
    if held is not None:
        out.write_text(held, encoding="utf-8")
    trial, why, rows = _M._admit_launch(out, None, resuming=False)
    assert (why, rows) == ("", [])
    assert trial   # a fresh id: the run can only start a new trial


def test_a_fresh_run_never_overwrites_a_results_file_holding_rows(tmp_path):
    out = _results(tmp_path / "results.json", [_row()])
    trial, why, _ = _M._admit_launch(out, None, resuming=False)
    assert trial == ""
    assert why.startswith(str(out)) and "will not be overwritten" in why
    assert "--skip-existing" in why


def test_a_resume_loads_its_own_rows_under_its_own_trial(tmp_path):
    out = _results(tmp_path / "results.json", [_row(), _row(id="synth-0002")])
    trial, why, rows = _M._admit_launch(out, None, resuming=True)
    assert (trial, why) == ("t1", "")
    assert [r["id"] for r in rows] == ["synth-0001", "synth-0002"]


def test_a_resume_never_loads_rows_graded_under_another_rule(tmp_path):
    out = _results(tmp_path / "results.json",
                   [_row(law="similarity/2026-08-01")])
    trial, why, rows = _M._admit_launch(out, None, resuming=True)
    assert (trial, rows) == ("", [])
    assert "another verdict rule (similarity/2026-08-01;" in why
    assert f"grades under {LAW})" in why


def test_one_results_file_holds_one_trial(tmp_path):
    out = _results(tmp_path / "results.json",
                   [_row("t1"), _row("t2", id="synth-0002")])
    trial, why, _ = _M._admit_launch(out, None, resuming=True)
    assert trial == ""
    assert "more than one trial" in why


def test_rows_that_carry_no_trial_are_not_resumed(tmp_path):
    out = _results(tmp_path / "results.json", [_row(trial="")])
    trial, why, _ = _M._admit_launch(out, None, resuming=True)
    assert trial == "" and "more than one trial" in why


@pytest.mark.parametrize("held, fragment", [
    ("not json", "cannot be read as a results file"),
    ('{"id": "synth-0001"}', "not a results file this program wrote"),
    ('["synth-0001"]', "not a results file this program wrote"),
])
def test_a_file_that_is_not_a_results_file_is_refused(tmp_path, held,
                                                      fragment):
    out = tmp_path / "results.json"
    out.write_text(held, encoding="utf-8")
    for resuming in (False, True):
        trial, why, rows = _M._admit_launch(out, None, resuming=resuming)
        assert (trial, rows) == ("", [])
        assert fragment in why


def test_a_zero_byte_results_file_resumes_with_no_rows(tmp_path):
    out = tmp_path / "results.json"
    out.write_text("", encoding="utf-8")
    trial, why, rows = _M._admit_launch(out, None, resuming=True,
                                        trial_id="named")
    assert (trial, why, rows) == ("named", "", [])


# ---------------------------------------------------------------------------
# a named trial id
# ---------------------------------------------------------------------------

def test_a_fresh_launch_takes_the_named_trial_id(tmp_path):
    out = tmp_path / "results.json"
    trial, why, _ = _M._admit_launch(out, None, resuming=False,
                                     trial_id="named")
    assert (trial, why) == ("named", "")


def test_a_named_id_that_contradicts_the_rows_is_another_launch(tmp_path):
    out = _results(tmp_path / "results.json", [_row("t1")])
    trial, why, _ = _M._admit_launch(out, None, resuming=True,
                                     trial_id="named")
    assert trial == ""
    assert "holds the rows of trial t1" in why and "named trial named" in why


def test_a_relaunch_before_its_first_row_takes_the_flights_stamps_trial(
        tmp_path):
    out = tmp_path / "results.json"
    flights = tmp_path / "flights"
    (flights / "flights" / "synth-0001").mkdir(parents=True)
    _stamp(flights, "s1", out)
    trial, why, rows = _M._admit_launch(out, flights, resuming=True)
    assert (trial, why, rows) == ("s1", "", [])
    # ...and the stamp's own id is what a named launch must repeat
    trial2, why2, _ = _M._admit_launch(out, flights, resuming=True,
                                       trial_id="named")
    assert trial2 == "" and "holds the flights of trial s1" in why2


def test_a_stamp_written_for_another_results_file_names_nothing(tmp_path):
    out = tmp_path / "results.json"
    flights = tmp_path / "flights"
    (flights / "flights" / "synth-0001").mkdir(parents=True)
    _stamp(flights, "s1", tmp_path / "other.json")
    trial, why, _ = _M._admit_launch(out, flights, resuming=True,
                                     trial_id="named")
    # the directory belongs to trial s1, not to this launch
    assert trial == "" and "belongs to another trial (s1" in why


# ---------------------------------------------------------------------------
# the flights directory belongs to one trial
# ---------------------------------------------------------------------------

def test_an_untouched_flights_directory_is_admitted(tmp_path):
    flights = tmp_path / "flights"
    for made in (False, True):
        if made:
            flights.mkdir()
        trial, why, _ = _M._admit_launch(tmp_path / "results.json",
                                         flights, resuming=False,
                                         trial_id="named")
        assert (trial, why) == ("named", "")


def test_flights_with_no_stamp_are_never_mixed_in(tmp_path):
    flights = tmp_path / "flights"
    (flights / "flights" / "synth-0001").mkdir(parents=True)
    trial, why, _ = _M._admit_launch(tmp_path / "results.json", flights,
                                     resuming=False, trial_id="named")
    assert trial == "" and "carries no trial stamp" in why


def test_another_trials_flights_directory_is_refused(tmp_path):
    flights = tmp_path / "flights"
    flights.mkdir()
    _stamp(flights, "s1", tmp_path / "results.json")
    trial, why, _ = _M._admit_launch(tmp_path / "results.json", flights,
                                     resuming=False, trial_id="named")
    assert trial == "" and "belongs to another trial (s1" in why


def test_the_stamps_own_trial_is_admitted_under_the_same_rule(tmp_path):
    out = tmp_path / "results.json"
    flights = tmp_path / "flights"
    (flights / "flights" / "synth-0001").mkdir(parents=True)
    _stamp(flights, "s1", out)
    trial, why, _ = _M._admit_launch(out, flights, resuming=True,
                                     trial_id="s1")
    assert (trial, why) == ("s1", "")
    # a stamp written under another verdict rule is not this trial's
    _stamp(flights, "s1", out, law="similarity/2026-08-01")
    trial, why, _ = _M._admit_launch(out, flights, resuming=True,
                                     trial_id="s1")
    assert trial == "" and "belongs to another trial" in why


# ---------------------------------------------------------------------------
# a case child belongs to its parent's trial
# ---------------------------------------------------------------------------
# A trial of more than one case runs each case in a child process that
# re-executes the program with the parent's flags and a temporary results
# file. The child passes the same admission its parent did: with the
# parent's flights directory, it is admitted only under the parent's trial
# id; and its memo is the trial's, not a temporary one.

def _child_case():
    return _M.Case(id="synth-0001", path="src/a.py", language="python",
                   dataset="synth-history", base="", current="",
                   replayed="", expected_resolved="x = 1\n",
                   marker_original="")


def _spawned_child(monkeypatch, parent_argv):
    import subprocess
    from types import SimpleNamespace as NS
    seen = {}

    class _Proc:
        returncode = 0

    def _fake_run(cmd, env, preexec_fn, timeout):
        seen["cmd"], seen["env"] = cmd, env
        out = Path(cmd[cmd.index("--out") + 1])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps([_row(trial="t1", id="synth-0001") | {
            "language": "python", "dataset": "synth-history"}]),
            encoding="utf-8")
        return _Proc()

    monkeypatch.setattr(subprocess, "run", _fake_run)
    monkeypatch.setattr(sys, "argv", ["live_eval_realworld.py", *parent_argv])
    monkeypatch.setattr(_M, "_TRIAL_ID", "t1")
    row, death = _M._run_case_isolated_child(
        _child_case(), NS(case_timeout=2300))
    assert death == "" and row is not None
    return seen, row


def _parent_argv(trial_dir):
    """A parent launch that minted its own trial id: its argv names none."""
    return ["--provider", "p", "--out", str(trial_dir / "results.json"),
            "--preserve-flights", str(trial_dir / "flights"),
            "--case", "synth-0001"]


def test_a_case_child_is_launched_into_its_parents_trial(tmp_path,
                                                         monkeypatch):
    results = tmp_path / "results.json"
    monkeypatch.setattr(_M, "_ERA_MEMO_PATH",
                        tmp_path / "results.era_memo.json")
    monkeypatch.setattr(sys, "argv", ["live_eval_realworld.py",
                                      *_parent_argv(tmp_path)])
    monkeypatch.setattr(_M, "_TRIAL_ID", "t1")
    seen, row = _spawned_child(monkeypatch, _parent_argv(tmp_path))
    cmd = seen["cmd"]
    assert cmd[-6:-4] == ["--case", "synth-0001"]
    assert cmd[-2:] == ["--trial-id", "t1"]
    assert cmd.count("--trial-id") == 1
    assert "--skip-existing" not in cmd and str(results) not in cmd
    assert seen["env"]["CAPYBASE_CASE_CHILD"] == "1"
    assert seen["env"]["CAPYBASE_ERA_MEMO"] == str(
        tmp_path / "results.era_memo.json")
    # the row the child wrote comes back under the trial's id
    assert (row.id, row.trial_id, row.verdict_law) == ("synth-0001", "t1", LAW)
    # the child's own admission, with the parent's directory and id, holds
    flights = tmp_path / "flights"
    flights.mkdir()
    _M._stamp_flights(flights, "t1", results)
    child_out = Path(cmd[cmd.index("--out") + 1])
    trial, why, _ = _M._admit_launch(child_out, flights, resuming=False,
                                     trial_id=cmd[-1])
    assert (trial, why) == ("t1", "")


def test_a_named_parent_id_in_the_argv_does_not_reach_the_child_twice(
        tmp_path, monkeypatch):
    seen, _ = _spawned_child(monkeypatch,
                             [*_parent_argv(tmp_path), "--trial-id", "old"])
    # the id the parent holds wins: its argv may name an earlier launch's
    cmd = seen["cmd"]
    assert cmd.count("--trial-id") == 1 and cmd[-2:] == ["--trial-id", "t1"]


def test_the_memo_lives_beside_the_results_file_unless_handed(
        tmp_path, monkeypatch):
    monkeypatch.delenv("CAPYBASE_ERA_MEMO", raising=False)
    out = tmp_path / "results.json"
    assert _M._era_memo_path_for(out) == tmp_path / "results.era_memo.json"
    monkeypatch.setenv("CAPYBASE_ERA_MEMO", "/var/tmp/parent.era_memo.json")
    assert _M._era_memo_path_for(out) == Path("/var/tmp/parent.era_memo.json")


def test_the_handed_memo_name_is_one_the_launch_gate_knows():
    # the program refuses an unknown CAPYBASE_* variable: a child handed
    # its trial's memo under an unknown name would be refused at launch
    assert "CAPYBASE_ERA_MEMO" in _M._known_env_names()


def test_only_the_parent_stamps_the_flights_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("CAPYBASE_CASE_CHILD", raising=False)
    flights = tmp_path / "flights"
    flights.mkdir()
    _M._stamp_flights(flights, "t1", tmp_path / "results.json")
    assert _M._flights_dir_trial(flights) == {
        "trial_id": "t1", "verdict_law": LAW,
        "out": str(tmp_path / "results.json")}
    # a case child's results file is temporary: the stamp keeps naming
    # the trial's real one
    monkeypatch.setenv("CAPYBASE_CASE_CHILD", "1")
    _M._stamp_flights(flights, "t1", tmp_path / "capy-case-out-x" / "row.json")
    assert _M._flights_dir_trial(flights)["out"] == str(
        tmp_path / "results.json")


# ---------------------------------------------------------------------------
# what a trial leaves on its rows, and what it reads from the machine
# ---------------------------------------------------------------------------

def test_every_row_carries_its_trial_and_the_verdict_rule(monkeypatch):
    monkeypatch.setattr(_M, "_TRIAL_ID", "20261125-120000-ab12cd34")
    row = _M._stamp_row(_M.CaseResult(
        id="synth-0001", language="c", dataset="synth-history"))
    assert (row.trial_id, row.verdict_law) == (
        "20261125-120000-ab12cd34", LAW)
    # the rule is a pinned, dated string: changing what decides a verdict
    # changes it, and rows graded under the old rule stop being resumed
    assert LAW == "resolved+built+registered-suite-passed/2026-11-25"
    ids = {_M._new_trial_id() for _ in range(50)}
    assert len(ids) == 50


def test_the_probe_memo_is_this_trials_own(tmp_path):
    # outside a trial there is no memo at all: the default is not a file in
    # the home directory that every run would share
    assert _M._ERA_MEMO_PATH is None
    assert _M._era_memo_load() == {}
    _M._era_memo_store("synth-0001", {"class": "era"})   # writes nothing
    # in a trial the memo sits beside the trial's results file
    memo = tmp_path / "results.era_memo.json"
    memo.write_text(json.dumps({"synth-0002": {"class": "toolchain"}}),
                    encoding="utf-8")
    _M._ERA_MEMO_PATH = memo
    try:
        assert set(_M._era_memo_load()) == {"synth-0002"}
        _M._era_memo_store("synth-0001", {"class": "era"})
        assert set(json.loads(memo.read_text(encoding="utf-8"))) == {
            "synth-0001", "synth-0002"}
    finally:
        _M._ERA_MEMO_PATH = None


# ---------------------------------------------------------------------------
# the program itself: the refusal comes before anything else happens
# ---------------------------------------------------------------------------

def _program(*argv):
    # a clean CAPYBASE_* environment: the program refuses unknown ones
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("CAPYBASE_")}
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / "live_eval_realworld.py"),
         *argv], capture_output=True, text=True, cwd=str(REPO), env=env,
        timeout=120)


def test_the_program_refuses_to_overwrite_a_results_file(tmp_path):
    out = _results(tmp_path / "results.json", [_row()])
    before = out.read_bytes()
    r = _program("--out", str(out))
    assert r.returncode == 2, r.stdout + r.stderr
    assert "REFUSED:" in r.stderr and "will not be overwritten" in r.stderr
    assert out.read_bytes() == before   # untouched


def test_the_program_refuses_to_resume_rows_of_another_rule(tmp_path):
    out = _results(tmp_path / "results.json", [_row(law="similarity/old")])
    before = out.read_bytes()
    r = _program("--out", str(out), "--skip-existing")
    assert r.returncode == 2, r.stdout + r.stderr
    assert "another verdict rule" in r.stderr
    assert out.read_bytes() == before


# ---------------------------------------------------------------------------
# the launcher: a directory per trial, a recorded launch, an exact resume
# ---------------------------------------------------------------------------

PREFLIGHT_STUB = (
    "import sys\n"
    "if 'no-such-provider' in sys.argv:\n"
    "    print('PREFLIGHT REFUSED (stub)')\n"
    "    sys.exit(1)\n"
    "print('[PASS] stub')\n")

#: A stand-in for the interpreter. The launcher reads and writes a trial's
#: record through short programs on stdin or ``-c``, so those run for real;
#: the trial program's invocation is recorded, with the scratch environment
#: it was given.
PYTHON_STUB = """#!/bin/sh
if [ "$1" = "-c" ] || [ "$1" = "-" ]; then exec "$REAL_PY" "$@"; fi
printf '%s\\n' "$@" > "$RECORD/argv.txt"
env | grep -E '^(TMPDIR|CAPYBASE_WORKTREE_DIR)=' > "$RECORD/env.txt"
exit 7
"""


@pytest.fixture
def launch(tmp_path):
    root = tmp_path / "trials"
    pre = tmp_path / "preflight.py"
    pre.write_text(PREFLIGHT_STUB)
    py = tmp_path / "python-stub"
    py.write_text(PYTHON_STUB)
    py.chmod(0o755)
    record = tmp_path / "record"

    def run(*argv, dry=False, trial_id=None):
        record.mkdir(exist_ok=True)
        for f in record.iterdir():
            f.unlink()
        env = dict(os.environ, TRIAL_ROOT=str(root), PREFLIGHT=str(pre),
                   PYTHON=str(py), REAL_PY=sys.executable, RECORD=str(record))
        env.pop("DRY_RUN", None)
        env.pop("TRIAL_ID", None)
        if dry:
            env["DRY_RUN"] = "1"
        if trial_id:
            env["TRIAL_ID"] = trial_id
        return subprocess.run([str(LAUNCHER), *argv], capture_output=True,
                              text=True, env=env, timeout=120), record

    def trials():
        return sorted(p for p in root.iterdir()) if root.exists() else []

    def recorded(record):
        """What the launcher invoked: the program's path, then its flags."""
        return (record / "argv.txt").read_text().splitlines()

    return run, trials, recorded


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _git(*args):
    return subprocess.run(["git", "-C", str(REPO), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


#: The recorded invocation's shape: the program, then four flags of a value
#: each, then the trial's own arguments.
FLAGS = slice(1, 9)


def test_a_new_trial_gets_a_directory_of_its_own(launch):
    run, trials, recorded = launch
    r, record = run("prov-a", "--case", "synth-0001", "--case-timeout", "900")
    assert r.returncode == 7, r.stdout + r.stderr   # the trial's own exit
    (trial,) = trials()
    rec = _read(trial / "launch.json")
    tid = rec["trial_id"]
    assert trial.name == tid
    assert (rec["provider"], rec["argv"]) == (
        "prov-a", ["--case", "synth-0001", "--case-timeout", "900"])
    # the tree the trial runs on is part of its record
    assert rec["commit"] == _git("rev-parse", "HEAD")
    assert rec["tree_dirty"] == bool(_git("status", "--porcelain",
                                          "--untracked-files=no"))
    argv = recorded(record)
    assert argv == [
        str(REPO / "scripts" / "live_eval_realworld.py"),
        "--provider", "prov-a", "--trial-id", tid,
        "--out", str(trial / "results.json"),
        "--preserve-flights", str(trial / "flights"),
        "--case", "synth-0001", "--case-timeout", "900"]
    # the trial's scratch is in its directory, never on the RAM-backed /tmp
    env = dict(line.split("=", 1) for line in
               (record / "env.txt").read_text().splitlines())
    assert env == {"TMPDIR": f"{trial}/tmp",
                   "CAPYBASE_WORKTREE_DIR": f"{trial}/worktrees"}
    assert sorted(p.name for p in trial.iterdir()) == [
        "flights", "launch.json", "log.txt", "preflight.txt", "tmp",
        "worktrees"]
    assert "[PASS] stub" in (trial / "preflight.txt").read_text()
    assert f"trial {tid}:" in r.stdout and "rc=7" in r.stdout
    assert f"--resume {trial}" in r.stdout


def test_two_launches_never_share_a_directory(launch):
    run, trials, _ = launch
    for _ in range(2):
        r, _ = run("prov-a")
        assert r.returncode == 7, r.stdout + r.stderr
    a, b = trials()
    assert a != b
    assert (_read(a / "launch.json")["trial_id"]
            != _read(b / "launch.json")["trial_id"])


@pytest.mark.parametrize("owned", [
    "--out", "--preserve-flights", "--skip-existing", "--trial-id"])
def test_the_launchers_own_flags_are_refused(launch, owned):
    run, trials, _ = launch
    r, _ = run("prov-a", owned, "x")
    assert r.returncode == 2
    assert f"REFUSED: {owned} is the launcher's" in r.stderr
    assert trials() == []


def test_resume_replays_the_recorded_launch(launch):
    run, trials, recorded = launch
    r, record = run("prov-a", "--case", "synth-0001", "--case-timeout", "900")
    assert r.returncode == 7, r.stdout + r.stderr
    (trial,) = trials()
    tid = _read(trial / "launch.json")["trial_id"]
    first = recorded(record)
    # the trial ran partway: its log and its results file hold this trial's own
    (trial / "log.txt").write_text("the first launch's output\n")
    _results(trial / "results.json", [_row(trial=tid)])

    r, record = run("--resume", str(trial))
    assert r.returncode == 7, r.stdout + r.stderr
    # the same launch under the same trial id, with the resume flag added
    again = recorded(record)
    assert again == [*first[:FLAGS.stop], "--skip-existing",
                     *first[FLAGS.stop:]]
    assert again[4] == tid
    assert trials() == [trial]   # no second directory, no second trial
    # the earlier part of the trial's log is kept
    assert (trial / "log.txt").read_text().startswith(
        "the first launch's output\n")


def test_resume_refuses_anything_beside_the_trial_directory(launch):
    run, trials, _ = launch
    r, _ = run("prov-a")
    assert r.returncode == 7, r.stdout + r.stderr
    (trial,) = trials()
    r, record = run("--resume", str(trial), "--case", "synth-0002")
    assert r.returncode == 2 and "exactly one argument" in r.stderr
    r, record = run("--resume")
    assert r.returncode == 2 and "exactly one argument" in r.stderr
    # a refused resume launches nothing
    assert not (record / "argv.txt").exists()


def test_resume_refuses_a_directory_that_is_not_a_trial(launch, tmp_path):
    run, _, _ = launch
    r, _ = run("--resume", str(tmp_path))
    assert r.returncode == 2 and "no launch.json" in r.stderr


def test_a_refusing_preflight_creates_no_trial(launch):
    run, trials, recorded = launch
    r, record = run("no-such-provider")
    assert r.returncode == 1
    assert "PREFLIGHT REFUSED (stub)" in r.stdout
    assert "== trial" not in r.stdout
    assert trials() == [] and not (record / "argv.txt").exists()


def test_a_directory_that_exists_is_never_taken_as_a_new_trial(launch):
    run, trials, _ = launch
    r, _ = run("prov-a", trial_id="named")
    assert r.returncode == 7, r.stdout + r.stderr
    assert [t.name for t in trials()] == ["named"]
    # a second launch under the same name is another trial: refused, and
    # the first trial's record is left as it was
    before = (trials()[0] / "launch.json").read_bytes()
    r, _ = run("prov-b", trial_id="named")
    assert r.returncode == 2 and "already exists" in r.stderr
    assert [t.name for t in trials()] == ["named"]
    assert (trials()[0] / "launch.json").read_bytes() == before


def test_a_named_trial_resumes_under_its_own_name(launch):
    run, trials, recorded = launch
    r, _ = run("prov-a", "--case", "synth-0001", trial_id="named")
    assert r.returncode == 7, r.stdout + r.stderr
    # the resume does not re-derive the name: the record's id is the trial's
    r, record = run("--resume", str(trials()[0]))
    assert r.returncode == 7, r.stdout + r.stderr
    assert recorded(record)[4] == "named"


def test_dry_run_prints_the_launch_and_creates_nothing(launch):
    run, trials, _ = launch
    r, _ = run("prov-a", "--case", "synth-0001", dry=True)
    assert r.returncode == 0, r.stdout + r.stderr
    shown = " ".join(r.stdout.split())
    assert "DRY_RUN: trial" in shown
    for fragment in ("--trial-id", "--preserve-flights", "TMPDIR=",
                     "CAPYBASE_WORKTREE_DIR=", "--case synth-0001",
                     "--provider prov-a"):
        assert fragment in shown
    assert trials() == []


def test_no_provider_is_a_usage_error(launch):
    run, trials, _ = launch
    r, _ = run()
    assert r.returncode == 2 and "usage:" in r.stderr
    assert trials() == []
