"""The empty-side honor arm keeps the survivor's additions on a SPLIT sub-unit.

php-history-0049: a 134-line region that current deleted and the replayed
side extended (a 20-line function inserted ahead of it) splits into three
sub-units. The honor arm asked ``deletion_respecting_union`` whether the
first sub-unit's 29 lines — the function and the region's first 8 base
lines — carry additions, and handed it the WHOLE region's base. A fragment
aligned against the whole base matches nothing in place: the insertion
dissolved into replace opcodes, the union reported "nothing added", and the
deletion dropped a function two other files call. The base is now scoped to
the sub-unit's own aligned slice of the region."""

from __future__ import annotations

import difflib
import json
from pathlib import Path

import pytest

from capybase.merge_intent import deletion_respecting_union, union_base_slice

REPO = Path(__file__).resolve().parent.parent
CASE = REPO / "extracted-testdata/realworld/php-history-0049.json"
PATH = "main/streams/streams.c"


def _handler(name: str, extra: list[str] | None = None) -> list[str]:
    return [f"static int {name}(int arg)", "{", "\tif (!arg) {",
            "\t\treturn -1;", "\t} else {", "\t\targ = arg + 1;", "\t}",
            *(extra or []), "\treturn arg;", "}", ""]


def _new_function() -> list[str]:
    return ["static int escape_key(const char *key, size_t len)", "{",
            "\tint out = 0;", "\tfor (size_t i = 0; i < len; i++) {",
            "\t\tif (!key[i]) {", "\t\t\tout += 2;", "\t\t} else {",
            "\t\t\tout++;", "\t\t}", "\t}", "\treturn out;", "}", ""]


def _shape() -> tuple[str, str, str]:
    """(region base, region survivor, first sub-unit). The base is a family
    of look-alike handlers, the first repeated later (a twin); the survivor
    inserts one new function ahead of them; the first sub-unit is that
    function plus the region's first 8 base lines."""
    base = (_handler("alpha_prepare")
            + _handler("beta_prepare", ["\targ = arg * 2;"])
            + _handler("gamma_prepare")
            + _handler("alpha_prepare", ["\t/* a twin of the first handler */"])
            + _handler("delta_prepare"))
    new = _new_function()
    return "\n".join(base), "\n".join(new + base), "\n".join(new + base[:8])


def _nonblank(text: str) -> list[str]:
    return [ln for ln in text.split("\n") if ln.strip()]


def test_the_slice_is_the_sub_units_own_base_lines():
    region_base, survivor, sub = _shape()
    assert union_base_slice(region_base, survivor, sub) == "\n".join(
        region_base.splitlines()[:8])


def test_the_whole_region_and_an_unfound_text_keep_the_region_base():
    region_base, survivor, sub = _shape()
    assert union_base_slice(region_base, survivor, survivor) is region_base
    assert union_base_slice(region_base, survivor, "int unrelated;\n") is region_base
    assert union_base_slice(region_base, survivor, "") is region_base
    assert len(sub) < len(survivor)          # the sub-unit IS a strict slice


def test_the_insertion_vanishes_against_the_whole_base():
    """The defect, pinned: the same fragment, the same function."""
    region_base, survivor, sub = _shape()
    assert deletion_respecting_union(region_base, sub, "c") is None
    kept = deletion_respecting_union(region_base, sub, "c", survivor)
    assert _nonblank(kept) == _nonblank("\n".join(_new_function()))


def test_the_whole_region_is_unchanged_by_the_scoping():
    region_base, survivor, _ = _shape()
    plain = deletion_respecting_union(region_base, survivor, "c")
    assert deletion_respecting_union(region_base, survivor, "c", survivor) == plain
    assert _nonblank(plain) == _nonblank("\n".join(_new_function()))


def test_an_edit_of_deleted_content_is_still_no_addition():
    """A sub-unit whose lines the region REPLACED (a handler rewritten, not
    inserted) unions to nothing: its slice keeps the replaced base lines,
    so the alignment reads a replace, never an insert."""
    region_base = "\n".join(_handler("alpha_prepare")
                            + _handler("beta_prepare") + _handler("gamma_prepare"))
    rewritten = ["static int beta_prepare(int arg)", "{", "\tif (!arg) {",
                 "\t\treturn -2;", "\t}", "\treturn arg * 3;", "}", ""]
    survivor = "\n".join(_handler("alpha_prepare") + rewritten
                         + _handler("gamma_prepare"))
    sub = "\n".join(rewritten)
    slice_ = union_base_slice(region_base, survivor, sub)
    assert _nonblank(slice_) == _nonblank("\n".join(_handler("beta_prepare")))
    assert deletion_respecting_union(region_base, sub, "c", survivor) is None


def _orch(repo: Path):
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


class _HonorClient:
    """The decision chokepoint, answering honor to every ask."""

    def ask(self, question, *, unit_key="session"):
        from capybase.decisions import DecisionAnswer, DecisionOutcome

        return DecisionOutcome(ok=True, error=None,
                               answer=DecisionAnswer(choice=question.options[0]))


@pytest.mark.skipif(not CASE.exists(), reason="corpus case not present")
def test_honor_keeps_a_split_sub_units_insertion(tmp_path):
    """Through the real extractor and the real seat on the case as a stopped
    rebase: the fork honors every sub-unit; the first carries the insertion
    and resolves to exactly the human's inserted lines, the other two to
    empty."""
    from tests.conftest import git
    from tests.multistep_builder import CommitEdit, build_multistep_rebase

    case = json.loads(CASE.read_text())
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    build_multistep_rebase(
        repo, base_files={PATH: case["base"]},
        feat_commits=[CommitEdit("feat", {PATH: case["replayed"]})],
        main_commits=[CommitEdit("main", {PATH: case["current"]})],
        stop_early=True)
    orch = _orch(repo)
    units, _ = orch.extractor.extract_all(
        1, "s", supported_types={"UU", "AA", "AU", "UA", "DU", "UD"})
    subs = units[PATH]
    assert len(subs) == 3 and all("#s" in u.unit_id for u in subs)
    assert all(not (u.current.text or "").strip() for u in subs)
    orch._empty_side_client = _HonorClient()

    accepted = [orch._try_empty_side_fragment(u) for u in subs]
    assert all(out is not None for out in accepted)

    human = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(
            None, case["current"].splitlines(),
            case["expected_resolved"].splitlines(), autojunk=False).get_opcodes():
        if tag == "insert":
            human += case["expected_resolved"].splitlines()[j1:j2]
    got = [out.accepted.resolved_text for out in accepted]
    assert _nonblank(got[0]) == _nonblank("\n".join(human))
    assert got[1:] == ["", ""]
