"""Corpus admission filters (s27 integration) — the s27-prelim discoveries
made operational: binary/non-source paths (gettext .mo catalogs), empty
marker_original, exact-duplicate tuples, and python-2-era oracles whose
gates can never pass (scikit-0090's oracle fails py_compile).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.fetch_mergeconflict_datasets import admit_case  # noqa: E402


def _run(kwargs, seen):
    return admit_case(seen_hashes=seen, **kwargs)


def _mk(**over):
    defaults = dict(
        conflict_path="src/main.py", base="a = 1\n", current="a = 2\n",
        replayed="a = 3\n", merged="a = 4\n",
        marker_original="<<<<<<< A\na = 2\n=======\na = 3\n>>>>>>> B\n",
        language="python",
    )
    defaults.update(over)
    return defaults


def test_admits_plain_source_conflict():
    ok, why = _run(_mk(), set())
    assert ok and why is None


def test_rejects_non_source_paths():
    # gettext .mo catalogs were once content-classified as python.
    ok, why = _run(_mk(conflict_path="resources/localization/be/messages.mo"), set())
    assert not ok and why == "non_source"
    ok, why = _run(_mk(conflict_path="docs/schema.json", language="unknown"), set())
    assert not ok and why == "non_source"


def test_rejects_binary_content():
    ok, why = _run(_mk(merged="x\x00y"), set())
    assert not ok and why == "binary"


def test_rejects_clean_merge_and_empty_markers():
    ok, why = _run(_mk(marker_original=None), set())
    assert not ok and why == "clean_merge"
    # git merge-file on binary content returned "" (not None) and slipped
    # the old None guard.
    ok, why = _run(_mk(marker_original=""), set())
    assert not ok and why == "empty_markers"


def test_rejects_exact_duplicates():
    seen: set[str] = set()
    ok1, _ = _run(_mk(), seen)
    ok2, why2 = _run(_mk(), seen)
    assert ok1 and not ok2 and why2 == "duplicate"


def test_rejects_py2_oracle_for_py_paths():
    ok, why = _run(_mk(merged="print 'hello'\n"), set())
    assert not ok and why == "py2_oracle"


def test_keeps_pyx_oracles_unparsed():
    # Cython .pyx content (cdef etc.) cannot ast-parse as python; the
    # language-era filter applies to .py only.
    ok, why = _run(_mk(conflict_path="cython/foo.pyx",
                             merged="cdef int x = 1\n"), set())
    assert ok and why is None


def test_rejects_a_conflict_that_only_states_a_version():
    """Two release branches each bump the version, and the conflict is
    that line alone. Its resolution is to keep the newer number, which says
    nothing about how the sides combine, so the case is not in the corpus."""
    for marker in (
        # a constant
        "<<<<<<< A\n    public const VERSION = '13.0.0';\n=======\n"
        "    public const VERSION = '12.0.0';\n>>>>>>> B\n",
        # preprocessor defines, several of them
        "<<<<<<< A\n#define UV_VERSION_MINOR 1\n#define UV_VERSION_PATCH 2\n"
        "=======\n#define UV_VERSION_MINOR 0\n#define UV_VERSION_PATCH 9\n>>>>>>> B\n",
        # a tuple, and blank lines are not content
        "<<<<<<< A\n__version__ = (1, 2, 3)\n\n=======\n\n__version__ = (1, 1, 9)\n"
        ">>>>>>> B\n",
        # a type before the name and a comment after the value
        "<<<<<<< A\npub static const VERSION: &str = \"0.2.0\"; // next\n=======\n"
        "pub static const VERSION: &str = \"0.1.0\"; // current\n>>>>>>> B\n",
        # one side removed the line
        "<<<<<<< A\n=======\nversion = \"1.0\"\n>>>>>>> B\n",
        # a version under a version key
        "<<<<<<< A\n    'version' => '8.0.1',\n=======\n    'version' => '8.0.0',\n"
        ">>>>>>> B\n",
        # more than one block, all of them version lines
        "<<<<<<< A\n#define UV_VERSION_MINOR 2\n=======\n#define UV_VERSION_MINOR 1\n"
        ">>>>>>> B\nint f(void);\n<<<<<<< A\n#define UV_VERSION_PATCH 3\n=======\n"
        "#define UV_VERSION_PATCH 1\n>>>>>>> B\n",
    ):
        ok, why = _run(_mk(marker_original=marker), set())
        assert not ok and why == "version_marker_only", marker


def test_keeps_a_conflict_with_a_version_line_and_anything_else():
    """The rule is about the conflict as a whole. One line that is not a
    version, in this block or in another, and the case stays."""
    for marker in (
        # a version line and a changed line of code
        "<<<<<<< A\nconst VERSION = '13.0.0';\nfoo();\n=======\n"
        "const VERSION = '12.0.0';\nbar();\n>>>>>>> B\n",
        # one block of version lines and another of code
        "<<<<<<< A\n#define MINOR 2\n=======\n#define MINOR 1\n>>>>>>> B\n"
        "int f(void) {\n<<<<<<< A\n  return 1;\n=======\n  return 2;\n>>>>>>> B\n}\n",
        # a version read from a call
        "<<<<<<< A\nVERSION = get_version()\n=======\nVERSION = read_version()\n"
        ">>>>>>> B\n",
        # a name that has version inside a longer word
        "<<<<<<< A\nsubversion = 3\n=======\nsubversion = 2\n>>>>>>> B\n",
        # a flag, not a number
        "<<<<<<< A\nreleased = True\n=======\nreleased = False\n>>>>>>> B\n",
    ):
        ok, why = _run(_mk(marker_original=marker), set())
        assert ok and why is None, marker


def test_which_names_say_version():
    """A word of the name is ``version`` or ``release``, in any case;
    inside a longer word it is not."""
    from scripts.fetch_mergeconflict_datasets import _names_a_version
    for name in ("VERSION", "__version__", "kVersion", "release_version",
                 "LIB_RELEASE", "DATA_VERSION", "phpVersion"):
        assert _names_a_version(name), name
    for name in ("subversion", "converted", "universal", "released",
                 "diversion"):
        assert not _names_a_version(name), name


def test_py3_oracle_admitted():
    ok, why = _run(_mk(merged="print('hello')\n"), set())
    assert ok and why is None


def test_rejects_duplicate_definitions_in_texts():
    # tikv-0024: the human oracle kept both sides' identical decode_data
    # (a true positive — rustc E0201; a broken oracle).
    dup_src = ("pub fn decode_data(r: &mut T) -> Result<u64> {\n"
               "    1\n}\n\npub fn decode_data(r: &mut T) -> Result<u64> {\n"
               "    1\n}\n")
    ok, why = _run(_mk(conflict_path="src/util/codec/rpc.rs", language="rust",
                       merged=dup_src), set())
    assert not ok and why == "dup_definitions"
    # and pristine sides fire too
    ok, why = _run(_mk(conflict_path="src/util/codec/rpc.rs", language="rust",
                       replayed=dup_src), set())
    assert not ok and why == "dup_definitions"
