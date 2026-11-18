"""M9 / SA18 (S29-313f, M9-Y): THE SEMANTIC REGRESSION CORPUS
— every discovered real semantic failure becomes a PERMANENT
fixture (S, R, T, bad C, the minimal counterexample, the
acceptable resolution): a growing benchmark of ACTUAL Capybase
failure modes, replayable against every future version of the
system.

THE LAYOUT (the module note's): a root directory (the default
is /var/tmp/capybase-semantic-corpus), one directory per case
—

    <root>/<case_id>/
      meta.json          the case id, notes, the minimal
                         counterexample (SA6's dict form)
      s/  r/  t/         the three histories' trees
      bad_c/             the candidate that fumbled
      resolution/        the acceptable resolution's tree

— plain files, no ODB dependency: the fixture outlives the
repo it came from. meta.json is DETERMINISTIC (sorted keys, no
timestamps): adding the same case twice writes byte-identical
bytes, and the corpus replays against any future system.

THE IDENTITY RULE: a case id IS its fixture — re-adding the
same case with the same content is a no-op (idempotent;
rediscovery is not a new failure), and re-adding with DIFFERENT
content is REJECTED (silent overwrite would launder what a
case means). Case ids and tree paths are traversal-safe (no
absolute paths, no '..' — the P72 escape class, held at the
store's own door).

THE REPLAY SEAM: materialize_case rebuilds a real repository
from a fixture (S committed, R on a branch, T on main, the bad
candidate on its own branch) and returns the four oids — the
consumer side of the benchmark: run the current system against
every fixture and the counterexample must be rediscovered.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from capybase.counterexample import Counterexample
from capybase.adapters.lsp import _run_bounded  # RR58-21

#: the default corpus root (the module note's path)
DEFAULT_CORPUS_ROOT = "/var/tmp/capybase-semantic-corpus"

_CASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _safe_case_id(case_id: str) -> str:
    if not isinstance(case_id, str) \
            or not _CASE_ID_RE.match(case_id) \
            or ".." in case_id:
        raise ValueError(
            f"case id {case_id!r} is not store-safe (letters, "
            f"digits, dot, dash, underscore; no traversal)")
    return case_id


def _safe_tree(tree: dict) -> dict:
    """A tree is path -> text, RELATIVE and traversal-free —
    the fixture writes inside its own directory only."""
    if not isinstance(tree, dict) or not tree:
        raise ValueError(
            "a fixture tree is a non-empty {path: text} dict")
    out = {}
    for path, text in tree.items():
        if not isinstance(path, str) or not path \
                or path.startswith("/") or ".." in \
                Path(path.replace("\\", "/")).parts:
            raise ValueError(
                f"tree path {path!r} is not relative-and-safe")
        if not isinstance(text, str):
            raise ValueError(
                f"tree path {path!r} content must be text, got "
                f"{type(text).__name__}")
        out[path.replace("\\", "/")] = text
    return out


def snapshot_tree(git, oid: str) -> dict:
    """Capture a live tree as {path: text} — the fixture's
    durable form, straight from the ODB."""
    # RR19-60: -z — NUL-separated RAW paths. The default ls-tree quoting
    # octal-escapes and double-quotes non-ASCII paths, and git show
    # cannot resolve the quoted form — a UTF-8 filename killed the
    # snapshot at the cat-file read.
    res = git._run(["ls-tree", "-r", "--name-only", "-z", oid],
                   what="corpus snapshot: ls-tree")
    if not res.ok:
        raise ValueError(
            f"the tree {oid[:12]} did not read: "
            f"{res.stderr.strip()[:200]}")
    tree: dict = {}
    for path in res.stdout.split("\0"):
        if not path:
            continue
        show = git._run(["show", f"{oid}:{path}"],
                        what="corpus snapshot: cat-file")
        if not show.ok:
            raise ValueError(
                f"the blob {oid[:12]}:{path} did not read")
        text = show.stdout
        # the corpus stores TEXT trees: a binary blob would be
        # silently mangled by the text read (the review's probe:
        # 10 bytes came back as 9 chars) and the fixture would
        # not round-trip the behavior it claims to preserve
        if "\x00" in text:
            raise ValueError(
                f"the blob {oid[:12]}:{path} is binary — the "
                f"corpus stores text trees; a binary fixture "
                f"cannot replay byte-for-byte")
        # RR35-08: the OLD encode guard here was provably dead —
        # the text arrives replace-decoded (git_backend's stdout
        # decode), so .encode("utf-8") can never fail and a Latin-1
        # smart quote (no NUL, invalid UTF-8) passed BOTH checks and
        # was stored as U+FFFD: the fixture silently failed to
        # round-trip the behavior it claims to preserve. The honest
        # signal at the decoded seat: a REPLACEMENT CHARACTER means
        # the decode replaced something — refuse with the path named.
        if "\ufffd" in text:
            raise ValueError(
                f"the blob {oid[:12]}:{path} did not decode as "
                f"text (non-UTF-8 bytes became U+FFFD) — the "
                f"corpus stores text trees")
        tree[path] = text
    return tree


@dataclass(frozen=True)
class CaseFixture:
    """One stored case, loaded whole: the five trees, the
    minimal counterexample, and the case's notes (part of the
    fixture's identity — a case id IS its fixture, notes
    included)."""

    case_id: str
    s_tree: dict
    r_tree: dict
    t_tree: dict
    bad_c_tree: dict
    resolution_tree: dict
    counterexample: dict
    notes: str = ""

    def to_meta(self) -> dict:
        meta = {
            "case_id": self.case_id,
            "counterexample": self.counterexample,
            "layout": ["s", "r", "t", "bad_c", "resolution"],
        }
        if self.notes:
            meta["notes"] = self.notes
        return meta


class SemanticCorpus:
    """The permanent fixture store. Adding is idempotent on
    identical content and refuses a conflicting overwrite;
    loading returns the whole fixture; materializing rebuilds
    a live repository for replay."""

    def __init__(self, root):
        self.root = Path(root)

    def _case_dir(self, case_id: str) -> Path:
        return self.root / _safe_case_id(case_id)

    def case_ids(self) -> list:
        if not self.root.is_dir():
            return []
        return sorted(
            p.name for p in self.root.iterdir()
            if p.is_dir() and (p / "meta.json").is_file())

    def __len__(self) -> int:
        return len(self.case_ids())

    def _write_tree(self, directory: Path, tree: dict) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for path, text in sorted(tree.items()):
            target = directory / path
            target.parent.mkdir(parents=True, exist_ok=True)
            # RR19-60: the write/read pair is utf-8 (an LC_ALL=C runner
            # would UnicodeEncodeError on non-ASCII fixtures at write
            # and mangle them at read)
            target.write_text(text, encoding="utf-8")

    def _read_tree(self, directory: Path) -> dict:
        tree = {}
        if not directory.is_dir():
            return tree
        for path in sorted(
                p.relative_to(directory).as_posix()
                for p in directory.rglob("*") if p.is_file()):
            tree[path] = (directory / path).read_text(encoding="utf-8")
        return tree

    def add_case(self, *, case_id: str, s_tree: dict,
                 r_tree: dict, t_tree: dict, bad_c_tree: dict,
                 resolution_tree: dict,
                 counterexample: Counterexample,
                 notes: str = "") -> str:
        """Store one failure permanently. Returns 'stored' or
        'present' (the idempotent no-op); a conflicting
        overwrite raises — a case id IS its fixture."""
        trees = {
            "s": _safe_tree(s_tree),
            "r": _safe_tree(r_tree),
            "t": _safe_tree(t_tree),
            "bad_c": _safe_tree(bad_c_tree),
            "resolution": _safe_tree(resolution_tree),
        }
        if not isinstance(counterexample, Counterexample):
            raise ValueError(
                "the corpus stores Counterexamples, got "
                f"{type(counterexample).__name__}")
        if not isinstance(notes, str):
            raise ValueError("notes must be text")
        directory = self._case_dir(case_id)
        if (directory / "meta.json").is_file():
            existing = self.load_case(case_id)
            same = (existing.s_tree == trees["s"]
                    and existing.r_tree == trees["r"]
                    and existing.t_tree == trees["t"]
                    and existing.bad_c_tree == trees["bad_c"]
                    and existing.resolution_tree
                    == trees["resolution"]
                    and existing.counterexample
                    == counterexample.to_dict()
                    and existing.notes == notes)
            if not same:
                raise ValueError(
                    f"case {case_id!r} already exists with "
                    f"DIFFERENT content — a case id is its "
                    f"fixture; choose a new id or inspect the "
                    f"conflict")
            return "present"
        fixture = CaseFixture(
            case_id=_safe_case_id(case_id),
            counterexample=counterexample.to_dict(),
            s_tree=trees["s"], r_tree=trees["r"],
            t_tree=trees["t"], bad_c_tree=trees["bad_c"],
            resolution_tree=trees["resolution"],
            notes=notes)
        self._write_tree(directory / "s", trees["s"])
        self._write_tree(directory / "r", trees["r"])
        self._write_tree(directory / "t", trees["t"])
        self._write_tree(directory / "bad_c", trees["bad_c"])
        self._write_tree(directory / "resolution",
                         trees["resolution"])
        (directory / "meta.json").write_text(
            json.dumps(fixture.to_meta(), sort_keys=True,
                       indent=1),
            encoding="utf-8")
        return "stored"

    def load_case(self, case_id: str) -> CaseFixture:
        """Load one stored case whole."""
        directory = self._case_dir(case_id)
        if not (directory / "meta.json").is_file():
            raise ValueError(
                f"the corpus has no case {case_id!r}")
        meta = json.loads(
            (directory / "meta.json").read_text(
                encoding="utf-8"))
        # the meta's identity must agree with its directory —
        # a moved case (or a tampered meta) would silently
        # mislabel the fixture (the review's probe: directory
        # 'renamed-case' loaded as case_id 'c1')
        if meta.get("case_id") != _safe_case_id(case_id):
            raise ValueError(
                f"the fixture at {case_id!r} carries meta "
                f"case_id {meta.get('case_id')!r} — a moved or "
                f"tampered case mislabels itself and is "
                f"refused")
        counterexample = meta.get("counterexample")
        if not isinstance(counterexample, dict):
            raise ValueError(
                f"case {case_id!r}'s meta carries no "
                f"counterexample — the fixture is garbled")
        # the store is not a bypass around the artifact's own
        # invariants: the counterexample revalidates on load
        Counterexample.from_dict(counterexample)
        notes = meta.get("notes", "")
        if not isinstance(notes, str):
            raise ValueError(
                f"case {case_id!r}'s meta carries garbled notes"
                f" ({type(notes).__name__}) — the fixture is "
                f"refused")
        # RR35-09: the read side mirrors the writer's tree contract
        # (_safe_tree: a fixture tree is a NON-EMPTY {path: text}
        # dict) — _read_tree returns {} for a missing directory, so a
        # tmp-cleaner that removed the tree files while keeping
        # meta.json materialized EMPTY commits and the replay
        # "rediscovered" against an empty repository: corrupted input
        # laundered into an affirmative benchmark result, under the
        # "the store is not a bypass" law's own banner.
        trees = {
            "s": self._read_tree(directory / "s"),
            "r": self._read_tree(directory / "r"),
            "t": self._read_tree(directory / "t"),
            "bad_c": self._read_tree(directory / "bad_c"),
            "resolution": self._read_tree(
                directory / "resolution"),
        }
        for _leg, _tree in trees.items():
            if not _tree:
                raise ValueError(
                    f"case {case_id!r}'s {_leg} tree is empty or "
                    f"missing — the fixture is garbled")
        return CaseFixture(
            case_id=meta.get("case_id", case_id),
            s_tree=trees["s"],
            r_tree=trees["r"],
            t_tree=trees["t"],
            bad_c_tree=trees["bad_c"],
            resolution_tree=trees["resolution"],
            counterexample=counterexample,
            notes=notes)

    def materialize_case(self, case_id: str, repo_path) -> dict:
        """Rebuild a live repository from the fixture: S
        committed on main, R on a branch, T advancing main, the
        bad candidate on its own branch. Returns the four oids
        plus the resolution's tree — the replay's inputs."""
        fixture = self.load_case(case_id)
        repo = Path(repo_path)
        # a materialize CLEARS the target before each commit —
        # refusing a non-empty directory is the only honest
        # contract (the review's probe: user data was deleted
        # without a word)
        if repo.exists():
            strays = [p for p in repo.iterdir()
                      if p.name != ".git"]
            if strays:
                raise ValueError(
                    f"materialize_case refuses the non-empty "
                    f"directory {repo} — the rebuild clears it; "
                    f"point the replay at a fresh path")
        repo.mkdir(parents=True, exist_ok=True)

        def run(*args):
            # the house hermetic-git idiom (rewind_replay /
            # counterfactual_probe): the identity rides -c flags
            # — a clean CI container with no ~/.gitconfig would
            # crash the very first commit ('Author identity
            # unknown', probed exit 128 — the fixture must
            # materialize from the corpus alone) — and the
            # pinned, scrubbed env keeps the run context fully
            # determined by cwd and these flags.
            from capybase.adapters.lsp import _run_bounded
            from capybase.lookahead import plumbing_env
            # RR58-21: the session-kill law with the check=True
            # contract preserved (an expiry raises the same
            # CalledProcessError a failure would).
            _p, _exp = _run_bounded(
                ["git", "-c", "user.email=corpus@capybase",
                 "-c", "user.name=capybase-corpus", *args],
                timeout=120, cwd=repo, env=plumbing_env(), text=True)
            if _exp or _p.returncode != 0:
                raise subprocess.CalledProcessError(
                    _p.returncode, _p.args, _p.stdout, _p.stderr)

        def commit_tree(tree: dict, message: str) -> str:
            # the clear phase scopes to INSIDE the repo: rglob
            # yields paths whose .parts carry every ANCESTOR
            # component too, so a repo materialized under a
            # .git-named ancestor (a worktree scratch) matched
            # '.git' on every path, skipped the unlink entirely,
            # and S's files contaminated T's commit (probed:
            # main tracked S's old.py beside tnew.py).
            for path in list(repo.rglob("*")):
                if ".git" not in path.relative_to(repo).parts \
                        and path.is_file():
                    path.unlink()
            for d in sorted(
                    [p for p in repo.rglob("*")
                     if ".git" not in
                     p.relative_to(repo).parts and p.is_dir()],
                    reverse=True):
                d.rmdir()
            for path, text in sorted(tree.items()):
                target = repo / path
                target.parent.mkdir(parents=True,
                                    exist_ok=True)
                target.write_text(text, encoding="utf-8")
            run("add", "-A")
            run("commit", "-q", "--allow-empty", "-m", message)
            _p, _exp = _run_bounded(
                ["git", "rev-parse", "HEAD"], timeout=60, cwd=repo,
                text=True)
            if _exp or _p.returncode != 0:
                raise subprocess.CalledProcessError(
                    _p.returncode, _p.args, _p.stdout, _p.stderr)
            return _p.stdout.strip()

        run("init", "-q", "-b", "main")
        s = commit_tree(fixture.s_tree, "S (the fixture)")
        run("checkout", "-q", "-b", "feat")
        r = commit_tree(fixture.r_tree, "R")
        run("checkout", "-q", "main")
        t = commit_tree(fixture.t_tree, "T")
        run("checkout", "-q", "-b", "candidate", "main")
        bad_c = commit_tree(fixture.bad_c_tree,
                            "C (the fumble)")
        return {"s": s, "r": r, "t": t, "bad_c": bad_c,
                "resolution_tree": dict(
                    fixture.resolution_tree)}

    #: the class is ABOUT corpora, not a pytest test
    __test__ = False
