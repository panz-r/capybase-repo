"""2026-11-19 — the scenario miner's committer-identity law (the
cap-40 re-mine's blocker, found live).

RAISING THE SCENARIO CAP 20→40 required re-mining, and the first
re-mine attempt hard-failed immediately (_HardMineError, rc=128,
"rebase --onto failed ... lazy-fetch or internal failure") — but a
manual mirror of the walk under the DEFAULT environment sailed
through all 101 candidates. The bisect: the miner's s27-84 hermetic
env (GIT_CONFIG_GLOBAL=/dev/null) also nulls the user's committer
identity, and a rebase that RECREATES commits needs one — every
conflicted replay died at its first pick with "Please tell me who
you are" (82 of 101 merges; only fast-forward-clean rebases, which
recreate nothing, survived). The rc-128 message upstream blamed
lazy-fetch; the truth was identity.

The fix: synthetic author/committer identity via ENV vars (the
config-level isolation intact — no rebase.backend/gpgsign leakage;
none of the user's identity in the throwaway worktrees' commits).

Pins (parent-RED both): a real conflicted rebase under the miner's
env survives (rc 0/1, no identity error), and the env carries the
synthetic identity while keeping the s27-84 isolation keys.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _miner_module(monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "miner_identity", REPO / "scripts" / "mine_rebase_scenarios.py")
    M = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "miner_identity", M)
    spec.loader.exec_module(M)
    return M


def _conflicted_repo(d: Path):
    """A repo whose topic side rebases onto main with a CLEAN pick
    BEFORE the conflicted one — the pick order is the point: a clean
    pick makes the rebase RECREATE a commit (the identity-demanding
    moment; a conflicted-first pick stops before creating anything
    and passes even without identity — the live blocker's 708-commit
    sources always had clean picks first)."""
    d.mkdir(parents=True, exist_ok=True)

    def g(*a):
        subprocess.run(["git", "-C", str(d), *a], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    (d / "f.txt").write_text("line1\nline2\nline3\n")
    g("add", "f.txt")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "base")
    g("checkout", "-q", "-b", "topic")
    (d / "other.txt").write_text("clean addition\n")
    g("add", "other.txt")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "topic clean pick")
    (d / "f.txt").write_text("line1\nTOPIC\nline3\n")
    g("add", "f.txt")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "topic conflicting edit")
    g("checkout", "-q", "main")
    (d / "f.txt").write_text("line1\nMAIN\nline3\n")
    g("add", "f.txt")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "main edit")
    return d


def test_conflicted_rebase_survives_the_miner_env(tmp_path, monkeypatch):
    """THE LIVE BLOCKER'S PIN: a rebase that recreates a conflicted
    pick runs rc=1 (the mining path) under _git_env() — parent-RED:
    without the synthetic identity the same rebase dies rc=128 with
    'Please tell me who you are' (the misread-as-lazy-fetch death)."""
    M = _miner_module(monkeypatch)
    d = _conflicted_repo(tmp_path / "repo")
    env = M._git_env()
    # the env exactly as the miner ships it (the env-shape twin below
    # pins that the identity present IS the miner's synthetic one —
    # popping the keys here would strip the fix along with any leak)
    base = subprocess.run(
        ["git", "-C", str(d), "merge-base", "main", "topic"],
        capture_output=True, text=True, env=env).stdout.strip()
    rc = subprocess.run(
        ["git", "-C", str(d), "rebase", "--onto", "main", base,
         "topic"],
        capture_output=True, text=True, env=env)
    assert rc.returncode == 1, (rc.returncode, rc.stderr[-300:])
    assert "who you are" not in rc.stderr


def test_the_env_isolates_config_but_carries_identity(monkeypatch):
    """The s27-84 isolation keys stay AND the synthetic identity
    rides: GLOBAL=/dev/null + NOSYSTEM + LC_ALL + PAGER, plus the
    four identity vars naming the miner (never the user)."""
    M = _miner_module(monkeypatch)
    env = M._git_env()
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1"
    assert env["LC_ALL"] == "C"
    assert env["GIT_PAGER"] == "cat"
    assert env["GIT_AUTHOR_NAME"] == "capybase scenario miner"
    assert env["GIT_COMMITTER_EMAIL"] == "miner@capybase.invalid"


def test_the_language_gate_accepts_every_language_its_map_carries(monkeypatch):
    """The extension map and the parser's choices are two hand-kept lists
    in one script, and they drifted once: a language the map carried was
    missing from the choices, so a run naming it died in the parser while
    the map held its real mapping. Every mapped language is an accepted
    choice, and so is ``all``, which needs no mapping."""
    import ast
    import contextlib
    import io
    source = (REPO / "scripts" / "mine_rebase_scenarios.py").read_text()
    mapped = choices = None
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "_EXTS"
                for target in node.targets):
            mapped = set(ast.literal_eval(node.value))
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument" and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "--language"):
            listed = [ast.literal_eval(kw.value) for kw in node.keywords
                      if kw.arg == "choices"]
            assert len(listed) == 1
            choices = set(listed[0])
    assert mapped, "the miner's extension map was not found"
    assert choices, "the miner's --language choices were not found"
    assert mapped <= choices, mapped - choices
    assert "all" in choices
    M = _miner_module(monkeypatch)
    for language in sorted(mapped):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = M.main(["--dataset", "all", "--language", language, "--list"])
        assert rc == 0, language
