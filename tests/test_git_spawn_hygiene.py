"""Hand-rolled git spawns get the scrubbed environment and a shut stdin.

GitBackend strips GIT_DIR, GIT_WORK_TREE and the other git-context
variables from every spawn: a planted value re-homes the run at another
repository, with green preflights, because the environment beats `-C`. A
subprocess call that spells out its own git argv never passes through
that method, so nothing stripped anything for it, and a call that only
captured its output left stdin inherited — a parent pipe that never
closes held it until the timeout.

This census reads the source instead of intercepting a process. Every
subprocess call whose argv is a list beginning with the word git must
take an environment derived from session_git_env (plumbing_env composes
its stricter cut on that helper) and must close or capture stdin. The
walk is over every module under the package, so a seat added later is
held to the same two habits without being registered here.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

import capybase
from capybase.git_backend import session_git_env

SRC = Path(capybase.__file__).resolve().parent
SPAWN_METHODS = frozenset(
    {"run", "Popen", "call", "check_call", "check_output"})
SCRUBS = ("session_git_env", "plumbing_env")
SHUT_STDIN = ("DEVNULL", "PIPE")


def _text(node) -> str:
    return ast.unparse(node)


def _leads_with_git(node) -> bool:
    """A list or tuple literal whose first element is the word git."""
    if not isinstance(node, (ast.List, ast.Tuple)) or not node.elts:
        return False
    first = node.elts[0]
    return isinstance(first, ast.Constant) and first.value == "git"


def _contains(outer, node) -> bool:
    return any(child is node for child in ast.walk(outer))


def _scopes(node, functions, tree) -> list:
    """The function definitions enclosing ``node``, innermost first, and
    the module last. A method sits inside its class, so the candidates
    are every function in the module, not the module's direct children."""
    found = [fn for fn in functions if _contains(fn, node)]
    found.sort(key=lambda fn: (-fn.lineno, fn.end_lineno or 0))
    found.append(tree)
    return found


def _own_nodes(scope) -> list:
    """The nodes of one scope's own statements: a nested function, class
    or lambda is another scope, whatever name it binds."""
    found = []
    stack = list(ast.iter_child_nodes(scope))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda,
                          ast.ClassDef)):
            continue
        found.append(n)
        stack.extend(ast.iter_child_nodes(n))
    return found


def _values_bound_to(name: str, scopes) -> list:
    """What ``name`` is assigned in the scope that binds it: plain,
    augmented and annotated assignments whose whole target is that name.
    Scopes are innermost first, and the first that binds the name
    decides — an outer binding of the same name is shadowed, as Python
    sees it."""
    for scope in scopes:
        values = []
        for n in _own_nodes(scope):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 \
                    and isinstance(n.targets[0], ast.Name) \
                    and n.targets[0].id == name:
                values.append(n.value)
            elif isinstance(n, ast.AugAssign) \
                    and isinstance(n.target, ast.Name) \
                    and n.target.id == name:
                values.append(ast.BinOp(left=n.target, op=n.op, right=n.value))
            elif isinstance(n, ast.AnnAssign) \
                    and isinstance(n.target, ast.Name) \
                    and n.target.id == name and n.value is not None:
                values.append(n.value)
        if values:
            return values
    return []


