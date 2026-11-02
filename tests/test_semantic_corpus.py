"""M9 / SA18 (S29-313f, M9-Y): the semantic regression corpus
— every discovered real semantic failure becomes a permanent,
deterministic, replayable fixture (S, R, T, bad C, the minimal
counterexample, the acceptable resolution).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from corpus._gitshim import git
from capybase.differ import differential_run
from capybase.git_backend import GitBackend
from capybase.semantic_assurance import BehaviorVersion
from capybase.semantic_corpus import (
    SemanticCorpus,
    snapshot_tree,
)
from capybase.semantic_probes import ProbeSpec


def _oid(repo, *args):
    return subprocess.run(["git", *args], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture(scope="module")
def discovered(tmp_path_factory):
    """A real witness: the O17 story (S: f=1; R: f=2; T: g
    added; the fumble is T's tree) discovered through
    differential_run, plus the trees snapshotted from the
    live ODB."""
    repo = tmp_path_factory.mktemp("sa18-src")
    git(repo, "init", "-q", "-b", "main")
    (repo / "m.py").write_text("def f():\n    return 1\n")
    (repo / "probe.py").write_text(
        "import m\nprint(m.f())\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "m.py").write_text("def f():\n    return 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "g.py").write_text("G = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    g = GitBackend(repo)
    spec = ProbeSpec(probe_id="pr-f",
                     command=(sys.executable, "probe.py"),
                     cwd_rel="", focus="f", input_value=None,
                     input_class="none",
                     origin_kind="type_constraint",
                     provenance="", region="", detail="")
    base = {BehaviorVersion.SOURCE:
                _oid(repo, "rev-parse", "main~1"),
            BehaviorVersion.REPLAY:
                _oid(repo, "rev-parse", "feat"),
            BehaviorVersion.TARGET:
                _oid(repo, "rev-parse", "main")}
    (cx,) = differential_run(
        g, [spec],
        versions={**base, BehaviorVersion.CANDIDATE:
                  base[BehaviorVersion.TARGET]}).candidates
    return {"repo": repo, "git": g, "spec": spec, "cx": cx,
            "base": base,
            "trees": dict(
                s_tree=snapshot_tree(
                    g, base[BehaviorVersion.SOURCE]),
                r_tree=snapshot_tree(
                    g, base[BehaviorVersion.REPLAY]),
                t_tree=snapshot_tree(
                    g, base[BehaviorVersion.TARGET]),
                bad_c_tree=snapshot_tree(
                    g, base[BehaviorVersion.TARGET]),
                resolution_tree=snapshot_tree(
                    g, base[BehaviorVersion.REPLAY]))}


def test_store_roundtrip_and_determinism(discovered,
                                         tmp_path):
    """The layout round-trips byte-for-byte (five trees + the
    counterexample dict), the meta is DETERMINISTIC (identical
    inputs -> identical bytes, no timestamps), and re-adding
    the same case is the idempotent no-op while a conflicting
    overwrite is rejected — a case id IS its fixture."""
    d = discovered
    root = tmp_path / "corpus"
    store = SemanticCorpus(root)
    assert store.add_case(
        case_id="o17-replay-lost-001", counterexample=d["cx"],
        notes="the O17 story, first fixture",
        **d["trees"]) == "stored"
    assert store.case_ids() == ["o17-replay-lost-001"]
    assert len(store) == 1

    fixture = store.load_case("o17-replay-lost-001")
    assert fixture.s_tree == d["trees"]["s_tree"]
    assert fixture.r_tree == d["trees"]["r_tree"]
    assert fixture.t_tree == d["trees"]["t_tree"]
    assert fixture.bad_c_tree == d["trees"]["bad_c_tree"]
    assert fixture.resolution_tree \
        == d["trees"]["resolution_tree"]
    assert fixture.counterexample == d["cx"].to_dict()

    # idempotent re-add (RR25-05: the notes ride the fixture's
    # identity now — the same content INCLUDES the same notes)
    assert store.add_case(
        case_id="o17-replay-lost-001", counterexample=d["cx"],
        notes="the O17 story, first fixture",
        **d["trees"]) == "present"
    assert len(store) == 1

    # a conflicting overwrite is refused
    with pytest.raises(ValueError, match="DIFFERENT content"):
        store.add_case(
            case_id="o17-replay-lost-001",
            counterexample=d["cx"],
            s_tree={"m.py": "different"},
            r_tree=d["trees"]["r_tree"],
            t_tree=d["trees"]["t_tree"],
            bad_c_tree=d["trees"]["bad_c_tree"],
            resolution_tree=d["trees"]["resolution_tree"])

    # determinism: a fresh store, the identical add
    root2 = tmp_path / "corpus2"
    SemanticCorpus(root2).add_case(
        case_id="o17-replay-lost-001", counterexample=d["cx"],
        notes="the O17 story, first fixture",
        **d["trees"])
    a = (root / "o17-replay-lost-001"
         / "meta.json").read_bytes()
    b = (root2 / "o17-replay-lost-001"
         / "meta.json").read_bytes()
    assert a == b and b"notes" in a


def test_the_replay_redisCOVERS_the_witness(discovered,
                                            tmp_path):
    """The benchmark's consumer side: materialize_case rebuilds
    a live repository from the stored fixture, and the current
    system RUNNING AGAINST IT rediscovers the SAME
    counterexample id — the failure is permanent and the
    corpus replays."""
    d = discovered
    store = SemanticCorpus(tmp_path / "corpus")
    store.add_case(case_id="o17-replay-lost-001",
                   counterexample=d["cx"], **d["trees"])
    replay_dir = tmp_path / "replay"
    oids = store.materialize_case("o17-replay-lost-001",
                                  replay_dir)
    assert oids["s"] != oids["r"] != oids["bad_c"]
    report = differential_run(
        GitBackend(replay_dir), [d["spec"]],
        versions={BehaviorVersion.SOURCE: oids["s"],
                  BehaviorVersion.REPLAY: oids["r"],
                  BehaviorVersion.TARGET: oids["t"],
                  BehaviorVersion.CANDIDATE: oids["bad_c"]})
    (rediscovered,) = report.candidates
    assert rediscovered.counterexample_id \
        == d["cx"].counterexample_id
    assert rediscovered.classification.value == "replay_only"


def test_gates(discovered, tmp_path):
    """Traversal-safe case ids and tree paths (the P72 escape
    class, held at the store's own door); the counterexample
    revalidates on LOAD (the store is not a bypass); a missing
    case names itself."""
    d = discovered
    store = SemanticCorpus(tmp_path / "corpus")
    trees = d["trees"]
    for bad_id in ("../evil", "", "/abs", "a/b", ".hidden"):
        with pytest.raises(ValueError,
                           match="store-safe"):
            store.add_case(case_id=bad_id,
                           counterexample=d["cx"], **trees)
    with pytest.raises(ValueError, match="relative-and-safe"):
        store.add_case(case_id="ok-id",
                       counterexample=d["cx"],
                       s_tree={"../escape": "x"},
                       r_tree=trees["r_tree"],
                       t_tree=trees["t_tree"],
                       bad_c_tree=trees["bad_c_tree"],
                       resolution_tree=trees["resolution_tree"])
    with pytest.raises(ValueError, match="Counterexamples"):
        store.add_case(case_id="ok-id", counterexample=object(),
                       **trees)
    with pytest.raises(ValueError, match="no case"):
        store.load_case("missing")

    # a tampered meta (a counterexample the artifact refuses)
    store.add_case(case_id="ok-id", counterexample=d["cx"],
                   **trees)
    meta_path = (tmp_path / "corpus" / "ok-id"
                 / "meta.json")
    meta = json.loads(meta_path.read_text())
    meta["counterexample"]["classification"] = "unknown"
    meta_path.write_text(json.dumps(meta))
    with pytest.raises(ValueError):
        store.load_case("ok-id")

    # a MOVED case directory mislabels itself — refused
    import shutil
    shutil.move(str(tmp_path / "corpus" / "ok-id"),
                str(tmp_path / "corpus" / "moved-case"))
    with pytest.raises(ValueError, match="mislabels"):
        store.load_case("moved-case")


def test_materialize_refuses_victim_dirs(discovered,
                                          tmp_path):
    """The review's destructive find: materialize_case CLEARS
    its target before each commit — a non-empty directory is
    refused (user data survives); a fresh path still
    materializes and the replay redisCOVERS the witness."""
    d = discovered
    store = SemanticCorpus(tmp_path / "corpus")
    store.add_case(case_id="o17-replay-lost-001",
                   counterexample=d["cx"], **d["trees"])
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "precious.txt").write_text("user data")
    with pytest.raises(ValueError, match="non-empty"):
        store.materialize_case("o17-replay-lost-001", victim)
    assert (victim / "precious.txt").read_text() \
        == "user data"

    oids = store.materialize_case(
        "o17-replay-lost-001", tmp_path / "replay")
    report = differential_run(
        GitBackend(tmp_path / "replay"), [d["spec"]],
        versions={BehaviorVersion.SOURCE: oids["s"],
                  BehaviorVersion.REPLAY: oids["r"],
                  BehaviorVersion.TARGET: oids["t"],
                  BehaviorVersion.CANDIDATE: oids["bad_c"]})
    (rediscovered,) = report.candidates
    assert rediscovered.counterexample_id \
        == d["cx"].counterexample_id


def test_snapshot_refuses_binary(discovered, tmp_path):
    """The corpus stores TEXT trees: a binary blob would be
    silently mangled by the text read (10 bytes -> 9 chars,
    the review's probe) and the fixture would not round-trip
    the behavior it claims to preserve — refused, the blob
    named."""
    repo = discovered["repo"]
    (repo / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "binary added")
    binary_oid = _oid(repo, "rev-parse", "HEAD")
    with pytest.raises(ValueError, match="binary"):
        snapshot_tree(discovered["git"], binary_oid)


def test_rr19_60_utf8_paths_and_content_round_trip(tmp_path):
    """RR19-60 (fails pre-fix on the quotepath leg): ls-tree's DEFAULT
    output octal-escapes and double-quotes non-ASCII paths, and git show
    cannot resolve the quoted form — a UTF-8 filename killed the
    snapshot at the cat-file read; and the disk write/read pair rode
    the locale's encoding (an LC_ALL=C runner UnicodeEncodeError'd on
    non-ASCII fixtures at write). -z paths (raw, NUL-separated) and the
    explicit utf-8 pair fix both."""
    import subprocess as _sp
    from pathlib import Path as P
    from capybase.git_backend import GitBackend
    from capybase.semantic_corpus import SemanticCorpus, snapshot_tree
    repo = tmp_path / "r"
    repo.mkdir()
    def _git(*a):
        r = _sp.run(["git", "-C", str(repo), *a], capture_output=True)
        assert r.returncode == 0, r.stderr
    _git("init", "-q", "-b", "main")
    _git("config", "core.quotepath", "true")  # the hostile default
    (repo / "doc").mkdir()
    (repo / "doc" / "résumé.py").write_text(
        "# café — naïve\nx = 1\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-qm", "utf8 fixture")
    oid = _sp.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                  capture_output=True, text=True).stdout.strip()
    g = GitBackend(repo)
    tree = snapshot_tree(g, oid)
    assert tree == {"doc/résumé.py": "# café — naïve\nx = 1\n"}, tree
    # the disk pair round-trips byte-for-byte
    corpus = SemanticCorpus(tmp_path / "corpus")
    corpus._write_tree(tmp_path / "corpus" / "t", tree)
    back = corpus._read_tree(tmp_path / "corpus" / "t")
    assert back == tree


def test_rr25_05_notes_are_identity_and_materialize_hermetic(
        tmp_path, monkeypatch):
    """RR25-05 (all legs live-probed): notes were persisted to
    meta.json but dropped by CaseFixture/load_case and ABSENT
    from add_case's identity check — re-adding the same case
    with DIFFERENT notes returned 'present' (probe verbatim:
    'stored present has notes: False') while the module's law
    says a case id IS its fixture; materialize_case ran git
    with no identity (-c flags) and crashed the first commit
    in a clean CI container (probe: exit status 128), skipped
    the clear phase for a repo under a .git-named ANCESTOR
    (rglob paths carry ancestor components — probe: main
    tracked S's old.py beside tnew.py), and wrote meta/trees
    without encoding='utf-8' (the RR19-60 disease's siblings)."""
    from capybase.counterexample import (
        Counterexample, ProbeRef)
    from capybase.semantic_assurance import BehaviorClass
    cx = Counterexample(
        counterexample_id="rr25-05", probe=ProbeRef(
            probe_id="p-1", command=("true",)),
        classification=BehaviorClass.REPLAY_ONLY,
        violated_obligations=("ob-1",),
        involved_entities=("f",))
    store = SemanticCorpus(tmp_path / "corpus")
    trees = dict(
        s_tree={"old.py": "1\n"},
        r_tree={"old.py": "2\n", "rnew.py": "r\n"},
        t_tree={"tnew.py": "t\n"}, bad_c_tree={"bad.py": "b\n"},
        resolution_tree={"res.py": "x\n"})
    assert store.add_case(case_id="c", counterexample=cx,
                          notes="note A", **trees) == "stored"
    # the round trip: the loaded fixture carries its notes
    assert store.load_case("c").notes == "note A"
    # conflicting notes are DIFFERENT content — refused, not
    # laundered through 'present'
    with pytest.raises(ValueError, match="DIFFERENT content"):
        store.add_case(case_id="c", counterexample=cx,
                       notes="DIFFERENT NOTE", **trees)
    assert store.add_case(case_id="c", counterexample=cx,
                          notes="note A", **trees) == "present"

    # hermetic identity: no global/system gitconfig, no author
    # env — the -c flags alone must carry the commits
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for var in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
                "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
                "EMAIL"):
        monkeypatch.delenv(var, raising=False)
    # the .git-named ANCESTOR: the clear phase must scope to
    # INSIDE the repo, and main's tree must be T alone
    repo = tmp_path / ".git" / "worktrees" / "w1" / "c"
    oids = store.materialize_case("c", repo)
    tracked = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "--name-only",
         "HEAD"],
        capture_output=True, text=True, check=True)
    assert tracked.stdout.split() == ["bad.py"]
    t_tree = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "--name-only",
         oids["t"]],
        capture_output=True, text=True, check=True)
    assert t_tree.stdout.split() == ["tnew.py"], t_tree.stdout
