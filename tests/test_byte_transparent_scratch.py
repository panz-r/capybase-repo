"""The tests of hostile names make their scratch where the name can exist.

A file name with raw bytes in it (``b"a\\xff"``) is refused by a filesystem
that accepts UTF-8 names alone; a tmpfs holds it. The suite's scratch root is
disk-backed, so a plain ``tempfile.mkdtemp()`` landed such a test's repository
where its own name could not be made, and the test failed on the filesystem
whatever the source did. Four tests failed that way under every run on the
disk-backed root and passed only when run alone with a tmpfs scratch root.
"""

from __future__ import annotations

from pathlib import Path

from tests import conftest


def test_the_scratch_is_made_in_the_first_root_that_holds_the_name(
        tmp_path, monkeypatch):
    # which root can hold the name is the filesystem's answer, so the pins
    # give it by rule and depend on no filesystem
    first, second = tmp_path / "refusing", tmp_path / "holding"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(conftest, "BYTE_TRANSPARENT_ROOTS", (str(first), str(second)))
    monkeypatch.setattr(conftest, "_takes_undecodable_name",
                        lambda root, name: root == second)
    made = conftest.byte_transparent_mkdtemp("capy-probe-")
    assert made.parent == second and made.name.startswith("capy-probe-")
    assert list(first.iterdir()) == [] and list(second.iterdir()) == [made]


def test_no_root_holds_the_name_is_answered_as_none(tmp_path, monkeypatch):
    only = tmp_path / "refusing"
    only.mkdir()
    monkeypatch.setattr(conftest, "BYTE_TRANSPARENT_ROOTS", (str(only),))
    monkeypatch.setattr(conftest, "_takes_undecodable_name",
                        lambda root, name: False)
    assert conftest.root_holding_undecodable_names("capy-probe-") is None


def test_the_probe_leaves_nothing_behind_either_way(tmp_path):
    plain = tmp_path / "capy-probe-plain"
    assert conftest._takes_undecodable_name(tmp_path, plain.name) is True
    assert not plain.exists()
    undecodable = tmp_path / "capy-\udcff"
    # a filesystem's own answer, either way
    assert isinstance(conftest._takes_undecodable_name(tmp_path, undecodable.name),
                      bool)
    assert not undecodable.exists()


def test_the_four_tests_of_hostile_names_use_that_scratch():
    """Each names the helper and no longer the bare temporary directory."""
    repo = Path(__file__).resolve().parents[1]

    def body(file_name: str, test: str) -> str:
        source = (repo / "tests" / file_name).read_text()
        return source.split(f"def {test}(", 1)[1].split("\ndef ", 1)[0]

    tests = (("test_rr44_phase1.py", "test_rr44_10_hostile_path_common_dir_and_clean"),
             ("test_rr44_phase1.py", "test_rr44_13_distinct_hostile_names_do_not_collide"),
             ("test_rr45_phase1.py", "test_rr45_10_hostile_path_rebase_state_resolves"),
             ("test_rr38_phase5.py", "test_rr38_12_unmerged_roundtrip_keeps_path_bytes"))
    for file_name, test in tests:
        text = body(file_name, test)
        assert "byte_transparent_mkdtemp(" in text, test
        assert "tempfile.mkdtemp(" not in text, test
        assert "shutil.rmtree(" in text, test      # the scratch is removed