def _is_git_argv(node, scopes, assumed=frozenset()) -> bool:
    """Whether the argv's first element is the word git, through a
    literal, a concatenation (the left operand holds the first element)
    and names bound in the enclosing scopes. A name met on the way
    down is assumed to lead with git — ``args = args + [...]`` extends
    the argv it was, and the name's other bindings still decide."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_git_argv(node.left, scopes, assumed)
    if isinstance(node, ast.Name):
        if node.id in assumed:
            return True
        bound = _values_bound_to(node.id, scopes)
        return bool(bound) and all(
            _is_git_argv(v, scopes, assumed | {node.id}) for v in bound)
    return _leads_with_git(node)


def _is_scrubbed_env(node, scopes) -> bool:
    text = _text(node)
    if any(scrub in text for scrub in SCRUBS):
        return True
    if isinstance(node, ast.Name):
        bound = _values_bound_to(node.id, scopes)
        return bool(bound) and all(
            any(scrub in _text(v) for scrub in SCRUBS) for v in bound)
    return False


def _is_spawn(call) -> bool:
    fn = call.func
    if isinstance(fn, ast.Attribute):
        return fn.attr in SPAWN_METHODS
    return isinstance(fn, ast.Name) and fn.id in SPAWN_METHODS


def violations(sources=None) -> list[tuple[str, int, list[str]]]:
    """Every git spawn that lacks a habit: its module, line, and what it
    lacks. ``sources`` are (path, module name) pairs; the default is
    every module under the package."""
    found = []
    pairs = sources if sources is not None else [
        (p, str(p.relative_to(SRC))) for p in sorted(SRC.rglob("*.py"))]
    for path, rel in pairs:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        functions = [fn for fn in ast.walk(tree)
                     if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not _is_spawn(call):
                continue
            if not call.args:
                continue
            scopes = _scopes(call, functions, tree)
            if not _is_git_argv(call.args[0], scopes):
                continue
            keywords = {kw.arg: kw.value for kw in call.keywords if kw.arg}
            lacks = []
            if "input" not in keywords and not (
                    "stdin" in keywords
                    and _text(keywords["stdin"]).endswith(SHUT_STDIN)):
                lacks.append("stdin")
            if "env" not in keywords or \
                    not _is_scrubbed_env(keywords["env"], scopes):
                lacks.append("env")
            if lacks:
                found.append((rel, call.lineno, lacks))
    return found


def test_every_literal_git_spawn_is_scrubbed_and_shut():
    bad = violations()
    assert not bad, "git spawns without the session env or a shut stdin: " \
        + "; ".join(f"{mod}:{line} lacks {' and '.join(lacks)}"
                    for mod, line, lacks in bad)


#: One module per case, each with one spawn. The census is a reading of
#: the source, so it is checked on sources written for it: every shape it
#: resolves, and the near-shapes that must not count. The package walk
#: itself stays open — nothing is registered.
CASES = [
    pytest.param(
        "import subprocess\n"
        "subprocess.run(['git', 'status'], capture_output=True)\n",
        ["stdin", "env"], id="bare"),
    pytest.param(
        "import os\n"
        "import subprocess\n"
        "env = dict(os.environ)\n"
        "subprocess.run(['git', 'log'], capture_output=True,\n"
        "               stdin=subprocess.DEVNULL, env=env)\n",
        ["env"], id="raw-environ-copy"),
    pytest.param(
        "import subprocess\n"
        "argv = ['git', 'diff']\n"
        "subprocess.Popen(argv, capture_output=True, env=session_git_env())\n",
        ["stdin"], id="argv-bound-to-a-name"),
    pytest.param(
        "import os\n"
        "import subprocess\n"
        "class C:\n"
        "    def m(self, repo):\n"
        "        env = dict(os.environ)\n"
        "        subprocess.run(['git', 'log'], capture_output=True,\n"
        "                       stdin=subprocess.DEVNULL, env=env)\n",
        ["env"], id="method-in-a-class"),
    pytest.param(
        "import subprocess\n"
        "def f(repo):\n"
        "    args = ['git', 'status']\n"
        "    args = args + ['--short']\n"
        "    args += ['-z']\n"
        "    subprocess.check_output(args, env=session_git_env())\n",
        ["stdin"], id="argv-extended-from-itself"),
    pytest.param(
        "import subprocess\n"
        "def f(repo):\n"
        "    subprocess.call(['git', '-C', repo] + ['log'],\n"
        "                    capture_output=True, env=session_git_env())\n",
        ["stdin"], id="literal-concatenated"),
    pytest.param(
        "import subprocess\n"
        "from capybase.git_backend import session_git_env\n"
        "env = 'bound at module level, to something else'\n"
        "def f(repo):\n"
        "    env = session_git_env()\n"
        "    env['GIT_INDEX_FILE'] = 'idx'\n"
        "    subprocess.run(['git', 'write-tree'], capture_output=True,\n"
        "                   stdin=subprocess.DEVNULL, env=env)\n",
        [], id="env-built-on-the-scrub-shadowing-a-module-binding"),
    pytest.param(
        "import subprocess\n"
        "from capybase.lookahead import plumbing_env\n"
        "def f(repo):\n"
        "    subprocess.run(['git', 'ls-files'], capture_output=True,\n"
        "                   stdin=subprocess.PIPE, env=plumbing_env())\n",
        [], id="plumbing-env"),
    pytest.param(
        "import subprocess\n"
        "from capybase.git_backend import session_git_env\n"
        "def f(repo):\n"
        "    subprocess.run(['git', 'patch-id'], input=b'',\n"
        "                   capture_output=True, env=session_git_env())\n",
        [], id="input-is-a-captured-stdin"),
    pytest.param(
        "import subprocess\n"
        "subprocess.run(['make'], capture_output=True)\n",
        [], id="not-git"),
    pytest.param(
        "import subprocess\n"
        "def f(repo):\n"
        "    cmd = ['make', '-C', repo]\n"
        "    subprocess.run(cmd, capture_output=True)\n",
        [], id="name-bound-to-a-non-git-argv"),
]


@pytest.mark.parametrize("source, lacks", CASES)
def test_the_census_judges_each_shape_it_reads(tmp_path, source, lacks):
    path = tmp_path / "case.py"
    path.write_text(source)
    if not lacks:
        assert violations([(path, "case.py")]) == []
        return
    ((rel, line, found),) = violations([(path, "case.py")])
    assert (rel, found) == ("case.py", lacks)
    assert source.splitlines()[line - 1].lstrip().startswith("subprocess."), \
        "the report names the spawn's own line"


def _commit_all(repo: Path) -> str:
    """One commit of everything in ``repo``, identity supplied on the
    command line; the commit's oid."""
    def git(*argv):
        r = subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t",
             "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
             *argv], capture_output=True, text=True, check=True,
            stdin=subprocess.DEVNULL, env=session_git_env())
        return r.stdout.strip()
    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "-m", "one")
    return git("rev-parse", "HEAD")


def test_a_planted_git_dir_does_not_rehome_a_hand_rolled_spawn(
        tmp_path, monkeypatch):
    """The habit the census demands, on a process. The environment beats
    `-C`: with GIT_DIR pointing at another repository, a hand-rolled
    spawn that names its repository by `-C` reads that other one unless
    the context variables were stripped first."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "f.txt").write_text("hello\n")
    oid = _commit_all(repo)
    other = tmp_path / "other"
    other.mkdir()
    (other / "g.txt").write_text("other\n")
    _commit_all(other)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    shown = subprocess.run(
        ["git", "-C", str(repo), "show", f"{oid}:f.txt"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
        env=session_git_env())
    assert shown.returncode == 0, shown.stderr
    assert shown.stdout == "hello\n"
