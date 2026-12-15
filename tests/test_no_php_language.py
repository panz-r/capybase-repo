"""PHP is not a language capybase handles.

The corpus's php family is the PHP interpreter's own source, which is C.
The code carried a PHP-language surface — a catalog entry and an adapter,
`#` comments in the string lexer, reserved keywords, a `php -l` probe and
a seat in every code-language list — and no corpus case exercised it. It
is gone: a `.php` path names no language, and no table names the language.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from capybase.adapters import string_lexer
from capybase.adapters.language import EXTENSION_TO_LANGUAGE, _LANGUAGE_CATALOG, adapter_for
from capybase.conflict_extractor import detect_language

_SRC = Path(__file__).resolve().parents[1] / "src" / "capybase"


def test_a_php_path_names_no_language():
    assert detect_language("web/index.php") is None
    assert ".php" not in EXTENSION_TO_LANGUAGE
    assert "php" not in {spec.language_id for spec in _LANGUAGE_CATALOG}
    assert adapter_for("php").name == "text"


def test_no_table_names_the_language():
    from capybase import semantic_probes
    from capybase.adapters import structural
    from capybase.adapters.structural import _RESERVED_KEYWORDS
    from capybase import resolution_engine, structural_resolver, subsumption_evidence, value_resolution
    assert "php" not in _RESERVED_KEYWORDS
    assert ".php" not in semantic_probes._STEP_CHECKERS
    assert "php" not in subsumption_evidence._COMMENT_LEADS
    for languages in (structural_resolver._CODE_LANGUAGES_FOR_TEXT_RULE,
                      structural_resolver._WS_EQUIV_LANGUAGES,
                      value_resolution._A_LANGS,
                      resolution_engine._MASKING_LANGUAGES):
        assert "php" not in languages


def test_the_string_lexer_reads_php_as_no_language():
    """Unknown text: `#` opens a comment, `//` does not — the reading of
    any language the catalog does not list."""
    assert string_lexer.comment_style_table("php") == (False, True, False)


def test_the_mixed_comment_reading_is_not_a_language():
    """The seats that read a text written in several languages at once —
    a repository's test files, a manifest beside code — used to ask for
    the masker's reading of PHP to get both comment styles. They ask for
    that reading by name now."""
    mixed = string_lexer.MIXED_LINE_COMMENTS
    assert string_lexer.comment_style_table(mixed) == (True, True, False)
    masked = string_lexer.blank_strings_and_comments(
        "// a\n# b\nx = 1\n", mixed)
    first, second, third, _tail = masked.split("\n")
    assert first.strip() == "" and second.strip() == ""
    assert "x = 1" in third


def test_no_module_names_the_language():
    """The quoted name `php` and the quoted suffix `.php` appear in one
    module only: the orchestrator's arm that regenerates the PHP
    interpreter's generated headers with the interpreter's own build
    tool — a C repository's build step, not a language."""
    offenders = []
    for path in sorted(_SRC.rglob("*.py")):
        if path.name == "orchestrator.py":
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
            if '"php"' in line or "'php'" in line or '".php"' in line or "'.php'" in line:
                offenders.append(f"{path.relative_to(_SRC)}:{n}: {line.strip()[:70]}")
    assert not offenders, offenders


_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script(name: str):
    spec = importlib.util.spec_from_file_location(
        "no_php_" + name.replace(".", "_"), _SCRIPTS / name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_live_harness_has_no_php_gate():
    module = _script("live_eval_realworld.py")
    assert not hasattr(module, "_php_lint")
    case = SimpleNamespace(id="x", path="a.php", language="php")
    assert module._text_gate(Path("."), case, "<?php\n", None) == (None, "no_compile_step")


def test_the_miners_language_gate_has_no_php():
    """Both miners take ``--language`` as a closed list of choices. The
    language left the list with its mapping: naming it is the parser's
    own error, as naming any language the maps do not carry."""
    for name in ("mine_rebase_scenarios.py", "fetch_mergeconflict_datasets.py"):
        with pytest.raises(SystemExit) as caught:
            _script(name).main(["--language", "php", "--list"])
        assert caught.value.code == 2, name


def test_no_dataset_holds_php_conflicts():
    """Two datasets of PHP files — an HTTP client library and a web
    framework — were registered while the language was handled. Neither
    was meant, and both left the corpus. A `.php` conflict is no case: no
    registry names a dataset for it, no suite is registered for one, and
    the fetch script does not admit the suffix."""
    import corpus._realworld_build as build
    from corpus.rebase_scenario_loader import _GIT_HISTORY_CLONE_SUBDIR
    datasets = _script("fetch_mergeconflict_datasets.py")
    for name in ("guzzle-history", "laravel-history"):
        assert name not in datasets.DATASETS
        assert name not in _GIT_HISTORY_CLONE_SUBDIR
        assert build.family_registration(name) is None
    assert ".php" not in datasets._SOURCE_EXTS
    assert ".php" not in datasets._EXT_LANG


def test_no_case_of_the_two_datasets_is_left_on_disk():
    """Their files are not tracked, so the removal shows on disk only: the
    corpus directory holds none of their cases or scenarios."""
    root = Path(__file__).resolve().parents[1] / "extracted-testdata"
    if not root.is_dir():  # the corpus is not tracked; a machine without it holds none
        return
    left = sorted(p.name for p in root.glob("*/*.json")
                  if p.name.startswith(("guzzle-history-", "laravel-history-")))
    assert not left, left


def test_the_harness_has_one_materialization_for_every_family():
    """The working-view checkout was written for the two datasets of PHP
    files, whose trees the archive left without their sources and tests.
    It left with them: a case's tree is the archive's, whatever its
    language, and no branch reads a language the catalog does not have."""
    module = _script("live_eval_realworld.py")
    assert not hasattr(module, "_extract_full_tree")
    assert not hasattr(module, "_fetch_tree_blobs")
    source = (_SCRIPTS / "live_eval_realworld.py").read_text()
    assert 'case.language == "php"' not in source
