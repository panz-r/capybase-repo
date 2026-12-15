"""TRIAL-R80 followup — the era-.gitignore force-add (guzzle-0420's
SETUP_FAILED, root-caused live).

THE SHAPE: 0420's materialized tree comes from `git archive` of the
upstream parent — an era whose .gitignore excludes the conflict path's
directory (`src/Guzzle/`, "ignore services being tested"; its
`!`-negations are unrescuable under git's parent-exclusion law). The
REAL repo tracked these files BEFORE the rule landed; a fresh
synthetic repo has no tracked-first immunity — `add -A` staged
NOTHING for the anchored write, the 'current' commit went EMPTY, and
git failed rc 1 SILENTLY under -q (a 1-second SETUP_FAILED reading
like a case verdict). Era-confirmed: 0354/0138's upstream parents
carry no such ignore; only 0420's window does.

THE FIX: the builder's three adds are force adds — the synthetic
worktree holds exactly the real repo's TRACKED set (archive output
is tracked-by-construction), so -f stages reality; the ignore's
cruft lines never applied to the archive.

PIN (parent-RED: the same builder raised the silent RuntimeError):
the REAL _materialize_conflict on a fixture crate whose tree carries
the 0420-shaped .gitignore and a case anchored under the ignored
dir — materializes cleanly (three commits + the rebase's conflict)
instead of dying at the empty 'current' commit.
"""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _fixture_crate(d: Path) -> Path:
    """A mini crate_source: real git repo whose tree carries the
    0420-era .gitignore shape and a tracked file under the ignored
    dir, plus a merge commit so both baseline paths resolve."""
    crate = d / "crate"
    crate.mkdir()

    def g(*a):
        subprocess.run(["git", "-C", str(crate)] + list(a), check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    # the era ignore: the dir excluded, negations that cannot rescue
    # children (git's parent-exclusion law)
    (crate / ".gitignore").write_text(
        "coverage\nsrc/Guzzle/\n!src/Guzzle/Guzzle.php\n"
        "!src/Guzzle/Common\n!src/Guzzle/Service\n")
    srv = crate / "src" / "Guzzle" / "Service"
    srv.mkdir(parents=True)
    # tracked-first (how the real repo carries the file)
    (srv / "ServiceBuilder.php").write_text("<?php\n// tracked\n")
    g("add", "-f", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "root")
    g("checkout", "-q", "-b", "topic")
    (srv / "ServiceBuilder.php").write_text("<?php\n// topic edit\n")
    g("add", "-f", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "topic change")
    g("checkout", "-q", "main")
    (srv / "ServiceBuilder.php").write_text("<?php\n// main edit\n")
    g("add", "-f", "-A")
    g("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
      "-m", "main change")
    merge = subprocess.run(
        ["git", "-C", str(crate), "rev-parse", "HEAD"],
        capture_output=True, text=True).stdout.strip()
    g("merge", "-q", "--no-ff", "-X", "ours", "-m", "merge", "topic")
    ms = subprocess.run(
        ["git", "-C", str(crate), "rev-parse", "HEAD"],
        capture_output=True, text=True).stdout.strip()
    return crate, ms


def test_era_gitignored_anchor_materializes(tmp_path):
    sys.path.insert(0, str(REPO / "scripts"))
    import live_eval_realworld as lev

    crate, merge_sha = _fixture_crate(tmp_path)
    srv = "src/Guzzle/Service/ServiceBuilder.php"
    case = lev.Case(
        id="fixture-history-0001", path=srv, language="unknown",
        base="<?php\n// base\n", current="<?php\n// current\n",
        replayed="<?php\n// replayed\n",
        expected_resolved="<?php\n// merged\n",
        marker_original="<<<<<<<\n", dataset="fixture-history",
        conflict_path=srv, merge_sha=merge_sha)
    repo = tmp_path / "r"
    repo.mkdir()
    lev._materialize_conflict(
        case, repo, crate_source=crate, pre_merge_baseline=False)
    # the anchored file IS tracked at all three commits and the
    # rebase stopped in conflict at it
    st = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"],
        capture_output=True, text=True).stdout
    assert any(l.startswith("UU") and l.endswith(srv)
               for l in st.splitlines()), st
    on_disk = (repo / srv).read_text()
    assert "<<<<<<<" in on_disk
