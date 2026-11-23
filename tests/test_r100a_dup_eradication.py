"""TRIAL-R100-a pins: the redeclaration spelling in the duplicate-
eradication rung's diagnostic parser.

php-0232's law: gcc's ``redeclaration of 'clisock' with no linkage``
(a local variable declared twice in one scope — the merge kept the
bare context declaration and spliced in the other side's initialized
one) declined ``no_name_in_diagnostic`` on a buffer whose content
was the oracle at sim 1.00. The parser knew ``redefinition`` (the
body-collision verb) but not ``redeclaration`` (the declaration
verb) — the one error class this rung exists to fix.
"""

from types import SimpleNamespace as NS

from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit)
from capybase.deterministic_rungs import _try_duplicate_eradication_repair

_SPECIMEN = ("xp_socket.c:873:22: error: redeclaration of "
             "\u2018clisock\u2019 with no linkage")

_BUFFER = """\
int outer(void) {
	php_socket_t clisock;
	if (ready()) {
		php_socket_t clisock = accept(sock, NULL, NULL);
		use(clisock);
	}
	return 0;
}
"""

_ORIGINAL = _BUFFER.replace(
    "\t\tphp_socket_t clisock = accept(sock, NULL, NULL);\n", "")


def _fixture(lang="c"):
    S = lambda l, t: ConflictSide(label=l, text=t)  # noqa: E731
    unit = ConflictUnit(
        session_id="s", step_index=1, path="xp_socket.c", language=lang,
        unit_id="xp_socket.c:1:5", unit_kind="whole_file",
        base=S("BASE", ""), current=S("CURRENT_UPSTREAM_SIDE", ""),
        replayed=S("REPLAYED_COMMIT_SIDE", ""),
        original_worktree_text=_ORIGINAL, marker_span=None,
        structural_metadata={})
    cand = CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, resolved_text=_BUFFER,
        prompt_version="t", provenance="llm", model_name="m")
    return [(unit, cand)]


def _events():
    out = []
    return out, (lambda et, p: out.append((et, p)))


def test_r100a_redeclaration_unicode_quotes_engage():
    """THE 0232 SPECIMEN: the name parses from gcc's redeclaration
    spelling with Unicode curly quotes — the rung engages (no
    no_name_in_diagnostic) and lands the correct cut."""
    acc = _fixture()
    evs, j = _events()
    out = _try_duplicate_eradication_repair(
        [NS(message=_SPECIMEN)], _ORIGINAL, acc, 0, journal=j)
    assert out is not None, evs
    assert not any(r == "no_name_in_diagnostic" for _, r in evs)
    fixed = out[0][1].resolved_text
    assert "\tphp_socket_t clisock;\n" not in fixed   # the bare decl cut
    assert "clisock = accept(sock" in fixed            # the intent kept


def test_r100a_redeclaration_ascii_quotes_engage():
    acc = _fixture()
    evs, j = _events()
    out = _try_duplicate_eradication_repair(
        [NS(message="xp_socket.c:873:22: error: redeclaration of "
                    "'clisock' with no linkage")],
        _ORIGINAL, acc, 0, journal=j)
    assert out is not None, evs


def test_r100a_redefinition_vocabulary_unchanged():
    """The S30-156a control: the redefinition verb (both quote styles)
    still parses."""
    acc = _fixture()
    for msg in ("x.c:9:1: error: redefinition of \u2018clisock\u2019",
                "x.c:9:1: error: redefinition of 'clisock'"):
        evs, j = _events()
        out = _try_duplicate_eradication_repair(
            [NS(message=msg)], _ORIGINAL, acc, 0, journal=j)
        assert out is not None, (msg, evs)


def test_r100a_identical_redeclarations_cut_the_second():
    """Two byte-identical declarations: the pure-echo rule (the second
    goes), regardless of which verb gcc used."""
    buf = ("int f(void) {\n\tint clisock;\n\tint clisock;\n"
           "\tx = clisock;\n\treturn 0;\n}\n")
    orig = buf.replace("\tint clisock;\n", "", 1)
    S = lambda l, t: ConflictSide(label=l, text=t)  # noqa: E731
    unit = ConflictUnit(
        session_id="s", step_index=1, path="x.c", language="c",
        unit_id="x.c:1:5", unit_kind="whole_file",
        base=S("BASE", ""), current=S("CURRENT_UPSTREAM_SIDE", ""),
        replayed=S("REPLAYED_COMMIT_SIDE", ""),
        original_worktree_text=orig, marker_span=None,
        structural_metadata={})
    cand = CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, resolved_text=buf,
        prompt_version="t", provenance="llm", model_name="m")
    evs, j = _events()
    out = _try_duplicate_eradication_repair(
        [NS(message=_SPECIMEN)], orig, [(unit, cand)], 0, journal=j)
    assert out is not None, evs
    assert out[0][1].resolved_text.count("int clisock;") == 1
