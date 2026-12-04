"""A case named with ``--case`` that is not loaded is refused, not skipped.

The real-world harness's loader already refuses two such shapes loudly,
a named id on the UNBUILDABLE register and a named family without a
registered test suite. Every other way a named id drops out - a typo,
``--lang``, ``--limit``, the size guard, an empty oracle - reached
"no cases; exiting" and exit 0: nothing had run, and the exit read as a
complete run.

``main`` is not driven here. Its startup sweeps stale worktrees and kills
stale build processes, which a test must not do on a box with a paused
trial; the derivation is pinned on its own and the refusal's wiring by
source.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import sys
from pathlib import Path
from types import SimpleNamespace as NS


def _harness():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_named_case",
        Path(__file__).resolve().parent.parent / "scripts"
        / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_named_case"] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _harness()


def test_the_named_ids_that_did_not_load_are_listed():
    loaded = [NS(id="b-0002"), NS(id="a-0001")]
    assert _M._named_cases_missing(["a-0001", "nope", "b-0002"], loaded) == [
        "nope"]
    assert _M._named_cases_missing(["a-0001"], loaded) == []
    # a name given twice, both absent, is named once
    assert _M._named_cases_missing(["x", "x"], []) == ["x"]


def test_no_named_case_has_nothing_to_refuse():
    assert _M._named_cases_missing(None, []) == []
    assert _M._named_cases_missing([], []) == []


def test_main_refuses_the_missing_named_cases_with_rc_2():
    """The wiring: the refusal sits in main before the run, and returns 2
    when the derivation names an id."""
    src = inspect.getsource(_M.main)
    m = re.search(r"_named_cases_missing\(args\.case, cases\)", src)
    assert m, "main does not ask which named cases are missing"
    tail = src[m.end():m.end() + 900]
    refuse = tail.index("return 2")
    assert "REFUSED" in tail[:refuse], "the refusal is not said"
    assert "Nothing was run" in tail[:refuse]
    # and it comes before anything is run: before the loaded-cases notice
    assert src.index("_named_cases_missing(") < src.index(
        'print(f"loaded {len(cases)} cases')
