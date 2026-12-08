"""M9 / SA8 and SA21: THE PROBE SPEC AND THE STEP PROBE.

PROBES ARE DATA: a ProbeSpec is the serializable argv + the input value
+ the metadata — execution stays with the executor (SA1's
run_behavior_probe against S/R/T/C). Direct construction validates what
from_dict validates: a garbled entry is rejected with its type named,
never coerced, and a truncated store dict never fabricates a null input
under a borrowed class label.

THE STEP PROBE (SA21): the step's own conflicted file, run as an
import-time probe. Its selection is LANGUAGE-AWARE (S29-377): python
runs the file as an import-time script, C and C++ parse through
cc/c++ -fsyntax-only, PHP through php -l where the binary exists (an
absent one is a NAMED decline); Rust is recorded out.

The generators and the ranking this module was named for — eight
generators of declared surface material, the surface records they read,
and five weighted factors that ordered their probes — had no caller and
are gone, with the template substitution that turned a generated input
into a spec.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

#: M9/SA21: the step's own conflicted file, run as an import-time
#: probe (the file executing IS the behavior being compared). The
#: origin is provenance, never a prediction (the S29-338c law).
KIND_LIVE_SURFACE = "live_surface"

#: M9/L0 (S29-347): a probe whose input is an EXISTING TEST
#: discovered by SA4 over the step's own four trees — the test FILE
#: run as the probe (its body EXECUTES, not just imports).
KIND_DISCOVERED_TEST = "discovered_existing_test"


def _require_str(value, what: str) -> str:
    if not isinstance(value, str):
        raise ValueError(
            f"probe {what} must be a string, got "
            f"{type(value).__name__}: {value!r}")
    return value


def _require_str_tuple(value, what: str) -> tuple:
    if not isinstance(value, (list, tuple)):
        raise ValueError(
            f"probe {what} must be a list of strings, got "
            f"{type(value).__name__}")
    return tuple(_require_str(item, f"{what} entry")
                 for item in value)


def _jsonable(value, what: str):
    # RR25-23: allow_nan=False — Python's json admits NaN/Infinity
    # by default (illegal in RFC 8259), and a probe's value is
    # serialized into its command, where a bare NaN token breaks
    # every strict parser downstream
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError(
            f"probe {what} must be a JSON value, got "
            f"{type(value).__name__}: {value!r}")
    return value


@dataclass(frozen=True)
class ProbeSpec:
    """One probe as DATA: the final argv, the input value it feeds,
    and the metadata the audit reads. Execution is the executor's."""

    probe_id: str
    command: tuple               # tuple[str, ...] — final argv
    cwd_rel: str
    focus: str                   # the entity it targets
    input_value: object          # the JSON value
    input_class: str
    origin_kind: str
    provenance: str
    region: str
    detail: str

    def __post_init__(self) -> None:
        for what, value in (
                ("probe_id", self.probe_id),
                ("cwd_rel", self.cwd_rel),
                ("focus", self.focus),
                ("input_class", self.input_class),
                ("origin_kind", self.origin_kind),
                ("provenance", self.provenance),
                ("region", self.region),
                ("detail", self.detail)):
            _require_str(value, what)
        if not isinstance(self.command, (list, tuple)):
            raise ValueError(
                f"probe command must be a list of strings, got "
                f"{type(self.command).__name__}")
        for part in self.command:
            _require_str(part, "command element")
        _jsonable(self.input_value, "input_value")

    def to_dict(self) -> dict:
        return {
            "probe_id": self.probe_id,
            "command": list(self.command),
            "cwd_rel": self.cwd_rel,
            "focus": self.focus,
            "input_value": self.input_value,
            "input_class": self.input_class,
            "origin_kind": self.origin_kind,
            "provenance": self.provenance,
            "region": self.region,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProbeSpec":
        if not isinstance(d, dict):
            raise ValueError(
                f"probe spec must be a dict, got "
                f"{type(d).__name__}")
        # the identity set is REQUIRED — a truncated store dict
        # must not silently fabricate a null input under a
        # borrowed class label (the SA6 lesson: the store is not
        # a bypass around the artifact's own shape)
        for required in ("probe_id", "command", "focus",
                         "input_value", "input_class",
                         "origin_kind"):
            if required not in d:
                raise ValueError(
                    f"probe spec is missing the required field "
                    f"{required!r} — a truncated entry is "
                    f"garbled, not defaulted")
        return cls(
            probe_id=_require_str(d["probe_id"], "probe_id"),
            command=_require_str_tuple(d["command"], "command"),
            cwd_rel=_require_str(d.get("cwd_rel", ""), "cwd_rel"),
            focus=_require_str(d["focus"], "focus"),
            input_value=_jsonable(d["input_value"],
                                  "input_value"),
            input_class=_require_str(d["input_class"],
                                     "input_class"),
            origin_kind=_require_str(d["origin_kind"],
                                     "origin_kind"),
            provenance=_require_str(d.get("provenance", ""),
                                    "provenance"),
            region=_require_str(d.get("region", ""), "region"),
            detail=_require_str(d.get("detail", ""), "detail"),
        )

    #: the class is ABOUT probes, not a pytest test
    __test__ = False


# ----------------------------------------------------------------- S29-377
# THE LANGUAGE CHECKERS (the step probe's per-language commands)

#: S29-377 (S29-376's recorded increment): the shadow pass's
#: probe selection was .py-ONLY — every non-python dataset
#: (php/c/cpp/rust) declined with "no python surface" and the
#: corpus's seven newest flights sat OUTSIDE the shadow's
#: denominator. The table: python stays the file-as-import-
#: script probe (unchanged); C/C++ probe via cc/c++
#: -fsyntax-only (parse-level acceptance — a merge that breaks
#: syntax diverges; includes outside the tree fail IDENTICALLY
#: on all four versions, so uniform errors stay honest
#: AGREEDs, never false witnesses); PHP via php -l,
#: capability-gated (an absent binary is a NAMED decline, not
#: a garbage rc-127 probe). RUST IS RECORDED-OUT: single-file
#: rustc fails for era-independent reasons (extern crates,
#: ``use crate::`` — the live harness's own finding), so a
#: single-file rust probe would be uniform-error noise; the
#: crate-context probe is a later increment.
import shutil as _shutil
import sys as _sys

#: suffix -> (checker argv prefix, input_class, input_class
#: label for the capability decline)
_STEP_CHECKERS: dict = {
    ".py": (None, "file_import"),
    ".c": (("cc", "-fsyntax-only"), "file_parse"),
    ".h": (("cc", "-fsyntax-only"), "file_parse"),
    ".cpp": (("c++", "-fsyntax-only"), "file_parse"),
    ".cc": (("c++", "-fsyntax-only"), "file_parse"),
    ".cxx": (("c++", "-fsyntax-only"), "file_parse"),
    ".hpp": (("c++", "-fsyntax-only"), "file_parse"),
    ".php": (("php", "-l"), "file_parse"),
}


def select_step_probe(units_by_path) \
        -> "tuple[tuple[str, tuple[str, ...], str] | None, str]":
    """The step probe's language-aware selection (probes are
    DATA): the first (sorted) conflicted path whose suffix has
    a checker, with the checker's argv and input class. A
    missing checker binary is a NAMED decline (never a
    garbage command-not-found probe). Returns
    ((probe_file, argv, input_class), "") on success or
    (None, reason) on decline."""
    covered: list = []
    for path in units_by_path:
        # RR25-23: uppercase extensions (foo.CPP, bar.C, mod.PY)
        # are the same files — the suffix normalizes lowercase
        suffix = (path.rsplit(".", 1)[-1].lower()
                  if "." in path else "")
        if f".{suffix}" in _STEP_CHECKERS:
            covered.append(path)
    if not covered:
        return None, ("no probe surface in the step (no "
                      ".py/.c/.cpp/.php file; rust is "
                      "recorded-out — the single-file rustc "
                      "probe is uniform-error noise)")
    # RR16-03: iterate the (sorted) candidates until one's checker is
    # AVAILABLE — the old first-candidate-only check starved steps with
    # a valid .py file whenever an alphabetically-earlier file's
    # interpreter (php, c++) was missing on the host.
    for probe_file in sorted(covered):
        prefix, input_class = _STEP_CHECKERS[
            f".{probe_file.rsplit('.', 1)[-1].lower()}"]
        if prefix is None:
            return (probe_file,
                    (_sys.executable, probe_file),
                    input_class), ""
        binary = prefix[0]
        if _shutil.which(binary) is not None:
            return (probe_file, (*prefix, probe_file),
                    input_class), ""
    return None, ("no probe surface in the step (no candidate's "
                  "checker binary is available)")
